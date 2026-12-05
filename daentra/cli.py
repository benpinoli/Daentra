import argparse
import json
import logging
import os
from datetime import date
from pathlib import Path

import uvicorn
from pydantic import TypeAdapter

from .contracts import Coverage, Key, Label, Program
from .denver import demo_fixture, demo_program
from .optimizer import validate_program
from .runtime import runtime, worker_loop

slug = TypeAdapter(Key).validate_python


def paths(command):
    command.add_argument("--tenant", type=slug, required=True)
    command.add_argument("--program", type=slug, required=True)
    command.add_argument("--expected-revision", type=int, default=0)


def region_paths(command):
    command.add_argument("--region", type=Path, required=True)
    command.add_argument("--cache", type=Path, default=Path(".cache/sources"))
    command.add_argument("--refresh", action="store_true", help="Refresh the street, transit, and local area downloads")
    command.add_argument("--catalog", action="store_true", help="Use the shared PostGIS Census catalog")


def get_catalog(enabled):
    from .catalog import Catalog

    return Catalog(runtime()[0]) if enabled else None


def census_vintage(command):
    command.add_argument("--year", type=int, required=True, choices=range(2020, 2101), metavar="YEAR")


def census_states(command):
    selection = command.add_mutually_exclusive_group(required=True)
    selection.add_argument("--state", action="append", help="State FIPS. Repeat to import multiple states.")
    selection.add_argument("--nationwide", action="store_true", help="Import the 50 states and Washington, D.C.")
    command.add_argument("--cache", type=Path, default=Path(".cache/sources"))


def main():
    parser = argparse.ArgumentParser(prog="daentra")
    subcommands = parser.add_subparsers(dest="command", required=True)
    serve = subcommands.add_parser("serve", help="Run the HTTP service")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", default=8000, type=int)
    worker = subcommands.add_parser("worker", help="Process queued scenarios")
    worker.add_argument("--solve-seconds", default=15, type=float)
    worker.add_argument("--poll-seconds", default=0.25, type=float)
    demo = subcommands.add_parser("seed-denver", help="Install the Denver study fixture")
    demo.add_argument("--tenant", type=slug, default="denver")
    demo.add_argument("--program", type=slug, default="denver")
    demo.add_argument("--expected-revision", type=int, default=0)
    demo.add_argument("--fixture", type=Path, default=Path("mobile-treatment-demo/dist/denver/denver.json"))
    install = subcommands.add_parser("install-program", help="Register a program and its coverage artifact")
    paths(install)
    install.add_argument("--coverage", type=Path, required=True)
    install.add_argument("--config", type=Path, required=True)
    coverage_builder = subcommands.add_parser("build-coverage", help="Build regional coverage from public inputs")
    region_paths(coverage_builder)
    coverage_builder.add_argument("--output", type=Path, required=True)
    publish = subcommands.add_parser("publish-region", help="Build and register a regional program in one command")
    paths(publish)
    region_paths(publish)
    publish.add_argument("--config", type=Path, required=True)
    census = subcommands.add_parser("import-census", help="Load a shared Census vintage into PostGIS")
    census_vintage(census)
    census_states(census)
    census.add_argument("--acs-file", help="Optional path to a pinned ACS B25044 public snapshot")
    census.add_argument("--tiger-file", action="append", default=[], metavar="STATE=PATH", help="Pin a TIGER snapshot")
    counties = subcommands.add_parser("import-counties", help="Load versioned Census county boundaries into PostGIS")
    census_vintage(counties)
    census_states(counties)
    counties.add_argument("--boundary-file", help="Optional path to a pinned Census county boundary ZIP")
    county_list = subcommands.add_parser("list-counties", help="Show county availability and dated routing coverage")
    census_vintage(county_list)
    location = county_list.add_mutually_exclusive_group()
    location.add_argument("--state", help="Limit the list to a two-digit Census state FIPS")
    location.add_argument("--county", help="Show a five-digit county GEOID and its display geometry")
    county_list.add_argument("--date", type=date.fromisoformat, help="List routing coverage for this service date")
    routing = subcommands.add_parser("register-routing", help="Register dated coverage in the shared routing catalog")
    routing.add_argument("--region-id", type=slug, required=True)
    routing.add_argument("--region", type=Path, required=True)
    routing.add_argument("--coverage", type=Path, required=True)
    token = subcommands.add_parser("token", help="Create a token and print it once")
    token.add_argument("--tenant", type=slug, required=True)
    token.add_argument("--role", choices=("viewer", "planner", "admin"), required=True)
    token.add_argument("--subject", type=TypeAdapter(Label).validate_python, required=True)
    subcommands.add_parser("revoke-token", help="Revoke the token supplied in DAENTRA_ACCESS_TOKEN")
    logging.basicConfig(level=logging.INFO)
    args = parser.parse_args()
    if args.command == "serve":
        uvicorn.run("daentra.api:create_app", factory=True, host=args.host, port=args.port)
        return
    try:
        if args.command == "build-coverage":
            try:
                from .build_coverage import build_file
            except ImportError as exc:
                parser.error(f"Install the data dependencies with uv sync --group data. {exc}")
            print(json.dumps(build_file(args.region, args.cache, args.output, args.refresh, get_catalog(args.catalog))))
            return
        if args.command in {"import-census", "import-counties"}:
            from .catalog import US_STATES, Catalog
            from .region import (
                SourceCache,
                census_origins,
                county_boundaries,
                state_demographics,
            )

            states = US_STATES if args.nationwide else list(dict.fromkeys(args.state))
            if not set(states) <= set(US_STATES) | {"72"}:
                parser.error("Supply supported Census state codes")
            catalog = Catalog(runtime()[0])
            catalog.initialize()
            cache = SourceCache(args.cache, Path.cwd())
            if args.command == "import-counties":
                boundaries, digest = county_boundaries(cache, args.year, states, args.boundary_file)
                count = catalog.replace_counties(args.year, boundaries, digest)
                print(json.dumps({"vintage": args.year, "counties": count, "source_digest": digest}))
                return
            overrides = dict(entry.split("=", 1) for entry in args.tiger_file)
            weights = state_demographics(cache, args.year, states, args.acs_file)
            for state in states:
                origins, sources = census_origins(cache, args.year, {}, args.acs_file, overrides, states={state},
                                                  household_data=weights.pop(state))
                count = catalog.replace(args.year, origins, sources)
                print(json.dumps({"state": state, "counties": count, "origins": len(origins)}), flush=True)
            return
        database, artifacts = runtime()
        if args.command in {"list-counties", "register-routing"}:
            from .catalog import Catalog

            catalog = Catalog(database)
            catalog.initialize()
            if args.command == "list-counties":
                if args.county:
                    result = catalog.county(args.year, args.county, args.date)
                    if result is None:
                        raise ValueError("This county and Census vintage are not in the catalog")
                else:
                    result = catalog.counties(args.year, args.state, args.date)
            else:
                from .build_coverage import Region

                region = Region.model_validate_json(args.region.read_bytes())
                coverage = Coverage.model_validate_json(args.coverage.read_bytes())
                digest = artifacts.put(coverage)
                result = catalog.register_routing(args.region_id, region, digest, artifacts.load(digest))
            print(json.dumps(result, default=str))
        elif args.command == "worker":
            if not 0.1 <= args.solve_seconds <= 120 or not 0.05 <= args.poll_seconds <= 30:
                parser.error("Worker solve limit must be 0.1–120 seconds and poll interval 0.05–30 seconds")
            worker_loop(database, artifacts, args.solve_seconds, args.poll_seconds)
        elif args.command == "token":
            print(database.create_token(args.tenant, args.role, os.environ.get("DAENTRA_ACCESS_TOKEN"), args.subject))
        elif args.command == "revoke-token":
            if not database.revoke_token(os.environ.get("DAENTRA_ACCESS_TOKEN", "")):
                parser.error("No matching token")
        else:
            if args.command == "publish-region":
                from .build_coverage import from_file

                coverage = from_file(args.region, args.cache, args.refresh, get_catalog(args.catalog))
            elif args.command == "seed-denver":
                coverage = demo_fixture(args.fixture)
            else:
                coverage = Coverage.model_validate_json(args.coverage.read_bytes())
            digest = artifacts.put(coverage)
            program = (
                demo_program(coverage, digest) if args.command == "seed-denver" else
                Program.model_validate(json.loads(args.config.read_bytes()) | {"coverage": digest})
            )
            validate_program(artifacts.load(digest), program)
            existing = database.get_program(args.tenant, args.program)
            expected = args.expected_revision
            if (args.command == "seed-denver" and existing and expected == 0
                    and existing["config"] == program.model_dump(mode="json")):
                expected = existing["revision"]
            revision = database.put_program(args.tenant, args.program, program, expected)
            print(json.dumps({"program": args.program, "revision": revision, "coverage": digest}))
    except ImportError as exc:
        parser.exit(1, f"Install the data or cloud dependencies with uv sync --group data --group cloud. {exc}\n")
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
