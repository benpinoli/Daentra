const colors = { down: '#bc695b', neutral: '#e1e5df', up: '#3b9e7d', unknown: '#888a90' };

export function accessMap(canvas, onOrigin) {
  const ctx = canvas.getContext('2d');
  let shapes = [], sites = new Map(), changes = new Map(), stops = [], fixed = [], bounds = null, selected = null;
  let zoom = 1, panX = 0, panY = 0, transform = null, drag = null;

  function setCoverage(coverage) {
    const center = coverage.sites[0];
    const ratio = Math.max(0.1, Math.cos(center.lat * Math.PI / 180));
    const project = ([lon, lat]) => [(((lon - center.lon + 540) % 360) - 180) * ratio, center.lat - lat];
    bounds = [Infinity, Infinity, -Infinity, -Infinity];
    function point(value) {
      const [x, y] = project(value);
      bounds[0] = Math.min(bounds[0], x);
      bounds[1] = Math.min(bounds[1], y);
      bounds[2] = Math.max(bounds[2], x);
      bounds[3] = Math.max(bounds[3], y);
      return [x, y];
    }
    sites = new Map(coverage.sites.map(site => [site.id, point([site.lon, site.lat])]));
    shapes = coverage.origins.map(origin => {
      const shape = new Path2D();
      for (const ring of origin.rings || []) {
        ring.forEach((coords, index) => {
          const [x, y] = point(coords);
          if (index === 0) shape.moveTo(x, y);
          else shape.lineTo(x, y);
        });
        shape.closePath();
      }
      return { id: origin.id, shape, dot: !origin.rings?.length && origin.point ? point(origin.point) : null };
    });
    selected = null;
    recenter();
  }

  function color(id) {
    const delta = changes.get(id);
    if (delta === null) return colors.unknown;
    if (delta > 0) return colors.up;
    if (delta < 0) return colors.down;
    return colors.neutral;
  }

  function draw() {
    const width = canvas.clientWidth, height = canvas.clientHeight;
    if (!bounds || !width || !height) return;
    const pixels = Math.min(devicePixelRatio || 1, 2);
    const w = Math.round(width * pixels), h = Math.round(height * pixels);
    if (canvas.width !== w) canvas.width = w;
    if (canvas.height !== h) canvas.height = h;
    ctx.setTransform(pixels, 0, 0, pixels, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const [left, top, right, bottom] = bounds;
    const scale = zoom * Math.min((width - 28) / Math.max(0.001, right - left),
      (height - 28) / Math.max(0.001, bottom - top));
    const tx = width / 2 - (left + right) * scale / 2 + panX;
    const ty = height / 2 - (top + bottom) * scale / 2 + panY;
    transform = { scale, tx, ty };
    ctx.translate(tx, ty);
    ctx.scale(scale, scale);
    let outline;
    for (const item of shapes) {
      const { id, dot, shape } = item;
      ctx.fillStyle = color(id);
      if (dot) {
        ctx.beginPath();
        ctx.arc(...dot, 2.8 / scale, 0, Math.PI * 2);
        ctx.fill();
      } else {
        ctx.fill(shape, 'evenodd');
        ctx.strokeStyle = '#8fa59b';
        ctx.lineWidth = 0.65 / scale;
        ctx.stroke(shape);
      }
      if (id === selected) outline = item;
    }
    if (outline) {
      ctx.strokeStyle = '#142d27';
      ctx.lineWidth = 2 / scale;
      if (outline.dot) {
        ctx.beginPath();
        ctx.arc(...outline.dot, 5 / scale, 0, Math.PI * 2);
        ctx.stroke();
      } else ctx.stroke(outline.shape);
    }
    ctx.setTransform(pixels, 0, 0, pixels, 0, 0);
    for (const [id, point] of sites) {
      const active = stops.includes(id), stationary = fixed.includes(id);
      const x = point[0] * scale + tx, y = point[1] * scale + ty;
      ctx.beginPath();
      ctx.arc(x, y, active ? 9 : 5, 0, Math.PI * 2);
      ctx.fillStyle = active ? '#253b99' : stationary ? '#076450' : 'white';
      ctx.fill();
      ctx.lineWidth = active || stationary ? 2 : 1.25;
      ctx.strokeStyle = active || stationary ? 'white' : '#4d6258';
      ctx.stroke();
      if (active) {
        ctx.strokeStyle = 'white';
        ctx.lineWidth = 1;
        ctx.strokeRect(x - 4, y - 2.5, 8, 4.5);
        for (const dx of [-2.5, 2.5]) {
          ctx.beginPath();
          ctx.arc(x + dx, y + 3.5, 1, 0, Math.PI * 2);
          ctx.fillStyle = 'white';
          ctx.fill();
        }
      }
    }
  }

  canvas.addEventListener('pointerdown', event => {
    canvas.setPointerCapture(event.pointerId);
    drag = { x: event.clientX, y: event.clientY, startX: panX, startY: panY };
  });
  canvas.addEventListener('pointermove', event => {
    if (!drag) return;
    panX = drag.startX + event.clientX - drag.x;
    panY = drag.startY + event.clientY - drag.y;
    draw();
  });
  canvas.addEventListener('pointercancel', () => { drag = null; });
  canvas.addEventListener('pointerup', event => {
    if (!drag) return;
    const moved = Math.hypot(event.clientX - drag.x, event.clientY - drag.y);
    drag = null;
    if (moved >= 5 || !transform) return;
    const box = canvas.getBoundingClientRect();
    const { scale, tx, ty } = transform;
    const x = (event.clientX - box.left - tx) / scale, y = (event.clientY - box.top - ty) / scale;
    ctx.save();
    ctx.resetTransform();
    const hit = shapes.find(({ shape, dot }) => dot
      ? Math.hypot(x - dot[0], y - dot[1]) * scale < 7
      : ctx.isPointInPath(shape, x, y, 'evenodd'));
    ctx.restore();
    if (hit) onOrigin(hit.id);
  });
  new ResizeObserver(draw).observe(canvas);

  function recenter() {
    zoom = 1;
    panX = panY = 0;
    draw();
  }

  return {
    setCoverage, recenter,
    zoom(factor) { zoom = Math.max(0.5, Math.min(30, zoom * factor)); draw(); },
    select(id) { selected = id; draw(); },
    setChanges(items) { changes = new Map(items.map(({ id, before, after }) => [id, before === null ? null : after - before])); draw(); },
    showStops(mobile, clinics) { stops = mobile; fixed = clinics; draw(); },
  };
}
