# Validation

Both examples compare four shifts with one van and 21 total service hours. They weight households without a vehicle and use a 30-minute trip limit. An added household-day is access beyond the modeled fixed clinic on one service date.

| Dec 7–11, 2026 | Baseline added household-days | Optimized added household-days | Difference |
| --- | ---: | ---: | ---: |
| Denver Health published schedule | 14,398 | 17,289 | +2,891 |
| Salt Lake County illustrative schedule | 5,212 | 9,671 | +4,459 |

The Denver backend matches the bundled Denver study for the same inputs and requirements. Total modeled household-days, including Pavilion K, were 75,283 before and 78,174 after. The test also reconciles gains and losses by area with the countywide difference.

A Docker Compose smoke test ran the separate API, worker, and PostgreSQL services. The Denver request took 430 ms from submission to its first finished poll on that local run. The solver reported 7.3 ms. The approved export contained exactly four service shifts. This measurement covers cached Denver coverage and a single planner request.

Salt Lake was built from 2024 ACS/TIGER block groups, an OpenStreetMap street extract, and Utah Transit Authority scheduled GTFS. Of 712 block groups, 701 had a reference point within 250 meters of a walkable street. The comparison covered 23,254 of the 23,393 estimated households without a vehicle. The demonstration uses illustrative sites, eligibility, fixed service, and baseline hours. [Regional configuration](../examples/salt-lake.region.json) · [Hours](../examples/salt-lake.program.json) · [Scenario](../examples/salt-lake.scenario.json)

The Salt Lake coverage artifact had SHA-256 `f2d764bda79fb1f0f6010791f0daae5b1487209d7780660d439a472656d70f1a`. Use the dated inputs below for replay. Current street and transit URLs can return newer releases.

| Input | SHA-256 |
| --- | --- |
| 2024 ACS B25044 | `db636e7d249d1f5c83aae67589b47f199827e2969ba6128cae101ac0d1c3e86e` |
| 2024 Utah TIGER/Line block groups | `2770ae77529841faf36064b7a0ac39423a35ca85a7cb8215805edb8aebebaf79` |
| Geofabrik Utah streets | `124c30b7d21026e08f86cd802139f2e50e67a045b3d9513365689d26ac233c1c` |
| UTA static GTFS 2026 DEC_20261124 | `4df076fe769d0dbc7a9a375d1424b1ce57183072fc4a7d64949ecb1360b6eba2` |

## Automated checks

```sh
uv sync --locked --group data --group cloud --group browser
uv run --no-sync playwright install chromium
uv run --no-sync ruff check .
uv run --no-sync pytest -q
```

The suite compares the solver with exhaustive enumeration on small cases, checks locked shifts and access floors, tests worker lease recovery and authorization, and drives the planner through login, solve, map toggles, approval, and CSV download. It also tests holiday schedule overrides, transit after midnight, invalid daylight-saving times, and directed walking links.

Set `DAENTRA_TEST_DATABASE_URL` to a disposable PostGIS database, then run `uv run --no-sync pytest -q tests/test_workflow.py` to exercise the job and approval workflow on PostgreSQL. The fixture creates an isolated schema for each test.

The scores reflect travel under the configured inputs. A pilot should verify representative trips with the operator and compare ground observations before putting an approved modeled schedule into service.
