import base64
from datetime import date, timedelta
from itertools import combinations
from pathlib import Path

import pytest

from daentra.contracts import Coverage, Program, Scenario, Shift
from daentra.coverage import Inventory
from daentra.denver import demo_fixture, demo_program
from daentra.optimizer import compare, prepare, solve

FIXTURE = Path(__file__).parents[1] / "mobile-treatment-demo/dist/denver/denver.json"
DIGEST = "a" * 64
MONDAY = date(2026, 12, 7)


@pytest.fixture
def small():
    days = [MONDAY, MONDAY + timedelta(days=1)]
    sites = [{"id": key, "name": key, "lat": 40, "lon": -105} for key in ("a", "b", "clinic")]
    masks = {(0, "a"): 0b011, (0, "b"): 0b110, (0, "clinic"): 0b001,
             (1, "a"): 0b010, (1, "b"): 0b100, (1, "clinic"): 0b001}
    dataset = Coverage.model_validate({
        "name": "Small case", "week": MONDAY, "timezone": "America/Denver", "mode": "walk",
        "dates": days, "grid": {"start": 480, "end": 540}, "sites": sites,
        "origins": [{"id": f"group-{i}", "area": "East" if i < 2 else "West", "households": weight}
                    for i, weight in enumerate((10, 20, 30))],
        "profiles": [{"date": days[day], "site": site, "masks": base64.b64encode(bytes([mask]) * 5).decode()}
                     for (day, site), mask in masks.items()],
        "sources": {"routing": "hand-checked case"},
    })

    def shift(day, site):
        return Shift(date=day, site=site, start=480, end=540)

    options = [shift(day, site) for day in days for site in ("a", "b")]
    program = Program(name="Hospital", treatment="Screening", coverage=DIGEST, candidate_hours=options,
                      fixed=[shift(day, "clinic") for day in days], published=[options[0], options[2]])
    return dataset, program


def test_denver_parity():
    coverage = demo_fixture(FIXTURE)
    result = solve(
        Inventory(coverage), demo_program(coverage, DIGEST),
        Scenario(vans=1, shifts=4, budget_minutes=1260, weighting="without_vehicle",
                 required_sites=["eastside", "westside"], windows=[{"start": 480, "end": 795},
                                                                  {"start": 705, "end": 1020}]),
    )
    assert result["solver_status"] == "optimal"
    assert result["published"]["household_days"] == 75_283
    assert result["published"]["added_household_days"] == 14_398
    assert result["optimized"]["household_days"] == 78_174
    assert result["optimized"]["added_household_days"] == 17_289
    assert result["optimized"]["van_minutes"] == 1260
    assert sum(area["gained_household_days"] - area["lost_household_days"] for area in result["areas"]) == 2891


def test_exhaustive_against_optimizer(small):
    dataset, program = small
    inv = Inventory(dataset)
    for fleet, count in [(1, 1), (1, 2), (2, 1), (2, 2), (2, 3), (2, 4)]:
        scenario = Scenario(vans=fleet, shifts=count, budget_minutes=count * 60)
        prep = prepare(inv, program, scenario)
        outcomes = [
            compare(inv, program, options, prep.weights, prep.fixed)["optimized"]["added_household_days"]
            for options in combinations(prep.options, count)
            if all(sum(shift.date == day for shift in options) <= fleet for day in dataset.dates)
        ]
        result = solve(inv, program, scenario)
        assert result["solver_status"] == "optimal"
        assert result["optimized"]["added_household_days"] == max(outcomes)


def test_constraints_and_unknown_cohort(small):
    dataset, program = small
    inv = Inventory(dataset)
    terms = {"vans": 1, "shifts": 2, "budget_minutes": 120,
             "access_floors": [{"area": "West", "minimum_days": 2, "minimum_households": 30}]}
    assert solve(inv, program, Scenario(**terms))["optimized"]["added_household_days"] == 80
    assert solve(inv, program, Scenario(**terms, locked=[program.published[0]]))["solver_status"] == "infeasible"
    unknown = Inventory(dataset.model_copy(update={"known_origins": "Aw=="}))
    result = solve(unknown, program, Scenario(vans=1, shifts=2, budget_minutes=120))
    assert result["coverage"]["known_households"] == 30
    assert result["origins"][2] == {"id": "group-2", "before": None, "after": None}
    assert result["areas"][1]["unknown_households"] == 30
