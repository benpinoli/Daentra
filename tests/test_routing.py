from datetime import date
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("osmium")

from daentra.streets import WalkNetwork
from daentra.transit import (
    Feed,
    Timetables,
    latest_board_times,
    transfers_for,
    wall_seconds,
)


def sample_gtfs(path):
    tables = {
        "agency": "agency_timezone\nAmerica/Denver\n",
        "calendar": (
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
            "monday,1,0,0,0,0,0,0,20261201,20261231\n"
            "sunday,0,0,0,0,0,0,1,20261201,20261231\n"
        ),
        "calendar_dates": "service_id,date,exception_type\nmonday,20261207,2\nholiday,20261207,1\n",
        "stops": "stop_id,stop_lon,stop_lat\na,-111.891,40.76\nb,-111.895,40.76\n",
        "trips": "trip_id,service_id\nlate,sunday\nregular,monday\nreplacement,holiday\n",
        "stop_times": (
            "trip_id,stop_id,stop_sequence,arrival_time,departure_time\n"
            "late,a,1,25:00:00,25:00:00\nlate,b,2,25:10:00,25:10:00\n"
            "regular,a,1,09:00:00,09:00:00\nregular,b,2,09:10:00,09:10:00\n"
            "replacement,a,1,10:00:00,10:00:00\nreplacement,b,2,10:15:00,10:15:00\n"
        ),
    }
    with ZipFile(path, "w") as z:
        for name, text in tables.items():
            z.writestr(name + ".txt", text)


def test_gtfs_exception_and_service_after_midnight(tmp_path):
    path = tmp_path / "calendar.zip"
    sample_gtfs(path)
    tz = ZoneInfo("America/Denver")
    feed = Feed(path, tz.key)
    table = Timetables([feed], tz)
    day = date(2026, 12, 7)
    assert feed.active(day) == ("holiday",)
    _, timetable = table.day(day, 0, 36000 + 1200)
    transfer = transfers_for(table, [[(0, 5)], [(1, 5)]])
    assert latest_board_times(timetable, 4200, 1800, [(1, 0)], transfer) == {0: 3480}
    assert latest_board_times(timetable, 9 * 3600 + 900, 1800, [(1, 0)], transfer) == {}
    assert latest_board_times(timetable, 10 * 3600 + 900, 1800, [(1, 0)], transfer) == {0: 35880}
    with pytest.raises(ValueError, match="outside"):
        table.day(date(2027, 1, 1), 0, 0)
    with pytest.raises(ValueError, match="nonexistent"):
        wall_seconds(date(2026, 3, 8), 135, tz)


def test_directed_walk_graph_and_route_cache(tmp_path):
    source = tmp_path / "streets.osm"
    source.write_text(
        '<osm version="0.6"><node id="1" lat="40.0" lon="-111.0"/>'
        '<node id="2" lat="40.0" lon="-110.999"/><node id="3" lat="40.0" lon="-110.998"/>'
        '<way id="10"><nd ref="1"/><nd ref="2"/><tag k="highway" v="footway"/>'
        '<tag k="oneway:foot" v="yes"/></way>'
        '<way id="11"><nd ref="2"/><nd ref="3"/><tag k="highway" v="service"/>'
        '<tag k="access" v="private"/></way></osm>',
        encoding="utf-8",
    )
    points = [(-111.0, 40), (-110.999, 40), (-110.98, 40)]
    for _ in range(2):
        network = WalkNetwork(source, points, 1000, tmp_path / "graph", "fixed-content")
        snaps = network.snap(points)
        assert snaps[2] is None
        assert [index for index, _ in network.links(snaps[:1], snaps[1:2], 180)[0]] == [0]
        assert network.links(snaps[1:2], snaps[:1], 180) == [[]]
