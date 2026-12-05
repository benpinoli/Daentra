import logging
import os
from datetime import timedelta
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, model_validator

from .contracts import Key, Label, Program, Record, Shift, Site, Window
from .optimizer import validate_program
from .storage import Conflict

logger = logging.getLogger(__name__)


class ClinicWindow(Window):
    day: Annotated[int, Field(strict=True, ge=0, le=6)]
    kind: Literal["candidate", "fixed", "baseline"]


class ClinicSetup(Site):
    windows: list[ClinicWindow] = Field(min_length=1, max_length=32)


class RegionSetup(Record):
    name: Label
    expected_revision: Annotated[int, Field(strict=True, ge=0)] = 0
    clinics: list[ClinicSetup] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def valid_clinics(self):
        if len({clinic.id for clinic in self.clinics}) != len(self.clinics):
            raise ValueError("Use a unique ID for each clinic")
        if not any(window.kind == "candidate" for clinic in self.clinics for window in clinic.windows):
            raise ValueError("Add at least one candidate mobile shift")
        return self


def configure_region_setup(app, database, artifacts, admin):
    template_dir = os.environ.get("DAENTRA_REGION_TEMPLATES")
    templates = ({path.name.removesuffix(".region.json"): path for path in sorted(Path(template_dir).glob("*.region.json"))}
                 if template_dir else {})
    cache_path = Path(os.environ.get("DAENTRA_REGION_SOURCE_CACHE",
                                    str(Path(os.environ.get("DAENTRA_DATA", ".cache/daentra-v1")) / "regional-cache")))
    use_catalog = os.environ.get("DAENTRA_REGION_USE_CATALOG") == "1"
    build_lock = Lock()

    def load_template(path):
        from .build_coverage import Region

        return Region.model_validate_json(path.read_bytes())

    @app.get("/api/region-templates")
    def templates_list(_account=admin):
        try:
            return [{"id": key, **load_template(path).model_dump(
                mode="json", include={"name", "week", "weekdays", "counties", "timezone"})}
                    for key, path in templates.items()]
        except (ImportError, OSError, ValueError) as exc:
            logger.exception("Could not read the configured region templates")
            raise HTTPException(503, "The server's region templates are unavailable") from exc

    @app.post("/api/region-templates/{template_id}/programs/{program_id}")
    def register_region(template_id: Key, program_id: Key, setup: RegionSetup, account=admin):
        path = templates.get(template_id)
        if path is None:
            raise HTTPException(404, "Region template not found")
        current = database.get_program(account["tenant"], program_id)
        if setup.expected_revision != (current["revision"] if current else 0):
            raise HTTPException(409, "The program revision has changed. Use the current revision or a new program ID.")
        if not build_lock.acquire(blocking=False):
            raise HTTPException(409, "A region is being prepared. Retry after that build finishes.")

        try:
            return prepare_region(database, artifacts, cache_path, use_catalog, path, load_template(path),
                                  account["tenant"], program_id, setup)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except (ImportError, OSError) as exc:
            logger.exception("Failed to build the requested coverage")
            raise HTTPException(503, "Regional routing inputs are unavailable") from exc
        finally:
            build_lock.release()


def prepare_region(database, artifacts, cache_path, use_catalog, path, template, tenant, program_id, setup):
    from .build_coverage import build
    from .catalog import Catalog
    from .region import SourceCache

    sites = [Site(id=clinic.id, name=clinic.name, lat=clinic.lat, lon=clinic.lon) for clinic in setup.clinics]
    kinds = {"candidate": [], "fixed": [], "baseline": []}
    grid = template.grid
    for clinic in setup.clinics:
        for window in clinic.windows:
            if (window.day not in template.weekdays or window.start < grid.start or window.end > grid.end
                    or (window.start - grid.start) % grid.step or (window.end - grid.start) % grid.step
                    or window.end - window.start < grid.first_check_in_offset + grid.last_check_in_buffer):
                raise ValueError(f"{clinic.name} has a window outside the region's modeled days or time grid")
            day = template.week + timedelta(days=window.day)
            kinds[window.kind].append(Shift(site=clinic.id, date=day, start=window.start, end=window.end))

    program = Program(name=setup.name, treatment="Mobile care", coverage="0" * 64,
                      candidate_hours=kinds["candidate"], fixed=kinds["fixed"], published=kinds["baseline"],
                      baseline_label="Entered baseline" if kinds["baseline"] else "Fixed clinics only")
    region = template.model_copy(update={"name": setup.name, "sites": sites})
    cache = SourceCache(cache_path, path.resolve().parent)
    digest = artifacts.put(build(region, cache, Catalog(database) if use_catalog else None))
    program = program.model_copy(update={"coverage": digest})
    validate_program(artifacts.load(digest), program)
    revision = database.put_program(tenant, program_id, program, setup.expected_revision)
    return {"id": program_id, "revision": revision, "coverage": digest}
