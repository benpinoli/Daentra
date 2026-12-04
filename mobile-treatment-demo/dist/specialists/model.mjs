export const days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'];
export const slotsPerClinic = 8;

export const districts = [
  { name: 'North', x: -90, y: -450, demand: 20 },
  { name: 'West', x: -560, y: 46, demand: 24 },
  { name: 'Central', x: 5, y: 45, demand: 20 },
  { name: 'East', x: 575, y: -125, demand: 38 },
  { name: 'South', x: 125, y: 435, demand: 30 },
];

export const specialists = [
  { name: 'Cardiologist A', color: '#254db7', x: -335, y: -302 },
  { name: 'Cardiologist B', color: '#087565', x: -385, y: 270 },
  { name: 'Cardiologist C', color: '#985415', x: 255, y: 166 },
];

export const baseline = [[0, 1, 2], [0, 1, 2], [0, 1, 3], [0, 1, 2], [0, 4, 3]];

// The Denver map uses coordinates in 10-meter units. Use whole tenths of a mile
// as the travel cost, starting and ending each clinic day at the same base.
const travel = specialists.map(base => districts.map(clinic =>
  Math.round(20 * Math.hypot(base.x - clinic.x, base.y - clinic.y) / 160.934)));

const indices = districts.map((_, index) => index);
const dailyAssignments = indices.flatMap(first => indices.filter(second => second !== first)
  .flatMap(second => indices.filter(third => third !== first && third !== second)
    .map(third => {
      const assignment = [first, second, third];
      return { assignment, miles: dailyTravel(assignment) };
    })));

function dailyTravel(assignment) {
  return assignment.reduce((total, district, specialist) => total + travel[specialist][district], 0);
}

function appointments(counts) {
  return counts.map((count, index) => Math.min(count * slotsPerClinic, districts[index].demand));
}

export function summarize(schedule) {
  const counts = districts.map(() => 0);
  let miles = 0;
  for (const day of schedule) {
    for (const district of day) counts[district]++;
    miles += dailyTravel(day);
  }
  const covered = appointments(counts);
  return { counts, covered, total: covered.reduce((sum, value) => sum + value, 0), miles: miles / 10 };
}

export function optimize(goal, minimum) {
  let states = [{ counts: districts.map(() => 0), miles: 0, kept: 0, schedule: [], ways: 1 }];
  for (const [day] of days.entries()) {
    const next = new Map();
    for (const state of states) {
      for (const { assignment, miles } of dailyAssignments) {
        const counts = state.counts.slice();
        for (const district of assignment) counts[district]++;
        if (counts.some(count => count + days.length - day - 1 < minimum)) continue;

        const key = counts.join(',');
        const existing = next.get(key);
        const distance = state.miles + miles;
        const kept = state.kept + assignment.filter((district, specialist) => district === baseline[day][specialist]).length;
        if (!existing || distance < existing.miles || (distance === existing.miles && kept > existing.kept)) {
          next.set(key, { counts, miles: distance, kept, schedule: [...state.schedule, assignment],
            ways: state.ways + (existing?.ways ?? 0) });
        } else {
          existing.ways += state.ways;
        }
      }
    }
    states = [...next.values()];
  }

  let best;
  let feasible = 0;
  for (const state of states) {
    feasible += state.ways;
    const total = appointments(state.counts).reduce((sum, value) => sum + value, 0);
    const score = goal === 'travel' ? [-state.miles, total, state.kept] : [total, -state.miles, state.kept];
    if (!best || isBetter(score, best.score)) best = { state, score };
  }
  return { schedule: best.state.schedule, feasible };
}

function isBetter(score, previous) {
  const index = score.findIndex((value, position) => value !== previous[position]);
  return index !== -1 && score[index] > previous[index];
}
