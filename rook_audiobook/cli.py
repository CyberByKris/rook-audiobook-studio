from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from .errors import RookError
from .capabilities import capability_matrix
from .inventory import inventory_asset, measure_audio
from .planning import dry_run_plan, load_project
from .processing import produce
from .profiles import list_profiles, load_profile
from .authorization import verify_authorization
from .util import write_json_atomic
from .validation import validate_output


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="rook-audiobook")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("profiles")
    commands.add_parser("capabilities")
    inventory = commands.add_parser("inventory")
    inventory.add_argument("path", type=Path)
    inventory.add_argument("--measure", action="store_true")
    plan = commands.add_parser("plan")
    plan.add_argument("--project", required=True, type=Path)
    plan.add_argument("--no-media-inspection", action="store_true")
    plan.add_argument("--output", type=Path)
    for name in ("preflight", "produce"):
        item = commands.add_parser(name)
        item.add_argument("--project", required=True, type=Path)
        item.add_argument("--profile", required=True)
        item.add_argument("--authorization", required=True, type=Path)
        item.add_argument("--authorization-sha256", required=True)
    validate = commands.add_parser("validate")
    validate.add_argument("--profile", required=True)
    validate.add_argument("path", type=Path)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "profiles":
            value = [{"id": p.id, "version": p.version, "formats": sorted(p.output_formats)} for p in list_profiles()]
        elif args.command == "capabilities":
            value = capability_matrix()
        elif args.command == "inventory":
            value = measure_audio(args.path) if args.measure else inventory_asset(args.path)
        elif args.command == "plan":
            value = dry_run_plan(args.project, not args.no_media_inspection)
            if args.output:
                write_json_atomic(args.output, value)
        elif args.command == "preflight":
            project = load_project(args.project)
            value = verify_authorization(project, args.project.resolve(), load_profile(args.profile), args.authorization, args.authorization_sha256)
        elif args.command == "produce":
            value = produce(args.project, args.profile, args.authorization, args.authorization_sha256)
        else:
            value = validate_output(args.path, load_profile(args.profile))
        print(json.dumps(value, indent=2))
        return 0
    except (RookError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"REJECTED: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
