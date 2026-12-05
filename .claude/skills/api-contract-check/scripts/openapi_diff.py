#!/usr/bin/env python3
"""Compare two OpenAPI 3.x documents and classify contract changes.

Usage:
    python openapi_diff.py base.json head.json [--format markdown|json] [--fail-on breaking|risky|never]

Classifies each change as BREAKING, RISKY, or SAFE from the point of view of an
existing client. Direction matters: request schemas may only become more
permissive; response schemas may only become more constrained.

This is a structural diff only. It cannot see behavior changes (defaults applied
in code, validators, sort order, side effects); those need a code review.

Exit code: 1 if findings at or above --fail-on (default: breaking), else 0.
Standard library only; works on Python 3.8+.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

HTTP_METHODS = ("get", "put", "post", "delete", "patch", "options", "head", "trace")
BREAKING, RISKY, SAFE = "BREAKING", "RISKY", "SAFE"
LEVEL_ORDER = {BREAKING: 0, RISKY: 1, SAFE: 2}

# Constraints where the new value being *larger* tightens a request (min-like),
# and where it being *smaller* tightens a request (max-like).
MIN_LIKE = ("minimum", "exclusiveMinimum", "minLength", "minItems", "minProperties")
MAX_LIKE = ("maximum", "exclusiveMaximum", "maxLength", "maxItems", "maxProperties")


class Findings:
    def __init__(self) -> None:
        self.items: List[Dict[str, str]] = []

    def add(self, level: str, where: str, message: str) -> None:
        self.items.append({"level": level, "where": where, "message": message})


class Spec:
    def __init__(self, doc: Dict[str, Any]) -> None:
        self.doc = doc

    def deref(self, node: Any) -> Tuple[Any, Optional[str]]:
        """Follow local $ref chains. Returns (resolved node, last ref name)."""
        ref_name = None
        seen: Set[str] = set()
        while isinstance(node, dict) and "$ref" in node:
            ref = node["$ref"]
            if not isinstance(ref, str) or not ref.startswith("#/") or ref in seen:
                break
            seen.add(ref)
            ref_name = ref.rsplit("/", 1)[-1]
            target: Any = self.doc
            for part in ref[2:].split("/"):
                part = part.replace("~1", "/").replace("~0", "~")
                target = target.get(part, {}) if isinstance(target, dict) else {}
            node = target
        return (node if node is not None else {}), ref_name


# --------------------------------------------------------------------------- schema helpers


def is_null_schema(schema: Dict[str, Any]) -> bool:
    return schema.get("type") == "null" or schema.get("enum") == [None]


def split_nullable(spec: Spec, schema: Any) -> Tuple[Dict[str, Any], bool, List[Dict[str, Any]]]:
    """Return (resolved schema, nullable, non-null union members).

    Handles OpenAPI 3.0 `nullable: true`, 3.1 `type: [x, "null"]`, and the
    Pydantic v2 `anyOf: [X, {type: null}]` pattern.
    """
    schema, _ = spec.deref(schema)
    if not isinstance(schema, dict):
        return {}, False, []
    nullable = bool(schema.get("nullable"))
    t = schema.get("type")
    if isinstance(t, list) and "null" in t:
        nullable = True
    for key in ("anyOf", "oneOf"):
        if key in schema:
            members = []
            for m in schema[key]:
                r, _ = spec.deref(m)
                if isinstance(r, dict) and is_null_schema(r):
                    nullable = True
                else:
                    members.append(m)
            return schema, nullable, members
    return schema, nullable, [schema]


def type_signature(spec: Spec, schema: Any, depth: int = 0) -> str:
    """Shallow, comparable description of a schema's type."""
    resolved, ref_name = spec.deref(schema)
    if not isinstance(resolved, dict) or depth > 4:
        return "any"
    _, _, members = split_nullable(spec, resolved)
    if len(members) > 1:
        return "|".join(sorted({type_signature(spec, m, depth + 1) for m in members}))
    if members and members[0] is not resolved:
        return type_signature(spec, members[0], depth + 1)
    t = resolved.get("type")
    if isinstance(t, list):
        t = "|".join(sorted(x for x in t if x != "null"))
    if "allOf" in resolved and len(resolved["allOf"]) == 1:
        return type_signature(spec, resolved["allOf"][0], depth + 1)
    if t == "array":
        return f"array<{type_signature(spec, resolved.get('items', {}), depth + 1)}>"
    if t == "object" or "properties" in resolved:
        return "object"
    if t is None:
        if "enum" in resolved:
            return "enum"
        return "any"
    fmt = resolved.get("format")
    return f"{t}({fmt})" if fmt else str(t)


def type_set(spec: Spec, schema: Any) -> Set[str]:
    _, _, members = split_nullable(spec, schema)
    return {type_signature(spec, m) for m in members} or {"any"}


def widens(old: Set[str], new: Set[str]) -> bool:
    """True if every old type is still accepted by new (integer fits in number)."""
    if "any" in new:
        return True
    for t in old:
        if t in new:
            continue
        if t.startswith("integer") and any(n.startswith("number") for n in new):
            continue
        return False
    return True


def single_member(spec: Spec, schema: Any) -> Optional[Dict[str, Any]]:
    _, _, members = split_nullable(spec, schema)
    if len(members) != 1:
        return None
    resolved, _ = spec.deref(members[0])
    if isinstance(resolved, dict) and "allOf" in resolved and len(resolved["allOf"]) == 1:
        resolved, _ = spec.deref(resolved["allOf"][0])
    return resolved if isinstance(resolved, dict) else None


# --------------------------------------------------------------------------- schema comparison


def compare_schema(
    base: Spec,
    head: Spec,
    old: Any,
    new: Any,
    where: str,
    direction: str,
    out: Findings,
    visited: Optional[Set[Tuple[int, int]]] = None,
) -> None:
    """direction: 'request' (client -> server) or 'response' (server -> client)."""
    visited = visited if visited is not None else set()
    key = (id(base.deref(old)[0]), id(head.deref(new)[0]))
    if key in visited:
        return
    visited.add(key)

    _, old_null, _ = split_nullable(base, old)
    _, new_null, _ = split_nullable(head, new)
    if direction == "response" and new_null and not old_null:
        out.add(BREAKING, where, "response value can now be null")
    if direction == "request" and old_null and not new_null:
        out.add(BREAKING, where, "null is no longer accepted")

    old_types, new_types = type_set(base, old), type_set(head, new)
    if old_types != new_types:
        if direction == "request":
            if widens(old_types, new_types):
                out.add(SAFE, where, f"accepted type widened {sorted(old_types)} -> {sorted(new_types)}")
            else:
                out.add(BREAKING, where, f"type changed {sorted(old_types)} -> {sorted(new_types)}")
        else:
            if widens(new_types, old_types):
                out.add(SAFE, where, f"type narrowed {sorted(old_types)} -> {sorted(new_types)}")
            else:
                out.add(BREAKING, where, f"type changed {sorted(old_types)} -> {sorted(new_types)}")
        return

    o, n = single_member(base, old), single_member(head, new)
    if o is None or n is None:
        return

    # enums
    if "enum" in o or "enum" in n:
        old_enum = {json.dumps(v, sort_keys=True) for v in o.get("enum", [])}
        new_enum = {json.dumps(v, sort_keys=True) for v in n.get("enum", [])}
        removed, added = old_enum - new_enum, new_enum - old_enum
        if "enum" in o and "enum" not in n:
            removed, added = set(), set()
            if direction == "response":
                out.add(RISKY, where, "enum constraint removed; arbitrary values may now be returned")
        elif "enum" not in o and "enum" in n:
            if direction == "request":
                out.add(BREAKING, where, "value is now restricted to an enum")
            removed, added = set(), set()
        if removed:
            level = BREAKING if direction == "request" else SAFE
            out.add(level, where, f"enum values removed: {', '.join(sorted(removed))}")
        if added:
            level = SAFE if direction == "request" else RISKY
            note = "" if direction == "request" else " (clients with exhaustive enum handling may fail)"
            out.add(level, where, f"enum values added: {', '.join(sorted(added))}{note}")

    # constraints only matter for what the server accepts
    if direction == "request":
        for c in MIN_LIKE:
            if c in n and (c not in o or _num(n[c]) > _num(o[c])):
                out.add(BREAKING, where, f"{c} tightened {o.get(c)} -> {n[c]}")
        for c in MAX_LIKE:
            if c in n and (c not in o or _num(n[c]) < _num(o[c])):
                out.add(BREAKING, where, f"{c} tightened {o.get(c)} -> {n[c]}")
        if n.get("pattern") and n.get("pattern") != o.get("pattern"):
            out.add(BREAKING if not o.get("pattern") else RISKY, where,
                    f"pattern changed {o.get('pattern')!r} -> {n['pattern']!r}")
        if o.get("additionalProperties") is not False and n.get("additionalProperties") is False:
            out.add(BREAKING, where, "extra properties are now rejected")

    # arrays
    if "items" in o and "items" in n:
        compare_schema(base, head, o["items"], n["items"], f"{where}[]", direction, out, visited)

    # objects
    old_props, new_props = o.get("properties", {}), n.get("properties", {})
    old_req, new_req = set(o.get("required", [])), set(n.get("required", []))
    if old_props or new_props:
        for name in sorted(set(old_props) | set(new_props)):
            path = f"{where}.{name}"
            if name not in new_props:
                if direction == "response":
                    out.add(BREAKING, path, "field removed from response")
                elif n.get("additionalProperties") is False:
                    out.add(BREAKING, path, "field removed and extra properties are rejected")
                else:
                    out.add(RISKY, path, "field removed from request; clients still sending it are silently ignored")
                continue
            if name not in old_props:
                if direction == "request" and name in new_req:
                    out.add(BREAKING, path, "new required field")
                else:
                    out.add(SAFE, path, "field added")
                continue
            if direction == "request" and name in new_req and name not in old_req:
                out.add(BREAKING, path, "field became required")
            if direction == "response" and name in old_req and name not in new_req:
                out.add(RISKY, path, "field is no longer guaranteed to be present")
            compare_schema(base, head, old_props[name], new_props[name], path, direction, out, visited)


def _num(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


# --------------------------------------------------------------------------- operations


def normalize_path(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


def path_param_names(path: str) -> List[str]:
    return re.findall(r"\{([^}:]+)", path)


def collect_operations(spec: Spec) -> Dict[Tuple[str, str], Tuple[str, Dict[str, Any], List[Any]]]:
    ops = {}
    for path, item in (spec.doc.get("paths") or {}).items():
        item, _ = spec.deref(item)
        shared_params = item.get("parameters", [])
        for method in HTTP_METHODS:
            if method in item:
                ops[(normalize_path(path), method)] = (path, item[method], shared_params)
    return ops


def collect_params(spec: Spec, path: str, op: Dict[str, Any], shared: List[Any]) -> Dict[Tuple[str, str], Dict[str, Any]]:
    params: Dict[Tuple[str, str], Dict[str, Any]] = {}
    order = path_param_names(path)
    for raw in list(shared) + list(op.get("parameters", [])):
        p, _ = spec.deref(raw)
        loc, name = p.get("in"), p.get("name", "")
        if loc == "path":
            # Path params are positional for clients; renaming one is not breaking.
            key = ("path", f"#{order.index(name)}" if name in order else name)
        elif loc == "header":
            key = (loc, name.lower())
        else:
            key = (loc, name)
        params[key] = p
    return params


def effective_security(spec: Spec, op: Dict[str, Any]) -> List[Dict[str, List[str]]]:
    sec = op.get("security", spec.doc.get("security", []))
    return [s for s in (sec or [])]


def security_label(reqs: List[Dict[str, List[str]]]) -> str:
    if not reqs or all(not r for r in reqs):
        return "none"
    return " OR ".join(" + ".join(f"{k}{sorted(v) if v else ''}" for k, v in sorted(r.items())) or "anonymous" for r in reqs)


def compare_operation(base: Spec, head: Spec, old: Tuple, new: Tuple, where: str, out: Findings) -> None:
    old_path, old_op, old_shared = old
    new_path, new_op, new_shared = new

    if new_op.get("deprecated") and not old_op.get("deprecated"):
        out.add(SAFE, where, "marked deprecated")
    if old_op.get("operationId") and old_op.get("operationId") != new_op.get("operationId"):
        out.add(RISKY, where, f"operationId changed {old_op.get('operationId')!r} -> {new_op.get('operationId')!r} "
                              "(renames methods in generated SDKs)")

    # security
    old_sec, new_sec = effective_security(base, old_op), effective_security(head, new_op)
    old_open = not old_sec or any(not r for r in old_sec)
    new_open = not new_sec or any(not r for r in new_sec)
    if old_open and not new_open:
        out.add(BREAKING, where, f"authentication now required ({security_label(new_sec)})")
    elif not old_open and new_open:
        out.add(RISKY, where, "authentication no longer required — confirm this is intentional (security review)")
    elif security_label(old_sec) != security_label(new_sec):
        out.add(RISKY, where, f"security requirements changed {security_label(old_sec)} -> {security_label(new_sec)}")

    # parameters
    old_params = collect_params(base, old_path, old_op, old_shared)
    new_params = collect_params(head, new_path, new_op, new_shared)
    for key in sorted(set(old_params) | set(new_params)):
        loc, name = key
        pw = f"{where} {loc} param '{name}'"
        if key not in new_params:
            out.add(RISKY, pw, "parameter removed (FastAPI silently ignores unknown params; clients won't notice)")
            continue
        np_ = new_params[key]
        if key not in old_params:
            out.add(BREAKING if np_.get("required") else SAFE, pw,
                    "new required parameter" if np_.get("required") else "optional parameter added")
            continue
        op_ = old_params[key]
        if np_.get("required") and not op_.get("required"):
            out.add(BREAKING, pw, "parameter became required")
        old_default = (base.deref(op_.get("schema", {}))[0] or {}).get("default")
        new_default = (head.deref(np_.get("schema", {}))[0] or {}).get("default")
        if old_default != new_default and not np_.get("required"):
            out.add(RISKY, pw, f"default changed {old_default!r} -> {new_default!r}")
        compare_schema(base, head, op_.get("schema", {}), np_.get("schema", {}), pw, "request", out)

    # request body
    old_body, _ = base.deref(old_op.get("requestBody")) if old_op.get("requestBody") else (None, None)
    new_body, _ = head.deref(new_op.get("requestBody")) if new_op.get("requestBody") else (None, None)
    if new_body and not old_body:
        out.add(BREAKING if new_body.get("required") else SAFE, f"{where} body",
                "request body now required" if new_body.get("required") else "optional request body added")
    elif old_body and not new_body:
        out.add(RISKY, f"{where} body", "request body removed; clients still sending one are ignored")
    elif old_body and new_body:
        if new_body.get("required") and not old_body.get("required"):
            out.add(BREAKING, f"{where} body", "request body became required")
        old_content, new_content = old_body.get("content", {}), new_body.get("content", {})
        for media in sorted(set(old_content) - set(new_content)):
            out.add(BREAKING, f"{where} body", f"content type {media} no longer accepted")
        for media in sorted(set(old_content) & set(new_content)):
            compare_schema(base, head, old_content[media].get("schema", {}), new_content[media].get("schema", {}),
                           f"{where} body", "request", out)

    # responses
    old_resp, new_resp = old_op.get("responses", {}), new_op.get("responses", {})
    for code in sorted(set(old_resp) | set(new_resp)):
        rw = f"{where} -> {code}"
        if code not in new_resp:
            level = BREAKING if str(code).startswith("2") else RISKY
            out.add(level, rw, "response status code removed")
            continue
        if code not in old_resp:
            out.add(RISKY if str(code).startswith("2") else SAFE, rw, "response status code added")
            continue
        o, _ = base.deref(old_resp[code])
        n, _ = head.deref(new_resp[code])
        oc, nc = (o or {}).get("content", {}), (n or {}).get("content", {})
        if oc and not nc:
            out.add(BREAKING, rw, "response body removed")
        for media in sorted(set(oc) - set(nc)):
            if nc:
                out.add(BREAKING, rw, f"response content type {media} removed")
        for media in sorted(set(oc) & set(nc)):
            compare_schema(base, head, oc[media].get("schema", {}), nc[media].get("schema", {}), rw, "response", out)


def diff(base_doc: Dict[str, Any], head_doc: Dict[str, Any]) -> Findings:
    base, head = Spec(base_doc), Spec(head_doc)
    out = Findings()
    old_ops, new_ops = collect_operations(base), collect_operations(head)

    removed = set(old_ops) - set(new_ops)
    added = set(new_ops) - set(old_ops)

    # Trailing-slash moves are reported as such rather than as remove + add.
    for key in sorted(removed):
        npath, method = key
        alt = (npath.rstrip("/") if npath.endswith("/") else npath + "/", method)
        if alt in added:
            removed.discard(key)
            added.discard(alt)
            where = f"{method.upper()} {old_ops[key][0]}"
            out.add(RISKY, where, f"trailing slash changed -> {new_ops[alt][0]} (clients get a 307 redirect)")
            compare_operation(base, head, old_ops[key], new_ops[alt], where, out)

    for key in sorted(removed):
        out.add(BREAKING, f"{key[1].upper()} {old_ops[key][0]}", "operation removed")
    for key in sorted(added):
        out.add(SAFE, f"{key[1].upper()} {new_ops[key][0]}", "operation added")
    for key in sorted(set(old_ops) & set(new_ops)):
        compare_operation(base, head, old_ops[key], new_ops[key], f"{key[1].upper()} {new_ops[key][0]}", out)

    # de-duplicate (shared schemas can be reached via several routes; keep each unique)
    seen, unique = set(), []
    for f in out.items:
        sig = (f["level"], f["where"], f["message"])
        if sig not in seen:
            seen.add(sig)
            unique.append(f)
    out.items = sorted(unique, key=lambda f: (LEVEL_ORDER[f["level"]], f["where"]))
    return out


def render_markdown(findings: Findings) -> str:
    counts = {lvl: sum(1 for f in findings.items if f["level"] == lvl) for lvl in LEVEL_ORDER}
    lines = [f"# OpenAPI diff: {counts[BREAKING]} breaking, {counts[RISKY]} risky, {counts[SAFE]} safe", ""]
    if not findings.items:
        lines.append("No contract changes detected.")
    for lvl in (BREAKING, RISKY, SAFE):
        group = [f for f in findings.items if f["level"] == lvl]
        if group:
            lines.append(f"## {lvl}")
            lines.extend(f"- `{f['where']}` — {f['message']}" for f in group)
            lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", help="OpenAPI JSON of the base (old) version")
    parser.add_argument("head", help="OpenAPI JSON of the head (new) version")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--fail-on", choices=("breaking", "risky", "never"), default="breaking")
    args = parser.parse_args()

    with open(args.base, encoding="utf-8") as fh:
        base_doc = json.load(fh)
    with open(args.head, encoding="utf-8") as fh:
        head_doc = json.load(fh)

    findings = diff(base_doc, head_doc)
    if args.format == "json":
        print(json.dumps(findings.items, indent=2))
    else:
        print(render_markdown(findings))

    levels = {f["level"] for f in findings.items}
    if args.fail_on == "breaking" and BREAKING in levels:
        return 1
    if args.fail_on == "risky" and levels & {BREAKING, RISKY}:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
