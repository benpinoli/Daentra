"""Compare Denver Health's published MOMAT schedule with feasible alternatives.

Python dependencies: numpy, scipy, pyshp. Run `python compare_schedules.py --help`.
"""

import argparse
from bisect import bisect_left, bisect_right
from collections import defaultdict
import csv
from datetime import date, timedelta
from hashlib import sha256
import io
from itertools import combinations, product
import json
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

import numpy as np
from scipy.spatial import cKDTree
import shapefile


SOURCES = {
    "rtd.zip": "https://www.rtd-denver.com/files/gtfs/google_transit.zip",
    "colorado_bg.zip": "https://www2.census.gov/geo/tiger/TIGER2024/BG/tl_2024_08_bg.zip",
    "b25044.dat": "https://www2.census.gov/programs-surveys/acs/summary_file/2024/table-based-SF/data/5YRData/acsdt5y2024-b25044.dat",
    "b01003.dat": "https://www2.census.gov/programs-surveys/acs/summary_file/2024/table-based-SF/data/5YRData/acsdt5y2024-b01003.dat",
}
# Census Geocoder, Public_AR_Current, matched to the published street addresses.
SITES = {
    "Eastside": (39.7551048, -104.9759662),  # 501 28th St
    "Westside": (39.7339375, -105.0250818),  # 1100 Federal Blvd
    "Pavilion K": (39.7267503, -104.9903497),  # 667 Bannock St
}
WINDOWS = {"morning": (480, 795), "later": (705, 1020), "fixed": (345, 795)}
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri")
CALENDAR_FIELDS = ("monday", "tuesday", "wednesday", "thursday", "friday")
PUBLISHED = (None, ("Eastside", "morning"), ("Westside", "morning"),
             ("Eastside", "morning"), ("Westside", "morning"))
THRESHOLDS = (25, 30, 35, 40)
MAX_TRIP_MINUTES = max(THRESHOLDS)
BOARDING_BUFFER = 120
TRANSFER_RADIUS = 500
ACCESS_RADIUS = 900
NO_PATH = -100000


def get_inputs(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name, url in SOURCES.items():
        path = folder / name
        if not path.exists():
            print(f"Downloading {name}", flush=True)
            with urlopen(url, timeout=90) as response:
                data = response.read()
            path.write_bytes(data)


def acs_estimates(path, *columns):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        header = stream.readline().rstrip().split("|")
        indices = [header.index(column) for column in columns]
        return {row[0].split("US")[1]: sum(int(row[index]) for index in indices)
                for line in stream if line.startswith("1500000US08031")
                for row in [line.rstrip("\r\n").split("|")]}


def origins(folder):
    carless = acs_estimates(folder / "b25044.dat", "B25044_E003", "B25044_E010")
    population = acs_estimates(folder / "b01003.dat", "B01003_E001")
    with ZipFile(folder / "colorado_bg.zip") as archive:
        with shapefile.Reader(dbf=io.BytesIO(archive.read("tl_2024_08_bg.dbf"))) as reader:
            rows = sorted((row["GEOID"], float(row["INTPTLAT"]), float(row["INTPTLON"]))
                          for row in reader.records() if row["COUNTYFP"] == "031")
    ids = [row[0] for row in rows]
    if not set(ids) == carless.keys() == population.keys():
        raise ValueError("The ACS tables and TIGER geography do not cover the same block groups")
    weights = np.array([[carless[key], population[key]] for key in ids], dtype=np.int64)
    if np.any(weights < 0):
        raise ValueError("The ACS tables contain an unavailable or negative estimate")
    return ids, xy([row[1:] for row in rows]), weights


def xy(latlon):
    # Local equirectangular projection centered on Denver, in meters.
    return (np.asarray(latlon) - [39.74, -104.99]) * [111200, 85475]


def gtfs_rows(archive, name):
    with io.TextIOWrapper(archive.open(name), encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def seconds(text):
    hour, minute, second = map(int, text.split(":"))
    return hour * 3600 + minute * 60 + second


class Timetable:
    def __init__(self, path, monday):
        with ZipFile(path) as archive:
            self.feed = next(gtfs_rows(archive, "feed_info.txt"))
            calendars = list(gtfs_rows(archive, "calendar.txt"))
            exceptions = defaultdict(list)
            for row in gtfs_rows(archive, "calendar_dates.txt"):
                exceptions[row["date"]].append((row["service_id"], row["exception_type"]))
            self.services = []
            for offset, weekday in enumerate(DAYS):
                stamp = (monday + timedelta(days=offset)).strftime("%Y%m%d")
                if not self.feed["feed_start_date"] <= stamp <= self.feed["feed_end_date"]:
                    raise ValueError(f"{stamp} lies outside the RTD feed dates")
                active = {row["service_id"] for row in calendars
                          if row[CALENDAR_FIELDS[offset]] == "1" and row["start_date"] <= stamp <= row["end_date"]}
                for service, kind in exceptions[stamp]:
                    if kind == "1":
                        active.add(service)
                    else:
                        active.discard(service)
                if not active:
                    raise ValueError(f"No active GTFS service on {weekday} {stamp}")
                self.services.append(frozenset(active))

            services = set.union(*(set(active) for active in self.services))
            trip_service = {row["trip_id"]: row["service_id"]
                            for row in gtfs_rows(archive, "trips.txt") if row["service_id"] in services}
            stop_rows = {row["stop_id"]: (float(row["stop_lat"]), float(row["stop_lon"]))
                         for row in gtfs_rows(archive, "stops.txt") if row["location_type"] in ("", "0")}
            stop_index = {key: index for index, key in enumerate(stop_rows)}
            self.points = xy(list(stop_rows.values()))
            trip_stops = defaultdict(list)
            for row in gtfs_rows(archive, "stop_times.txt"):
                trip = row["trip_id"]
                if trip in trip_service:
                    trip_stops[trip].append((int(row["stop_sequence"]), stop_index[row["stop_id"]],
                                             seconds(row["arrival_time"]), seconds(row["departure_time"]),
                                             row["pickup_type"] in ("", "0"),
                                             row["drop_off_type"] in ("", "0")))

        by_service = defaultdict(list)
        for trip_index, (trip, rows) in enumerate(trip_stops.items()):
            rows.sort()
            for index, (previous, following) in enumerate(zip(rows, rows[1:])):
                _, origin, _, departure, pickup, _ = previous
                _, destination, arrival, _, _, dropoff = following
                if arrival < departure:
                    raise ValueError(f"Negative running time in RTD trip {trip}")
                by_service[trip_service[trip]].append((departure, index, arrival, origin,
                                                       destination, trip_index, pickup, dropoff))
        self.trip_count = len(trip_stops)
        self.connections = {}
        for active in set(self.services):
            legs = sorted(leg for service in active for leg in by_service[service])
            self.connections[active] = (legs, [leg[0] for leg in legs])


def walking_links(tree, sources, targets, radius, seconds_per_meter):
    return [tuple((index, int(np.ceil(np.linalg.norm(point - targets[index]) * seconds_per_meter)))
                  for index in indices)
            for point, indices in zip(sources, tree.query_ball_point(sources, radius))]


def latest_trip_starts(legs, departures, deadline, egress, transfers, stop_count, trip_count):
    """Scan the timetable backward, retaining the latest feasible time at each stop."""
    earliest = deadline - MAX_TRIP_MINUTES * 60
    latest = [NO_PATH] * stop_count
    for stop, walk in egress:
        latest[stop] = deadline - walk

    boarded = [False] * trip_count
    begin = bisect_left(departures, earliest)
    end = bisect_right(departures, deadline)
    for departure, _, arrival, origin, destination, trip, pickup, dropoff in reversed(legs[begin:end]):
        if arrival > deadline:
            continue
        if not boarded[trip] and not (dropoff and arrival <= latest[destination]):
            continue
        boarded[trip] = True
        ready = departure - BOARDING_BUFFER
        if pickup:
            # A transfer may start at a neighboring stop, including the boarding stop itself.
            for neighbor, walk in transfers[origin]:
                candidate = ready - walk
                if candidate >= earliest and candidate > latest[neighbor]:
                    latest[neighbor] = candidate
    return latest


def travel_times(timetable, points, detour=1.25):
    # Walking uses straight-line distance with a detour factor, at 4.8 km/h.
    seconds_per_meter = detour / (4800 / 3600)
    tree = cKDTree(timetable.points)
    walking = walking_links(tree, points, timetable.points, ACCESS_RADIUS / detour, seconds_per_meter)
    transfers = walking_links(tree, timetable.points, timetable.points,
                              TRANSFER_RADIUS / detour, seconds_per_meter)
    site_names = list(SITES)
    sites = xy([SITES[name] for name in site_names])
    egress = dict(zip(site_names, walking_links(tree, sites, timetable.points,
                                               ACCESS_RADIUS / detour, seconds_per_meter)))
    cache = {}
    all_times = {}
    for day, service in enumerate(timetable.services):
        legs, departures = timetable.connections[service]
        for name, point in zip(site_names, sites):
            direct_walk = np.ceil(np.linalg.norm(points - point, axis=1) * seconds_per_meter)
            windows = ("fixed",) if name == "Pavilion K" else ("morning", "later")
            for window in windows:
                key = (service, name, window)
                if key not in cache:
                    opening, closing = WINDOWS[window]
                    best = direct_walk.copy()
                    # A deadline at least 40 min after opening guarantees that any qualifying
                    # trip starts and reaches the site during posted hours. Allow 15 min at closing.
                    for minute in range(opening + 45, closing - 14, 15):
                        deadline = minute * 60
                        latest = latest_trip_starts(legs, departures, deadline, egress[name], transfers,
                                                    len(timetable.points), timetable.trip_count)
                        arrival_cost = [deadline - max((latest[stop] - walk for stop, walk in links),
                                                       default=NO_PATH) for links in walking]
                        best = np.minimum(best, arrival_cost)
                    cache[key] = best
                all_times[day, name, window] = cache[key]
    return all_times


def schedules():
    shifts = tuple(product(("Eastside", "Westside"), ("morning", "later")))
    for days in combinations(range(len(DAYS)), 4):
        for chosen in product(shifts, repeat=4):
            by_day = dict(zip(days, chosen))
            yield tuple(by_day.get(day) for day in range(len(DAYS)))


def schedule_label(schedule):
    return [{"day": day, "site": shift[0], "window": shift[1]}
            for day, shift in zip(DAYS, schedule) if shift is not None]


def coverage_days(schedule, fixed, mobile):
    days = fixed.copy()
    for day, shift in enumerate(schedule):
        if shift is not None:
            days[day] |= mobile[day, *shift]
    return days.sum(axis=0)


def public_counts(days, weights, reference=None):
    counts = {"covered_once": weights[days >= 1].sum(axis=0).tolist(),
              "covered_three_days": weights[days >= 3].sum(axis=0).tolist(),
              "covered_all_weekdays": weights[days == len(DAYS)].sum(axis=0).tolist(),
              "weighted_weekdays": (days @ weights).tolist()}
    if reference is not None:
        counts.update({"gained_weekly_access": weights[(days > 0) & (reference == 0)].sum(axis=0).tolist(),
                       "lost_weekly_access": weights[(days == 0) & (reference > 0)].sum(axis=0).tolist(),
                       "more_covered_days": weights[days > reference].sum(axis=0).tolist(),
                       "fewer_covered_days": weights[days < reference].sum(axis=0).tolist()})
    return counts


def optimize(times, weights, threshold, reference_schedules=()):
    mobile = {key: trip_time <= threshold * 60 for key, trip_time in times.items() if key[1] != "Pavilion K"}
    fixed = np.array([times[day, "Pavilion K", "fixed"] <= threshold * 60 for day in range(len(DAYS))])
    current = coverage_days(PUBLISHED, fixed, mobile)
    options = []
    for schedule in schedules():
        days = coverage_days(schedule, fixed, mobile)
        options.append((schedule, days, len({shift[0] for shift in schedule if shift}),
                        sum(before == after for before, after in zip(PUBLISHED, schedule))))

    def summarize(option):
        schedule, days, _, _ = option
        return {"schedule": schedule_label(schedule), **public_counts(days, weights, current)}

    outcomes = {"pavilion_only": public_counts(fixed.sum(axis=0), weights),
                "published": public_counts(current, weights), "schedules_scored": len(options)}
    outcomes["reference_schedules"] = {
        name: {"schedule": schedule_label(schedule),
               **public_counts(coverage_days(schedule, fixed, mobile), weights, current)}
        for name, schedule in reference_schedules
    }
    selections = {}
    for weight_index, name in enumerate(("carless_households", "residents")):
        target = weights[:, weight_index]

        def score(option):
            _, days, _, kept = option
            return (int(target[days > 0].sum()), int(target[days >= 3].sum()), int(days @ target), kept)

        best = max(options, key=score)
        both = max((option for option in options if option[2] == 2), key=score)
        no_loss = max((option for option in options if not np.any((current > 0) & (option[1] == 0))), key=score)
        retime_one = max((option for option in options if option[3] >= len(DAYS) - 1 and
                          all((before[0] if before else None) == (after[0] if after else None)
                              for before, after in zip(PUBLISHED, option[0]))), key=score)
        winners = sum(score(option)[0] == score(best)[0] for option in options)
        outcomes[name] = {"best": summarize(best), "best_both_sites": summarize(both),
                          "best_no_weekly_loss": summarize(no_loss), "best_retime_one_shift": summarize(retime_one),
                          "ties_on_primary_score": winners}
        selections[name] = (best[0], best[1])
    return outcomes, current, selections


def write_origins(path, ids, weights, current, best, travel):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("block_group_geoid", "households_with_no_vehicle", "residents",
                         "published_accessible_weekdays", "optimized_accessible_weekdays",
                         "pavilion_k_accessible_weekdays"))
        writer.writerows(zip(ids, weights[:, 0], weights[:, 1], current, best, travel))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True, help="Cache directory for the four public inputs")
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--monday", type=date.fromisoformat, default=date(2026, 12, 7))
    args = parser.parse_args()
    if args.monday.weekday() != 0:
        parser.error("--monday must be a Monday")
    get_inputs(args.inputs)
    args.output.mkdir(parents=True, exist_ok=True)
    print("Loading ACS, TIGER and RTD inputs", flush=True)
    ids, points, weights = origins(args.inputs)
    timetable = Timetable(args.inputs / "rtd.zip", args.monday)
    print(f"Loaded {len(ids)} block groups, {len(timetable.points)} stops and {timetable.trip_count} trips", flush=True)
    results = {"week_of": args.monday.isoformat(), "feed": timetable.feed,
               "active_services": [sorted(services) for services in timetable.services],
               "input_sha256": {name: sha256((args.inputs / name).read_bytes()).hexdigest() for name in SOURCES},
               "block_groups": len(ids), "weight_order": ["carless_households", "residents"],
               "total_weights": weights.sum(axis=0).tolist(), "published_schedule": schedule_label(PUBLISHED),
               "candidate_windows": {k: [f"{t // 60:02d}:{t % 60:02d}" for t in v] for k, v in WINDOWS.items()},
               "thresholds": {}, "walking_sensitivity_at_30_minutes": {}}
    reference_schedules = ()
    for detour in (1.25, 1.15, 1.40):
        print(f"Routing travel times with walking detour factor {detour}", flush=True)
        times = travel_times(timetable, points, detour)
        for threshold in THRESHOLDS if detour == 1.25 else (30,):
            result, current, selections = optimize(times, weights, threshold, reference_schedules if detour != 1.25 else ())
            if detour == 1.25:
                results["thresholds"][str(threshold)] = result
                if threshold == 30:
                    baseline = np.array([times[day, "Pavilion K", "fixed"] <= 1800 for day in range(len(DAYS))])
                    best = selections["carless_households"][1]
                    retime = {row["day"]: (row["site"], row["window"])
                              for row in result["carless_households"]["best_retime_one_shift"]["schedule"]}
                    reference_schedules = (("30_minute_winner", selections["carless_households"][0]),
                                           ("30_minute_retime_one_shift", tuple(retime.get(day) for day in DAYS)))
                    write_origins(args.output / "denver_block_group_comparison.csv", ids, weights, current, best,
                                  baseline.sum(axis=0))
            else:
                results["walking_sensitivity_at_30_minutes"][str(detour)] = result
    (args.output / "denver_schedule_results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print("Comparison complete", flush=True)


if __name__ == "__main__":
    main()
