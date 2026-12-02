import json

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
