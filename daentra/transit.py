import csv
import io
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import UTC, datetime, time, timedelta
from itertools import pairwise
from pathlib import PurePosixPath
from zipfile import ZipFile

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
DAY_SECONDS = 86400
BOARDING_BUFFER = 120


def seconds(value):
    hour, minute, sec = map(int, value.split(":"))
    if not (0 <= hour < 72 and 0 <= minute < 60 and 0 <= sec < 60):
        raise ValueError(f"Unsupported GTFS stop time {value}")
    return hour * 3600 + minute * 60 + sec


def gtfs_date(value):
    return datetime.strptime(value, "%Y%m%d").date()


def rows(archive, members, name):
    if name in members:
        with io.TextIOWrapper(archive.open(members[name]), encoding="utf-8-sig", newline="") as stream:
            yield from csv.DictReader(stream)


class Feed:
    def __init__(self, path, timezone):
        self.overrides = {}
        self.by_service = defaultdict(list)
        self.stops = []
        self.maximum = 0
        with ZipFile(path) as archive:
            members = {PurePosixPath(name).name: name for name in archive.namelist()}

            def read(name):
                return rows(archive, members, f"{name}.txt")

            agencies = {row["agency_timezone"] for row in read("agency")}
            if agencies != {timezone}:
                raise ValueError(f"Each GTFS agency must use the configured time zone {timezone}")
            if next(read("frequencies"), None):
                raise ValueError("This coverage builder supports fixed scheduled trips. The feed has frequency-based trips.")
            self.calendars = [(row["service_id"], gtfs_date(row["start_date"]), gtfs_date(row["end_date"]),
                               frozenset(i for i, name in enumerate(WEEKDAYS) if row.get(name) == "1"))
                              for row in read("calendar")]
            self.exceptions = defaultdict(dict)
            for row in read("calendar_dates"):
                self.exceptions[gtfs_date(row["date"])][row["service_id"]] = row["exception_type"] == "1"
            info = next(read("feed_info"), {})
            self.version = info.get("feed_version", "")
            starts = [start for _, start, _, _ in self.calendars] + list(self.exceptions)
            ends = [end for _, _, end, _ in self.calendars] + list(self.exceptions)
            if not starts:
                raise ValueError("GTFS provides no service calendar")
            self.start = gtfs_date(info["feed_start_date"]) if info.get("feed_start_date") else min(starts)
            self.end = gtfs_date(info["feed_end_date"]) if info.get("feed_end_date") else max(ends)
            stop_indices = {}
            for row in read("stops"):
                if row.get("location_type", "") in {"", "0"} and row.get("stop_lon") and row.get("stop_lat"):
                    stop_indices[row["stop_id"]] = len(self.stops)
                    self.stops.append((float(row["stop_lon"]), float(row["stop_lat"])))
            for row in read("transfers"):
                start, end = stop_indices.get(row["from_stop_id"]), stop_indices.get(row["to_stop_id"])
                kind = row.get("transfer_type", "0")
                specific = any(row.get(key) for key in ("from_route_id", "to_route_id", "from_trip_id", "to_trip_id"))
                if specific and kind == "3":
                    raise ValueError("Route- or trip-specific prohibited transfers are unsupported")
                if not specific and start is not None and end is not None and kind in {"2", "3"}:
                    self.overrides[start, end] = None if kind == "3" else int(row["min_transfer_time"])
            trips = {row["trip_id"]: row["service_id"] for row in read("trips")}
            stop_times = defaultdict(list)
            for row in read("stop_times"):
                if row["stop_id"] not in stop_indices or row["trip_id"] not in trips:
                    raise ValueError("GTFS stop times must reference fixed stops and valid trips")
                stop_times[row["trip_id"]].append((
                    int(row["stop_sequence"]), stop_indices[row["stop_id"]], row.get("arrival_time"),
                    row.get("departure_time"), row.get("pickup_type", "") in {"", "0"},
                    row.get("drop_off_type", "") in {"", "0"},
                ))
            for trip, times in stop_times.items():
                self.add_trip(trips[trip], times)
            if not self.by_service or not self.stops:
                raise ValueError("GTFS contains no usable fixed-route service")

    def add_trip(self, service, rows):
        parsed = []
        for _, stop, arrival, departure, pickup, dropoff in sorted(rows):
            parsed.append([stop, seconds(arrival or departure) if arrival or departure else None,
                           seconds(departure or arrival) if departure or arrival else None, pickup, dropoff])
        known = [index for index, row in enumerate(parsed) if row[1] is not None]
        if not known or known[0] > 0 or known[-1] != len(parsed) - 1:
            raise ValueError("GTFS trips must have times for the first and last stop")
        for left, right in pairwise(known):
            for index in range(left + 1, right):
                offset = (parsed[right][1] - parsed[left][2]) * (index - left) // (right - left)
                parsed[index][1] = parsed[index][2] = parsed[left][2] + offset
        legs = []
        for sequence, (previous, following) in enumerate(pairwise(parsed)):
            origin, arrival, departure, pickup, _ = previous
            target, finish, _, _, dropoff = following
            if not arrival <= departure <= finish:
                raise ValueError("GTFS trip times must be nondecreasing")
            legs.append((departure, sequence, finish, origin, target, pickup, dropoff))
        if legs:
            self.maximum = max(self.maximum, legs[-1][2])
            self.by_service[service].append(legs)

    def active(self, day):
        active = {service for service, start, end, week in self.calendars
                  if start <= day <= end and day.weekday() in week}
        for service, running in self.exceptions.get(day, {}).items():
            if running:
                active.add(service)
            else:
                active.discard(service)
        return tuple(sorted(active.intersection(self.by_service)))


def wall_seconds(day, minute, timezone):
    naive = datetime.combine(day, time()) + timedelta(minutes=minute)
    local = naive.replace(tzinfo=timezone)
    if local.utcoffset() != local.replace(fold=1).utcoffset():
        raise ValueError(f"Ambiguous or nonexistent check-in time {naive}. Use a grid outside the clock change.")
    return int(local.timestamp())


def service_epoch(day, timezone):
    noon = datetime.combine(day, time(12), tzinfo=timezone).astimezone(UTC)
    return int(noon.timestamp()) - 12 * 3600


class Timetables:
    def __init__(self, feeds, timezone):
        self.feeds = feeds
        self.timezone = timezone
        self.stops = []
        self.overrides = {}
        self.offsets = []
        self.cache = {}
        for feed in feeds:
            offset = len(self.stops)
            self.offsets.append(offset)
            self.stops.extend(feed.stops)
            self.overrides.update({(a + offset, b + offset): value for (a, b), value in feed.overrides.items()})

    def day(self, day, earliest, latest):
        midnight = wall_seconds(day, 0, self.timezone)
        pattern = []
        for index, feed in enumerate(self.feeds):
            if not feed.start <= day <= feed.end:
                raise ValueError(f"Service date {day} is outside a GTFS feed's valid range")
            for days_ago in range(feed.maximum // DAY_SECONDS, -2, -1):
                service_day = day - timedelta(days=days_ago)
                shift = service_epoch(service_day, self.timezone) - midnight
                if shift > latest or shift + feed.maximum < earliest:
                    continue
                if not feed.start <= service_day <= feed.end:
                    raise ValueError(f"GTFS lacks an adjacent date that can affect service on {day}")
                services = feed.active(service_day)
                if services:
                    pattern.append((index, shift, services))
        key = tuple(pattern)
        if key not in self.cache:
            trip_number = 0
            legs = []
            for index, shift, active in key:
                feed = self.feeds[index]
                offset = self.offsets[index]
                for service in active:
                    for trip in feed.by_service[service]:
                        legs.extend((departure + shift, sequence, finish + shift, start + offset,
                                     end + offset, trip_number, pickup, dropoff)
                                    for departure, sequence, finish, start, end, pickup, dropoff in trip)
                        trip_number += 1
            legs.sort()
            self.cache[key] = (legs, [leg[0] for leg in legs])
        return key, self.cache[key]


def transfers_for(table, walking):
    inbound = []
    for target, links in enumerate(walking):
        neighbors = dict(links)
        # Same-stop transfers have no off-street connector cost.
        if target in neighbors:
            neighbors[target] = 0
        valid = []
        for source, walk in neighbors.items():
            minimum = table.overrides.get((source, target), 0)
            if minimum is not None:
                valid.append((source, max(walk + BOARDING_BUFFER, minimum)))
        inbound.append(valid)
    return inbound


def latest_board_times(timetable, deadline, limit, egress, transfers):
    legs, departures = timetable
    earliest = deadline - limit
    unavailable = earliest - 1
    exits = {stop: deadline - walk for stop, walk in egress if deadline - walk >= earliest}
    best = {}
    transfer_ready = dict(exits)
    boarded = set()

    def relax(leg):
        departure, _, arrival, origin, destination, trip, pickup, dropoff = leg
        if arrival > deadline or (trip not in boarded
                                  and not (dropoff and arrival <= transfer_ready.get(destination, unavailable))):
            return False
        changed = trip not in boarded
        boarded.add(trip)
        ready = departure - BOARDING_BUFFER
        if pickup and ready >= earliest and ready > best.get(origin, unavailable):
            best[origin] = ready
            for neighbor, walk_and_buffer in transfers[origin]:
                candidate = departure - walk_and_buffer
                if candidate >= earliest and candidate > transfer_ready.get(neighbor, unavailable):
                    transfer_ready[neighbor] = candidate
            changed = True
        return changed

    index = bisect_right(departures, deadline) - 1
    begin = bisect_left(departures, earliest)
    while index >= begin:
        group_start = bisect_left(departures, departures[index], begin, index + 1)
        extension = range(index, group_start - 1, -1)
        for step in extension:
            relax(legs[step])
        if index > group_start and any(legs[step][0] == legs[step][2] for step in extension):
            hits = True
            while hits:
                hits = False
                for step in extension:
                    hits = relax(legs[step]) or hits
        index = group_start - 1
    return best
