const NEUTRAL = '#dce6dd';
const GAINS = ['#92c8ac', '#4f9d7b', '#287d5f', '#17624a', '#0e4d3b'];
const LOSSES = ['#e7ab97', '#d7836b', '#c0624d', '#a44536', '#873429'];
const VAN_COLOR = '#223c70';

export function paintVan(context, x, y, color = VAN_COLOR) {
  context.save();
  context.translate(x, y);
  context.beginPath();
  context.roundRect(-12, -11, 24, 21, 6);
  context.fillStyle = color;
  context.fill();
  context.lineWidth = 2;
  context.strokeStyle = '#fff';
  context.stroke();

  context.beginPath();
  context.moveTo(-8, 3);
  context.lineTo(-8, -5);
  context.lineTo(3, -5);
  context.lineTo(8, -1);
  context.lineTo(8, 3);
  context.closePath();
  context.lineWidth = 1.25;
  context.stroke();
  context.strokeRect(2, -3, 3, 2);
  context.beginPath();
  context.arc(-5, 4, 1.6, 0, 2 * Math.PI);
  context.moveTo(7, 4);
  context.arc(5.4, 4, 1.6, 0, 2 * Math.PI);
  context.fillStyle = '#fff';
  context.fill();
  context.restore();
}

export function pathsFor(rings, closed = true) {
  const path = new Path2D();
  for (const points of rings) {
    path.moveTo(points[0], points[1]);
    for (let index = 2; index < points.length; index += 2) path.lineTo(points[index], points[index + 1]);
    if (closed) path.closePath();
  }
  return path;
}

function boundingBox(rings) {
  const box = [Infinity, Infinity, -Infinity, -Infinity];
  for (const points of rings) {
    for (let index = 0; index < points.length; index += 2) {
      box[0] = Math.min(box[0], points[index]);
      box[1] = Math.min(box[1], points[index + 1]);
      box[2] = Math.max(box[2], points[index]);
      box[3] = Math.max(box[3], points[index + 1]);
    }
  }
  return box;
}

export function createMap(canvas, data, selectArea) {
  const context = canvas.getContext('2d');
  const popup = document.querySelector('#map-popup');
  const scaleBar = document.querySelector('#map-scale');
  const boundaries = pathsFor(data.boundaries);
  const highways = pathsFor(data.highways, false);
  const shapes = data.groups.map((group, index) => ({
    index, name: group[1], shape: pathsFor(group[4]), box: boundingBox(group[4]),
  }));
  let camera = { x: -10, y: 30, zoom: 1 };
  let dimensions = { width: 1, height: 1, dpi: 1 };
  let results;
  let vans = [];
  let selected = -1;
  let drag;

  const scale = () => Math.max(dimensions.width / 3450, dimensions.height / 1660) * camera.zoom;

  function project(x, y) {
    const s = scale();
    return [(x - camera.x) * s + dimensions.width / 2, (y - camera.y) * s + dimensions.height / 2];
  }

  function unproject(x, y) {
    const s = scale();
    return [camera.x + (x - dimensions.width / 2) / s, camera.y + (y - dimensions.height / 2) / s];
  }

  function render() {
    const { width, height, dpi } = dimensions;
    const s = scale();
    context.setTransform(dpi, 0, 0, dpi, 0, 0);
    context.fillStyle = '#edf1ec';
    context.fillRect(0, 0, width, height);

    context.save();
    context.translate(width / 2, height / 2);
    context.scale(s, s);
    context.translate(-camera.x, -camera.y);
    const min = unproject(0, 0);
    const max = unproject(width, height);
    context.strokeStyle = '#f5f8f4';
    context.lineWidth = .65 / s;
    for (const { index, shape, box } of shapes) {
      if (box[0] > max[0] || box[2] < min[0] || box[1] > max[1] || box[3] < min[1]) continue;
      const delta = results ? results.after[index] - results.before[index] : 0;
      context.fillStyle = delta > 0 ? GAINS[delta - 1] : delta < 0 ? LOSSES[-delta - 1] : NEUTRAL;
      context.fill(shape, 'evenodd');
      context.stroke(shape);
    }
    context.lineWidth = .85 / s;
    context.strokeStyle = '#849b904f';
    context.stroke(boundaries);
    context.strokeStyle = '#fafbf5d4';
    context.lineWidth = 2.6 / s;
    context.stroke(highways);
    context.strokeStyle = '#9baea09a';
    context.lineWidth = .75 / s;
    context.stroke(highways);
    if (selected >= 0) {
      context.lineWidth = 2.35 / s;
      context.strokeStyle = '#253d35';
      context.stroke(shapes[selected].shape);
    }
    context.restore();

    data.sites.forEach(([name, x, y], index) => {
      const [sx, sy] = project(x, y);
      const activeVan = vans.some(van => van.site === index);
      if (activeVan) {
        paintVan(context, sx, sy);
      } else {
        context.beginPath();
        context.arc(sx, sy, 5, 0, 2 * Math.PI);
        context.fillStyle = index === 2 ? '#f9fcf8' : '#173c31';
        context.fill();
        context.strokeStyle = index === 2 ? '#173c31' : '#fff';
        context.lineWidth = 1.7;
        context.stroke();
      }
      context.font = '600 12px Segoe UI, sans-serif';
      context.textBaseline = 'middle';
      context.lineWidth = 3;
      context.lineJoin = 'round';
      context.strokeStyle = '#f8fbf5';
      const labelX = sx + (activeVan ? 16 : 9);
      context.strokeText(name, labelX, sy + 1);
      context.fillStyle = activeVan ? VAN_COLOR : '#18372d';
      context.fillText(name, labelX, sy + 1);
    });

    const miles = [10, 5, 2, 1, .5, .25].find(value => value * 160.934 * s <= 100) ?? .25;
    scaleBar.style.width = `${miles * 160.934 * s}px`;
    scaleBar.textContent = `${miles} mi`;
  }

  function endHover() {
    popup.hidden = true;
    canvas.classList.remove('inspectable');
  }

  function zoom(factor, x = dimensions.width / 2, y = dimensions.height / 2) {
    const [beforeX, beforeY] = unproject(x, y);
    camera.zoom = Math.max(.37, Math.min(7, camera.zoom * factor));
    const [afterX, afterY] = unproject(x, y);
    camera.x += beforeX - afterX;
    camera.y += beforeY - afterY;
    endHover();
    render();
  }

  function findShape(x, y) {
    const [worldX, worldY] = unproject(x, y);
    context.save();
    context.resetTransform();
    const shape = shapes.find(({ shape, box }) => worldX >= box[0] && worldX <= box[2] &&
      worldY >= box[1] && worldY <= box[3] && context.isPointInPath(shape, worldX, worldY, 'evenodd'));
    context.restore();
    return shape;
  }

  function showHover(name, details, x, y) {
    const title = document.createElement('strong');
    title.textContent = name;
    const subtitle = document.createElement('span');
    subtitle.textContent = details;
    popup.replaceChildren(title, subtitle);
    popup.hidden = false;
    popup.style.left = `${Math.max(4, Math.min(x + 12, dimensions.width - popup.offsetWidth - 4))}px`;
    popup.style.top = `${Math.max(4, Math.min(y + 12, dimensions.height - popup.offsetHeight - 4))}px`;
    canvas.classList.add('inspectable');
  }

  function coordinates(event) {
    const bounds = canvas.getBoundingClientRect();
    return [event.clientX - bounds.left, event.clientY - bounds.top];
  }

  function showVanAt(x, y) {
    const activeVan = vans.find(({ site }) => {
      const [, siteX, siteY] = data.sites[site];
      const [sx, sy] = project(siteX, siteY);
      return Math.abs(x - sx) <= 13 && Math.abs(y - sy) <= 12;
    });
    if (!activeVan) return false;
    showHover(data.sites[activeVan.site][0], `${activeVan.source} van stop · ${activeVan.time}`, x, y);
    return true;
  }

  canvas.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0) return;
    canvas.setPointerCapture(event.pointerId);
    drag = { start: coordinates(event), x: camera.x, y: camera.y, moved: false };
  });
  canvas.addEventListener('pointermove', event => {
    if (!event.isPrimary) return;
    const [x, y] = coordinates(event);
    if (drag) {
      const dx = x - drag.start[0];
      const dy = y - drag.start[1];
      if (drag.moved || Math.hypot(dx, dy) > 4) {
        drag.moved = true;
        camera.x = drag.x - dx / scale();
        camera.y = drag.y - dy / scale();
        canvas.classList.add('dragging');
        endHover();
        render();
      }
      return;
    }
    if (showVanAt(x, y)) return;
    const area = findShape(x, y);
    if (area && results) {
      const { index, name } = area;
      showHover(name, `${results.before[index]} → ${results.after[index]} reachable weekdays`, x, y);
    } else endHover();
  });
  canvas.addEventListener('pointerup', event => {
    if (!drag || !event.isPrimary) return;
    const wasDrag = drag.moved;
    drag = undefined;
    canvas.classList.remove('dragging');
    if (!wasDrag) {
      const [x, y] = coordinates(event);
      if (showVanAt(x, y)) return;
      const area = findShape(x, y);
      if (area) selectArea(area.index);
    }
  });
  canvas.addEventListener('pointercancel', () => {
    drag = undefined;
    canvas.classList.remove('dragging');
  });
  canvas.addEventListener('pointerleave', endHover);
  canvas.addEventListener('wheel', event => {
    if (!event.ctrlKey && !event.metaKey) return;
    event.preventDefault();
    zoom(event.deltaY < 0 ? 1.28 : 1 / 1.28, ...coordinates(event));
  }, { passive: false });
  document.querySelector('#zoom-in').addEventListener('click', () => zoom(1.35));
  document.querySelector('#zoom-out').addEventListener('click', () => zoom(1 / 1.35));
  document.querySelector('#recenter').addEventListener('click', () => {
    camera = { x: -10, y: 30, zoom: 1 };
    endHover();
    render();
  });

  new ResizeObserver(() => {
    const { width, height } = canvas.getBoundingClientRect();
    const dpi = Math.min(devicePixelRatio || 1, 2);
    dimensions = { width, height, dpi };
    canvas.width = Math.round(width * dpi);
    canvas.height = Math.round(height * dpi);
    render();
  }).observe(canvas);

  return {
    update(before, after) {
      results = { before, after };
      endHover();
      render();
    },
    showVans(stops) {
      vans = stops;
      endHover();
      render();
    },
    select(index, focus = false) {
      selected = index;
      if (focus && index >= 0) {
        const box = shapes[index].box;
        camera.x = (box[0] + box[2]) / 2;
        camera.y = (box[1] + box[3]) / 2;
        camera.zoom = Math.max(camera.zoom, 1.5);
      }
      endHover();
      render();
    },
  };
}
