from datetime import date, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator

Key = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]
Label = Annotated[str, Field(min_length=1, max_length=160)]
Minutes = Annotated[int, Field(strict=True, ge=0, le=1440)]
Weight = Annotated[int, Field(strict=True, ge=0, le=10_000_000)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Weighting = Literal["households", "without_vehicle"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Window(Record):
    start: Minutes
    end: Minutes

    @model_validator(mode="after")
    def positive_duration(self):
        if self.end <= self.start:
            raise ValueError("Shift windows must end after opening on the same service day")
        return self


class Shift(Window):
    date: date
    site: Key

    @property
    def key(self):
        return self.date, self.site, self.start, self.end


class Site(Record):
    id: Key
    name: Label
    lat: Annotated[float, Field(ge=-90, le=90)]
    lon: Annotated[float, Field(ge=-180, le=180)]


class Origin(Record):
    id: Key
    area: Label
    households: Weight
    without_vehicle: Weight | None = None
    point: tuple[float, float] | None = None
    rings: list[list[tuple[float, float]]] | None = None

    @model_validator(mode="after")
    def valid_weights_and_geometry(self):
        if self.without_vehicle is not None and self.without_vehicle > self.households:
            raise ValueError("Households without a vehicle cannot exceed all households")
        points = (point for ring in self.rings or [] for point in ring)
        if self.point is not None and not in_coordinates(self.point):
            raise ValueError("Origin point must be [longitude, latitude]")
        if any(not in_coordinates(point) for point in points):
            raise ValueError("Origin geometry must use WGS84 coordinates")
        if any(len(ring) < 4 or ring[0] != ring[-1] for ring in self.rings or []):
            raise ValueError("All origin rings must be closed")
        return self


def in_coordinates(point):
    lon, lat = point
    return -180 <= lon <= 180 and -90 <= lat <= 90


class Grid(Record):
    start: Minutes = 0
    end: Minutes = 1440
    step: Annotated[int, Field(ge=5, le=60)] = 15
    first_check_in_offset: Annotated[int, Field(ge=0, le=120)] = 45
    last_check_in_buffer: Annotated[int, Field(ge=0, le=120)] = 15

    @model_validator(mode="after")
    def aligned(self):
        if (self.end <= self.start or (self.end - self.start) % self.step
                or self.first_check_in_offset % self.step or self.last_check_in_buffer % self.step):
            raise ValueError("Time grid and check-in offsets must align")
        return self

    @property
    def bins(self):
        return (self.end - self.start) // self.step + 1


class Profile(Record):
    date: date
    site: Key
    masks: str


class Coverage(Record):
    name: Label
    week: date
    timezone: str
    mode: Literal["walk_transit", "walk"]
    travel_minutes: Annotated[int, Field(ge=5, le=90)] = 30
    grid: Grid = Field(default_factory=Grid)
    dates: list[date] = Field(min_length=1, max_length=7)
    sites: list[Site] = Field(min_length=1, max_length=100)
    origins: list[Origin] = Field(min_length=1, max_length=30_000)
    profiles: list[Profile] = Field(max_length=700)
    known_origins: str | None = None
    sources: dict[str, Label] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def inventory(self):
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Use an IANA time zone") from exc
        if self.week.weekday() or sorted(set(self.dates)) != self.dates:
            raise ValueError("Set week to Monday and supply unique dates in order")
        if any(not 0 <= (day - self.week).days < 7 for day in self.dates):
            raise ValueError("Service dates must fall in the selected week")
        site_ids = {site.id for site in self.sites}
        if len(site_ids) != len(self.sites) or len({origin.id for origin in self.origins}) != len(self.origins):
            raise ValueError("Sites and origins must each have unique IDs")
        keys = {(profile.date, profile.site) for profile in self.profiles}
        if len(keys) != len(self.profiles) or any(day not in self.dates or site not in site_ids for day, site in keys):
            raise ValueError("Every routing profile must have a unique inventory date and site")
        return self


class Program(Record):
    name: Label
    treatment: Label
    coverage: Digest
    baseline_label: Label = "Published"
    candidate_hours: list[Shift] = Field(min_length=1, max_length=700)
    fixed: list[Shift] = Field(default_factory=list, max_length=700)
    published: list[Shift] = Field(default_factory=list, max_length=700)

    @model_validator(mode="after")
    def unique_shifts(self):
        for shifts in (self.candidate_hours, self.fixed, self.published):
            if len({shift.key for shift in shifts}) != len(shifts):
                raise ValueError("Duplicate shifts are ambiguous")
        return self


class DayLimit(Record):
    date: date
    vans: Annotated[int, Field(ge=0, le=100)]


class AccessFloor(Record):
    area: Label
    minimum_days: Annotated[int, Field(ge=1, le=7)] = 1
    minimum_households: Annotated[int, Field(ge=1, le=300_000_000_000)]


class Scenario(Record):
    vans: Annotated[int, Field(ge=1, le=100)]
    budget_minutes: Annotated[int, Field(ge=1, le=1_008_000)]
    exact_budget: bool = True
    shifts: Annotated[int, Field(ge=1, le=700)] | None = None
    windows: list[Window] = Field(default_factory=list, max_length=32)
    options: list[Shift] = Field(default_factory=list, max_length=1200)
    locked: list[Shift] = Field(default_factory=list, max_length=700)
    required_sites: list[Key] = Field(default_factory=list, max_length=100)
    daily_limits: list[DayLimit] = Field(default_factory=list, max_length=7)
    access_floors: list[AccessFloor] = Field(default_factory=list, max_length=32)
    weighting: Weighting = "households"
    coverage: Digest | None = None
    program_revision: Annotated[int, Field(ge=1)] | None = None

    @model_validator(mode="after")
    def distinct_dates_and_options(self):
        if self.windows and self.options:
            raise ValueError("Supply shift windows or explicit shift options")
        if len({entry.date for entry in self.daily_limits}) != len(self.daily_limits):
            raise ValueError("Daily availability may only be set once per date")
        return self


def week_dates(monday, days=7):
    return [monday + timedelta(days=offset) for offset in range(days)]
