import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from daentra.api import create_app
from daentra.contracts import Scenario
from daentra.coverage import Artifacts
from daentra.denver import demo_fixture, demo_program
from daentra.runtime import process_one
from daentra.storage import LEASE_SECONDS, Database, program_from

FIXTURE = Path(__file__).parents[1] / "mobile-treatment-demo/dist/denver/denver.json"
SCENARIO = {"vans": 1, "shifts": 4, "budget_minutes": 1260, "weighting": "without_vehicle",
            "required_sites": ["eastside", "westside"],
            "windows": [{"start": 480, "end": 795}, {"start": 705, "end": 1020}]}
ENDPOINT = "/api/programs/denver"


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
