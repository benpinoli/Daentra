import { loadDenverData } from '../denver/data.mjs';
import { pathsFor } from '../denver/map.mjs';
import { districts, specialists } from './model.mjs';

export const colors = ['#234ac8', '#7846aa', '#087769'];

export async function createSpecialistMap(canvas) {
  const data = await loadDenverData();
  const context = canvas.getContext('2d');
  const background = document.createElement('canvas');
  const backdrop = background.getContext('2d');
  if (!context || !backdrop) throw new Error('Canvas is unavailable');

  const blocks = pathsFor(data.groups.flatMap(group => group[4]));
  const highways = pathsFor(data.highways, false);
  let width, height, scale;
  let assignment = [];
  let progress = 1;

  function resize() {
    ({ width, height } = canvas.getBoundingClientRect());
    const dpi = Math.min(window.devicePixelRatio || 1, 2);
    scale = Math.min(width / 1510, height / 1110);
    canvas.width = background.width = Math.max(1, Math.round(width * dpi));
    canvas.height = background.height = Math.max(1, Math.round(height * dpi));
    context.setTransform(dpi, 0, 0, dpi, 0, 0);
    backdrop.setTransform(dpi, 0, 0, dpi, 0, 0);
    backdrop.fillStyle = '#edf2fb';
    backdrop.fillRect(0, 0, width, height);
    backdrop.save();
    backdrop.translate(width / 2, height / 2);
    backdrop.scale(scale, scale);
    backdrop.fillStyle = '#dfe8f5';
    backdrop.fill(blocks, 'evenodd');
    backdrop.strokeStyle = '#f9fbff';
    backdrop.lineWidth = .85 / scale;
    backdrop.stroke(blocks);
    backdrop.strokeStyle = '#a3b2ce';
    backdrop.lineWidth = 1.35 / scale;
    backdrop.stroke(highways);
    backdrop.restore();
    render();
  }

  const project = ({ x, y }) => [width / 2 + x * scale, height / 2 + y * scale];

  function label(text, x, y) {
    context.font = '650 12px system-ui';
    context.textAlign = 'center';
    context.textBaseline = 'middle';
    context.lineWidth = 3;
    context.lineJoin = 'round';
    context.strokeStyle = '#f9fbff';
    context.strokeText(text, x, y);
    context.fillStyle = '#162647';
    context.fillText(text, x, y);
  }

  function render() {
    if (!width || !height) return;
    context.drawImage(background, 0, 0, width, height);

    for (const [index, district] of assignment.entries()) {
      const [x, y] = project(specialists[index]);
      const [endX, endY] = project(districts[district]);
      const middleX = (x + endX) / 2;
      const middleY = (y + endY) / 2 - 12;
      context.beginPath();
      context.moveTo(x, y);
      context.quadraticCurveTo(middleX, middleY, endX, endY);
      context.strokeStyle = '#fff';
      context.lineWidth = 5;
      context.stroke();
      context.strokeStyle = colors[index];
      context.lineWidth = 2.4;
      context.setLineDash([6, 4]);
      context.stroke();
      context.setLineDash([]);

      if (progress > 0 && progress < 1) {
        // Follow the same quadratic curve as the assignment line.
        const t = progress * progress * (3 - 2 * progress);
        const startWeight = (1 - t) ** 2;
        const middleWeight = 2 * (1 - t) * t;
        const endWeight = t ** 2;
        context.beginPath();
        context.arc(startWeight * x + middleWeight * middleX + endWeight * endX,
          startWeight * y + middleWeight * middleY + endWeight * endY, 5.5, 0, 2 * Math.PI);
        context.fillStyle = colors[index];
        context.fill();
        context.lineWidth = 2;
        context.strokeStyle = '#fff';
        context.stroke();
      }
    }

    for (const [index, district] of districts.entries()) {
      const [x, y] = project(district);
      const specialist = assignment.indexOf(index);
      context.beginPath();
      context.arc(x, y, 6, 0, 2 * Math.PI);
      context.fillStyle = specialist < 0 ? '#fff' : colors[specialist];
      context.fill();
      context.strokeStyle = specialist < 0 ? '#5a7099' : '#fff';
      context.lineWidth = 2;
      context.stroke();
      label(`${district.name} clinic`, x, y + 16);
    }

    for (const [index, base] of specialists.entries()) {
      const [x, y] = project(base);
      context.fillStyle = '#fff';
      context.fillRect(x - 6, y - 6, 12, 12);
      context.fillStyle = colors[index];
      context.fillRect(x - 4, y - 4, 8, 8);
      label(`${base.name} base`, x, y - 14);
    }
  }

  new ResizeObserver(resize).observe(canvas);
  resize();
  return (nextAssignment, nextProgress = 1) => {
    assignment = nextAssignment;
    progress = nextProgress;
    render();
  };
}
