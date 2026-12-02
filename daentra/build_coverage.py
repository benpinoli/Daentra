import base64
import logging
import re
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from pydantic import Field, model_validator

from .contracts import Coverage, Grid, Record, Site, week_dates
from .region import Input, SourceCache, census_origins, checksum, label_areas
from .streets import SPEED_METERS_PER_SECOND, WalkNetwork
from .transit import Feed, Timetables, latest_board_times, transfers_for, wall_seconds

logger = logging.getLogger(__name__)
ACCESS_WALK_SECONDS = 720
TRANSFER_WALK_SECONDS = 450


class Region(Record):
    name: str
    week: date
    weekdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4], min_length=1, max_length=7)
    timezone: str
    census_year: int = Field(ge=2020, le=2100)
    counties: dict[str, str] = Field(min_length=1, max_length=20)
    sites: list[Site] = Field(min_length=1, max_length=100)
    streets: Input
    gtfs: list[Input] = Field(default_factory=list, max_length=10)
    areas: Input | None = None
    area_name_field: str = "name"
    travel_minutes: int = Field(default=30, ge=5, le=90)
    grid: Grid = Field(default_factory=Grid)
    acs_file: str | None = None
    tiger_files: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid(self):
        if self.week.weekday() or any(day not in range(7) for day in self.weekdays):
            raise ValueError("Supply a Monday and a list of day indices from zero through six")
        if len(self.weekdays) != len(set(self.weekdays)):
            raise ValueError("Weekday indices must be unique")
        if any(not re.fullmatch(r"[0-9]{5}", county) for county in self.counties):
            raise ValueError("County keys must be five-digit Census FIPS codes")
        if len(self.sites) != len({site.id for site in self.sites}):
            raise ValueError("Site IDs must be unique")
        return self


def packed(mask):
    return np.packbits(mask, bitorder="little").tobytes()


def encoded(content):
    return base64.b64encode(content).decode("ascii")


def build(region, source_cache, catalog=None):
    timezone = ZoneInfo(region.timezone)
    dates = [day for index, day in enumerate(week_dates(region.week)) if index in region.weekdays]
    if catalog:
        origins, sources = catalog.origins(region.census_year, region.counties)
    else:
        origins, sources = census_origins(
            source_cache, region.census_year, region.counties, region.acs_file, region.tiger_files,
        )
    if region.areas:
        boundaries = source_cache.get(region.areas.location, ".geojson", refreshable=True)
        origins = label_areas(boundaries, origins, region.area_name_field)
        sources["areas"] = f"{region.areas.attribution} sha256:{checksum(boundaries)}"
    if len(origins) > 30_000:
        raise ValueError("A region may contain up to 30,000 origins")
    logger.info("Loaded %s Census block groups", len(origins))
    street_input = source_cache.get(region.streets.location, ".osm.pbf", refreshable=True)
    street_hash = checksum(street_input)
    sources["streets"] = f"{region.streets.attribution} sha256:{street_hash}"
    sources["routing"] = "Daentra timetable and OSM walking v1; excludes real-time delays and on-demand service"
    feeds = []
    for index, feed in enumerate(region.gtfs):
        path = source_cache.get(feed.location, ".zip", refreshable=True)
        sources[f"gtfs-{index + 1}"] = f"{feed.attribution} sha256:{checksum(path)}"
        feeds.append(Feed(path, region.timezone))
    if len(sources) > 32:
        raise ValueError("Too many data sources for one region")
    table = Timetables(feeds, timezone)
    origin_points = [origin.point for origin in origins]
    site_points = [(site.lon, site.lat) for site in region.sites]
    limit = region.travel_minutes * 60
    buffer = max(5_000, limit * SPEED_METERS_PER_SECOND + 1_000)
    graph = WalkNetwork(street_input, [*site_points, *origin_points], buffer,
                        source_cache.directory / "walking", street_hash)
    logger.info("Loaded walking graph with %s nodes and %s directed edges", len(graph.points), graph.graph.nnz)
    snapped_origins = graph.snap(origin_points)
    snapped_sites = graph.snap(site_points)
    snapped_stops = graph.snap(table.stops)
    for site, snap in zip(region.sites, snapped_sites, strict=True):
        if snap is None:
            raise ValueError(f"{site.name} has no nearby walkable street in the supplied extract")
    known = [snap is not None for snap in snapped_origins]
    if not any(known):
        raise ValueError("No Census origin could be snapped to the walking graph")
    sources["routing-quality"] = (
        f"{sum(known)}/{len(known)} origins and {sum(snap is not None for snap in snapped_stops)}/"
        f"{len(snapped_stops)} feed stops snapped within 250 meters"
    )
    direct = graph.links(snapped_sites, snapped_origins, limit, reverse=True)
    egress = graph.links(snapped_sites, snapped_stops, min(limit, ACCESS_WALK_SECONDS), reverse=True)
    access = graph.links(snapped_stops, snapped_origins, min(limit, ACCESS_WALK_SECONDS), reverse=True)
    transfer_links = graph.links(snapped_stops, snapped_stops, min(limit, TRANSFER_WALK_SECONDS), reverse=True)
    transfers = transfers_for(table, transfer_links)
    if feeds and not any(access):
        raise ValueError("No active walking links from the region's origins to the supplied feed stops")
    logger.info("Prepared walking, access, and transfer links")

    grid = region.grid
    profiles = []
    cached = {}
    for day in dates:
        deadlines = (tuple(wall_seconds(day, minute, timezone) - wall_seconds(day, 0, timezone)
                           for minute in range(grid.start, grid.end + 1, grid.step))
                     if feeds else tuple(range(grid.start * 60, grid.end * 60 + 1, grid.step * 60)))
        pattern, timetable = table.day(day, deadlines[0] - limit, deadlines[-1])
        key = (pattern, deadlines)
        if key not in cached:
            logger.info("Routing %s service pattern with %s connections", day, len(timetable[0]))
            packs = []
            for walk, exit_links in zip(direct, egress, strict=True):
                walking_mask = np.zeros(len(origins), dtype=bool)
                walking_mask[[origin for origin, _ in walk]] = True
                bins = []
                for deadline in deadlines:
                    available = walking_mask.copy()
                    if timetable[0]:
                        for stop, latest in latest_board_times(timetable, deadline, limit, exit_links, transfers).items():
                            for origin, walking in access[stop]:
                                if latest - walking >= deadline - limit:
                                    available[origin] = True
                    bins.append(packed(available))
                packs.append(encoded(b"".join(bins)))
            cached[key] = packs
        profiles.extend({"date": day, "site": site.id, "masks": mask}
                        for site, mask in zip(region.sites, cached[key], strict=True))
    return Coverage.model_validate({
        "name": region.name, "week": region.week, "timezone": region.timezone,
        "mode": "walk_transit" if feeds else "walk", "travel_minutes": region.travel_minutes,
        "grid": grid, "dates": dates, "sites": region.sites, "origins": origins, "profiles": profiles,
        "known_origins": None if all(known) else encoded(packed(known)), "sources": sources,
    })


def build_file(config: Path, cache: Path, output: Path, refresh=False, catalog=None):
    coverage = from_file(config, cache, refresh, catalog)
    from tempfile import NamedTemporaryFile

    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(coverage.model_dump_json().encode())
    try:
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    return {"coverage": str(output), "origins": len(coverage.origins), "profiles": len(coverage.profiles)}


def from_file(config, cache, refresh=False, catalog=None):
    region = Region.model_validate_json(config.read_bytes())
    return build(region, SourceCache(cache, config.resolve().parent, refresh), catalog)
