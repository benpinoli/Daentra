import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from daentra.api import create_app
from daentra.catalog import Catalog
from daentra.contracts import Coverage, Scenario
from daentra.coverage import Artifacts
from daentra.denver import demo_fixture, demo_program
from daentra.runtime import process_one
from daentra.storage import LEASE_SECONDS, Database, program_from

FIXTURE = Path(__file__).parents[1] / "mobile-treatment-demo/dist/denver/denver.json"
SCENARIO = {"vans": 1, "shifts": 4, "budget_minutes": 1260, "weighting": "without_vehicle",
            "required_sites": ["eastside", "westside"],
            "windows": [{"start": 480, "end": 795}, {"start": 705, "end": 1020}]}
ENDPOINT = "/api/programs/denver"


def test_county_routing_catalog(tmp_path):
    postgres = os.environ.get("DAENTRA_TEST_DATABASE_URL")
    if not postgres:
        pytest.skip("County routing catalog requires PostgreSQL with PostGIS")
    from daentra.build_coverage import Region

    server = create_engine(postgres)
    schema = f"test_counties_{uuid4().hex}"
    with server.begin() as conn:
        conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
    database = Database(server.url.update_query_dict({"options": f"-csearch_path={schema},public"}))
    try:
        catalog = Catalog(database)
        catalog.initialize()
        county = {"geoid": "49035", "name": "Salt Lake County",
                  "geometry": "MULTIPOLYGON (((-112 40, -111 40, -111 41, -112 40)))"}
        catalog.replace_counties(2024, [county], "a" * 64)
        day = date(2026, 12, 7)
        assert catalog.counties(2024, "49", day)[0]["routing"] == []
        assert catalog.county(2024, "49035")["geometry"]["type"] == "MultiPolygon"
        assert catalog.county(2024, "49036") is None

        site = {"id": "downtown", "name": "Test stop", "lat": 40.76, "lon": -111.89}
        source = {"location": "streets.osm.pbf", "attribution": "Walk network"}
        region = Region(name="Salt Lake", week=day, weekdays=[0], timezone="America/Denver", census_year=2024,
                        counties={"49035": "Salt Lake County"}, sites=[site], streets=source,
                        grid={"start": 480, "end": 540})
        inputs = {"streets": f"Walk network sha256:{'b' * 64}", "households": f"2024 ACS sha256:{'c' * 64}",
                  "tiger-49": f"2024 TIGER/Line sha256:{'d' * 64}"}
        coverage = Coverage(name=region.name, week=day, timezone=region.timezone, mode="walk", grid=region.grid,
                            dates=[day], sites=[site], origins=[{"id": "490351001001", "area": "Salt Lake County",
                                                                "households": 20}],
                            profiles=[{"date": day, "site": "downtown", "masks": "AQEBAQE="}], sources=inputs)
        artifacts = Artifacts(tmp_path)
        digest = artifacts.put(coverage)
        inventory = artifacts.load(digest)
        with pytest.raises(ValueError, match="clinic locations"):
            catalog.register_routing("salt-lake", region.model_copy(update={"sites": []}), digest, inventory)
        assert catalog.register_routing("salt-lake", region, digest, inventory)["known_origins"] == 1
        assert catalog.county(2024, "49035", day)["routing"][0]["coverage_digest"] == digest
        assert catalog.county(2024, "49035", date(2026, 12, 8))["routing"] == []
        catalog.replace_counties(2024, [county], "e" * 64)
        assert catalog.county(2024, "49035", day)["routing"] == []
        catalog.register_routing("salt-lake", region, digest, inventory)
        assert catalog.county(2024, "49035", day)["routing"][0]["coverage_digest"] == digest
    finally:
        database.engine.dispose()
        with server.begin() as conn:
            conn.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        server.dispose()


@pytest.fixture
def workflow(tmp_path):
    postgres = os.environ.get("DAENTRA_TEST_DATABASE_URL")
    catalog = None
    if postgres:
        catalog = create_engine(postgres)
        name = f"test_{uuid4().hex}"
        with catalog.begin() as conn:
            conn.exec_driver_sql(f"CREATE SCHEMA {name}")
        database = Database(catalog.url.update_query_dict({"options": f"-csearch_path={name}"}))
    else:
        database = Database(f"sqlite:///{tmp_path / 'test.db'}")
    database.initialize()
    artifacts = Artifacts(tmp_path / "coverage")
    coverage = demo_fixture(FIXTURE)
    program = demo_program(coverage, artifacts.put(coverage))
    database.put_program("denver", "denver", program, 0)
    planner = database.create_token("denver", "planner")
    admin = database.create_token("denver", "admin")
    viewer = database.create_token("denver", "viewer")
    outsider = database.create_token("other", "admin")
    with TestClient(create_app(database, artifacts)) as client:
        yield database, artifacts, client, {
            role: {"Authorization": f"Bearer {token}"} for role, token in
            [("planner", planner), ("admin", admin), ("viewer", viewer), ("outsider", outsider)]
        }
    database.engine.dispose()
    if catalog is not None:
        with catalog.begin() as conn:
            conn.exec_driver_sql(f"DROP SCHEMA {name} CASCADE")
        catalog.dispose()


def test_submit_solve_approve_export(workflow):
    database, artifacts, client, auth = workflow
    assert client.get(ENDPOINT).status_code == 401
    assert client.get(ENDPOINT, headers=auth["outsider"]).status_code == 404
    assert client.post(ENDPOINT + "/runs", json=SCENARIO, headers=auth["viewer"]).status_code == 403
    headers = auth["planner"] | {"Idempotency-Key": "retry-safe"}
    accepted = client.post(ENDPOINT + "/runs", json=SCENARIO, headers=headers)
    assert accepted.status_code == 202, accepted.text
    uri = accepted.json()["url"]
    assert client.post(ENDPOINT + "/runs", json=SCENARIO, headers=headers).json()["url"] == uri
    assert client.post(ENDPOINT + "/runs", json=SCENARIO | {"budget_minutes": 1250}, headers=headers).status_code == 409
    assert client.get(uri, headers=auth["viewer"]).json()["state"] == "queued"
    assert process_one(database, artifacts)
    assert not process_one(database, artifacts)
    result = client.get(uri, headers=auth["viewer"]).json()
    assert result["state"] == "finished"
    assert result["result"]["optimized"]["added_household_days"] == 17_289
    assert result["result"]["solver_library"].startswith("OR-Tools ")
    assert client.get(uri, headers=auth["outsider"]).status_code == 404
    assert client.get(uri + "/schedule.csv", headers=auth["viewer"]).status_code == 409
    body = {"schedule_digest": result["schedule_digest"]}
    approved = client.post(uri + "/approval", headers=auth["planner"], json=body)
    assert approved.status_code == 200
    assert approved.json()["approved_by"]
    assert client.post(uri + "/approval", headers=auth["planner"], json=body).json() == approved.json()
    exported = client.get(uri + "/schedule.csv", headers=auth["viewer"])
    assert exported.status_code == 200
    assert len(exported.text.splitlines()) == 5
    assert "America/Denver" in exported.text


def test_expired_claim_and_pinned_revision(workflow):
    database, artifacts, client, auth = workflow
    program = database.get_program("denver", "denver")
    run_id = database.submit("denver", "denver", 1, program_from(program), Scenario(**SCENARIO))
    first = database.claim(now=100)
    second = database.claim(now=100 + LEASE_SECONDS)
    assert first["id"] == second["id"] == run_id
    assert first["claim"] != second["claim"]
    assert not database.finish(first, result={}, now=101)
    assert database.finish(second, error="retry", retry=True, now=101 + LEASE_SECONDS)
    updated = program["config"] | {"name": "Updated Denver"}
    assert client.put(ENDPOINT, headers=auth["admin"], json={"expected_revision": 1, "program": updated}).status_code == 200
    assert process_one(database, artifacts)
    uri = ENDPOINT + "/runs/" + run_id
    row = client.get(uri, headers=auth["viewer"]).json()
    assert row["state"] == "finished"
    assert row["program_revision"] == 1
    assert client.post(uri + "/approval", headers=auth["planner"],
                       json={"schedule_digest": row["schedule_digest"]}).status_code == 409


def test_concurrent_workers_claim_once(workflow):
    database, _, _, _ = workflow
    row = database.get_program("denver", "denver")
    ids = {database.submit("denver", "denver", 1, program_from(row), Scenario(**SCENARIO))
           for _ in range(4)}
    with ThreadPoolExecutor(max_workers=8) as pool:
        claims = list(pool.map(lambda _: database.claim(), range(8)))
    claimed = [row["id"] for row in claims if row is not None]
    assert len(set(claimed)) == len(claimed) == len(ids)
    assert set(claimed) == ids
