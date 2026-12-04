export const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'];
export const PUBLISHED = [[], [{ site: 0, start: 480, end: 795 }],
  [{ site: 1, start: 480, end: 795 }], [{ site: 0, start: 480, end: 795 }],
  [{ site: 1, start: 480, end: 795 }]];
export const DEFAULT_WINDOWS = [{ start: 480, end: 795 }, { start: 705, end: 1020 }];

export function createPlanner(data) {
  const size = Math.ceil(data.groups.length / 8);
  const [first, last, step] = data.time;
  const profiles = data.profiles.map(sites => sites.map(encoded =>
    Uint8Array.from(atob(encoded), char => char.charCodeAt(0))));
  const maskCache = new Map();

  function mask(day, { site, start, end }) {
    const service = data.serviceDays[day];
    const key = `${service}-${site}-${start}-${end}`;
    if (maskCache.has(key)) return maskCache.get(key);

    const profile = profiles[service][site];
    const result = new Uint8Array(size);
    // Match the Denver analysis. Evaluate arrival targets from 45 minutes after
    // opening through 15 minutes before closing, on a quarter-hour grid.
    for (let minute = start + 45; minute <= end - 15; minute += step) {
      if (minute < first || minute > last) continue;
      const offset = (minute - first) / step * size;
      for (let byte = 0; byte < size; byte++) result[byte] |= profile[offset + byte];
    }
    if (maskCache.size > 500) maskCache.clear();
    maskCache.set(key, result);
    return result;
  }

  const fixed = WEEKDAYS.map((_, day) => mask(day, { site: 2, start: 345, end: 795 }));

  function dailyMask(day, shifts) {
    const result = fixed[day].slice();
    for (const shift of shifts) {
      const coverage = mask(day, shift);
      for (let byte = 0; byte < size; byte++) result[byte] |= coverage[byte];
    }
    return result;
  }

  function evaluate(schedule, weights) {
    const coverageDays = new Uint8Array(weights.length);
    let householdDays = 0;
    let added = 0;
    let minutes = 0;
    for (const [day, shifts] of schedule.entries()) {
      const available = dailyMask(day, shifts);
      householdDays += weightOf(available, weights);
      added += weightOf(available, weights) - weightOf(fixed[day], weights);
      minutes += shifts.reduce((sum, shift) => sum + shift.end - shift.start, 0);
      for (let group = 0; group < weights.length; group++) {
        coverageDays[group] += (available[group >> 3] >> (group % 8)) & 1;
      }
    }
    return { schedule, coverageDays, householdDays, added, minutes,
      efficiency: minutes ? added * 60 / minutes : 0 };
  }

  function optimize({ vans, windows, requireBoth, weights }) {
    const windowKeys = new Set(windows.map(({ start, end }) => `${start}-${end}`));
    const unique = [...windowKeys].map(key => {
      const [start, end] = key.split('-').map(Number);
      return { start, end };
    });
    const shifts = [0, 1].map(site => unique.map(window => ({ site, ...window })));
    const choices = [[], ...shifts.flat().map(shift => [shift])];
    if (vans === 2) {
      for (const eastside of shifts[0]) {
        for (const westside of shifts[1]) choices.push([eastside, westside]);
      }
    }

    const requiredShifts = vans * 4;
    const starting = { minutes: 0, count: 0, clinics: 0, added: 0, kept: 0, schedule: [] };
    let states = [starting];
    for (let day = 0; day < WEEKDAYS.length; day++) {
      const fixedScore = weightOf(fixed[day], weights);
      const original = PUBLISHED[day];
      const dayChoices = choices.map(shifts => ({
        shifts,
        minutes: shifts.reduce((sum, shift) => sum + shift.end - shift.start, 0),
        clinics: shifts.reduce((bits, shift) => bits | (1 << shift.site), 0),
        added: weightOf(dailyMask(day, shifts), weights) - fixedScore,
        kept: shifts.length === 0 && original.length === 0 ? 1 :
          shifts.filter(shift => original.some(published => sameShift(shift, published))).length,
      }));
      const next = new Map();
      const daysLeft = WEEKDAYS.length - day - 1;
      for (const option of dayChoices) {
        for (const state of states) {
          const count = state.count + option.shifts.length;
          if (count > requiredShifts || count + daysLeft * vans < requiredShifts) continue;
          const minutes = state.minutes + option.minutes;
          const clinics = state.clinics | option.clinics;
          const added = state.added + option.added;
          const kept = state.kept + option.kept;
          const key = `${count},${minutes},${clinics}`;
          const previous = next.get(key);
          if (!previous || added > previous.added || (added === previous.added && kept > previous.kept)) {
            next.set(key, { count, minutes, clinics, added, kept, schedule: [...state.schedule, option.shifts] });
          }
        }
      }
      states = [...next.values()];
    }

    let best;
    for (const state of states) {
      if (requireBoth && state.clinics !== 3) continue;
      const difference = best ? state.added * best.minutes - best.added * state.minutes : 1;
      const winsTie = best && difference === 0 && (state.added > best.added ||
        (state.added === best.added && state.kept > best.kept));
      if (difference > 0 || winsTie) best = state;
    }
    if (!best) throw new Error('These settings do not produce a feasible schedule.');
    return evaluate(best.schedule, weights);
  }

  return { evaluate, optimize };
}

function weightOf(bytes, weights) {
  let weight = 0;
  for (let byte = 0; byte < bytes.length; byte++) {
    let active = bytes[byte];
    while (active) {
      const bit = active & -active;
      weight += weights[8 * byte + Math.log2(bit)];
      active ^= bit;
    }
  }
  return weight;
}

export function sameShift(a, b) {
  return a.site === b.site && a.start === b.start && a.end === b.end;
}
