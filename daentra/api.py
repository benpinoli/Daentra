import csv
import io
from enum import IntEnum
from importlib.metadata import version
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import RedirectResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from .contracts import Digest, Key, Program, Record, Scenario
from .optimizer import prepare, validate_program
from .region_setup import configure_region_setup
from .runtime import runtime
from .storage import Conflict, approval_digest, program_from

WEB = Path(__file__).with_name("web")
REGION_SETUP_WEB = Path(__file__).with_name("region_setup_web")
RUN_ID = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
bearer = HTTPBearer(auto_error=False)


class Role(IntEnum):
    viewer = 0
    planner = 1
    admin = 2


class ProgramUpdate(Record):
    expected_revision: Annotated[int, Field(ge=0)]
    program: Program


class Approval(Record):
    schedule_digest: Digest


def create_app(database=None, artifacts=None):
    if database is None or artifacts is None:
        database, artifacts = runtime()
    app = FastAPI(title="Daentra", version=version("daentra"))
    app.add_middleware(GZipMiddleware, minimum_size=2048)

    @app.middleware("http")
    async def headers(request, call_next):
        length = request.headers.get("content-length")
        if request.method in {"POST", "PUT"}:
            if length is None:
                return Response(status_code=411)
            if not length.isdecimal() or len(length) > 10 or int(length) > 2 * 1024 * 1024:
                return Response(status_code=413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        if request.url.path.startswith(("/planner", "/setup")):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
            )
        return response

    def require(role):
        def authenticate(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
            account = database.principal(credentials.credentials) if credentials else None
            if not account:
                raise HTTPException(401, "A valid access token is required", headers={"WWW-Authenticate": "Bearer"})
            if Role[account["role"]] < role:
                raise HTTPException(403, "This account does not have permission")
            return account
        return authenticate

    viewer, planner, admin = (Depends(require(role)) for role in Role)
    configure_region_setup(app, database, artifacts, admin)

    def get_program(account, program_id):
        row = database.get_program(account["tenant"], program_id)
        if row is None:
            raise HTTPException(404, "Program not found")
        return row

    def get_run(account, program_id, run_id):
        job = database.get_run(account["tenant"], program_id, run_id)
        if job is None:
            raise HTTPException(404, "Run not found")
        return job

    def get_inventory(digest, missing=503):
        try:
            return artifacts.load(digest)
        except (OSError, ValueError) as exc:
            raise HTTPException(missing, "Routing coverage is unavailable") from exc

    def map_payload(coverage):
        return {
            "name": coverage.name, "week": coverage.week, "timezone": coverage.timezone,
            "mode": coverage.mode, "travel_minutes": coverage.travel_minutes, "dates": coverage.dates,
            "grid": coverage.grid, "sites": coverage.sites, "origins": coverage.origins, "sources": coverage.sources,
        }

    def summarize_program(row):
        return {"id": row["id"], "revision": row["revision"], "program": row["config"]}

    @app.get("/healthz", include_in_schema=False)
    def health():
        with database.engine.connect() as conn:
            conn.exec_driver_sql("SELECT 1")
        return {"status": "ok"}

    @app.get("/api/account")
    def account_info(account=viewer):
        return dict(account)

    @app.get("/api/programs")
    def programs_list(account=viewer):
        return [summarize_program(row) for row in database.list_programs(account["tenant"])]

    @app.get("/api/programs/{program_id}")
    def program_detail(program_id: Key, account=viewer):
        row = get_program(account, program_id)
        inventory = get_inventory(row["config"]["coverage"])
        return summarize_program(row) | {"coverage": map_payload(inventory.coverage)}

    @app.put("/api/programs/{program_id}")
    def program_update(program_id: Key, changes: ProgramUpdate, account=admin):
        current = database.get_program(account["tenant"], program_id)
        if current is None or current["config"]["coverage"] != changes.program.coverage:
            raise HTTPException(422, "An operator must register the program's regional coverage first")
        inventory = get_inventory(changes.program.coverage)
        try:
            validate_program(inventory, changes.program)
            revision = database.put_program(account["tenant"], program_id, changes.program, changes.expected_revision)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"id": program_id, "revision": revision}

    @app.get("/api/programs/{program_id}/runs")
    def run_list(program_id: Key, limit: Annotated[int, Query(ge=1, le=100)] = 20, account=viewer):
        get_program(account, program_id)
        return [dict(row) for row in database.list_runs(account["tenant"], program_id, limit)]

    @app.post("/api/programs/{program_id}/runs", status_code=202)
    def submit_run(program_id: Key, scenario: Scenario,
                   idempotency_key: Annotated[Key | None, Header()] = None, account=planner):
        row = get_program(account, program_id)
        program = program_from(row)
        if scenario.coverage is not None and scenario.coverage != program.coverage:
            raise HTTPException(409, "Program routing coverage has changed. Reload the program.")
        if scenario.program_revision is not None and scenario.program_revision != row["revision"]:
            raise HTTPException(409, "Program configuration has changed. Reload the program.")
        inventory = get_inventory(program.coverage)
        try:
            prepare(inventory, program, scenario)
            run_id = database.submit(account["tenant"], program_id, row["revision"], program, scenario, idempotency_key)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"id": run_id, "url": f"/api/programs/{program_id}/runs/{run_id}"}

    @app.get("/api/programs/{program_id}/runs/{run_id}")
    def run_detail(program_id: Key, run_id: RUN_ID, account=viewer):
        job = get_run(account, program_id, run_id)
        keys = ("id", "state", "created", "program_revision", "scenario", "manifest", "result", "error")
        data = {key: job[key] for key in keys}
        data["fixed"] = job["config"]["fixed"]
        data["published"] = job["config"]["published"]
        data["baseline_label"] = job["config"].get("baseline_label", "Published")
        if job["result"] and "optimized" in job["result"]:
            data["schedule_digest"] = approval_digest(job)
            approved = database.get_approval(account["tenant"], run_id)
            data["approval"] = ({"approved": approved["approved"], "approved_by": approved["approved_by"]}
                                if approved else None)
        return data

    @app.get("/api/programs/{program_id}/runs/{run_id}/coverage")
    def run_coverage(program_id: Key, run_id: RUN_ID, account=viewer):
        job = get_run(account, program_id, run_id)
        return map_payload(get_inventory(job["config"]["coverage"]).coverage)

    @app.post("/api/programs/{program_id}/runs/{run_id}/approval")
    def run_approval(program_id: Key, run_id: RUN_ID, body: Approval, account=planner):
        job = get_run(account, program_id, run_id)
        try:
            approved = database.approve(job, body.schedule_digest, account["subject"])
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        return {key: approved[key] for key in ("run_id", "approved", "approved_by", "schedule_digest")}

    @app.get("/api/programs/{program_id}/runs/{run_id}/schedule.csv")
    def schedule_csv(program_id: Key, run_id: RUN_ID, account=viewer):
        job = get_run(account, program_id, run_id)
        if database.get_approval(account["tenant"], run_id) is None:
            raise HTTPException(409, "Approve this schedule before exporting it")
        inventory = get_inventory(job["config"]["coverage"])
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["date", "site_id", "site", "start_local", "end_local", "time_zone",
                         "latitude", "longitude", "program_revision", "run_id"])
        for shift in job["result"]["optimized"]["shifts"]:
            site = inventory.sites[shift["site"]]
            safe_name = site.name if site.name.lstrip(" \t\r\n")[:1] not in {"=", "+", "-", "@"} else "'" + site.name
            writer.writerow([shift["date"], site.id, safe_name, clock(shift["start"]), clock(shift["end"]),
                             inventory.coverage.timezone, site.lat, site.lon, job["program_revision"], run_id])
        return Response(output.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="schedule-{run_id}.csv"'})

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/planner/")

    if WEB.is_dir():
        app.mount("/planner", StaticFiles(directory=WEB, html=True), name="planner")
    if REGION_SETUP_WEB.is_dir():
        app.mount("/setup", StaticFiles(directory=REGION_SETUP_WEB, html=True), name="region-setup")
    return app


def clock(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"
