export const days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

export function distanceMiles(lonA, latA, lonB, latB) {
  const radians = Math.PI / 180;
  const a = Math.sin((latB - latA) * radians / 2) ** 2 +
    Math.cos(latA * radians) * Math.cos(latB * radians) * Math.sin((lonB - lonA) * radians / 2) ** 2;
  return 3958.76 * 2 * Math.asin(Math.sqrt(Math.min(1, a)));
}

function coverageForDay(points, clinics, day, vans, budget) {
  const fixed = clinics.filter(site => site.fixed && site.days.includes(day));
  const mobile = clinics.filter(site => !site.fixed && site.days.includes(day));
  const fixedReached = points.map((_, index) => fixed.some(site => site.reached[index]));
  const choices = new Map();

  function enumerate(start, minutes, stops) {
    const added = points.reduce((total, [, , population], index) =>
      total + (!fixedReached[index] && stops.some(site => site.reached[index]) ? population : 0), 0);
    if (!choices.has(minutes) || added > choices.get(minutes).added) {
      choices.set(minutes, { minutes, added, stops });
    }
    if (stops.length === vans) return;
    for (let index = start; index < mobile.length; index++) {
      const site = mobile[index];
      const nextMinutes = minutes + site.end - site.start;
      if (nextMinutes <= budget) enumerate(index + 1, nextMinutes, [...stops, site]);
    }
  }

  enumerate(0, 0, []);
  return { choices: [...choices.values()], fixedReached };
}

export function optimize(points, sites, { vans, budget, radius }) {
  const coverage = sites.map(site => ({ ...site, reached: points.map(([lon, lat]) =>
    distanceMiles(lon, lat, site.lon, site.lat) <= radius) }));
  const daily = days.map((_, index) => coverageForDay(points, coverage, index, vans, budget));
  let states = new Map([[0, { added: 0, plan: [] }]]);

  for (const { choices } of daily) {
    const next = new Map();
    for (const [minutes, state] of states) {
      for (const choice of choices) {
        const used = minutes + choice.minutes;
        const added = state.added + choice.added;
        if (used <= budget && (!next.has(used) || added > next.get(used).added)) {
          next.set(used, { added, plan: [...state.plan, choice.stops] });
        }
      }
    }
    states = next;
  }

  let best = { added: 0, minutes: 0, plan: days.map(() => []) };
  for (const [minutes, candidate] of states) {
    if (candidate.added > best.added || (candidate.added === best.added && minutes < best.minutes)) {
      best = { ...candidate, minutes };
    }
  }

  const extraDays = points.map((_, index) => best.plan.reduce((total, stops, day) =>
    total + Number(!daily[day].fixedReached[index] && stops.some(site => site.reached[index])), 0));
  const residents = points.reduce((total, [, , population], index) => total + (extraDays[index] ? population : 0), 0);
  return { ...best, extraDays, residents };
}
