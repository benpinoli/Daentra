import { loadDenverData } from './denver/data.mjs';
import { paintVan, pathsFor } from './denver/map.mjs';
import { createPlanner, DEFAULT_WINDOWS, PUBLISHED, WEEKDAYS } from './denver/planner.mjs';
import { setupWeekPlayback } from './week-playback.mjs';

const canvas = document.querySelector('#coverage-map');
const status = document.querySelector('#map-status');
const loss = ['#ebcdc5', '#dba99e', '#c78b80', '#b56c62', '#9c574e'];
const gain = ['#badecf', '#8cbfad', '#70aa97', '#559581', '#387f6a'];
const vanColors = ['#aa4b2b', '#2149d6'];
const clock = new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit', timeZone: 'UTC' });

function colorForChange(change) {
  if (change > 0) return gain[change - 1];
  if (change < 0) return loss[-change - 1];
  return '#e2e8f1';
}

function describeStop(shift, sites) {
  if (!shift) return 'No van shift';
  const time = clock.formatRange(new Date(shift.start * 60_000), new Date(shift.end * 60_000));
  return `${sites[shift.site][0]} · ${time}`;
}

async function loadMap() {
  const data = await loadDenverData();
  const context = canvas.getContext('2d');
  const background = document.createElement('canvas');
  const backdrop = background.getContext('2d');
  if (!context || !backdrop) throw new Error('Canvas is unavailable');

  const planner = createPlanner(data);
  const weights = data.groups.map(group => group[2]);
  const published = planner.evaluate(PUBLISHED, weights);
  const optimized = planner.optimize({ vans: 1, windows: DEFAULT_WINDOWS, requireBoth: true, weights });
  const schedules = [published.schedule, optimized.schedule];
  const areas = data.groups.map(group => pathsFor(group[4]));
  const roads = pathsFor(data.highways, false);
  const stopLabels = [document.querySelector('#published-stop'), document.querySelector('#optimized-stop')];
  let width, height, scale;
  let day = 1;
  let previousDay = day;
  let progress = 1;

  const project = ([, x, y]) => [width / 2 + scale * x, height / 2 + scale * y];

  function resize() {
    ({ width, height } = canvas.getBoundingClientRect());
    if (width === 0 || height === 0) return;
    const dpi = Math.min(window.devicePixelRatio || 1, 2);
    scale = Math.max(width / 1930, height / 1320);
    canvas.width = background.width = Math.round(width * dpi);
    canvas.height = background.height = Math.round(height * dpi);
    context.setTransform(dpi, 0, 0, dpi, 0, 0);
    backdrop.setTransform(dpi, 0, 0, dpi, 0, 0);
    backdrop.fillStyle = '#e9effb';
    backdrop.fillRect(0, 0, width, height);

    backdrop.save();
    backdrop.translate(width / 2, height / 2);
    backdrop.scale(scale, scale);
    backdrop.strokeStyle = '#f9fbff';
    backdrop.lineWidth = .8 / scale;
    for (const [index, area] of areas.entries()) {
      backdrop.fillStyle = colorForChange(optimized.coverageDays[index] - published.coverageDays[index]);
      backdrop.fill(area, 'evenodd');
      backdrop.stroke(area);
    }
    backdrop.strokeStyle = '#fff9';
    backdrop.lineWidth = 1.65 / scale;
    backdrop.stroke(roads);
    backdrop.restore();

    backdrop.font = '650 12px system-ui';
    backdrop.textAlign = 'center';
    backdrop.textBaseline = 'middle';
    backdrop.lineJoin = 'round';
    for (const site of data.sites) {
      const [x, y] = project(site);
      backdrop.beginPath();
      backdrop.arc(x, y, 3, 0, 2 * Math.PI);
      backdrop.fillStyle = '#142452';
      backdrop.fill();
      backdrop.lineWidth = 3;
      backdrop.strokeStyle = '#fff';
      backdrop.strokeText(site[0], x, y + 12);
      backdrop.fillText(site[0], x, y + 12);
    }
    draw();
  }

  function markerAt(scheduleIndex, dayIndex) {
    const [shift] = schedules[scheduleIndex][dayIndex];
    if (!shift) return null;
    const [other] = schedules[1 - scheduleIndex][dayIndex];
    const [x, y] = project(data.sites[shift.site]);
    const offset = other?.site === shift.site ? (scheduleIndex === 0 ? -13 : 13) : 0;
    return { x: x + offset, y: y - 12 };
  }

  function draw() {
    if (!width || !height) return;
    context.drawImage(background, 0, 0, width, height);
    const t = progress * progress * (3 - 2 * progress);
    for (const [index, color] of vanColors.entries()) {
      const current = markerAt(index, day);
      const previous = markerAt(index, previousDay);
      const from = previous ?? current;
      const to = current ?? previous;
      if (!from) continue;
      context.globalAlpha = (previous ? 1 - t : 0) + (current ? t : 0);
      paintVan(context, from.x + (to.x - from.x) * t, from.y + (to.y - from.y) * t, color);
    }
    context.globalAlpha = 1;
  }

  const enable = setupWeekPlayback({
    mapFrame: document.querySelector('#van-map-frame'),
    play: document.querySelector('#van-play'),
    weekdayButtons: [...document.querySelectorAll('#van-days button')],
    initialDay: day,
    transitionDuration: 650,
    showDay(index) {
      canvas.setAttribute('aria-label', `${WEEKDAYS[index]} published and optimized van stops. Map shading shows the change in reachable days over the whole week.`);
      for (const [mode, label] of stopLabels.entries()) {
        label.textContent = describeStop(schedules[mode][index][0], data.sites);
      }
    },
    drawDay(nextDay, fromDay, nextProgress) {
      day = nextDay;
      previousDay = fromDay;
      progress = nextProgress;
      draw();
    },
  });

  new ResizeObserver(resize).observe(canvas);
  resize();
  enable();
  status.hidden = true;
}

loadMap().catch(error => {
  console.error(error);
  status.textContent = 'The map is unavailable. The schedule comparison is below.';
});
