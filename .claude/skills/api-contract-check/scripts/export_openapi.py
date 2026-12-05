#!/usr/bin/env python3
"""Export the OpenAPI document of a FastAPI application to JSON.

Usage:
    python export_openapi.py app.main:app -o openapi.json
    python export_openapi.py app.main:create_app --app-dir /path/to/checkout

The target is `module.path:attribute`. If the attribute is a callable without an
`openapi` method (an app factory), it is called with no arguments.

Run it with the project's own interpreter so the project's FastAPI/Pydantic
versions are used. Importing the app may require environment variables; provide
dummy values rather than real secrets.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import sys


def load_app(target: str):
    module_name, _, attr_path = target.partition(":")
    if not module_name:
        raise SystemExit(f"invalid target {target!r}; expected 'module.path:attribute'")
    module = importlib.import_module(module_name)
    obj = module
    for part in (attr_path or "app").split("."):
        obj = getattr(obj, part)
    if callable(obj) and not hasattr(obj, "openapi"):
        obj = obj()
    if not hasattr(obj, "openapi"):
        raise SystemExit(f"{target!r} does not resolve to a FastAPI application")
    return obj


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("target", help="import path of the app, e.g. app.main:app")
    parser.add_argument("-o", "--output", help="output file (default: stdout)")
    parser.add_argument(
        "--app-dir",
        default=".",
        help="directory to import the app from (e.g. a git worktree of the base ref); default: cwd",
    )
    args = parser.parse_args()

    app_dir = os.path.abspath(args.app_dir)
    output = os.path.abspath(args.output) if args.output else None
    # Import from app_dir only: make sure a same-named package in cwd doesn't win.
    sys.path = [p for p in sys.path if os.path.abspath(p or ".") != os.getcwd()]
    sys.path.insert(0, app_dir)
    os.chdir(app_dir)

    app = load_app(args.target)
    spec = app.openapi()
    text = json.dumps(spec, indent=2, sort_keys=True, default=str)

    if output:
        with open(output, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    else:
        sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
