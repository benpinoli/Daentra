import { createMap } from './map.mjs';
import { createPlanner, DEFAULT_WINDOWS, PUBLISHED, sameShift, WEEKDAYS } from './planner.mjs';

const element = id => document.getElementById(id);
const number = new Intl.NumberFormat('en-US');
const decimal = new Intl.NumberFormat('en-US', { maximumFractionDigits: 1 });
const form = element('settings-form');
const option = element('area-select');
const vanDay = element('van-day');
const vanMode = element('van-mode');
const publishedVans = element('published-vans');
const button = element('optimize');
const message = element('form-message');
const method = element('method');
let data;
let planner;
let map;
let results;
let keepVanDay = false;

function minutes(value) {
  const [hours, remainder] = value.split(':').map(Number);
  return hours * 60 + remainder;
}

function clockTime(value) {
  const hour = Math.floor(value / 60);
  const minute = String(value % 60).padStart(2, '0');
  return `${hour % 12 || 12}:${minute} ${hour < 12 ? 'AM' : 'PM'}`;
}

function shiftTime(shift) {
  return `${clockTime(shift.start)}–${clockTime(shift.end)}`;
}

function signed(value) {
  return `${value > 0 ? '+' : value < 0 ? '−' : ''}${number.format(Math.abs(value))}`;
}

function settings() {
  const windows = ['a', 'b'].map(id => ({ start: minutes(element(`start-${id}`).value),
    end: minutes(element(`end-${id}`).value) }));
  if (windows.some(({ start, end }) => !Number.isFinite(start) || !Number.isFinite(end) || start < data.time[0] ||
      end > data.time[1] || start % data.time[2] !== 0 || end % data.time[2] !== 0 || end - start < 60)) {
    throw new Error('Enter shifts of at least one hour, between 5:30 AM and 8:30 PM, in 15-minute increments.');
  }
  const vans = Number(new FormData(form).get('fleet'));
  const weightField = Number(element('weights').value);
  return { vans, windows, requireBoth: element('both-sites').checked, weightField,
    weights: data.groups.map(group => group[weightField]) };
}

function setNote(text, error = false) {
  message.textContent = text;
  message.classList.toggle('error', error);
}

function renderSchedule(before, after) {
  const body = element('schedule-body');
  body.replaceChildren();
  for (const [day, weekday] of WEEKDAYS.entries()) {
    const row = body.insertRow();
    const heading = document.createElement('th');
    heading.scope = 'row';
    heading.textContent = weekday;
    row.append(heading);
    const unchanged = before[day].length === after[day].length && before[day].every((shift, index) =>
      sameShift(shift, after[day][index]));
    for (const [index, shifts] of [before[day], after[day]].entries()) {
      const cell = row.insertCell();
      if (index === 1 && !unchanged) cell.classList.add('changed');
      if (!shifts.length) {
        cell.textContent = 'No van shift';
        cell.classList.add('muted');
      }
      for (const shift of shifts) {
        const line = document.createElement('span');
        line.className = 'shift';
        line.textContent = data.sites[shift.site][0];
        const time = document.createElement('span');
        time.className = 'shift-time';
        time.textContent = shiftTime(shift);
        line.append(time);
        cell.append(line);
      }
    }
  }
}

function inspectArea(index, focus = false) {
  if (!results) return;
  const detail = element('area-details');
  option.value = index >= 0 ? String(index) : '';
  map.select(index, focus);
  if (index < 0) {
    detail.textContent = 'Select a block group to see its published and scenario access.';
    return;
  }
  const before = results.before.coverageDays[index];
  const after = results.after.coverageDays[index];
  const [id, neighborhood] = data.groups[index];
  const households = results.weights[index];
  const unit = results.weightField === 2 ? 'households without a vehicle' : 'households';
  detail.textContent = `${neighborhood} · Block group ${id.slice(5)} · ${before} to ${after} reachable weekdays (${signed(after - before)}). ${number.format(households)} ${unit}.`;
}

function fillAreaOptions() {
  const groups = new Map();
  data.groups.forEach(([id, neighborhood], index) => {
    if (!groups.has(neighborhood)) groups.set(neighborhood, []);
    const choice = document.createElement('option');
    choice.value = index;
    choice.textContent = `${neighborhood} · ${id.slice(5)}`;
    groups.get(neighborhood).push(choice);
  });
  for (const [name, entries] of [...groups].sort(([a], [b]) => a.localeCompare(b))) {
    const group = document.createElement('optgroup');
    group.label = name;
    group.append(...entries);
    option.append(group);
  }
  option.disabled = false;
}

function showVans() {
  const selectedSchedule = publishedVans.checked ? results.before.schedule : results.after.schedule;
  const source = publishedVans.checked ? 'Published' : 'Optimized';
  const shifts = selectedSchedule[Number(vanDay.value)];
  const stops = shifts.map(shift => ({ site: shift.site, time: shiftTime(shift), source }));
  map.showVans(stops);
  element('van-status').textContent = shifts.length
    ? `${source} stops · ${stops.map(stop => `${data.sites[stop.site][0]} ${stop.time}`).join(' · ')}`
    : `${source} schedule · No van stops scheduled. Pavilion K remains available.`;
}

function render({ before, after }) {
  element('efficiency').textContent = decimal.format(after.efficiency);
  element('efficiency-base').textContent = `${decimal.format(before.efficiency)} published`;
  element('household-days').textContent = number.format(after.added);
  element('household-days-base').textContent = `${signed(after.added - before.added)} vs. published`;
  element('hours').textContent = decimal.format(after.minutes / 60);
  element('hours-base').textContent = `${decimal.format(before.minutes / 60)} published`;
  renderSchedule(before.schedule, after.schedule);
  map.update(before.coverageDays, after.coverageDays);
  if (!keepVanDay) {
    const largestCount = Math.max(...after.schedule.map(shifts => shifts.length));
    vanDay.value = String(after.schedule.findIndex(shifts => shifts.length === largestCount));
  }
  showVans();
  inspectArea(option.value ? Number(option.value) : -1);
}

function run() {
  if (!planner) return;
  try {
    const config = settings();
    const before = planner.evaluate(PUBLISHED, config.weights);
    const after = planner.optimize(config);
    results = { ...config, before, after };
    render(results);
    setNote('Map and schedule updated.');
  } catch (error) {
    setNote(error.message, true);
  }
}

form.addEventListener('submit', event => {
  event.preventDefault();
  run();
});
form.addEventListener('input', () => {
  if (!planner) return;
  element('dashboard').setAttribute('aria-busy', 'false');
  setNote('Optimize to apply your changes.');
});
element('reset').addEventListener('click', () => {
  form.reset();
  keepVanDay = false;
  run();
});
vanDay.addEventListener('change', () => {
  keepVanDay = true;
  showVans();
});
vanMode.addEventListener('change', showVans);
option.addEventListener('change', () => inspectArea(option.value ? Number(option.value) : -1, true));
document.querySelector('a[href="#method"]').addEventListener('click', () => { method.open = true; });

try {
  const response = await fetch('./denver.json');
  if (!response.ok) throw new Error(`Denver data returned ${response.status}.`);
  data = await response.json();
  planner = createPlanner(data);
  map = createMap(element('map'), data, inspectArea);
  fillAreaOptions();
  run();
  setNote('');
  button.disabled = false;
  vanDay.disabled = false;
  vanMode.disabled = false;
  element('load-message').hidden = true;
} catch (error) {
  element('load-message').textContent = 'The Denver study data could not be loaded. Reload this page to try again.';
  console.error(error);
} finally {
  element('dashboard').setAttribute('aria-busy', 'false');
}
