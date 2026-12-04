import { setupWeekPlayback } from '../week-playback.mjs';
import { colors, createSpecialistMap } from './map.mjs';
import { days, districts, optimize, specialists } from './model.mjs';

const canvas = document.querySelector('#week-map');
const status = document.querySelector('#week-map-status');
const assignments = document.querySelector('#week-assignments');
const { schedule } = optimize('access', 1);
let draw;

function showDay(day) {
  canvas.setAttribute('aria-label', `${days[day]} specialist assignments on a Denver map. The assignments are listed below.`);
  assignments.replaceChildren(...schedule[day].map((district, index) => {
    const row = document.createElement('li');
    const dot = document.createElement('i');
    dot.setAttribute('aria-hidden', 'true');
    row.style.setProperty('--assignment-color', colors[index]);
    const text = document.createElement('div');
    const name = document.createElement('strong');
    const destination = document.createElement('span');
    name.textContent = specialists[index].name;
    destination.textContent = `${districts[district].name} clinic`;
    text.append(name, destination);
    row.append(dot, text);
    return row;
  }));
}

const enable = setupWeekPlayback({
  mapFrame: document.querySelector('#week-map-frame'),
  play: document.querySelector('#week-play'),
  weekdayButtons: [...document.querySelectorAll('[data-weekday]')],
  transitionDuration: 1900,
  showDay,
  drawDay: (day, previousDay, progress) => draw(schedule[day], progress),
});

createSpecialistMap(canvas).then(render => {
  draw = render;
  status.hidden = true;
  enable();
}).catch(error => {
  status.textContent = 'Map unavailable. The assignments are listed below.';
  console.error(error);
});
