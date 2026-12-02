# Daentra

Daentra schedules mobile care vans and compares modeled access with a baseline schedule. Planners can change fleet size, hours, site requirements, and access floors. The map shows where households gain or lose reachable days. Approved plans can be downloaded as a dated schedule with site coordinates and local hours.

## Run the planner

Use these commands from a repository checkout with Docker Compose installed.

```sh
docker compose up --build -d --wait
docker compose exec api daentra seed-denver
docker compose exec api daentra token --tenant denver --role admin --subject "Local planner"
```

Open [the local planner](http://127.0.0.1:8000/planner/) and sign in with the token printed by the last command. Choose **Optimize schedule** to solve the one-van Denver reference case. Change vans, shifts, or the weekly hours to explore a new scenario. Approve a result to download its CSV. The services and data survive restarts.

For a lighter local setup, run `uv sync --locked`. Then use `uv run daentra seed-denver` and `uv run daentra token --tenant denver --role admin --subject "Local planner"`. Start `uv run daentra worker` in one terminal and `uv run daentra serve` in another. This uses SQLite and local coverage files. The API schema is at [the local API docs](http://127.0.0.1:8000/docs).

[Onboard a region](docs/operator-guide.md) · [Backend architecture](docs/backend-architecture.md) · [Validation results](docs/validation.md)

## Run the static Denver demo

From the repository root, run the static site with Python 3.

```sh
python -m http.server 8765 --bind 127.0.0.1 --directory mobile-treatment-demo/dist
```

Open `http://127.0.0.1:8765`. Select one or two vans, choose the candidate shift hours, and optimize. Pick a weekday and use **Published / Optimized** to compare the stops and hours for that day. The map colors show the difference in reachable weekdays across the modeled week.

The demo ships with public-data-derived reachability for December 7–11, 2026. It runs without an API key or a server-side optimizer.

## Repository layout

| Path | Contents |
| --- | --- |
| `daentra/` | Planner UI, HTTP API, worker, constraint solver, and public-data coverage builder |
| `examples/` | Salt Lake County input and scenario files |
| `mobile-treatment-demo/dist/` | Standalone Denver demo with bundled map and routing data |
| `denver_momat/` | Python routing and data exports, the original schedule comparison, and its sensitivity checks |
| [`docs/backend-architecture.md`](docs/backend-architecture.md) | Backend design, API, and implementation milestones |

## Reproduce the Denver analysis

Use Python 3.14 with the tested dependency versions in `denver_momat/requirements.txt`. Put the original RTD GTFS archive in `.cache/denver/rtd.zip` to reproduce the historical run exactly. The comparison JSON records input hashes for the reference run. The scripts can fetch missing public inputs, and a current GTFS feed may cover a different week.

```sh
python -m pip install -r denver_momat/requirements.txt
python denver_momat/compare_schedules.py --inputs .cache/denver --output .cache/denver/results
python denver_momat/export_demo_data.py --inputs .cache/denver --output .cache/denver/denver.json
```

The original comparison prioritizes reach on at least one weekday and then uses repeat access to break ties. The browser demo maximizes additional household-days per van service hour. Its default Denver run gives **17,289 household-days** beyond Pavilion K, compared with **14,398** for the published schedule at the same **21 van-hours**.

## Data sources

- Denver Health publishes the mobile service schedule and the main clinic’s operating hours. [Mobile treatment schedule](https://www.denverhealth.org/services/mobile-health-centers/mobile-opioid-medication-assisted-treatment) · [Pavilion K hours](https://www.denverhealth.org/services/behavioral-and-mental-health-services/adult-services/substance-treatment-services/methadone-suboxone-opioid-treatment-services)
- Denver’s Regional Transportation District publishes the scheduled transit feed. [RTD GTFS](https://www.rtd-denver.com/open-records/open-spatial-information/gtfs)
- The United States Census Bureau provides household and vehicle availability estimates and geographic boundaries. [ACS table B25044](https://api.census.gov/data/2024/acs/acs5/groups/B25044.html) · [TIGER/Line block groups](https://www2.census.gov/geo/tiger/TIGER2024/BG/)
- The City and County of Denver provides statistical neighborhood boundaries. [Denver Open Data](https://services1.arcgis.com/zdB7qR0BtYrg0Xpl/arcgis/rest/services/Neighborhoods/FeatureServer/0)

Geographic reach measures which households could reach a stop under the modeled travel and check-in rules. A hospital decides which locations, hours, staffing and services are eligible for use.
