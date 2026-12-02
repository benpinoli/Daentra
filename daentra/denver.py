import json
from datetime import date

from .contracts import Coverage, Program, Shift, week_dates


def demo_fixture(path):
    source = json.loads(path.read_bytes())
    dates = week_dates(date.fromisoformat(source["week"]), 5)
    ids = ["eastside", "westside", "pavilion-k"]

    def coordinates(x, y):
        return [round(-104.99 + x * 10 / 85475, 7), round(39.74 - y * 10 / 111200, 7)]

    sites = []
    for site, (name, x, y) in zip(ids, source["sites"], strict=True):
        lon, lat = coordinates(x, y)
        sites.append({"id": site, "name": name, "lat": lat, "lon": lon})

    origins = []
    for key, area, carless, total, paths in source["groups"]:
        rings = []
        for points in paths:
            ring = [coordinates(x, y) for x, y in zip(points[::2], points[1::2], strict=True)]
            if ring[0] != ring[-1]:
                ring.append(ring[0])
            rings.append(ring)
        origins.append({"id": key, "area": area, "households": total, "without_vehicle": carless, "rings": rings})

    start, end, step = source["time"]
    return Coverage.model_validate({
        "name": "Denver Health public-data study",
        "week": dates[0],
        "timezone": "America/Denver",
        "mode": "walk_transit",
        "dates": dates,
        "sites": sites,
        "origins": origins,
        "grid": {"start": start, "end": end, "step": step},
        "profiles": [{"date": day, "site": site, "masks": source["profiles"][profile][index]}
                     for day, profile in zip(dates, source["serviceDays"], strict=True)
                     for index, site in enumerate(ids)],
        "sources": {"transit": f"RTD static GTFS {source['feed']}", "households": "2020–24 ACS B25044",
                    "boundaries": "2024 TIGER/Line and Denver Open Data",
                    "routing": "Denver reference model using approximate walks and scheduled transit"},
    })


def demo_program(coverage, digest):
    days = coverage.dates
    return Program(
        name="Denver Health", treatment="Mobile opioid treatment", coverage=digest,
        candidate_hours=[Shift(date=day, site=site.id, start=330, end=1230)
                         for day in days for site in coverage.sites[:2]],
        fixed=[Shift(date=day, site="pavilion-k", start=345, end=795) for day in days],
        published=[Shift(date=day, site=site, start=480, end=795)
                   for day, site in zip(days[1:], ["eastside", "westside"] * 2, strict=True)],
    )
