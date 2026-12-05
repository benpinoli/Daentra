# Daentra

Daentra helps hospitals schedule mobile clinics and allocate specialists across service districts. This repository contains the company website, both hackathon demos, and the mobile care planning backend.

## Run both hackathon demos

From the repository root, start a static server with Python 3.

```sh
python -m http.server 8765 --bind 127.0.0.1 --directory mobile-treatment-demo/dist
```

Open the [local homepage](http://127.0.0.1:8765/) for both animated maps and the objective functions. Choose a planner to change its inputs and rerun the optimization.

- [County planner](http://127.0.0.1:8765/county/) lets you find clinic entrances on a street map, enter weekly hours, and export an optimized schedule. Distance screening uses 2020 Census county equivalents across the 50 states and D.C. The dated Salt Lake pilot also offers walking and transit results at four example entrances.
- [Mobile care planner](http://127.0.0.1:8765/denver/) compares published and optimized schedules for the December 7–11, 2026 Denver study. Change van count and shifts to see how neighborhood access changes.
- [Specialist planner](http://127.0.0.1:8765/specialists/) lets you optimize appointment coverage or travel across five illustrative districts on a Denver map.

The planners run in the browser with bundled data and require no API key or Daentra backend. The county planner can look up street addresses using the U.S. Census Geocoder.

## Run the mobile care backend

Use these commands from a repository checkout with Docker Compose installed.

```sh
docker compose up --build -d --wait
docker compose exec api daentra seed-denver
docker compose exec api daentra token --tenant denver --role admin --subject "Local planner"
```

Open [the local planner](http://127.0.0.1:8000/planner/) and sign in with the token printed by the last command. Choose **Optimize schedule** to solve the one-van Denver reference case. Change vans, shifts, or the weekly hours to explore a new scenario. Approve a result to download its CSV. The services and data survive restarts.

For a lighter local setup, run `uv sync --locked`. Then use `uv run daentra seed-denver` and `uv run daentra token --tenant denver --role admin --subject "Local planner"`. Start `uv run daentra worker` in one terminal and `uv run daentra serve` in another. This uses SQLite and local coverage files. The API schema is at [the local API docs](http://127.0.0.1:8000/docs).

[Onboard a region](docs/operator-guide.md) · [Backend architecture](docs/backend-architecture.md) · [Validation results](docs/validation.md)

The authenticated regional setup screen builds new walking and transit coverage from clinic entrances and hours using a trusted, dated region template. Start the backend with `DAENTRA_REGION_TEMPLATES` pointing to a folder of `*.region.json` files, then open [Regional setup](http://127.0.0.1:8000/setup/) with an admin token. The Salt Lake region file in `examples/` supplies a pilot template. Setup installs a program for the existing schedule planner.

## Repository layout

| Path | Contents |
| --- | --- |
| `daentra/` | Planner UI, HTTP API, worker, constraint solver, and public-data coverage builder |
| `examples/` | Salt Lake County input and scenario files |
| [`mobile-treatment-demo/dist/`](mobile-treatment-demo/dist) | Daentra homepage, county planner, and both Denver browser demos |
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

The county planner uses 2020 Census block-group population and internal points, 2020 Census county codes, and simplified cartographic county boundaries. The street basemap uses locally bundled MapLibre with OpenFreeMap tiles and OpenStreetMap attribution. Regenerate the bundled county files from a repository checkout with the data dependencies installed. [TIGERweb block groups](https://tigerweb.geo.census.gov/arcgis/rest/services/Census2020/Tracts_Blocks/MapServer/1) · [County codes](https://www2.census.gov/geo/docs/reference/codes2020/) · [Boundary files](https://www2.census.gov/geo/tiger/GENZ2020/shp/) · [OpenFreeMap](https://openfreemap.org/)

```sh
uv sync --locked --group data
uv run --no-sync python mobile-treatment-demo/tools/build_county_data.py mobile-treatment-demo/dist/county/data
```
