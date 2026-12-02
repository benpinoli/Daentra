import logging
import os
from importlib.metadata import version
from pathlib import Path
from time import sleep

from .contracts import Scenario
from .coverage import Artifacts, S3Artifacts
from .optimizer import solve
from .storage import Database, program_from

logger = logging.getLogger(__name__)


def runtime():
    home = Path(os.environ.get("DAENTRA_DATA", ".cache/daentra-v1")).resolve()
    home.mkdir(parents=True, exist_ok=True)
    database = Database(os.environ.get("DAENTRA_DATABASE_URL", f"sqlite:///{home / 'db.sqlite3'}"))
    database.initialize()
    bucket = os.environ.get("DAENTRA_COVERAGE_BUCKET")
    artifacts = (S3Artifacts(bucket, os.environ.get("DAENTRA_COVERAGE_PREFIX", "coverage"))
                 if bucket else Artifacts(home / "coverage"))
    return database, artifacts


def process_one(database, artifacts, time_limit=15):
    job = database.claim()
    if job is None:
        return False
    try:
        program = program_from(job)
        inv = artifacts.load(program.coverage)
        result = solve(inv, program, Scenario.model_validate(job["scenario"]), time_limit)
        result["solver_library"] = f"OR-Tools {version('ortools')}"
    except ValueError as exc:
        database.finish(job, error=str(exc)[:300])
    except Exception:
        logger.exception("Worker could not process %s", job["id"])
        database.finish(job, error="An internal worker error prevented completion", retry=True)
    else:
        if not database.finish(job, result):
            logger.warning("Discarded result for an expired claim on %s", job["id"])
    return True


def worker_loop(database, artifacts, time_limit, interval):
    while True:
        if not process_one(database, artifacts, time_limit):
            sleep(interval)
