import hashlib
import io
import json
import re
import shutil
from collections import defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zipfile import ZipFile

import shapefile
from pydantic import Field
from shapely.geometry import MultiPolygon, Point, shape
from shapely.strtree import STRtree

from .contracts import Origin, Record

ACS_URL = ("https://www2.census.gov/programs-surveys/acs/summary_file/{year}/table-based-SF/"
           "data/5YRData/acsdt5y{year}-b25044.dat")
TIGER_URL = "https://www2.census.gov/geo/tiger/TIGER{year}/BG/tl_{year}_{state}_bg.zip"
COUNTY_URL = "https://www2.census.gov/geo/tiger/GENZ{year}/shp/cb_{year}_us_county_500k.zip"


class Input(Record):
    location: str
    attribution: str = Field(min_length=1, max_length=90)


class SourceCache:
    def __init__(self, directory, relative_to, refresh=False):
        self.directory = directory
        self.relative_to = relative_to
        self.refresh = refresh

    def get(self, source, suffix, refreshable=False):
        if not source.startswith("https://"):
            path = (self.relative_to / source).resolve()
            if not path.is_file():
                raise ValueError(f"Source file is missing: {path.name}")
            return path
        key = hashlib.sha256(source.encode()).hexdigest()
        store = self.directory / "sources" / key
        index = store / "current"
        if index.is_file() and not (self.refresh and refreshable):
            current = index.read_text(encoding="ascii").strip()
            if len(current) == 64 and all(char in "0123456789abcdef" for char in current):
                cached = store / (current + suffix)
                if cached.is_file():
                    return cached
        store.mkdir(parents=True, exist_ok=True)
        req = Request(source, headers={"User-Agent": "Daentra coverage builder/0.1"})
        with NamedTemporaryFile(dir=store, delete=False) as output:
            temporary = Path(output.name)
            try:
                with urlopen(req, timeout=90) as response:
                    if urlsplit(response.geturl()).scheme != "https":
                        raise ValueError("Data source redirected outside HTTPS")
                    shutil.copyfileobj(response, output)
            except BaseException:
                output.close()
                temporary.unlink(missing_ok=True)
                raise
        pointer = None
        try:
            content = checksum(temporary)
            path = store / (content + suffix)
            if not path.is_file():
                temporary.replace(path)
            with NamedTemporaryFile(dir=store, delete=False) as stream:
                pointer = Path(stream.name)
                stream.write(content.encode("ascii"))
            pointer.replace(index)
            return path
        finally:
            temporary.unlink(missing_ok=True)
            if pointer:
                pointer.unlink(missing_ok=True)


def checksum(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def county_boundaries(cache, year, states, boundary_file=None):
    """Read the national Census cartographic release for the requested states."""
    source = cache.get(boundary_file or COUNTY_URL.format(year=year), ".zip")
    boundaries = {}
    with ZipFile(source) as archive:
        files = {}
        for suffix in ("shp", "shx", "dbf"):
            names = [name for name in archive.namelist() if name.lower().endswith(f".{suffix}")]
            if len(names) != 1:
                raise ValueError("The county archive must contain one county shapefile")
            files[suffix] = io.BytesIO(archive.read(names[0]))
        with shapefile.Reader(**files) as reader:
            fields = {field[0] for field in reader.fields}
            if not {"GEOID", "NAMELSAD"} <= fields:
                raise ValueError("County boundaries need GEOID and NAMELSAD fields")
            for entry in reader.iterShapeRecords():
                geoid = entry.record["GEOID"]
                if geoid[:2] not in states:
                    continue
                name = entry.record["NAMELSAD"].strip()
                if not re.fullmatch(r"[0-9]{5}", geoid) or not name or geoid in boundaries:
                    raise ValueError(f"Invalid or duplicate county identifier {geoid}")
                geometry = shape(entry.shape.__geo_interface__)
                if geometry.geom_type == "Polygon":
                    geometry = MultiPolygon([geometry])
                west, south, east, north = geometry.bounds
                if (geometry.geom_type != "MultiPolygon" or geometry.is_empty or not geometry.is_valid
                        or not (-180 <= west <= east <= 180 and -90 <= south <= north <= 90)):
                    raise ValueError(f"County {geoid} must have a valid WGS84 polygon")
                boundaries[geoid] = {"geoid": geoid, "name": name, "geometry": geometry.wkt}
    if {geoid[:2] for geoid in boundaries} != set(states):
        raise ValueError("The county archive is missing one or more requested states")
    return list(boundaries.values()), checksum(source)


def estimates(path, counties, states=()):
    data = {}
    prefix = "1500000US"
    with path.open(encoding="utf-8-sig") as stream:
        header = stream.readline().rstrip().split("|")
        total, renter, owner = [header.index(column) for column in
                                ("B25044_E001", "B25044_E010", "B25044_E003")]
        for line in stream:
            if line.startswith(prefix) and (line[9:14] in counties or line[9:11] in states):
                row = line.rstrip("\r\n").split("|")
                try:
                    households, renter_no_car, owner_no_car = [int(row[index]) for index in (total, renter, owner)]
                except ValueError as exc:
                    raise ValueError(f"Missing household estimate for {row[0]}") from exc
                if min(households, renter_no_car, owner_no_car) < 0:
                    raise ValueError(f"Negative household estimate for {row[0]}")
                key = row[0][len(prefix):]
                data[key] = (households, owner_no_car + renter_no_car)
    return data


def demographics(cache, year, counties, acs_override, states):
    acs = cache.get(acs_override or ACS_URL.format(year=year), ".dat")
    weights = estimates(acs, counties, states)
    return weights, f"{year} ACS B25044 sha256:{checksum(acs)}"


def census_origins(cache, year, counties, acs_override=None, tiger_overrides=None, states=(), household_data=None):
    counties = {county: name for county, name in counties.items()}
    tiger_overrides = tiger_overrides or {}
    weights, household_source = household_data or demographics(cache, year, counties, acs_override, states)
    provenance = {"households": household_source}
    origins = []
    for state in sorted({county[:2] for county in counties} | set(states)):
        tiger = cache.get(tiger_overrides.get(state) or TIGER_URL.format(year=year, state=state), ".zip")
        provenance[f"tiger-{state}"] = f"{year} TIGER/Line block groups sha256:{checksum(tiger)}"
        with ZipFile(tiger) as archive:
            files = {suffix: next(name for name in archive.namelist() if name.lower().endswith(suffix))
                     for suffix in (".shp", ".shx", ".dbf")}
            with shapefile.Reader(**{key[1:]: io.BytesIO(archive.read(name)) for key, name in files.items()}) as reader:
                for pair in reader.iterShapeRecords():
                    row = pair.record
                    key = row["GEOID"]
                    if key[:5] not in counties and key[:2] not in states:
                        continue
                    if key not in weights:
                        raise ValueError(f"ACS and TIGER are missing a matching block group for {key}")
                    point = (float(row["INTPTLON"]), float(row["INTPTLAT"]))
                    geometry = shape(pair.shape.__geo_interface__).simplify(0.00012, preserve_topology=True)
                    polygons = (geometry,) if geometry.geom_type == "Polygon" else geometry.geoms
                    rings = [list(ring.coords) for polygon in polygons
                             for ring in (polygon.exterior, *polygon.interiors)]
                    count, no_car = weights[key]
                    origins.append(Origin(id=key, area=counties.get(key[:5], key[:5]), point=point, rings=rings,
                                          households=count, without_vehicle=no_car))
    if not origins or {origin.id for origin in origins} != weights.keys():
        raise ValueError("ACS and TIGER do not have the same block groups for the requested counties")
    return sorted(origins, key=lambda origin: origin.id), provenance


def state_demographics(cache, year, states, acs_override):
    estimates_by_id, source = demographics(cache, year, {}, acs_override, states)
    by_state = defaultdict(dict)
    for key, counts in estimates_by_id.items():
        by_state[key[:2]][key] = counts
    return {state: (by_state[state], source) for state in states}


def label_areas(path, origins, name_field):
    data = json.loads(path.read_bytes())
    if data.get("type") != "FeatureCollection":
        raise ValueError("Area shapes must be a GeoJSON FeatureCollection")
    geometries, names = [], []
    for feature in data["features"]:
        geometry = shape(feature["geometry"])
        name = feature["properties"].get(name_field)
        if (geometry.is_empty or not geometry.is_valid or geometry.geom_type not in {"Polygon", "MultiPolygon"}
                or not isinstance(name, str) or not 1 <= len(name) <= 160):
            raise ValueError("Each area needs a valid polygon and name")
        west, south, east, north = geometry.bounds
        if not (-180 <= west <= east <= 180 and -90 <= south <= north <= 90):
            raise ValueError("Area geometries must use WGS84 coordinates")
        geometries.append(geometry)
        names.append(name)
    if not geometries:
        raise ValueError("The area file contains no polygons")
    tree = STRtree(geometries)
    labeled = []
    for origin in origins:
        hits = tree.query(Point(*origin.point), predicate="intersects")
        if hits.size:
            best = min(hits, key=lambda index: (geometries[index].area, names[index]))
            origin = origin.model_copy(update={"area": names[best]})
        labeled.append(origin)
    return labeled
