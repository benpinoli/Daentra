# Daentra backend architecture

Daentra helps a mobile care program assign staffed shifts to candidate locations. The backend uses household estimates and routing data to score geographic access. A planner reviews proposed shifts and approves a schedule for staff.

## Scope and objective

Start with one dated service week and one staffed stop per van per day. A facility candidate specifies the entrance, approved hours, eligible services, and any staffing or vehicle requirements. Include fixed clinics if they provide the same service and are available to the modeled population.

A household counts once per day when it can reach an eligible site by its last check-in time within the selected travel limit. The default limit is 30 minutes. Count additions beyond fixed clinic coverage, then compare the proposed schedule with the hospital’s published schedule using the same origins, weights, calendar, and routing inputs. Report weekday reach and changes by area, including gross gains and losses.

Use a fixed weekly van-hour budget for the first backend solver. Maximizing added household-days at fixed hours also maximizes added household-days per van-hour. Present total reach and hourly efficiency together when comparing different budgets. A hospital can set service floors or require a certain number or spacing of reachable days for recurring treatment.

## Storage and data refresh

| Layer | Design |
| --- | --- |
| PostgreSQL and PostGIS | Store Census geography, household estimates, and source vintages. Index origin points spatially. Store program revisions, run inputs, claims, results, and approvals in PostgreSQL. Local development also supports SQLite. |
| Private S3 bucket or shared files | Store compressed reachability profiles by SHA-256 checksum. The regional builder keeps raw source snapshots and reusable street graphs in its local cache. |
| Durable run queue | The run table is the queue. Creating a run commits its pinned inputs and queue state together. Workers atomically claim rows and use time-limited leases and claim IDs to fence stale workers. PostgreSQL skips other workers’ locked rows. |
| Containerized services | API and solver workers share a locked image. Run data refresh and graph building as separate operator jobs so that cold routing leaves interactive plans responsive. |

An operator can import a Census release for a state or for the 50 states and Washington, D.C. The coverage builder combines matching American Community Survey estimates with TIGER/Line geography, optionally reading them from PostGIS. The routing graph extends beyond the scored Census origins so a trip can cross a county line. The selected set of counties defines which households are scored.

The regional builder routes walking on OpenStreetMap and walks plus scheduled transit on static GTFS feeds. It works backward from arrival deadlines and uses a compressed bitset of reachable origins for each site, date, and check-in time. Verified identical timetable patterns within a build share routing work. Changing household weights, shifts, or van counts reuses a published artifact. Changing site entrances, travel limits, or source inputs triggers a regional rebuild. The operator retains dated public files by checksum for replay. [OpenStreetMap](https://www.openstreetmap.org/copyright) · [GTFS schedule specification](https://gtfs.org/documentation/schedule/reference/)

## Workflow and API

1. **Publish coverage.** The builder validates and versions regional data before an operator registers it with the program. Each model carries source checksums, origin IDs, coverage flags, and site and calendar definitions.
2. **Submit a scenario.** `POST /api/programs/{id}/runs` validates the request, pins the program revision and coverage digest, and returns a run ID. The scenario carries candidate windows and options, household weights, site requirements, fleet and staffing rules, and the service-hour budget.
3. **Optimize.** Use OR-Tools CP-SAT to choose shifts under staffing and van limits, clinic hours, locked shifts, and any service floors. Count each household once per day across all reachable sites. Break ties by preserving published shifts where feasible. If multiple shifts per van per day are supported later, model travel and setup between stops before assigning them to the same van. [CP-SAT solver](https://developers.google.com/optimization/cp/cp_solver)
4. **Compare.** The run endpoint returns progress, schedule, solver status, household-days, van-hours, coverage quality, and changes by origin and area. A time-limited incumbent is labeled feasible. An optimal label means the solver proved optimality for the scenario.
5. **Approve and export.** A tenant’s planner approves a feasible schedule using its digest and the current program revision. Staff can download the exact approved revision as a CSV, including service dates, local hours, time zone, and site coordinates.

## Edge cases and acceptance criteria

| Case | Expected behavior |
| --- | --- |
| Holiday, daylight saving shift, or transit after midnight | Read dated GTFS exceptions and adjacent service days. Reject ambiguous check-in or shift times. Operators can use a grid outside the clock change. |
| Feed is missing or expired, or entrance cannot be routed | Fail the regional build while retaining the previous program revision. Show unknown coverage for origins that fail street snapping and compare both schedules on the same known cohort. |
| A large block group falls near the travel limit | The reported reach uses its Census reference point. For sensitivity analysis, build separate coverage at 25 and 35 minutes with the same inputs. |
| Coverage overlaps or a neighborhood loses days | Deduplicate household-days, show gains and losses separately, and support a configurable service floor. |
| Staffing rules cannot be met | Surface validation failures or infeasible constraints so the planner can adjust the inputs. |
| A worker retries or a feed refresh begins during a run | Use idempotent jobs, commit each run result once, and finish on pinned versions. Store a manifest with enough information to replay the run. |
| Hospital data is uploaded | Keep data and exports tenant-scoped. Start with aggregate demand by area and avoid requiring individual patient records. |

Requests use tenant-scoped access tokens. The run state and approval are durable in PostgreSQL. Client idempotency keys and worker claim fencing protect request retries. The API admits approved inputs only, and the artifact builder verifies that the public source dates and coverage are valid before activation.

## Pilot validation

Denver reproduces the study’s bundled profiles. The Salt Lake example exercises Census, street, and scheduled transit ingestion with a second agency. The validation suite checks the solver against small cases by exhaustive enumeration and checks holiday exceptions, transit after midnight, worker retry, tenant isolation, and schedule approval. [Validation results](validation.md)

The default solver limit is 15 seconds. End-to-end latency also depends on queueing, artifact loading, and map size. Use a pilot workload to measure latency and validate sample origin-to-site trips before treating access estimates as operational. The fixed-route model uses scheduled service, walking links, and representative origins. It excludes traffic, appointment capacity, patient-level demand, and real-time service changes. The workflow can export schedules for staff while a hospital confirms its integration requirements.

## Architecture diagram

```mermaid
flowchart LR
    Sources["Census, street data, and local GTFS"] --> Ingest["Scheduled ingestion and validation"]
    Ingest --> DB["PostgreSQL and PostGIS"]
    Ingest --> Raw["Versioned source and graph cache"]
    Ingest --> S3["Immutable coverage artifacts"]
    UI["Hospital planner"] --> API["Planning API"]
    API --> DB
    DB --> Queue["Run rows with leases"]
    Queue --> Workers["CP-SAT solver workers"]
    S3 <--> Workers
    DB <--> Workers
    API --> Compare["Schedule and access comparison"]
    Compare --> Approval["Hospital approval"]
    Approval --> Export["Approved schedule CSV"]
```
