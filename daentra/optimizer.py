from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ortools.sat.python import cp_model

from .contracts import Shift
from .coverage import bit_indices

SOLVER_VERSION = "cp-sat-household-days-v1"


def shift_minutes(shift, timezone):
    midnight = datetime.combine(shift.date, time())
    times = []
    for minutes in (shift.start, shift.end):
        naive = midnight + timedelta(minutes=minutes)
        start = naive.replace(tzinfo=timezone)
        later = start.replace(fold=1)
        if start.utcoffset() != later.utcoffset():
            raise ValueError(f"Ambiguous or nonexistent local shift time: {naive}")
        times.append(start.astimezone(UTC))
    return int((times[1] - times[0]).total_seconds() // 60)


def validate_program(inv, program):
    timezone = ZoneInfo(inv.coverage.timezone)
    fixed_keys = {(shift.date, shift.site) for shift in program.fixed}
    if any((shift.date, shift.site) in fixed_keys for shift in [*program.candidate_hours, *program.published]):
        raise ValueError("A site cannot be both fixed and mobile on the same day")
    for shift in [*program.candidate_hours, *program.fixed, *program.published]:
        inv.mask(shift)
        if shift_minutes(shift, timezone) <= 0:
            raise ValueError("Shift must have a positive elapsed duration")


@dataclass
class Prepared:
    options: list
    masks: list[int]
    lengths: list[int]
    by_date: dict
    by_site: dict
    fixed: dict
    published: frozenset
    locked: frozenset
    daily_limits: dict
    weights: list[int]


def prepare(inv, program, scenario):
    validate_program(inv, program)
    weights = inv.weights(scenario.weighting)
    hours = defaultdict(list)
    for shift in program.candidate_hours:
        hours[shift.date, shift.site].append(shift)

    if scenario.options:
        possible = scenario.options
    elif scenario.windows:
        possible = [Shift(date=slot.date, site=slot.site, **window.model_dump())
                    for slot in program.candidate_hours for window in scenario.windows
                    if slot.start <= window.start < window.end <= slot.end]
    else:
        possible = program.candidate_hours

    distinct = {shift.key: shift for shift in possible}
    if not distinct or len(distinct) > 1200:
        raise ValueError("Supply between 1 and 1,200 eligible shift choices")
    options = [distinct[key] for key in sorted(distinct)]
    locked = frozenset(shift.key for shift in scenario.locked)
    if not locked <= distinct.keys():
        raise ValueError("Every locked shift must be an eligible choice")

    masks, lengths = [], []
    by_date, by_site = defaultdict(list), defaultdict(list)
    tz = ZoneInfo(inv.coverage.timezone)
    for index, shift in enumerate(options):
        if not any(slot.start <= shift.start and shift.end <= slot.end for slot in hours[shift.date, shift.site]):
            raise ValueError(f"Shift {shift.key} is outside approved candidate hours")
        masks.append(inv.mask(shift))
        lengths.append(shift_minutes(shift, tz))
        by_date[shift.date].append(index)
        by_site[shift.site].append(index)
    if set(scenario.required_sites) - by_site.keys():
        raise ValueError("A required site has no eligible choices")
    daily_limits = {entry.date: entry.vans for entry in scenario.daily_limits}
    if any(day not in inv.coverage.dates or cap > scenario.vans for day, cap in daily_limits.items()):
        raise ValueError("Daily limits must use a modeled date and stay within the fleet size")
    areas = {origin.area for origin in inv.coverage.origins}
    if any(floor.area not in areas or floor.minimum_days > len(inv.coverage.dates)
           for floor in scenario.access_floors):
        raise ValueError("Access floors must reference an area and reachable number of dates")
    if not inv.known:
        raise ValueError("Routing is unknown for every origin")
    fixed = masks_by_date(inv, program.fixed)
    return Prepared(options, masks, lengths, by_date, by_site, fixed,
                    frozenset(shift.key for shift in program.published), locked, daily_limits, weights)


def masks_by_date(inv, schedule):
    masks = dict.fromkeys(inv.coverage.dates, 0)
    for shift in schedule:
        masks[shift.date] |= inv.mask(shift)
    return masks


def model_access(model, choices, inv, prep, floors):
    objective_terms = []
    floor_areas = {floor.area for floor in floors}
    area_daily = defaultdict(dict)
    membership_size = sum((mask & ~prep.fixed[shift.date]).bit_count()
                          for shift, mask in zip(prep.options, prep.masks, strict=True))
    if membership_size > 12_000_000:
        raise ValueError("This scenario exceeds the coverage work limit. Reduce origins or shift options.")
    for day in inv.coverage.dates:
        fixed = prep.fixed[day]
        incidence = defaultdict(list)
        for index in prep.by_date.get(day, []):
            for origin in bit_indices(prep.masks[index] & ~fixed):
                if prep.weights[origin]:
                    incidence[origin].append(index)
        patterns = defaultdict(list)
        for origin, hits in incidence.items():
            patterns[tuple(hits)].append(origin)
        for hits, origins in patterns.items():
            reached = choices[hits[0]]
            if len(hits) > 1:
                reached = model.new_bool_var(f"reach_{day}_{origins[0]}")
                model.add_max_equality(reached, [choices[index] for index in hits])
            objective_terms.append(sum(prep.weights[origin] for origin in origins) * reached)
            for origin in origins:
                if inv.coverage.origins[origin].area in floor_areas:
                    area_daily[origin][day] = reached

    floor_groups = defaultdict(list)
    for index, origin in enumerate(inv.coverage.origins):
        if origin.area in floor_areas and prep.weights[index] and (inv.known >> index) & 1:
            already = sum((mask >> index) & 1 for mask in prep.fixed.values())
            floor_groups[origin.area].append((already, list(area_daily[index].values()), prep.weights[index]))
    for floor in floors:
        terms, guaranteed = [], 0
        for already, reachable, weight in floor_groups[floor.area]:
            needed = floor.minimum_days - already
            if needed <= 0:
                guaranteed += weight
            elif needed <= len(reachable):
                meets = model.new_bool_var(f"floor_{floor.area}")
                model.add(sum(reachable) >= needed).only_enforce_if(meets)
                terms.append(weight * meets)
        shortfall = floor.minimum_households - guaranteed
        if shortfall > 0:
            model.add(sum(terms) >= shortfall)
    return sum(objective_terms)


def solve(inv, program, scenario, time_limit=15):
    prep = prepare(inv, program, scenario)
    model = cp_model.CpModel()
    choices = [model.new_bool_var(f"shift_{index}") for index in range(len(prep.options))]
    site_days = defaultdict(list)
    for choice, shift in zip(choices, prep.options, strict=True):
        site_days[shift.date, shift.site].append(choice)
        if shift.key in prep.locked:
            model.add(choice == 1)
    for terms in site_days.values():
        if len(terms) > 1:
            model.add_at_most_one(terms)
    for day, indices in prep.by_date.items():
        model.add(sum(choices[index] for index in indices) <= prep.daily_limits.get(day, scenario.vans))
    for site in set(scenario.required_sites):
        model.add(sum(choices[index] for index in prep.by_site[site]) >= 1)
    if scenario.shifts is not None:
        model.add(sum(choices) == scenario.shifts)
    else:
        model.add(sum(choices) >= 1)
    minutes = sum(length * choice for length, choice in zip(prep.lengths, choices, strict=True))
    if scenario.exact_budget:
        model.add(minutes == scenario.budget_minutes)
    else:
        model.add(minutes <= scenario.budget_minutes)

    added = model_access(model, choices, inv, prep, scenario.access_floors)
    kept = sum(choice for choice, shift in zip(choices, prep.options, strict=True) if shift.key in prep.published)
    model.maximize(added * (len(choices) + 1) + kept)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit
    solver.parameters.num_search_workers = 1
    status = solver.solve(model)
    if status == cp_model.MODEL_INVALID:
        raise RuntimeError("The optimizer rejected the model")
    summary = {
        "solver_status": solver.status_name(status).lower(),
        "solver_version": SOLVER_VERSION,
        "wall_seconds": round(solver.wall_time, 4),
    }
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return summary
    selected = [shift for choice, shift in zip(choices, prep.options, strict=True) if solver.value(choice)]
    return summary | compare(inv, program, selected, prep.weights, prep.fixed)


def compare(inv, program, selected, weights, fixed):
    before = masks_by_date(inv, program.published)
    after = masks_by_date(inv, selected)
    tz = ZoneInfo(inv.coverage.timezone)

    def measure(days, shifts):
        counts = [0] * len(weights)
        added = 0
        daily = []
        for day, mobile in days.items():
            for index in bit_indices(mobile | fixed[day]):
                counts[index] += 1
            score = sum(weights[index] for index in bit_indices(mobile & ~fixed[day]))
            added += score
            daily.append({"date": day.isoformat(), "household_days": sum(weights[i] for i in bit_indices(
                mobile | fixed[day])), "added_household_days": score})
        minutes = sum(shift_minutes(shift, tz) for shift in shifts)
        return counts, {
            "household_days": sum(count * weight for count, weight in zip(counts, weights, strict=True)),
            "added_household_days": added, "van_minutes": minutes,
            "added_per_van_hour": round(added * 60 / minutes, 4) if minutes else None, "daily": daily,
            "shifts": [shift.model_dump(mode="json") for shift in shifts],
        }

    old_counts, baseline = measure(before, program.published)
    new_counts, optimized = measure(after, selected)
    areas = defaultdict(lambda: [0, 0, 0, 0, 0])
    origins = []
    for index, origin in enumerate(inv.coverage.origins):
        if not (inv.known >> index) & 1:
            areas[origin.area][4] += weights[index]
            origins.append({"id": origin.id, "before": None, "after": None})
            continue
        old, new, weight = old_counts[index], new_counts[index], weights[index]
        area = areas[origin.area]
        area[0] += old * weight
        area[1] += new * weight
        area[2] += max(0, new - old) * weight
        area[3] += max(0, old - new) * weight
        origins.append({"id": origin.id, "before": old, "after": new})
    return {
        "published": baseline, "optimized": optimized,
        "net_household_days": optimized["household_days"] - baseline["household_days"],
        "coverage": {"known_origins": inv.known.bit_count(), "total_origins": len(weights),
                     "known_households": sum(weights[i] for i in bit_indices(inv.known)),
                     "total_households": sum(weights)},
        "areas": [{"area": key, "before_household_days": row[0], "after_household_days": row[1],
                   "gained_household_days": row[2], "lost_household_days": row[3],
                   "unknown_households": row[4]} for key, row in sorted(areas.items())],
        "origins": origins,
    }
