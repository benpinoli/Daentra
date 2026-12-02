"""Export public Denver data and scheduled-transit access for the planner demo."""

import argparse
from base64 import b64encode
from datetime import date
import io
import json
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

import numpy as np
import shapefile
from scipy.spatial import cKDTree

from compare_schedules import (ACCESS_RADIUS, SITES, TRANSFER_RADIUS, Timetable,
                               acs_estimates, get_inputs, latest_trip_starts,
                               origins, walking_links, xy)


NEIGHBORHOODS = ('https://services1.arcgis.com/zdB7qR0BtYrg0Xpl/arcgis/rest/services/'
                 'Neighborhoods/FeatureServer/0/query?where=1%3D1&outFields=NBHD_NAME&outSR=4326&f=geojson')
ROADS = 'https://www2.census.gov/geo/tiger/TIGER2024/ROADS/tl_2024_08031_roads.zip'
START = 330
END = 1230
STEP = 15


def cached_download(path, url):
    if not path.exists():
        with urlopen(url, timeout=60) as response:
            path.write_bytes(response.read())
    return path


def map_points(lonlat):
    points = np.asarray(lonlat)[:, ::-1]
    return np.rint(xy(points)[:, ::-1] / [10, -10]).astype(int)


def flatten(points):
    kept = np.r_[True, (points[1:] != points[:-1]).any(1)]
    return points[kept].ravel().tolist()


def contains(point, ring):
    x, y = point
    xs, ys = ring.T
    next_x, next_y = np.roll(xs, 1), np.roll(ys, 1)
    crosses = (ys > y) != (next_y > y)
    return np.count_nonzero(x < (next_x[crosses] - xs[crosses]) * (y - ys[crosses]) /
                            (next_y[crosses] - ys[crosses]) + xs[crosses]) % 2 == 1


def neighborhood_shapes(folder):
    features = json.loads(cached_download(folder / 'neighborhoods.geojson', NEIGHBORHOODS).read_bytes())['features']
    neighborhoods = []
    for feature in features:
        geometry = feature['geometry']
        polygons = geometry['coordinates']
        if geometry['type'] == 'Polygon':
            polygons = [polygons]
        polygons = [[map_points(ring) for ring in polygon] for polygon in polygons]
        neighborhoods.append((feature['properties']['NBHD_NAME'], polygons))
    return neighborhoods


def map_data(folder, ids, points):
    neighborhoods = neighborhood_shapes(folder)
    names = []
    for point in np.rint(points[:, ::-1] / [10, -10]).astype(int):
        name = next((name for name, polygons in neighborhoods
                     if any(contains(point, polygon[0]) and not any(contains(point, hole) for hole in polygon[1:])
                            for polygon in polygons)), 'Denver County')
        names.append(name)

    with ZipFile(folder / 'colorado_bg.zip') as archive:
        stem = 'tl_2024_08_bg'
        with shapefile.Reader(shp=io.BytesIO(archive.read(stem + '.shp')),
                              shx=io.BytesIO(archive.read(stem + '.shx')),
                              dbf=io.BytesIO(archive.read(stem + '.dbf'))) as reader:
            shapes = {row.record['GEOID']: row.shape for row in reader.iterShapeRecords()
                      if row.record['COUNTYFP'] == '031'}

    def paths(shape):
        for start, end in zip(shape.parts, [*shape.parts[1:], len(shape.points)]):
            yield flatten(map_points(shape.points[start:end]))

    groups = [[ring for ring in paths(shapes[geoid]) if len(ring) >= 8] for geoid in ids]
    with ZipFile(cached_download(folder / 'roads.zip', ROADS)) as archive:
        stem = 'tl_2024_08031_roads'
        with shapefile.Reader(shp=io.BytesIO(archive.read(stem + '.shp')),
                              shx=io.BytesIO(archive.read(stem + '.shx')),
                              dbf=io.BytesIO(archive.read(stem + '.dbf'))) as reader:
            highways = [line for row in reader.iterShapeRecords() if row.record['MTFCC'] == 'S1100'
                        for line in paths(row.shape) if len(line) >= 4]
    boundaries = [flatten(polygon[0]) for _, polygons in neighborhoods for polygon in polygons]
    return names, groups, highways, boundaries


def reachability(timetable, points):
    detour = 1.25
    seconds_per_meter = detour / (4800 / 3600)
    tree = cKDTree(timetable.points)
    walking = walking_links(tree, points, timetable.points, ACCESS_RADIUS / detour, seconds_per_meter)
    transfers = walking_links(tree, timetable.points, timetable.points,
                              TRANSFER_RADIUS / detour, seconds_per_meter)
    sites = xy(list(SITES.values()))
    egress_lists = walking_links(tree, sites, timetable.points, ACCESS_RADIUS / detour, seconds_per_meter)
    profiles = {}
    for service in dict.fromkeys(timetable.services):
        print('Routing ' + ', '.join(sorted(service)), flush=True)
        legs, departures = timetable.connections[service]
        packed_sites = []
        for point, egress in zip(sites, egress_lists):
            by_time = []
            direct_walk = np.ceil(np.linalg.norm(points - point, axis=1) * seconds_per_meter) <= 1800
            for minute in range(START, END + 1, STEP):
                deadline = minute * 60
                latest = latest_trip_starts(legs, departures, deadline, egress, transfers,
                                            len(timetable.points), timetable.trip_count)
                # Compare to the sample's arrival deadline, including time spent waiting.
                transit = np.fromiter((any(latest[stop] - walk >= deadline - 1800 for stop, walk in links)
                                       for links in walking), dtype=bool, count=len(points))
                by_time.append(np.packbits(direct_walk | transit, bitorder='little'))
            packed_sites.append(b64encode(np.array(by_time).tobytes()).decode('ascii'))
        profiles[service] = packed_sites
    return list(profiles.values()), [list(profiles).index(day) for day in timetable.services]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    get_inputs(args.inputs)
    ids, points, weights = origins(args.inputs)
    all_households = acs_estimates(args.inputs / 'b25044.dat', 'B25044_E001')
    names, polygons, highways, boundaries = map_data(args.inputs, ids, points)
    if not all(polygons) or names.count('Denver County') > 10:
        raise ValueError('Unexpected gap in Denver map coverage')
    timetable = Timetable(args.inputs / 'rtd.zip', date(2026, 12, 7))
    profiles, days = reachability(timetable, points)
    args.output.write_text(json.dumps({
        'week': '2026-12-07', 'feed': timetable.feed['feed_version'],
        'time': [START, END, STEP], 'profiles': profiles, 'serviceDays': days,
        'sites': [[name, *point] for name, point in zip(SITES, map_points(np.array(list(SITES.values()))[:, ::-1]).tolist())],
        'groups': [[geoid, name, int(no_car), all_households[geoid], rings]
                   for geoid, name, (no_car, _), rings in zip(ids, names, weights, polygons)],
        'highways': highways, 'boundaries': boundaries,
    }, separators=(',', ':'), ensure_ascii=False), encoding='utf-8')
    print(f'Exported {len(ids)} block groups and {len(profiles)} service profiles', flush=True)


if __name__ == '__main__':
    main()
