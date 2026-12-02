# Daentra backend architecture

Daentra helps a mobile care program assign staffed shifts to candidate locations. The backend uses household estimates and routing data to score geographic access. A planner reviews proposed shifts and approves a schedule for staff.

## Scope and objective

Start with one dated service week and one staffed stop per van per day. A facility candidate specifies the entrance, approved hours, eligible services, and any staffing or vehicle requirements. Include fixed clinics if they provide the same service and are available to the modeled population.

A household counts once per day when it can reach an eligible site by its last check-in time within the selected travel limit. The default limit is 30 minutes. Count additions beyond fixed clinic coverage, then compare the proposed schedule with the hospital’s published schedule using the same origins, weights, calendar, and routing inputs. Report weekday reach and changes by area, including gross gains and losses.

Use a fixed weekly van-hour budget for the first backend solver. Maximizing added household-days at fixed hours also maximizes added household-days per van-hour. Present total reach and hourly efficiency together when comparing different budgets. A hospital can set service floors or require a certain number or spacing of reachable days for recurring treatment.

## Storage and data refresh

| Layer | Design |
| --- | --- |
| PostgreSQL on Amazon RDS and PostGIS | Keep nationwide Census geography, household estimates, and source vintages. Index origin points spatially. Store each hospital’s program inputs, approved site and schedule revisions, run state, data manifests, and approval records. |
| S3 object storage | Keep raw source snapshots, regional street and transit graphs, compressed reachability artifacts, and result outputs. Use versioned object keys and content checksums. |
| SQS | Queue data ingestion, routing, and solver jobs. Use a transactional outbox and idempotent workers so retries can reuse the same run and input versions. |
| Containerized workers | Pin the routing and solver versions. Size routing workers for the graphs they load and isolate background data refreshes from interactive planning requests. |

Import nationwide American Community Survey block-group household estimates and matching geography once per release. Use households without a vehicle as an optional weight. Fetch local transit feeds and street extracts on a schedule, validate them, and publish new graph versions only after checks pass. Extend regional routing graphs across administrative boundaries so a trip can cross a city or county line. Rebuild affected graphs when an input changes.

Reachability artifacts are keyed by graph version, service date or verified equivalent service pattern, origin geography, clinic entrance, travel mode, and routing options. Changing household weights reuses existing routing if the origin locations are identical. Adding a clinic only computes the missing coverage. R5/r5r is the initial routing candidate, subject to a benchmark of its arrival-time matrix on representative jobs. [r5r arrival-time matrix](https://ipea.github.io/r5r/reference/arrival_travel_time_matrix.html) · [GTFS schedule specification](https://gtfs.org/documentation/schedule/reference/)

## Workflow and API

1. **Submit a scenario.** `POST /programs/{id}/runs` validates the request, pins the program and data revisions, and returns a run ID. The run specifies the service week, selected candidate shifts, household weights, travel profile, staffing rules, and time budget.
2. **Prepare coverage.** A worker builds any missing reachability files and validates their origin IDs, time grid, graph version, and coverage flags before recording them. Treat unknown coverage separately from a valid search returning no reachable route.
3. **Optimize.** Use OR-Tools CP-SAT to choose shifts under staffing and van limits, clinic hours, locked shifts, and any service floors. Count each household once per day across all reachable sites. Break ties by preserving published shifts where feasible. If multiple shifts per van per day are supported later, model travel and setup between stops before assigning them to the same van. [CP-SAT solver](https://developers.google.com/optimization/cp/cp_solver)
4. **Compare.** `GET /runs/{id}` returns progress, schedule, solver status, household-days, van-hours, coverage quality, and results by area. Label a time-limited incumbent as feasible and reserve optimal for a proven result under the supplied data and constraints.
5. **Approve and export.** An authorized planner approves a specific schedule revision. Staff can export that approved revision for use in their existing workflow. Choose Epic integration points with a pilot hospital once its scheduling workflow is clear.

## Edge cases and acceptance criteria

| Case | Expected behavior |
| --- | --- |
| Holiday, daylight saving shift, or service after midnight | Resolve the real GTFS service day and site time zone. Reuse another day's results only when service is equivalent. |
| Feed is missing or expired, or entrance cannot be routed | Return an explicit unknown coverage flag. Evaluate both plans with the same mode and valid origin cohort during a comparison. |
| A large block group falls near the travel limit | Check how the schedule ranks at 25, 30, and 35 minutes. Refine origin locations where the ranking is sensitive. |
| Coverage overlaps or a neighborhood loses days | Deduplicate household-days, show gains and losses separately, and support a configurable service floor. |
| Staffing rules cannot be met | Surface validation failures or infeasible constraints so the planner can adjust the inputs. |
| A worker retries or a feed refresh begins during a run | Use idempotent jobs, commit each run result once, and finish on pinned versions. Store a manifest with enough information to replay the run. |
| Hospital data is uploaded | Keep data and exports tenant-scoped. Start with aggregate demand by area and avoid requiring individual patient records. |

Use durable run state and an outbox in PostgreSQL. Commit result metadata after checking the output. Test worker restarts, duplicate delivery, partial writes, tenant isolation, and approval against the exact proposed revision. [Transactional outbox](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html) · [SQS delivery semantics](https://aws.amazon.com/sqs/features/)

## Build sequence

1. **Reproduce Denver through the API.** Score the fixture with pinned inputs and check its totals and neighborhood differences. Compare the solver with exhaustive enumeration on small cases.
2. **Automate one additional region.** Validate routing around the travel cutoff, holiday calendars, transfers, and cross-county trips. Onboard a second program using configuration and data imports.
3. **Pilot with a hospital.** Add actual site and staffing constraints, compare a real proposed schedule with the published one, and confirm how staff want to receive approved schedules.

Initial performance targets are under two seconds for cached comparisons and a feasible proposal within 15 seconds for a warm solve on the pilot workload. Measure cold routing separately, and establish those targets with benchmark data before offering them as commitments.

## Architecture diagram

```mermaid
flowchart LR
    Sources["Census, street data, and local GTFS"] --> Ingest["Scheduled ingestion and validation"]
    Ingest --> DB["PostgreSQL and PostGIS"]
    Ingest --> S3["S3 snapshots, graphs, and coverage"]
    UI["Hospital planner"] --> API["Planning API"]
    API --> DB
    DB --> Queue["SQS via transactional outbox"]
    Queue --> Workers["Routing and solver workers"]
    S3 <--> Workers
    DB <--> Workers
    API --> Compare["Schedule and access comparison"]
    Compare --> Approval["Hospital approval"]
    Approval --> Export["Staff export or Epic integration"]
```
