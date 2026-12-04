import { colors, createSpecialistMap } from './map.mjs';
import { baseline, days, districts, optimize, specialists, summarize } from './model.mjs';

const element = id => document.getElementById(id);
const number = new Intl.NumberFormat('en-US');
const demand = districts.reduce((sum, district) => sum + district.demand, 0);
const original = summarize(baseline);
const goal = element('goal');
const minimum = element('minimum');
const weekday = element('day');
const canvas = element('specialist-map');
const buttons = [...document.querySelectorAll('[data-view]')];
let optimized;
let view = 'optimized';
let map;

function assignmentForDay() {
  return (view === 'baseline' ? baseline : optimized)[Number(weekday.value)];
}

function displayDay() {
  const day = days[Number(weekday.value)];
  canvas.setAttribute('aria-label', `${day} ${view} specialist assignments on a Denver map. The assignments are listed below.`);
  element('assignment-list').replaceChildren(...assignmentForDay().map((district, specialist) => {
    const entry = document.createElement('li');
    const marker = document.createElement('i');
    marker.setAttribute('aria-hidden', 'true');
    entry.style.setProperty('--specialist-color', colors[specialist]);
    const description = document.createElement('div');
    const name = document.createElement('strong');
    name.textContent = specialists[specialist].name;
    const destination = document.createElement('span');
    destination.textContent = `Assigned to ${districts[district].name} clinic`;
    description.append(name, destination);
    entry.append(marker, description);
    return entry;
  }));
  map?.(assignmentForDay());
}

function displayWeek() {
  const floor = Number(minimum.value);
  const result = optimize(goal.value, floor);
  optimized = result.schedule;
  const summary = summarize(optimized);
  element('appointments').textContent = `${summary.total} of ${demand}`;
  element('appointments-baseline').textContent = `Baseline ${original.total} of ${demand}`;
  element('travel').textContent = `${number.format(summary.miles)} mi`;
  element('travel-baseline').textContent = `Baseline ${number.format(original.miles)} mi`;
  element('solve-note').textContent = `Optimal among ${number.format(result.feasible)} feasible weekly schedules.`;
  if (original.counts.some(count => count < floor)) {
    element('solve-note').append(' The baseline falls below this minimum in at least one district.');
  }

  const table = element('coverage-body');
  table.replaceChildren();
  for (const [index, district] of districts.entries()) {
    const row = table.insertRow();
    const heading = document.createElement('th');
    heading.scope = 'row';
    heading.textContent = district.name;
    row.append(heading);
    for (const value of [district.demand, original.covered[index], summary.covered[index]]) {
      row.insertCell().textContent = value;
    }
  }
  displayDay();
}

displayWeek();
for (const control of [goal, minimum, weekday, ...buttons]) control.disabled = false;
element('scenario-form').addEventListener('change', displayWeek);
weekday.addEventListener('change', displayDay);
for (const button of buttons) {
  button.addEventListener('click', () => {
    view = button.dataset.view;
    for (const option of buttons) option.setAttribute('aria-pressed', String(option === button));
    displayDay();
  });
}

createSpecialistMap(canvas).then(draw => {
  map = draw;
  map(assignmentForDay());
  element('map-status').hidden = true;
}).catch(error => {
  element('map-status').textContent = 'Map unavailable. The assignments are listed below.';
  console.error(error);
});
