import { createCountyMap } from './map.mjs';
import { loadSaltLake, matchSaltLakeSite, optimizeSaltLake } from './salt-lake.mjs';
import { days, optimize } from './solver.mjs';

const element = id => document.getElementById(id);
const form = element('county-form');
const stateSelect = element('state');
const countySelect = element('county');
const modelSelect = element('coverage-model');
const clinicList = element('clinic-list');
const solveStatus = element('solve-status');
const clock = new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit', timeZone: 'UTC' });
const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 });
const stateFiles = new Map();
const saltLakeCode = '49035';
const maxClinics = 10;
let countyIndex;
let county;
let pendingCounty = 0;
let placing;
let result;
let transitData;
let modeRequest = 0;

const field = (row, key) => row.querySelector(`[data-field="${key}"]`);
const siteRows = () => Array.from(clinicList.children);
const transitMode = () => modelSelect.value === 'transit';
const selectedVans = () => element('vans').valueAsNumber;
const selectedBudget = () => Math.round(element('budget').valueAsNumber * 60);

async function setModel() {
  const request = ++modeRequest;
  const isTransit = transitMode();
  element('shift-field').hidden = !isTransit;
  element('shifts').disabled = !isTransit;
  element('weight-field').hidden = !isTransit;
  element('weighting').disabled = !isTransit;
  element('radius-field').hidden = isTransit;
  element('budget-note').textContent = isTransit ? 'The transit pilot uses the exact number of shifts and van-hours entered.' :
    'The weekly van-hours are a maximum.';
  element('solve').disabled = !county || (isTransit && !transitData);
  resetResult();
  const note = element('coverage-note');
  if (!isTransit) {
    message(note, 'Estimates access using straight-line distance from Census block-group reference points.');
    return true;
  }
  message(note, 'Loading walking and transit coverage…');
  try {
    transitData ??= await loadSaltLake();
    if (request !== modeRequest) return false;
    message(note, 'December 7–11, 2026 · 30-minute modeled trips · four example clinic entrances.');
    element('solve').disabled = !county;
    return true;
  } catch (error) {
    if (request === modeRequest) message(note, 'The transit study could not load. Choose Distance screening to continue.', true);
    console.error(error);
    return false;
  }
}

async function readData(filename) {
  const response = await fetch(new URL(`./data/${filename}.json`, import.meta.url));
  if (!response.ok) throw new Error(`County data returned HTTP ${response.status}`);
  return response.json();
}

function stateData(code) {
  if (!stateFiles.has(code)) {
    stateFiles.set(code, readData(code).catch(error => {
      stateFiles.delete(code);
      throw error;
    }));
  }
  return stateFiles.get(code);
}

function message(node, value, error = false) {
  node.textContent = value;
  node.classList.toggle('error', error);
}

function coordinates(row) {
  const lat = field(row, 'lat');
  const lon = field(row, 'lon');
  if (!lat.value || !lon.value || !lat.validity.valid || !lon.validity.valid) return null;
  return { lat: lat.valueAsNumber, lon: lon.valueAsNumber };
}

function visibleSites() {
  const pins = new Map();
  for (const row of siteRows()) {
    const point = coordinates(row);
    if (!point) continue;
    const fixed = field(row, 'type').value === 'fixed';
    const key = `${point.lat},${point.lon},${fixed}`;
    if (!pins.has(key)) pins.set(key, { ...point, name: field(row, 'name').value.trim(), fixed });
  }
  return [...pins.values()];
}

const draw = createCountyMap(element('county-map'), (lon, lat) => {
  if (!placing || Math.abs(lat) > 90) return;
  const row = placing;
  field(row, 'lat').value = lat.toFixed(5);
  field(row, 'lon').value = lon.toFixed(5);
  row.querySelector('.address-status').hidden = true;
  setPinMode();
  message(element('pin-status'), 'Clinic location added from the map.');
  resetResult();
  field(row, 'lat').focus();
});

function setPinMode(row) {
  placing = row;
  element('county-map').toggleAttribute('data-placing', !!row);
  for (const clinic of siteRows()) clinic.querySelector('.pick-location').setAttribute('aria-pressed', String(clinic === row));
  const name = row ? field(row, 'name').value.trim() || 'this clinic' : '';
  message(element('pin-status'), row ? `Click the map to place ${name}. Press Escape to cancel.` :
    'Use coordinates or an address to place a clinic.');
}

function resetResult() {
  result = undefined;
  element('plan-results').hidden = true;
  message(solveStatus, county ? 'Ready to optimize.' : 'Choose a county to start.');
  draw(county, visibleSites());
}

function setCountyOptions() {
  const selected = countyIndex.find(([code]) => code === stateSelect.value);
  countySelect.replaceChildren(new Option('Choose a county', ''),
    ...(selected?.[2] ?? []).map(([code, name]) => new Option(name, code)));
  countySelect.disabled = !selected;
}

async function selectCounty() {
  const request = ++pendingCounty;
  const code = countySelect.value;
  county = undefined;
  modelSelect.options[1].disabled = code !== saltLakeCode;
  if (modelSelect.options[1].disabled) modelSelect.value = 'distance';
  setModel();
  element('solve').disabled = true;
  element('map-empty').hidden = false;
  element('map-empty').textContent = code ? 'Loading county geography…' : 'Choose your service area';
  element('map-heading-note').textContent = 'Select a county to see Census block groups.';
  for (const row of siteRows()) row.querySelector('.pick-location').disabled = true;
  setPinMode();
  resetResult();
  message(element('county-status'), code ? 'Loading the selected county…' : 'Select a county or county equivalent.');
  if (!code) return;

  try {
    const data = (await stateData(code.slice(0, 2)))[code];
    if (request !== pendingCounty) return;
    if (!data?.points.length) throw new Error('This county has no block-group data');
    county = { ...data, name: countySelect.selectedOptions[0].textContent, state: stateSelect.selectedOptions[0].textContent };
    const people = county.points.reduce((sum, [, , population]) => sum + population, 0);
    element('map-heading-note').textContent = `${county.name}, ${county.state}`;
    message(element('county-status'), `${number.format(people)} residents across ${number.format(county.points.length)} block groups in the 2020 Census.`);
    element('map-empty').hidden = true;
    for (const row of siteRows()) row.querySelector('.pick-location').disabled = false;
    await setModel();
  } catch (error) {
    if (request !== pendingCounty) return;
    message(element('county-status'), 'County data could not load. Re-select the county to retry.', true);
    element('map-empty').textContent = 'County map unavailable';
    console.error(error);
  }
}

function geocode(address) {
  return new Promise((resolve, reject) => {
    const callback = `daentraGeocode${crypto.randomUUID().replaceAll('-', '')}`;
    const script = document.createElement('script');
    const url = new URL('https://geocoding.geo.census.gov/geocoder/locations/onelineaddress');
    url.search = new URLSearchParams({ address, benchmark: 'Public_AR_Current', format: 'jsonp', callback });
    const timer = setTimeout(() => finish(null), 12000);
    function finish(result) {
      clearTimeout(timer);
      delete window[callback];
      script.remove();
      if (result) resolve(result.result?.addressMatches?.[0]);
      else reject(new Error('The U.S. Census address lookup is unavailable'));
    }
    window[callback] = finish;
    script.onerror = () => finish(null);
    script.src = url;
    document.head.append(script);
  });
}

async function lookup(row, button) {
  const address = field(row, 'address').value.trim();
  const status = row.querySelector('.address-status');
  const originalLat = field(row, 'lat').value;
  const originalLon = field(row, 'lon').value;
  status.hidden = false;
  if (!address) {
    message(status, 'Enter a street address with city and state or ZIP code.', true);
    field(row, 'address').focus();
    return;
  }
  button.disabled = true;
  message(status, 'Looking up this address…');
  try {
    const match = await geocode(address);
    if (address !== field(row, 'address').value.trim()) {
      message(status, 'Address changed. Look up the new address when ready.');
      return;
    }
    if (originalLat !== field(row, 'lat').value || originalLon !== field(row, 'lon').value) return;
    if (!match) {
      message(status, 'No matching address. Check the street and ZIP, or use coordinates.', true);
      return;
    }
    field(row, 'lat').value = match.coordinates.y.toFixed(5);
    field(row, 'lon').value = match.coordinates.x.toFixed(5);
    message(status, match.matchedAddress);
    resetResult();
  } catch (error) {
    message(status, 'Address lookup is unavailable. You can enter coordinates or place the clinic on the map.', true);
  } finally {
    button.disabled = false;
  }
}

function updateClinicLabels() {
  const rows = siteRows();
  element('add-site').disabled = rows.length >= maxClinics;
  for (const [index, row] of rows.entries()) {
    row.querySelector('legend').textContent = `Clinic ${index + 1}`;
    updateClinicSummary(row, index);
    row.querySelector('.remove-site').disabled = rows.length === 1;
    row.querySelector('.remove-site').setAttribute('aria-label', `Remove clinic ${index + 1}`);
  }
}

function updateClinicSummary(row, index = siteRows().indexOf(row)) {
  const name = field(row, 'name').value.trim() || `Clinic ${index + 1}`;
  const start = field(row, 'start').value;
  const end = field(row, 'end').value;
  row.querySelector('summary').textContent = start && end ? `${name} · ${formatTime(parseTime(start))}–${formatTime(parseTime(end))}` : name;
}

function addSite(site = {}) {
  const row = element('clinic-template').content.firstElementChild.cloneNode(true);
  const { available = [0, 1, 2, 3, 4], collapsed = false, ...fields } = site;
  row.open = !collapsed;
  for (const [key, value] of Object.entries(fields)) field(row, key).value = value;
  for (const [index, day] of days.entries()) {
    const label = document.createElement('label');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.value = index;
    input.checked = available.includes(index);
    input.setAttribute('aria-label', day);
    label.append(input, day.slice(0, 3));
    row.querySelector('.clinic-days div').append(label);
  }
  row.querySelector('.remove-site').addEventListener('click', () => {
    if (placing === row) setPinMode();
    row.remove();
    updateClinicLabels();
    resetResult();
  });
  const pin = row.querySelector('.pick-location');
  pin.disabled = !county;
  pin.addEventListener('click', () => {
    if (placing === row) setPinMode();
    else {
      setPinMode(row);
      element('county-map').scrollIntoView({ block: 'center' });
    }
  });
  const addressButton = row.querySelector('.geocode');
  addressButton.addEventListener('click', () => lookup(row, addressButton));
  clinicList.append(row);
  updateClinicLabels();
  return row;
}

function parseTime(value) {
  const [hours, minutes] = value.split(':').map(Number);
  return hours * 60 + minutes;
}

function readSite(row, index) {
  const name = field(row, 'name').value.trim();
  const location = coordinates(row);
  const start = parseTime(field(row, 'start').value);
  const end = parseTime(field(row, 'end').value);
  const available = Array.from(row.querySelectorAll('.clinic-days input:checked'), input => Number(input.value));
  if (!name || !location) throw new Error(`Enter a name and coordinates for clinic ${index + 1}.`);
  if (start >= end) throw new Error(`Closing time must be after opening time for ${name}.`);
  if (!available.length) throw new Error(`Select at least one available day for ${name}.`);
  return { ...location, name, start, end, days: available, fixed: field(row, 'type').value === 'fixed' };
}

function formatTime(value) {
  return clock.format(new Date(value * 60000));
}

function showResult() {
  const isTransit = transitMode();
  const tbody = element('schedule');
  tbody.replaceChildren();
  for (const [index, day] of days.entries()) {
    const row = tbody.insertRow();
    const heading = document.createElement('th');
    heading.scope = 'row';
    heading.textContent = day;
    row.append(heading);
    const cell = row.insertCell();
    const stops = result.plan[index];
    if (stops.length === 0) {
      cell.textContent = 'No van shift';
      cell.className = 'no-shift';
    }
    for (const stop of stops) {
      const entry = document.createElement('span');
      entry.textContent = `${stop.name} · ${formatTime(stop.start)}–${formatTime(stop.end)}`;
      cell.append(entry);
    }
  }
  element('resident-days').textContent = number.format(result.added);
  element('reach-label').textContent = isTransit ? 'Added household-days' : 'Added resident-days';
  element('people-label').textContent = isTransit ? 'Households gaining access' : 'Residents gaining access';
  element('residents').textContent = number.format(isTransit ? result.households : result.residents);
  element('hours-used').textContent = number.format(result.minutes / 60);
  element('export').disabled = !result.minutes;
  const difference = isTransit ? result.added - result.baselineAdded : 0;
  const baseline = isTransit ? ` ${number.format(result.baselineAdded)} added household-days in the illustrative baseline (${number.format(result.baselineMinutes / 60)} van-hours). This plan ${difference === 0 ? 'matches that reach' : `adds ${number.format(Math.abs(difference))} ${difference > 0 ? 'more' : 'fewer'} household-days`}.` : '';
  element('result-summary').textContent = result.minutes ? `Optimal under the entered limits and coverage model.${baseline}` :
    'No eligible shifts fit the budget and add access under these inputs.';
  const routing = element('routing-summary');
  routing.hidden = !isTransit;
  routing.textContent = isTransit ? `Routing coverage includes ${number.format(result.coverage.knownOrigins)} of ${number.format(result.coverage.totalOrigins)} block groups.` : '';
  element('plan-results').hidden = false;
  draw(isTransit ? { ...county, points: result.points } : county, visibleSites(), result);
  message(solveStatus, 'Plan calculated.');
  element('result-heading').focus();
}

function csvCell(value) {
  const text = String(value);
  const safe = typeof value === 'string' && /^[=+\-@\t\r]/.test(text) ? `'${text}` : text;
  return `"${safe.replaceAll('"', '""')}"`;
}

function hhmm(minutes) {
  return `${String(Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}`;
}

element('export').addEventListener('click', () => {
  if (!result?.minutes) return;
  const rows = [['Day', 'Service date', 'Clinic', 'Start local', 'End local', 'Latitude', 'Longitude'],
    ...result.plan.flatMap((stops, index) => stops.map(stop => [days[index], result.dates?.[index] ?? '',
      stop.name, hhmm(stop.start), hhmm(stop.end), stop.lat, stop.lon]))];
  const link = document.createElement('a');
  const url = URL.createObjectURL(new Blob([rows.map(row => row.map(csvCell).join(',')).join('\r\n') + '\r\n'], { type: 'text/csv' }));
  link.href = url;
  link.download = `daentra-${countySelect.value}-weekly-plan.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

function runTransit(sites) {
  const choices = [], fixed = [];
  for (const row of sites) {
    const entrance = matchSaltLakeSite(transitData, row.lat, row.lon);
    if (!entrance) throw new Error(`${row.name} is outside the four mapped pilot entrances. Use Distance screening for a new location.`);
    if (row.days.some(day => day >= transitData.dates.length)) {
      throw new Error('The transit study covers Monday to Friday. Choose weekdays to use this study.');
    }
    const shifts = row.days.map(day => ({ site: entrance.id, day, start: row.start, end: row.end }));
    (row.fixed ? fixed : choices).push(...shifts);
  }
  return optimizeSaltLake(transitData, { choices, fixed, vans: selectedVans(), budget: selectedBudget(),
    shifts: element('shifts').valueAsNumber, weighting: element('weighting').value });
}

form.addEventListener('submit', event => {
  event.preventDefault();
  if (!county) return;
  try {
    const sites = siteRows().map(readSite);
    if (sites.every(site => site.fixed)) throw new Error('Add at least one mobile stop.');
    result = transitMode() ? runTransit(sites) : optimize(county.points, sites, { vans: selectedVans(),
      budget: selectedBudget(), radius: Number(element('radius').value) });
    showResult();
  } catch (error) {
    message(solveStatus, error.message, true);
  }
});
form.addEventListener('input', event => {
  const clinic = event.target.closest('.clinic-entry');
  if (clinic) updateClinicSummary(clinic);
  if (event.target.matches('[data-field="lat"], [data-field="lon"]')) {
    event.target.closest('.clinic-fields').querySelector('.address-status').hidden = true;
  }
  resetResult();
});
form.addEventListener('invalid', event => {
  const row = event.target.closest('.clinic-entry');
  if (row) row.open = true;
}, true);
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && placing) setPinMode();
});
stateSelect.addEventListener('change', () => {
  setCountyOptions();
  selectCounty();
});
countySelect.addEventListener('change', selectCounty);
modelSelect.addEventListener('change', setModel);
element('add-site').addEventListener('click', () => {
  field(addSite(), 'name').focus();
  resetResult();
});

element('load-example').addEventListener('click', async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    stateSelect.value = '49';
    setCountyOptions();
    countySelect.value = saltLakeCode;
    modelSelect.value = 'distance';
    await selectCounty();
    if (!county || countySelect.value !== saltLakeCode) return;
    modelSelect.value = 'transit';
    if (!await setModel()) return;

    const groups = new Map();
    for (const [type, shifts] of [['mobile', transitData.candidate], ['fixed', transitData.fixed]]) {
      for (const { site, day, start, end } of shifts) {
        const key = `${type}/${site}/${start}/${end}`;
        const entry = groups.get(key) ?? { type, site, start: hhmm(start), end: hhmm(end), available: [] };
        entry.available.push(day);
        groups.set(key, entry);
      }
    }
    clinicList.replaceChildren();
    for (const { site, ...row } of groups.values()) {
      const entrance = transitData.sites.find(entry => entry.id === site);
      addSite({ ...row, name: entrance.name, lat: entrance.lat, lon: entrance.lon, collapsed: true });
    }
    element('vans').value = '1';
    element('budget').value = '21';
    element('shifts').value = '4';
    element('weighting').value = 'without_vehicle';
    form.requestSubmit();
  } finally {
    button.disabled = false;
  }
});

addSite();
readData('index').then(index => {
  countyIndex = index;
  for (const [code, name] of index) stateSelect.add(new Option(name, code));
  stateSelect.disabled = false;
  element('load-example').disabled = false;
  message(element('county-status'), 'Choose any 2020 Census county or county equivalent in the 50 states and D.C.');
}).catch(error => {
  message(element('county-status'), 'The county list could not load. Refresh the page to retry.', true);
  console.error(error);
});
