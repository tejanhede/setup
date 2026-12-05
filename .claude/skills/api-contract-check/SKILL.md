---
name: api-contract-check
description: Detect breaking and risky changes to an HTTP API contract in a FastAPI / Pydantic service. Use when reviewing or making changes to path operations, routers, Pydantic request/response models, query/path/header parameters, dependencies that enforce auth, exception handlers, status codes, or error response shapes — and before merging any PR that touches the public API. Also use when asked "is this a breaking change?", "will this break clients?", or to review API consistency.
---

# API Contract Check

An API contract is a promise to every client that already exists — mobile apps that won't update for months, partner integrations, generated SDKs, other services. The goal of this skill is to find every way a change could break or surprise an existing client, classify it, and recommend a safe path forward.

Work in two passes: a **mechanical diff** of the OpenAPI spec (catches structural changes), then a **semantic review** of the code diff (catches behavior changes the spec cannot express). Neither alone is sufficient.

---

## Step 1 — Scope the change

1. Determine the base to compare against. Default to the merge-base with the main branch:
   `git merge-base HEAD origin/main` (fall back to `main`, or ask if unclear). If reviewing uncommitted work, compare the working tree against `HEAD`.
2. List changed files: `git diff --name-only <base>`.
3. Identify contract-relevant changes. In a FastAPI codebase these typically live in:
   - Routers / path operation functions (`@router.get`, `APIRouter(prefix=...)`, `include_router(...)`)
   - Pydantic models used as request bodies, `response_model`, or return annotations
   - Parameter declarations (`Query`, `Path`, `Header`, `Cookie`, `Body`, `Form`, `File`)
   - Dependencies (`Depends`, `Security`) — especially auth, pagination, and rate limiting
   - Exception handlers, custom `HTTPException` subclasses, and error schemas
   - Middleware (CORS, auth, response transformation), app-level settings (`root_path`, `redirect_slashes`, `default_response_class`)
   - Serialization config (`model_config`, aliases, `json_encoders`, custom serializers)
   - Enums referenced by schemas

If none of these changed, say so and stop — no contract impact.

## Step 2 — Mechanical OpenAPI diff

Generate the OpenAPI document for both base and head, then diff them.

Locate the FastAPI app object (search for `FastAPI(`; the import path is usually something like `app.main:app` or `src.<pkg>.main:app`). Use the project's virtualenv interpreter.

```bash
SKILL_DIR=.claude/skills/api-contract-check
SCRATCH=$(mktemp -d)

# Head (current working tree)
<venv>/bin/python $SKILL_DIR/scripts/export_openapi.py <module:attr> -o $SCRATCH/head.json

# Base (checked out in an isolated worktree, so the working tree is untouched)
git worktree add --detach $SCRATCH/base <base-ref>
<venv>/bin/python $SKILL_DIR/scripts/export_openapi.py <module:attr> \
    --app-dir $SCRATCH/base -o $SCRATCH/base.json
git worktree remove --force $SCRATCH/base

# Diff
python3 $SKILL_DIR/scripts/openapi_diff.py $SCRATCH/base.json $SCRATCH/head.json
```

Notes:
- Importing the app may require environment variables (DB URL, secrets) because settings are validated at import time. Supply **dummy placeholder values** via env vars; never read or copy real secret files. `.env` files are usually gitignored and will not exist in the base worktree.
- A `ModuleNotFoundError` usually means the wrong interpreter: projects sometimes have several virtualenvs. Use the one that has every dependency the app imports.
- If the app uses a factory (`create_app()`), pass it as `module:create_app` — the export script calls it.
- If the project commits an OpenAPI snapshot (e.g. `openapi.json`), diff against that as the base instead.
- If the app cannot be imported at all, skip to Step 3 and do the analysis from the code diff alone; state this limitation in the report.
- The diff exits non-zero when it finds breaking changes; that is expected, not a tool failure.

Treat the diff output as a starting point. Verify each finding against the code — e.g. a "removed operation" may be an intentional, already-announced removal.

## Step 3 — Semantic review (what OpenAPI does not show)

Read the code diff for contract-relevant files and check every item in [references/breaking-changes.md](references/breaking-changes.md). The highest-yield things to look for:

- **Behavior changes behind an unchanged schema**: different default values, different sort order, changed pagination semantics, filters that now include/exclude different rows, side effects added to a previously safe `GET`, a `PUT` that's no longer idempotent.
- **Validation tightened in code**: new `field_validator` / `model_validator` / manual checks that reject input previously accepted.
- **Error contract changes**: different status code for the same condition, changed `detail` shape, new error codes not declared in `responses=`, `HTTPException` replaced by an unhandled exception (→ 500).
- **Auth changes**: a `Depends`/`Security` added, removed, or reordered; scopes changed; a route moved under a router with different dependencies.
- **Serialization changes**: aliases, `by_alias`, `response_model_exclude_none` / `exclude_unset`, datetime/Decimal/UUID formatting, Pydantic v1→v2 migration differences.
- **Routing changes**: prefix changes, trailing slashes, path parameter type converters, route ordering that causes a new route to shadow an existing one.

## Step 4 — Consistency review

For new or modified endpoints, check that they match the conventions already established in the codebase (look at sibling routers before judging):

- Resource naming (plural nouns, casing style of paths and JSON fields — snake_case vs camelCase is a codebase-wide decision, not a per-endpoint one)
- Same error response shape as other endpoints
- Pagination style and parameter names consistent with existing list endpoints; a maximum page size is enforced
- Correct method semantics and status codes (`201` + resource for create, `204` for empty delete, `404` vs `403` for inaccessible resources per existing convention)
- Explicit `response_model` (or return annotation) so the schema is documented and output is filtered — never return ORM objects or raw dicts with internal fields
- Separate request and response models (no `id`, timestamps, or server-owned fields accepted in create/update bodies)
- `responses=` declares non-default status codes the endpoint can return
- `summary`/`description`/`tags` present if the codebase uses them; `deprecated=True` on anything being phased out

## Step 5 — Classify and report

Classify every finding:

| Level | Meaning |
|---|---|
| **BREAKING** | An existing, correctly-behaving client will fail or misbehave. Must not ship without versioning or a migration plan. |
| **RISKY** | Will break *some* clients depending on how they were written (strict deserializers, exhaustive enum handling, reliance on undocumented behavior). Needs a conscious decision. |
| **SAFE** | Additive or backward compatible. |
| **CONSISTENCY** | Not breaking, but deviates from the API's own conventions. |

Report format:

```markdown
## API Contract Check: <base>..<head>

**Verdict:** BREAKING | RISKY | SAFE   (one line on why)

### Breaking
- `METHOD /path` — what changed. Impact: who breaks and how. Fix: safe alternative.

### Risky
- ...

### Safe
- (brief list)

### Consistency
- ...

### Not verified
- Anything you couldn't check (e.g. app failed to import, external consumers unknown).
```

Be concrete: name the endpoint, the field, the old and new value, and the exact client failure mode (e.g. "clients omitting `x` now receive 422"). Don't pad the report with SAFE items if there are many — summarize them.

## Step 6 — Recommend safe alternatives

For each BREAKING/RISKY finding, propose the backward-compatible version. Standard moves:

- **Rename a field** → add the new field, keep the old one populated (mark deprecated in the schema via `Field(deprecated=True)` or description), remove only after clients migrate.
- **Make an optional input required** → keep it optional with a server-side default; or introduce a new version of the endpoint.
- **Change a field's type** → add a new field with the new type alongside the old.
- **Remove an endpoint** → mark `deprecated=True`, announce, monitor traffic, then remove. Consider `Deprecation`/`Sunset` headers.
- **Change response shape substantially** → new versioned path (`/v2/...`) or content negotiation, per the codebase's versioning convention.
- **Add a new enum value to a response** → confirm clients handle unknown values; document that enums are open.
- **Tighten validation** → apply it only to newly created data, or log-and-allow first to measure impact.
- **Add auth to an endpoint** → coordinate a rollout; a contract change for every caller.

Don't apply fixes unless asked. If the user is the one making the change, offer to implement the safe alternative.
