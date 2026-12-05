import json
from datetime import timedelta

from sqlalchemy import text

US_STATES = (
    "01", "02", "04", "05", "06", "08", "09", "10", "11", "12", "13", "15", "16", "17", "18", "19",
    "20", "21", "22", "23", "24", "25", "26", "27", "28", "29", "30", "31", "32", "33", "34", "35",
    "36", "37", "38", "39", "40", "41", "42", "44", "45", "46", "47", "48", "49", "50", "51", "53",
    "54", "55", "56",
)


class Catalog:
    def __init__(self, database):
        if database.sqlite:
            raise ValueError("The shared Census catalog requires PostgreSQL with PostGIS")
        self.engine = database.engine

    def initialize(self):
        with self.engine.begin() as conn:
            conn.exec_driver_sql("SELECT pg_advisory_xact_lock(61243318)")
            conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS postgis")
            conn.exec_driver_sql("""
                CREATE TABLE IF NOT EXISTS census_block_groups (
                    vintage integer NOT NULL,
                    geoid varchar(12) NOT NULL,
                    county varchar(5) NOT NULL,
                    point geometry(Point, 4326) NOT NULL,
                    households integer NOT NULL,
                    without_vehicle integer NOT NULL,
                    rings jsonb NOT NULL,
                    PRIMARY KEY (vintage, geoid)
                )
            """)
            conn.exec_driver_sql("""
                CREATE INDEX IF NOT EXISTS census_bg_county ON census_block_groups (vintage, county)
            """)
            conn.exec_driver_sql("""
                CREATE INDEX IF NOT EXISTS census_bg_point ON census_block_groups USING gist (point)
            """)
            conn.exec_driver_sql("""
                CREATE TABLE IF NOT EXISTS census_county_sources (
                    vintage integer NOT NULL,
                    county varchar(5) NOT NULL,
                    households_source varchar(160) NOT NULL,
                    tiger_source varchar(160) NOT NULL,
                    PRIMARY KEY (vintage, county)
                )
            """)
            conn.exec_driver_sql("""
                CREATE TABLE IF NOT EXISTS county_boundaries (
                    vintage integer NOT NULL,
                    geoid varchar(5) NOT NULL,
                    state varchar(2) NOT NULL,
                    name text NOT NULL,
                    boundary geometry(MultiPolygon, 4326) NOT NULL,
                    source_digest varchar(64) NOT NULL,
                    PRIMARY KEY (vintage, geoid)
                )
            """)
            conn.exec_driver_sql("""
                CREATE INDEX IF NOT EXISTS county_boundaries_state ON county_boundaries (vintage, state, name)
            """)
            conn.exec_driver_sql("""
                CREATE INDEX IF NOT EXISTS county_boundaries_geometry ON county_boundaries USING gist (boundary)
            """)
            conn.exec_driver_sql("""
                CREATE TABLE IF NOT EXISTS routing_releases (
                    region_id varchar(80) NOT NULL,
                    coverage_digest varchar(64) NOT NULL,
                    vintage integer NOT NULL,
                    week date NOT NULL,
                    service_dates date[] NOT NULL,
                    timezone text NOT NULL,
                    mode varchar(16) NOT NULL,
                    travel_minutes integer NOT NULL,
                    sites integer NOT NULL,
                    origins integer NOT NULL,
                    known_origins integer NOT NULL,
                    sources jsonb NOT NULL,
                    registered timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (region_id, coverage_digest)
                )
            """)
            conn.exec_driver_sql("""
                CREATE TABLE IF NOT EXISTS routing_release_counties (
                    region_id varchar(80) NOT NULL,
                    coverage_digest varchar(64) NOT NULL,
                    county varchar(5) NOT NULL,
                    boundary_digest varchar(64) NOT NULL,
                    PRIMARY KEY (region_id, coverage_digest, county),
                    FOREIGN KEY (region_id, coverage_digest) REFERENCES routing_releases
                )
            """)
            conn.exec_driver_sql("""
                CREATE INDEX IF NOT EXISTS routing_release_counties_county ON routing_release_counties (county)
            """)

    def replace_counties(self, vintage, boundaries, digest):
        states = sorted({row["geoid"][:2] for row in boundaries})
        if not states:
            raise ValueError("The boundary release contains no counties")
        rows = [{**row, "vintage": vintage, "state": row["geoid"][:2], "digest": digest} for row in boundaries]
        with self.engine.begin() as conn:
            conn.exec_driver_sql("SELECT pg_advisory_xact_lock(61243320)")
            conn.execute(text("""
                DELETE FROM county_boundaries WHERE vintage=:vintage AND state=ANY(:states)
            """), {"vintage": vintage, "states": states})
            conn.execute(text("""
                INSERT INTO county_boundaries (vintage, geoid, state, name, boundary, source_digest)
                VALUES (:vintage, :geoid, :state, :name, ST_GeomFromText(:geometry, 4326), :digest)
            """), rows)
        return len(rows)

    def register_routing(self, region_id, region, digest, inventory):
        coverage = inventory.coverage
        days = sorted(region.week + timedelta(days=day) for day in region.weekdays)
        expected_origins = set(region.counties)
        if (coverage.week != region.week or coverage.dates != days or coverage.timezone != region.timezone
                or coverage.grid != region.grid or coverage.travel_minutes != region.travel_minutes
                or coverage.sites != region.sites or {row.id[:5] for row in coverage.origins} != expected_origins
                or coverage.mode != ("walk_transit" if region.gtfs else "walk")):
            raise ValueError("Coverage does not match the region's dates, clinic locations, county set, or routing settings")
        if len(inventory.profiles) != len(days) * len(coverage.sites) or not inventory.known:
            raise ValueError("Routing readiness requires every clinic-day profile and at least one routed origin")
        source_keys = {"households", "streets", *(f"tiger-{county[:2]}" for county in region.counties),
                       *(f"gtfs-{index}" for index in range(1, len(region.gtfs) + 1))}
        for key in sorted(source_keys):
            record = coverage.sources.get(key, "")
            _, separator, source = record.rpartition("sha256:")
            if not separator or len(source) != 64 or any(char not in "0123456789abcdef" for char in source):
                raise ValueError(f"Routing release needs a pinned source checksum for {key}")
            if (key == "households" or key.startswith("tiger-")) and not record.startswith(f"{region.census_year} "):
                raise ValueError(f"Routing release needs the matching Census vintage for {key}")
        release = {"region_id": region_id, "digest": digest, "vintage": region.census_year,
                   "week": coverage.week, "dates": days, "timezone": coverage.timezone, "mode": coverage.mode,
                   "travel_minutes": coverage.travel_minutes, "sites": len(coverage.sites),
                   "origins": len(coverage.origins), "known": inventory.known.bit_count(),
                   "sources": json.dumps(coverage.sources), "counties": sorted(expected_origins)}
        with self.engine.begin() as conn:
            conn.exec_driver_sql("SELECT pg_advisory_xact_lock(61243320)")
            boundaries = conn.execute(text("""
                SELECT geoid, source_digest FROM county_boundaries
                WHERE vintage=:vintage AND geoid=ANY(:counties)
            """), release).mappings().all()
            if {row["geoid"] for row in boundaries} != expected_origins:
                raise ValueError("Import county boundaries for this Census vintage before registering routed coverage")
            conn.execute(text("""
                INSERT INTO routing_releases (region_id, coverage_digest, vintage, week, service_dates, timezone,
                                              mode, travel_minutes, sites, origins, known_origins, sources)
                VALUES (:region_id, :digest, :vintage, :week, :dates, :timezone, :mode,
                        :travel_minutes, :sites, :origins, :known, CAST(:sources AS jsonb))
                ON CONFLICT DO NOTHING
            """), release)
            conn.execute(text("""
                INSERT INTO routing_release_counties (region_id, coverage_digest, county, boundary_digest)
                VALUES (:region_id, :digest, :county, :boundary_digest)
                ON CONFLICT (region_id, coverage_digest, county)
                DO UPDATE SET boundary_digest=EXCLUDED.boundary_digest
            """), [{"region_id": region_id, "digest": digest, "county": row["geoid"],
                    "boundary_digest": row["source_digest"]} for row in boundaries])
        return {"region": region_id, "coverage": digest, "vintage": region.census_year,
                "counties": sorted(expected_origins), "mode": coverage.mode, "dates": days,
                "known_origins": inventory.known.bit_count(), "origins": len(coverage.origins)}

    def counties(self, vintage, state=None, service_date=None):
        return self._counties(vintage, state=state, service_date=service_date)

    def county(self, vintage, geoid, service_date=None):
        return next(iter(self._counties(vintage, geoid=geoid, service_date=service_date)), None)

    def _counties(self, vintage, state=None, geoid=None, service_date=None):
        params = {"vintage": vintage, "state": state, "geoid": geoid, "day": service_date}
        with self.engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            rows = conn.execute(text("""
                SELECT c.geoid, c.state, c.name, c.vintage, c.source_digest,
                       EXISTS (SELECT 1 FROM census_county_sources s WHERE s.vintage=c.vintage AND s.county=c.geoid)
                           AS has_household_estimates,
                       CASE WHEN CAST(:geoid AS text) IS NOT NULL THEN ST_AsGeoJSON(c.boundary)::jsonb END AS geometry
                FROM county_boundaries c
                WHERE c.vintage=:vintage AND (CAST(:state AS text) IS NULL OR c.state=:state)
                  AND (CAST(:geoid AS text) IS NULL OR c.geoid=:geoid)
                ORDER BY c.state, c.name, c.geoid
            """), params).mappings().all()
            result = {row["geoid"]: dict(row) | {"routing": []} for row in rows}
            if service_date is not None and result:
                releases = conn.execute(text("""
                    SELECT DISTINCT ON (rc.county, r.mode, r.region_id, r.travel_minutes)
                           rc.county, r.region_id, r.coverage_digest, r.week, r.service_dates, r.timezone,
                           r.mode, r.travel_minutes, r.sites, r.origins, r.known_origins
                    FROM routing_release_counties rc JOIN routing_releases r USING (region_id, coverage_digest)
                    JOIN county_boundaries c ON c.vintage=r.vintage AND c.geoid=rc.county
                    WHERE r.vintage=:vintage AND rc.county=ANY(:counties) AND :day=ANY(r.service_dates)
                      AND c.source_digest=rc.boundary_digest
                    ORDER BY rc.county, r.mode, r.region_id, r.travel_minutes, r.registered DESC, r.coverage_digest DESC
                """), params | {"counties": list(result)}).mappings()
                for row in releases:
                    result[row["county"]]["routing"].append({key: value for key, value in row.items() if key != "county"})
        return list(result.values())

    def replace(self, vintage, origins, sources):
        counties = sorted({origin.id[:5] for origin in origins})
        if not counties:
            raise ValueError("The Census import has no origins")
        with self.engine.begin() as conn:
            conn.exec_driver_sql("SELECT pg_advisory_xact_lock(61243319)")
            conn.execute(text("""
                DELETE FROM census_block_groups WHERE vintage=:vintage AND county=ANY(:counties)
            """), {"vintage": vintage, "counties": counties})
            conn.execute(text("""
                INSERT INTO census_block_groups VALUES (
                    :vintage, :geoid, :county, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326),
                    :households, :without_vehicle, CAST(:rings AS jsonb)
                )
            """), [{"vintage": vintage, "geoid": origin.id, "county": origin.id[:5],
                    "lon": origin.point[0], "lat": origin.point[1], "households": origin.households,
                    "without_vehicle": origin.without_vehicle, "rings": json.dumps(origin.rings)} for origin in origins])
            conn.execute(text("""
                INSERT INTO census_county_sources VALUES (:vintage, :county, :households_source, :tiger_source)
                ON CONFLICT (vintage, county)
                DO UPDATE SET households_source=EXCLUDED.households_source, tiger_source=EXCLUDED.tiger_source
            """), [{"vintage": vintage, "county": county, "households_source": sources["households"],
                    "tiger_source": sources[f"tiger-{county[:2]}"]} for county in counties])
        return len(counties)

    def origins(self, vintage, counties):
        from .contracts import Origin

        params = {"vintage": vintage, "counties": list(counties)}
        with self.engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            versions = conn.execute(text("""
                SELECT county, households_source, tiger_source FROM census_county_sources
                WHERE vintage=:vintage AND county=ANY(:counties)
            """), params).mappings().all()
            if {entry["county"] for entry in versions} != counties.keys():
                raise ValueError("One or more requested counties are missing from the Census catalog")
            people = {entry["households_source"] for entry in versions}
            if len(people) != 1:
                raise ValueError("County household vintages differ. Refresh them together before routing.")
            sources = {"households": next(iter(people))}
            for entry in versions:
                key = f"tiger-{entry['county'][:2]}"
                if key in sources and sources[key] != entry["tiger_source"]:
                    raise ValueError("County geometry vintages differ in the same state. Refresh the state together.")
                sources[key] = entry["tiger_source"]
            rows = conn.execute(text("""
                SELECT geoid, county, ST_X(point) AS lon, ST_Y(point) AS lat, households, without_vehicle, rings
                FROM census_block_groups WHERE vintage=:vintage AND county=ANY(:counties) ORDER BY geoid
            """), params).mappings().all()
        return [Origin(id=row["geoid"], area=counties[row["county"]], households=row["households"],
                       without_vehicle=row["without_vehicle"], point=(row["lon"], row["lat"]), rings=row["rings"])
                for row in rows], sources
