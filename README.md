# Daentra

Daentra plans mobile care shifts and compares their geographic reach against a hospital’s published schedule. The current demo uses Denver Health’s Eastside and Westside mobile treatment stops, with Pavilion K as a fixed site. It compares household access using scheduled transit and approximate walks.

## Run the demo

From the repository root, run the static site with Python 3.

```sh
python -m http.server 8765 --bind 127.0.0.1 --directory mobile-treatment-demo/dist
```

Open `http://127.0.0.1:8765`. Select one or two vans, choose the candidate shift hours, and optimize. Pick a weekday and use **Published / Optimized** to compare the stops and hours for that day. The map colors show the difference in reachable weekdays across the modeled week.

The demo ships with public-data-derived reachability for December 7–11, 2026. It runs without an API key or a server-side optimizer.

## Repository layout

| Path | Contents |
| --- | --- |
| `mobile-treatment-demo/dist/` | Browser UI, optimizer, and bundled Denver map and reachability data |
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

The model estimates geographic reach. An operational schedule also depends on staffing, clinic capacity, and patients’ treatment schedules.
