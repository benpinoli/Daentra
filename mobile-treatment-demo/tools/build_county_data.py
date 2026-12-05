"""Build the county planner's 2020 Census data from public Census downloads."""

import argparse
import csv
import io
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import sleep
from urllib.parse import urlencode
from urllib.request import urlopen
from zipfile import ZipFile

import shapefile
from shapely.geometry import shape

CODES = 'https://www2.census.gov/geo/docs/reference/codes2020'
BOUNDARIES = 'https://www2.census.gov/geo/tiger/GENZ2020/shp/cb_2020_us_county_500k.zip'
TIGERWEB = 'https://tigerweb.geo.census.gov/arcgis/rest/services'
BLOCK_GROUPS = ('Census2020/Tracts_Blocks/MapServer/1/query', 'TIGERweb/tigerWMS_Census2020/MapServer/8/query')


def download(url):
    for attempt in range(3):
        try:
            with urlopen(url, timeout=65) as response:
                return response.read()
        except OSError:
            if attempt == 2:
                raise
            sleep(1 + attempt)


def code_rows(name):
    return list(csv.DictReader(io.StringIO(download(f'{CODES}/{name}').decode('utf-8-sig')), delimiter='|'))


def boundaries():
    with ZipFile(io.BytesIO(download(BOUNDARIES))) as archive:
        files = {suffix: io.BytesIO(archive.read(f'cb_2020_us_county_500k.{suffix}')) for suffix in ('shp', 'dbf')}
    with shapefile.Reader(**files) as reader:
        for record in reader.iterShapeRecords(fields=['GEOID']):
            geometry = shape(record.shape.__geo_interface__).simplify(.004, preserve_topology=True)
            polygons = geometry.geoms if geometry.geom_type == 'MultiPolygon' else [geometry]
            yield record.record['GEOID'], [
                [[round(lon, 4), round(lat, 4)] for lon, lat in ring.coords]
                for polygon in polygons for ring in [polygon.exterior, *polygon.interiors]
            ]


def block_groups(state):
    query = urlencode({'where': f"STATE='{state}'", 'returnGeometry': 'false',
                       'outFields': 'GEOID,INTPTLAT,INTPTLON,POP100', 'f': 'json'})
    for endpoint in BLOCK_GROUPS * 3:
        try:
            result = json.loads(download(f'{TIGERWEB}/{endpoint}?{query}'))
        except (OSError, ValueError):
            continue
        if result.get('features') and not result.get('exceededTransferLimit'):
            break
        sleep(1)
    else:
        raise ValueError(f'Incomplete TIGERweb block groups for state {state}')
    rows = sorted((row['attributes'] for row in result['features']), key=lambda row: row['GEOID'])
    return [(row['GEOID'][:5], [round(float(row['INTPTLON']), 5), round(float(row['INTPTLAT']), 5), int(row['POP100'])])
            for row in rows]


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    states = {row['STATEFP']: row['STATE_NAME'] for row in code_rows('national_state2020.txt')
              if int(row['STATEFP']) <= 56}
    county_rows = code_rows('national_county2020.txt')
    with ThreadPoolExecutor(max_workers=8) as pool:
        outline_job = pool.submit(lambda: dict(boundaries()))
        jobs = {state: pool.submit(block_groups, state) for state in states}
        outlines = outline_job.result()
        index = []
        files = {}
        for state, name in sorted(states.items(), key=lambda entry: entry[1]):
            counties = [[state + row['COUNTYFP'], row['COUNTYNAME']] for row in county_rows if row['STATEFP'] == state]
            counties.sort(key=lambda entry: entry[1])
            grouped = {code: {'points': [], 'rings': outlines.get(code, [])} for code, _ in counties}
            for code, point in jobs[state].result():
                grouped[code]['points'].append(point)
            if any(not county['points'] for county in grouped.values()):
                raise ValueError(f'Missing block groups for a county in {name}')
            index.append([state, name, counties])
            files[state] = grouped
            print(f'{name}: {len(counties)} county equivalents', flush=True)
    args.output.mkdir(parents=True, exist_ok=True)
    write_json(args.output / 'index.json', index)
    for state, grouped in files.items():
        write_json(args.output / f'{state}.json', grouped)


if __name__ == '__main__':
    main()
