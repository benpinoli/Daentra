const ENTRANCE_TOLERANCE = .00002;
const MAX_OPTIONS_PER_DAY = 12;
const inventories = new WeakMap();
let loading;

export function loadSaltLake() {
  loading ??= fetch(new URL('./data/salt-lake-transit.json', import.meta.url)).then(response => {
    if (!response.ok) throw new Error(`Salt Lake transit coverage returned HTTP ${response.status}.`);
    return response.json();
  }).catch(error => {
    loading = undefined;
    throw error;
  });
  return loading;
}

export function matchSaltLakeSite(data, lat, lon) {
  return data.sites.find(site => Math.abs(site.lat - lat) <= ENTRANCE_TOLERANCE &&
    Math.abs(site.lon - lon) <= ENTRANCE_TOLERANCE);
}

function key(shift) {
  return `${shift.day}:${shift.site}:${shift.start}:${shift.end}`;
}

function inventoryFor(data) {
  if (inventories.has(data)) return inventories.get(data);

  if (data.version !== 1) throw new Error('Unsupported Salt Lake transit data version.');
  const sites = new Map(data.sites.map(site => [site.id, site]));
  const stride = Math.ceil(data.points.length / 8);
  const grid = data.grid;
  const bins = (grid.end - grid.start) / grid.step + 1;

  function decode(encoded, length) {
    const raw = atob(encoded);
    if (raw.length !== length * stride) throw new Error('Salt Lake transit data has an invalid profile.');
    const masks = [];
    for (let offset = 0; offset < raw.length; offset += stride) {
      let mask = 0n;
      for (let index = offset + stride - 1; index >= offset; index--) {
        mask = (mask << 8n) | BigInt(raw.charCodeAt(index));
      }
      masks.push(mask);
    }
    return masks;
  }

  const profiles = new Map(data.profiles.map(([day, site, encoded]) => [`${day}:${site}`, decode(encoded, bins)]));
  const [known] = decode(data.known, 1);
  const eligible = new Map();

  function prepare(shift) {
    const id = key(shift);
    if (eligible.has(id)) return eligible.get(id);

    const site = sites.get(shift.site);
    const profile = profiles.get(`${shift.day}:${shift.site}`);
    if (!site || !profile) throw new Error('Choose a modeled Salt Lake clinic entrance and weekday.');
    const first = shift.start + grid.first_check_in_offset;
    const last = shift.end - grid.last_check_in_buffer;
    if (!Number.isInteger(shift.start) || !Number.isInteger(shift.end) || shift.start < grid.start ||
        shift.end > grid.end || (shift.start - grid.start) % grid.step || (shift.end - grid.start) % grid.step ||
        first > last) {
      throw new Error(`${site.name} needs at least 60 minutes on the 15-minute grid from 5:30 AM to 8:30 PM.`);
    }

    let mask = 0n;
    for (let minute = first; minute <= last; minute += grid.step) mask |= profile[(minute - grid.start) / grid.step];
    const option = { shift: { ...shift }, site, mask: mask & known, minutes: shift.end - shift.start };
    eligible.set(id, option);
    return option;
  }

  const inventory = { prepare, known };
  inventories.set(data, inventory);
  return inventory;
}

function sumWeight(mask, weights) {
  let total = 0;
  for (const weight of weights) {
    if (!mask) break;
    if (mask & 1n) total += weight;
    mask >>= 1n;
  }
  return total;
}

function hasOrigin(mask, index) {
  return Boolean((mask >> BigInt(index)) & 1n);
}

function masksByDay(options, dates) {
  const masks = Array(dates.length).fill(0n);
  for (const option of options) masks[option.shift.day] |= option.mask;
  return masks;
}

function isBetter(candidate, existing) {
  return !existing || candidate.added > existing.added ||
    (candidate.added === existing.added && candidate.kept > existing.kept);
}

function dailyChoices(options, fixed, baselineKeys, weights, { vans, budget, shifts }) {
  const groups = new Map();
  for (const option of options) {
    const site = option.site.id;
    if (!groups.has(site)) groups.set(site, []);
    groups.get(site).push(option);
  }
  const sites = [...groups.values()];
  const bestByBudget = new Map();

  function enumerate(index, stops, minutes, mask, kept) {
    if (index === sites.length || stops.length === Math.min(vans, shifts ?? vans)) {
      const score = { stops, minutes, count: stops.length, kept, added: sumWeight(mask & ~fixed, weights) };
      const id = `${minutes}:${score.count}`;
      if (isBetter(score, bestByBudget.get(id))) bestByBudget.set(id, score);
      return;
    }

    enumerate(index + 1, stops, minutes, mask, kept);
    for (const option of sites[index]) {
      if (minutes + option.minutes <= budget) {
        enumerate(index + 1, [...stops, option], minutes + option.minutes, mask | option.mask,
          kept + Number(baselineKeys.has(key(option.shift))));
      }
    }
  }

  enumerate(0, [], 0, 0n, 0);
  return [...bestByBudget.values()];
}

export function optimizeSaltLake(data, {
  vans = 1, budget = 1260, shifts = 4, exactBudget = true, choices = data.candidate, fixed = data.fixed,
  weighting = 'without_vehicle',
} = {}) {
  if (!Number.isInteger(vans) || vans < 1 || vans > 4) throw new Error('The Salt Lake pilot supports one to four vans.');
  if (!Number.isInteger(budget) || budget <= 0 || (shifts !== null && (!Number.isInteger(shifts) || shifts <= 0))) {
    throw new Error('Enter a positive van-hour budget and shift count.');
  }
  if (weighting !== 'without_vehicle' && weighting !== 'households') throw new Error('Choose a supported household weighting.');
  if (!choices.length) throw new Error('Choose at least one mobile clinic shift.');

  const { prepare, known } = inventoryFor(data);
  const weights = data.points.map(point => point[weighting === 'without_vehicle' ? 2 : 3]);
  const mobile = [...new Map(choices.map(shift => [key(shift), prepare(shift)])).values()];
  const fixedKeys = new Set(fixed.map(shift => `${shift.day}:${shift.site}`));
  if (mobile.some(({ shift }) => fixedKeys.has(`${shift.day}:${shift.site}`))) {
    throw new Error('A clinic entrance cannot offer both fixed and mobile service on the same day.');
  }
  const fixedMasks = masksByDay(fixed.map(prepare), data.dates);
  const baseline = data.baseline.map(prepare);
  const baselineMasks = masksByDay(baseline, data.dates);
  const baselineKeys = new Set(data.baseline.map(key));
  const daily = data.dates.map((_, day) => {
    const options = mobile.filter(option => option.shift.day === day);
    if (options.length > MAX_OPTIONS_PER_DAY) throw new Error(`Use no more than ${MAX_OPTIONS_PER_DAY} candidate shifts per day.`);
    return dailyChoices(options, fixedMasks[day], baselineKeys, weights, { vans, budget, shifts });
  });

  // Equal minutes and shift counts leave the same resources available on later days.
  let states = new Map([['0:0', { added: 0, kept: 0, minutes: 0, count: 0, plan: [] }]]);
  for (const day of daily) {
    const next = new Map();
    for (const state of states.values()) {
      for (const option of day) {
        const minutes = state.minutes + option.minutes;
        const count = state.count + option.count;
        if (minutes > budget || (shifts !== null && count > shifts)) continue;
        const id = `${minutes}:${count}`;
        const candidate = { added: state.added + option.added, kept: state.kept + option.kept };
        if (isBetter(candidate, next.get(id))) {
          next.set(id, { ...candidate, minutes, count, plan: [...state.plan, option.stops] });
        }
      }
    }
    states = next;
  }

  let best;
  for (const state of states.values()) {
    if (!state.count || (shifts !== null && state.count !== shifts) || (exactBudget && state.minutes !== budget)) continue;
    if (isBetter(state, best)) best = state;
  }
  if (!best) throw new Error('The eligible shifts cannot meet this fleet, shift count, and van-hour budget.');

  const optimizedMasks = masksByDay(best.plan.flat(), data.dates);
  const addedMasks = optimizedMasks.map((mask, day) => mask & ~fixedMasks[day]);
  const extraDays = weights.map((_, index) => addedMasks.reduce((sum, mask) => sum + Number(hasOrigin(mask, index)), 0));
  const changeDays = weights.map((_, index) => {
    if (!hasOrigin(known, index)) return null;
    return optimizedMasks.reduce((sum, mask, day) => sum + Number(hasOrigin(mask | fixedMasks[day], index)) -
      Number(hasOrigin(baselineMasks[day] | fixedMasks[day], index)), 0);
  });
  const plan = Array.from({ length: 7 }, (_, day) => (best.plan[day] ?? []).map(({ shift, site }) => ({
    ...shift, name: site.name, lat: site.lat, lon: site.lon,
  })));
  const baselineAdded = baselineMasks.reduce((total, mask, day) => total + sumWeight(mask & ~fixedMasks[day], weights), 0);
  return {
    plan, added: best.added, baselineAdded, minutes: best.minutes, dates: data.dates, extraDays, changeDays,
    baselineMinutes: baseline.reduce((total, option) => total + option.minutes, 0),
    households: weights.reduce((total, weight, index) => total + (extraDays[index] ? weight : 0), 0),
    points: data.points.map(([lon, lat], index) => [lon, lat, weights[index]]),
    coverage: {
      knownOrigins: data.points.reduce((total, _, index) => total + Number(hasOrigin(known, index)), 0),
      totalOrigins: data.points.length,
      knownHouseholds: sumWeight(known, weights),
      totalHouseholds: weights.reduce((total, weight) => total + weight, 0),
    },
  };
}
