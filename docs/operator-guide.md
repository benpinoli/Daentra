# Operator guide

## Register a program

For a browser-based setup, point `DAENTRA_REGION_TEMPLATES` to a folder of trusted `*.region.json` files and open `/setup/` with an admin token. Select the region template, add clinic entrance coordinates and dated hours, and create the program. The server selects the Census, street, and transit inputs from the template and builds coverage for the new locations. `DAENTRA_REGION_SOURCE_CACHE` can point to the existing download and walking-graph cache. Set `DAENTRA_REGION_USE_CATALOG=1` to use the installed PostGIS Census estimates. Programs created in setup can be opened in the existing planner.

Prepare a regional file like [the Salt Lake example](../examples/salt-lake.region.json). Set the Monday date, service days, time zone, Census year, and counties used to score access. Supply each site’s entrance coordinates. List the public GTFS feeds that serve the area and an OpenStreetMap PBF extract with a buffer around the study area. Omit the transit list for a walking-only study. Specify local GeoJSON polygons and an `area_name_field` to label results by neighborhood. The builder assigns a block group to a neighborhood using its Census reference point.

Prepare a program file like [the Salt Lake schedule](../examples/salt-lake.program.json). Enter the operator-approved candidate, fixed, and baseline hours for that week. Each record uses local minutes after midnight. A shift may run until midnight. Split overnight service into dated schedules and have the operator confirm the resulting operating rules. Set `baseline_label` if the comparison schedule is illustrative. The Salt Lake example uses hypothetical sites and hours.

```sh
uv sync --locked --group data
uv run daentra publish-region --tenant pilot --program salt-lake --region examples/salt-lake.region.json --config examples/salt-lake.program.json
uv run daentra token --tenant pilot --role planner --subject "Pilot planner"
```

Use the same database and coverage storage settings as the running API and worker. By default the builder caches raw public downloads by checksum under `.cache/sources`, along with the derived walk graph. It accepts local pinned source paths for dated replay. For a fresh transit feed, use `--refresh` and set the regional and schedule files to the supported dates. Use `--expected-revision` with the current revision when updating an installed program. Failed builds leave the active revision in place.

Run the publish command from your scheduler after the next dated operating schedule becomes available. The data team selects feeds and geography once for the region. The operator supplies the approved site hours and baseline for each modeled week. A missing feed or unsnappable clinic fails the build. Origins without a nearby walkable network are marked unknown and excluded consistently from both plans.

## Reuse the shared Census catalog

Use PostgreSQL with PostGIS enabled. Run the import once per Census vintage and reference it when building a region.

```sh
uv run daentra import-census --year 2024 --state 49
uv run daentra publish-region --catalog --tenant pilot --program salt-lake --region examples/salt-lake.region.json --config examples/salt-lake.program.json
```

Repeat `--state` to import multiple states, or use `--nationwide` for the 50 states and Washington, D.C. Each state is published atomically. The regional builder checks the household and TIGER hashes for consistency across the selected counties. Artifacts already used by plan runs remain pinned by checksum.

## Publish county maps and routing coverage

County display geometry and block-group household estimates have separate imports. The county import uses the Census Bureau's 1:500,000 cartographic boundaries, which are suitable for map display. Use matching vintages in the county and household catalogs. Both import commands support `--nationwide` for the 50 states and Washington, D.C. [Census cartographic boundaries](https://www.census.gov/geographies/mapping-files/time-series/geo/cartographic-boundary.html)

```sh
uv run daentra import-counties --year 2024 --state 49
uv run daentra import-census --year 2024 --state 49
uv run daentra build-coverage --catalog --region examples/salt-lake.region.json --output .cache/salt-lake.coverage.json
uv run daentra register-routing --region-id salt-lake --region examples/salt-lake.region.json --coverage .cache/salt-lake.coverage.json
uv run daentra list-counties --year 2024 --county 49035 --date 2026-12-07
```

Use the pinned road and transit inputs in the [validation notes](validation.md) to reproduce the dated Salt Lake example. For a new service week, set the regional configuration to dates supported by the feeds. Add an adjacent county to the region when its residents should count toward the objective. Keep nearby roads and transit connections in the extracts so trips can cross the study boundary.

`list-counties` returns county names, Census origin availability, and routed releases for the requested date. A routed release covers its recorded clinic entrances, service dates, and travel-time limit. A different clinic entrance needs newly calculated coverage. Give a public clinic inventory a separate region ID from hospital-managed programs. Register a release after reviewing sample trips and the count of block groups linked to the walking network. Use the same artifact store as the planning backend. The existing program workflow continues to manage candidate hours and planning permissions.

## Schedule and approve

- **Viewers** can inspect programs and download approved schedules. **Planners** can submit and approve scenarios. **Admins** can revise program hours within the registered coverage. An operator can issue and revoke tokens with the CLI. Supply a unique subject to attribute approvals.
- Van-hours are the sum of staffed service time. Fleet size limits the number of shifts on any one day. Use daily limits for tighter crew or vehicle availability, locked shifts for commitments, and required stops or area floors for continuity of access.
- The default objective maximizes added household-days at the requested weekly hours. With an “at most” budget, the optimizer maximizes added household-days under the cap and reports the actual hours used. Changing the budget can change total access and hourly efficiency independently.
- The approval binds to the exact run and shift list. Compare old runs in the planner or re-run against the current configuration to approve a new plan. The approval record names the operator and timestamp.
- For automation, send `POST /api/programs/{id}/runs` with a bearer token and an idempotency key. Use [the sample scenario](../examples/salt-lake.scenario.json) as a request body. Poll the returned run URL. The OpenAPI spec describes the response and approval endpoints.

## Deploy the services

Run the API and worker from the same locked container image. Deploy the API behind an HTTPS reverse proxy or load balancer. Configure a shared PostgreSQL database with backups and a private coverage bucket or durable shared file volume. Run one or more workers with the `worker` command and the same artifact settings. Each worker leases one solve at a time. The API health check is `/healthz`.

| Setting | Purpose |
| --- | --- |
| `DAENTRA_DATABASE_URL` | SQLAlchemy `postgresql+psycopg://` URL. URL-encode special characters in credentials. Use TLS for managed PostgreSQL. |
| `DAENTRA_DATA` | Private working directory. Without a database URL, it contains SQLite state. Without a bucket, it contains immutable coverage files. |
| `DAENTRA_COVERAGE_BUCKET` | Private Amazon S3 bucket for coverage files. Set a workload role on AWS and include the cloud dependency group outside Docker. |
| `DAENTRA_COVERAGE_PREFIX` | Object prefix. Defaults to `coverage`. |
| `DAENTRA_ACCESS_TOKEN` | Optional pre-generated token for `daentra token` or the token to revoke with `daentra revoke-token`. |

Grant API and worker identities read access on the coverage prefix. Grant the operator job permission to publish artifacts there. Keep the region inputs, cache, and publish job on an operator-accessible volume. Workload logs report unsupported feeds, routing failures, and expired claims. Monitor long queue waits, database health, and worker restarts during a pilot.

Site permissions, treatment cadence and appointment capacity belong in the hospital’s operating review. The system takes aggregate household inputs and exports approved schedules. An Epic integration would need the pilot hospital’s environment and a confirmed destination for the approved schedule.
