import { accessMap } from './map.mjs';

const element = id => document.getElementById(id);
const format = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 });
const dayFormat = new Intl.DateTimeFormat(undefined, { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' });
const dayLabel = day => dayFormat.format(new Date(day + 'T00:00:00Z'));
const clock = minute => String(Math.floor(minute / 60)).padStart(2, '0') + ':' + String(minute % 60).padStart(2, '0');
const minutes = value => value.split(':').reduce((hours, part) => 60 * hours + Number(part), 0);
const listOption = (value, label) => new Option(label, value);
let token = '', account, program, job, displayed, displayedDigest, serial = 0, busy = false;
const map = accessMap(element('map'), inspectOrigin);

function message(text, error = false) {
  element('status').textContent = text;
  element('status').classList.toggle('error', error);
}

function failure(error) { message(error.message, true); }
function endpoint() { return '/api/programs/' + element('program').value; }

async function request(path, options = {}) {
  const headers = { Authorization: 'Bearer ' + token, ...options.headers };
  if (options.body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch(path, { ...options, headers });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail = Array.isArray(body.detail) ? body.detail.map(item => item.msg).join(' · ') : body.detail;
    throw new Error(detail || 'Request failed (' + response.status + ')');
  }
  return response;
}

async function json(path, options) {
  return (await request(path, options)).json();
}

function setBusy(value) {
  busy = value;
  element('optimize').disabled = value || account?.role === 'viewer';
}

function addWindow(start = '', end = '') {
  const row = document.createElement('div');
  row.className = 'window';
  for (const [label, value] of [['Start', start], ['End', end]]) {
    const field = document.createElement('label');
    field.textContent = label;
    const input = document.createElement('input');
    input.type = 'time';
    input.value = value;
    input.step = program.coverage.grid.step * 60;
    input.required = true;
    field.append(input);
    row.append(field);
  }
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'quiet';
  remove.textContent = '×';
  remove.setAttribute('aria-label', 'Remove this time window');
  remove.addEventListener('click', () => row.remove());
  row.append(remove);
  element('windows').append(row);
}

function configureForm() {
  const { program: config, coverage } = program;
  const denver = coverage.name === 'Denver Health public-data study';
  element('windows').replaceChildren();
  if (denver) {
    addWindow('08:00', '13:15');
    addWindow('11:45', '17:00');
  }
  element('vans').value = Math.max(1, ...coverage.dates.map(day => config.published.filter(shift => shift.date === day).length));
  element('shifts').value = config.published.length || 1;
  const baselineMinutes = config.published.reduce((sum, shift) => sum + shift.end - shift.start, 0);
  const firstSlot = config.candidate_hours[0];
  element('hours').value = (baselineMinutes || firstSlot.end - firstSlot.start) / 60;
  element('budget').value = 'exact';
  element('daily').value = element('locked').value = element('floors').value = '';
  element('weights').value = denver ? 'without_vehicle' : 'households';
  const hasVehicleEstimate = coverage.origins.every(origin => origin.without_vehicle !== null);
  element('weights').options[1].disabled = !hasVehicleEstimate;
  const slots = new Set(config.candidate_hours.map(shift => shift.site));
  const required = element('sites');
  required.querySelectorAll('label').forEach(label => label.remove());
  for (const site of coverage.sites.filter(item => slots.has(item.id))) {
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.value = site.id;
    box.checked = denver;
    const label = document.createElement('label');
    label.className = 'check';
    label.append(box, site.name);
    required.append(label);
  }
  element('program-config').value = JSON.stringify(config, null, 2);
}

function putCoverage(coverage, digest) {
  displayed = coverage;
  displayedDigest = digest;
  element('day').replaceChildren(...coverage.dates.map(day => listOption(day, dayLabel(day))));
  element('areas').replaceChildren(listOption('', 'Choose an area'), ...Array.from(
    new Set(coverage.origins.map(origin => origin.area))).sort((a, b) => a.localeCompare(b)).map(area => listOption(area, area)));
  element('mode').textContent = coverage.travel_minutes + '-minute trip · ' +
    (coverage.mode === 'walk_transit' ? 'Walking and scheduled transit' : 'Walking');
  element('osm-attribution').hidden = !coverage.sources.streets;
  const sources = Object.entries(coverage.sources).map(([kind, source]) => {
    const entry = document.createElement('li');
    entry.textContent = kind + ' · ' + source;
    return entry;
  });
  element('sources').replaceChildren(...sources);
  map.setCoverage(coverage);
}

async function refreshRuns(path = endpoint()) {
  const current = serial;
  const runs = await json(path + '/runs');
  if (current !== serial) return;
  const choices = runs.map(run => listOption(run.id, new Date(run.created * 1000).toLocaleString() + ' · ' + run.state));
  element('runs').replaceChildren(listOption('', 'Choose a run'), ...choices);
  if (job) element('runs').value = job.id;
}

async function loadProgram() {
  const current = ++serial;
  setBusy(true);
  const data = await json(endpoint());
  if (current !== serial) return;
  program = data;
  job = null;
  element('period').textContent = data.program.treatment + ' · Week of ' + dayLabel(data.coverage.week) +
    ' · ' + data.coverage.timezone;
  configureForm();
  putCoverage(data.coverage, data.program.coverage);
  render();
  setBusy(false);
  await refreshRuns();
}

function readList(id) {
  const value = element(id).value.trim();
  if (!value) return [];
  let list;
  try { list = JSON.parse(value); } catch { throw new Error('Check the JSON entered in the advanced constraints.'); }
  if (!Array.isArray(list)) throw new Error('Advanced constraints must be JSON lists.');
  return list;
}

function scenario() {
  return {
    vans: Number(element('vans').value),
    shifts: element('shifts').value ? Number(element('shifts').value) : null,
    budget_minutes: Math.round(Number(element('hours').value) * 60),
    exact_budget: element('budget').value === 'exact',
    required_sites: [...element('sites').querySelectorAll('input:checked')].map(box => box.value),
    weighting: element('weights').value, coverage: program.program.coverage, program_revision: program.revision,
    windows: [...element('windows').children].map(row => {
      const [start, end] = [...row.querySelectorAll('input')].map(input => minutes(input.value));
      return { start, end };
    }),
    daily_limits: readList('daily'), locked: readList('locked'), access_floors: readList('floors'),
  };
}

function setMetric(id, value, tail = '') {
  element(id).textContent = value === null || value === undefined ? '—' : format.format(value) + tail;
}

function render() {
  const result = job?.result;
  const before = result?.published;
  const after = result?.optimized;
  const baseline = job?.baseline_label || program.program.baseline_label;
  element('baseline-heading').textContent = element('baseline-layer').textContent = baseline;
  setMetric('added', after?.added_household_days);
  setMetric('rate', after?.added_per_van_hour);
  setMetric('used', after ? after.van_minutes / 60 : null);
  const diff = result?.net_household_days;
  element('change').textContent = after ? (diff > 0 ? '+' : '') + format.format(diff) + ' vs. ' + baseline.toLowerCase() : 'Beyond fixed clinics';
  element('previous-rate').textContent = before?.added_per_van_hour != null ?
    format.format(before.added_per_van_hour) + ' ' + baseline.toLowerCase() : baseline + ' and optimized';
  element('previous-hours').textContent = before ? format.format(before.van_minutes / 60) + ' ' + baseline.toLowerCase() : 'Per service week';
  element('known').textContent = after ? format.format(result.coverage.known_households) + ' of ' +
    format.format(result.coverage.total_households) + ' modeled households have known routing coverage.' : '';
  const status = result?.solver_status || job?.state;
  const explanations = {
    optimal: 'Optimal under the modeled constraints.',
    feasible: 'Feasible schedule found before the time limit.',
    infeasible: 'No schedule satisfies these constraints.',
    unknown: 'The optimizer reached its time limit before finding a schedule.',
    queued: 'Waiting for the optimizer.',
    running: 'Solving the scenario.',
  };
  element('run-summary').textContent = job?.approval ? 'Approved by ' + job.approval.approved_by + '.' :
    job?.error || explanations[status] || 'Choose settings and run the optimizer.';
  element('approve').hidden = !after || Boolean(job?.approval) || account.role === 'viewer' ||
    job.program_revision !== program.revision;
  element('export').hidden = !job?.approval;
  const schedule = element('schedule');
  schedule.replaceChildren();
  const names = new Map(displayed.sites.map(site => [site.id, site.name]));
  for (const day of displayed.dates) {
    const row = schedule.insertRow();
    const dayCell = document.createElement('th');
    dayCell.scope = 'row';
    dayCell.textContent = dayLabel(day);
    row.append(dayCell);
    for (const shifts of [before?.shifts || job?.published || program.program.published, after?.shifts]) {
      const cell = row.insertCell();
      const entries = shifts?.filter(shift => shift.date === day);
      if (!entries?.length) cell.textContent = shifts ? 'No van shift' : '—';
      for (const shift of entries || []) {
        const text = document.createElement('span');
        text.textContent = names.get(shift.site) + ' · ' + clock(shift.start) + '–' + clock(shift.end);
        cell.append(text);
      }
    }
  }
  map.setChanges(result?.origins || []);
  updateMap();
  inspectArea();
}

function updateMap() {
  const day = element('day').value;
  const result = job?.result;
  const layer = element('layer').value;
  const planned = result?.[layer]?.shifts || (layer === 'published' ? job?.published || program.program.published : []);
  const shifts = planned.filter(shift => shift.date === day);
  const fixed = job?.fixed || program.program.fixed;
  map.showStops(shifts.map(shift => shift.site), fixed.filter(shift => shift.date === day).map(shift => shift.site));
  const names = new Map(displayed.sites.map(site => [site.id, site.name]));
  element('van-details').textContent = shifts.length ? shifts.map(shift =>
    names.get(shift.site) + ' · ' + clock(shift.start) + '–' + clock(shift.end)).join('  /  ') : 'No van stops to show.';
}

function inspectArea() {
  const name = element('areas').value;
  const area = job?.result?.areas?.find(entry => entry.area === name);
  element('area-details').textContent = area ? [
    name, format.format(area.gained_household_days) + ' gained household-days',
    format.format(area.lost_household_days) + ' lost',
    ...(area.unknown_households ? [format.format(area.unknown_households) + ' households with unknown access'] : []),
  ].join(' · ') : '';
}

function inspectOrigin(id) {
  const origin = displayed.origins.find(item => item.id === id);
  if (!origin) return;
  map.select(id);
  element('areas').value = origin.area;
  const row = job?.result?.origins?.find(item => item.id === id);
  element('area-details').textContent = origin.area + ' · ' + id + (row ?
    (row.before === null ? ' · Access unknown' : ' · ' + row.before + ' to ' + row.after + ' reachable days') : '');
}

async function showRun(path, current) {
  while (current === serial) {
    const row = await json(path);
    if (current !== serial) return;
    const digest = row.manifest.coverage_sha256;
    if (digest !== displayedDigest) {
      const coverage = digest === program.program.coverage ? program.coverage : await json(path + '/coverage');
      if (current !== serial) return;
      putCoverage(coverage, digest);
    }
    job = row;
    render();
    if (row.state === 'finished' || row.state === 'failed') {
      await refreshRuns();
      return;
    }
    await new Promise(resolve => setTimeout(resolve, 550));
  }
}

element('connect-form').addEventListener('submit', async event => {
  event.preventDefault();
  const button = event.currentTarget.querySelector('button');
  button.disabled = true;
  token = element('token').value.trim();
  try {
    const [identity, programs] = await Promise.all([json('/api/account'), json('/api/programs')]);
    if (!programs.length) throw new Error('No planning programs have been configured for this organization.');
    account = identity;
    element('program').replaceChildren(...programs.map(row => listOption(row.id, row.program.name)));
    await loadProgram();
    element('connection').hidden = true;
    element('workspace').hidden = element('account').hidden = false;
    element('program-editor').hidden = account.role !== 'admin';
    element('tenant').textContent = account.tenant;
    element('token').value = '';
    message('');
  } catch (error) {
    token = '';
    failure(error);
  } finally { button.disabled = false; }
});

element('disconnect').addEventListener('click', () => location.reload());
element('program').addEventListener('change', () => loadProgram().catch(failure));
element('add-window').addEventListener('click', () => addWindow());
element('recenter').addEventListener('click', map.recenter);
element('zoom-in').addEventListener('click', () => map.zoom(1.35));
element('zoom-out').addEventListener('click', () => map.zoom(1 / 1.35));
for (const id of ['day', 'layer']) element(id).addEventListener('change', updateMap);
element('areas').addEventListener('change', () => { map.select(null); inspectArea(); });

element('scenario').addEventListener('submit', async event => {
  event.preventDefault();
  if (busy) return;
  const current = ++serial;
  setBusy(true);
  message('Submitting scenario…');
  try {
    const accepted = await json(endpoint() + '/runs', {
      method: 'POST', body: JSON.stringify(scenario()),
      headers: { 'Idempotency-Key': crypto.randomUUID() },
    });
    if (current !== serial) return;
    message('');
    await showRun(accepted.url, current);
  } catch (error) { if (current === serial) failure(error); }
  finally { if (current === serial) setBusy(false); }
});

element('runs').addEventListener('change', async event => {
  if (!event.target.value) return;
  const current = ++serial;
  setBusy(true);
  message('');
  try { await showRun(endpoint() + '/runs/' + event.target.value, current); }
  catch (error) { if (current === serial) failure(error); }
  finally { if (current === serial) setBusy(false); }
});

element('approve').addEventListener('click', async () => {
  const current = serial;
  const run = job;
  const path = endpoint() + '/runs/' + run.id;
  element('approve').disabled = true;
  try {
    await json(path + '/approval', { method: 'POST', body: JSON.stringify({ schedule_digest: run.schedule_digest }) });
    if (current === serial) await showRun(path, current);
  } catch (error) { if (current === serial) failure(error); }
  finally { element('approve').disabled = false; }
});

element('export').addEventListener('click', async () => {
  const id = job.id;
  try {
    const response = await request(endpoint() + '/runs/' + id + '/schedule.csv');
    const file = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = file;
    link.download = 'schedule-' + id + '.csv';
    link.click();
    setTimeout(() => URL.revokeObjectURL(file), 1000);
  } catch (error) { failure(error); }
});

element('program-form').addEventListener('submit', async event => {
  event.preventDefault();
  const current = serial;
  try {
    const update = { expected_revision: program.revision, program: JSON.parse(element('program-config').value) };
    await json(endpoint(), { method: 'PUT', body: JSON.stringify(update) });
    if (current !== serial) return;
    await loadProgram();
    message('Program revision saved.');
  } catch (error) { if (current === serial) failure(error); }
});
