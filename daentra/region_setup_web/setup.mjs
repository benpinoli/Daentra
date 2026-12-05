const element = id => document.getElementById(id);
const templateChoice = element('template');
const setup = element('region-form');
const clinicList = element('clinic-list');
const dates = new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', month: 'long', day: 'numeric', year: 'numeric' });
const weekdays = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const field = (node, name) => node.querySelector(`[data-field="${name}"]`);
let token = '';
let templates = new Map();

function showStatus(id, message, error = false) {
  const status = element(id);
  status.textContent = message;
  status.classList.toggle('error', error);
}

async function request(url, options = {}) {
  const response = await fetch(url, {
    ...options,
    headers: { Authorization: `Bearer ${token}`, Accept: 'application/json', ...options.headers },
  });
  const document = await response.json().catch(() => null);
  if (!response.ok) {
    let detail = document?.detail;
    if (Array.isArray(detail)) detail = detail.map(item => item.msg).slice(0, 3).join(' ');
    throw new Error(detail || `The server returned HTTP ${response.status}.`);
  }
  if (!document) throw new Error('The server returned an empty response.');
  return document;
}

function serviceDays() {
  return templates.get(templateChoice.value)?.weekdays ?? [];
}

function renderDays(window) {
  const days = window.querySelector('.weekdays');
  const previous = [...days.querySelectorAll('input')];
  const selected = new Set(previous.filter(input => input.checked).map(input => Number(input.value)));
  const startWithAll = previous.length === selected.size;
  days.replaceChildren(...serviceDays().map(index => {
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.value = index;
    checkbox.checked = startWithAll || selected.has(index);
    checkbox.setAttribute('aria-label', weekdays[index]);
    const label = document.createElement('label');
    label.append(checkbox, weekdays[index].slice(0, 3));
    return label;
  }));
}

function updateLabels() {
  const rows = [...clinicList.children];
  for (const [index, clinic] of rows.entries()) {
    const name = field(clinic, 'name').value.trim() || `Clinic ${index + 1}`;
    clinic.querySelector('.clinic-title').textContent = name;
    const remove = clinic.querySelector('.remove-clinic');
    remove.disabled = rows.length === 1;
    remove.setAttribute('aria-label', `Remove ${name}`);
    const windows = [...clinic.querySelectorAll('.window')];
    for (const [number, hours] of windows.entries()) {
      hours.querySelector('.window-title').textContent = `Hours ${number + 1}`;
      const removeWindow = hours.querySelector('.remove-window');
      removeWindow.disabled = windows.length === 1;
      removeWindow.setAttribute('aria-label', `Remove hours ${number + 1} for ${name}`);
    }
  }
}

function invalidateSaved() {
  element('saved').hidden = true;
  showStatus('publish-status', '');
}

function addWindow(clinic) {
  const window = element('window-template').content.firstElementChild.cloneNode(true);
  renderDays(window);
  window.querySelector('.remove-window').addEventListener('click', () => {
    window.remove();
    updateLabels();
    invalidateSaved();
    clinic.querySelector('.add-window').focus();
  });
  clinic.querySelector('.window-list').append(window);
  updateLabels();
  return window;
}

function addClinic() {
  const clinic = element('clinic-template').content.firstElementChild.cloneNode(true);
  clinic.querySelector('.add-window').addEventListener('click', () => {
    field(addWindow(clinic), 'kind').focus();
    invalidateSaved();
  });
  clinic.querySelector('.remove-clinic').addEventListener('click', () => {
    clinic.remove();
    updateLabels();
    invalidateSaved();
    element('add-clinic').focus();
  });
  clinicList.append(clinic);
  addWindow(clinic);
  return clinic;
}

function renderTemplate() {
  const template = templates.get(templateChoice.value);
  const counties = Object.values(template.counties ?? {}).join(', ');
  const service = template.weekdays.map(day => weekdays[day].slice(0, 3)).join(', ');
  element('template-details').textContent = [counties, service, template.timezone].filter(Boolean).join(' · ');
  for (const window of clinicList.querySelectorAll('.window')) renderDays(window);
}

function minutes(value) {
  const [hours, mins] = value.split(':').map(Number);
  return hours * 60 + mins;
}

function clinicSlug(name) {
  return name.normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase()
    .replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 80).replace(/-$/g, '');
}

function readClinic(clinic) {
  const name = field(clinic, 'name').value.trim();
  const id = field(clinic, 'id').value.trim() || clinicSlug(name);
  if (!name || !id) throw new Error('Enter a name and a valid ID for each clinic.');
  const lat = field(clinic, 'lat').valueAsNumber;
  const lon = field(clinic, 'lon').valueAsNumber;
  const windows = Array.from(clinic.querySelectorAll('.window')).flatMap(window => {
    const start = minutes(field(window, 'start').value);
    const end = minutes(field(window, 'end').value);
    const kind = field(window, 'kind').value;
    const days = Array.from(window.querySelectorAll('.weekdays input:checked'), input => Number(input.value));
    if (start >= end) throw new Error(`Closing time must follow opening time for ${name}.`);
    if (days.length === 0) throw new Error(`Select at least one day for each set of hours at ${name}.`);
    return days.map(day => ({ day, start, end, kind }));
  });
  const keys = windows.map(({ day, start, end, kind }) => `${day}:${start}:${end}:${kind}`);
  if (new Set(keys).size !== keys.length) throw new Error(`Remove duplicate service hours for ${name}.`);
  return { id, name, lat, lon, windows };
}

element('sign-in').addEventListener('submit', async event => {
  event.preventDefault();
  const button = event.currentTarget.querySelector('button');
  button.disabled = true;
  token = element('access-token').value.trim();
  showStatus('connection-status', 'Signing in…');
  try {
    const available = await request('/api/region-templates');
    if (!available.length) throw new Error('No planning regions are configured for this deployment.');
    templates = new Map(available.map(template => [template.id, template]));
    templateChoice.replaceChildren(...available.map(template => new Option(
      `${template.name} · Week of ${dates.format(new Date(template.week))}`, template.id,
    )));
    renderTemplate();
    addClinic();
    element('access-token').value = '';
    element('connection').hidden = true;
    element('sign-out').hidden = setup.hidden = false;
    showStatus('connection-status', '');
    templateChoice.focus();
  } catch (error) {
    token = '';
    showStatus('connection-status', error.message, true);
  } finally {
    button.disabled = false;
  }
});

element('sign-out').addEventListener('click', () => {
  token = '';
  location.reload();
});
element('add-clinic').addEventListener('click', () => {
  field(addClinic(), 'name').focus();
  invalidateSaved();
});
templateChoice.addEventListener('change', renderTemplate);
setup.addEventListener('input', event => {
  if (event.target.matches('[data-field="name"]')) updateLabels();
  invalidateSaved();
});

setup.addEventListener('submit', async event => {
  event.preventDefault();
  const fields = element('setup-fields');
  const name = element('program-name').value.trim();
  const program = element('program-id').value.trim();
  const revision = element('expected-revision');
  const expected_revision = revision.value ? revision.valueAsNumber : 0;
  element('saved').hidden = true;

  try {
    const clinics = Array.from(clinicList.children, readClinic);
    if (!name) throw new Error('Enter a name for the program.');
    if (new Set(clinics.map(clinic => clinic.id)).size !== clinics.length) throw new Error('Use a unique ID for every clinic.');
    if (!clinics.some(clinic => clinic.windows.some(window => window.kind === 'candidate'))) {
      throw new Error('Enter eligible mobile stop hours for at least one clinic.');
    }
    fields.disabled = element('sign-out').disabled = true;
    showStatus('publish-status', 'Building walking and transit coverage. Keep this tab open.');
    const saved = await request(`/api/region-templates/${encodeURIComponent(templateChoice.value)}/programs/${encodeURIComponent(program)}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, expected_revision, clinics }),
    });
    revision.value = saved.revision;
    element('saved-summary').textContent = `${name} (${saved.id}, revision ${saved.revision}) is available in the schedule planner.`;
    element('saved').hidden = false;
    showStatus('publish-status', '');
    element('saved-heading').focus();
  } catch (error) {
    showStatus('publish-status', error.message, true);
  } finally {
    fields.disabled = element('sign-out').disabled = false;
  }
});
