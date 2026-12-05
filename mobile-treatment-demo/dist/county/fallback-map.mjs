const radians = Math.PI / 180;
const lonDelta = (lon, center) => ((lon - center + 540) % 360) - 180;

export function createFallbackMap(canvas, place) {
  const context = canvas.getContext('2d');
  let county;
  let sites = [];
  let result;
  let projection;

  function render() {
    const { width, height } = canvas.getBoundingClientRect();
    if (!width || !height) return;
    const dpi = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * dpi);
    canvas.height = Math.round(height * dpi);
    context.setTransform(dpi, 0, 0, dpi, 0, 0);
    context.fillStyle = '#edf2fd';
    context.fillRect(0, 0, width, height);

    if (!county) {
      projection = undefined;
      return;
    }

    const points = county.points;
    const center = points[0][0];
    const meanLatitude = points.reduce((sum, point) => sum + point[1], 0) / points.length;
    const longitudeScale = Math.max(.1, Math.cos(meanLatitude * radians));
    const vertices = county.rings.length ? county.rings.flat() : points;
    let left = Infinity, right = -Infinity, bottom = Infinity, top = -Infinity;
    for (const [lon, lat] of vertices) {
      const x = lonDelta(lon, center) * longitudeScale;
      left = Math.min(left, x);
      right = Math.max(right, x);
      bottom = Math.min(bottom, lat);
      top = Math.max(top, lat);
    }
    const scale = Math.min((width - 36) / Math.max(.006, right - left), (height - 36) / Math.max(.006, top - bottom));
    const cx = (left + right) / 2;
    const cy = (bottom + top) / 2;
    const project = (lon, lat) => [width / 2 + (lonDelta(lon, center) * longitudeScale - cx) * scale,
      height / 2 - (lat - cy) * scale];
    projection = (x, y) => [lonDelta(center + ((x - width / 2) / scale + cx) / longitudeScale, 0),
      cy - (y - height / 2) / scale];

    context.beginPath();
    for (const ring of county.rings) {
      context.moveTo(...project(...ring[0]));
      for (const vertex of ring.slice(1)) context.lineTo(...project(...vertex));
      context.closePath();
    }
    context.fillStyle = '#f9fbff';
    context.strokeStyle = '#9fb1d2';
    context.lineWidth = 1.4;
    context.fill('evenodd');
    context.stroke();

    for (const [index, [lon, lat, population]] of points.entries()) {
      if (population === 0) continue;
      const [x, y] = project(lon, lat);
      const added = result?.extraDays[index] ?? 0;
      context.beginPath();
      context.arc(x, y, added ? 2 + added / 3 : 1.8, 0, 2 * Math.PI);
      context.fillStyle = added ? '#12917b' : '#879bc0';
      context.fill();
    }

    context.font = '650 12px system-ui';
    context.textBaseline = 'middle';
    context.lineJoin = 'round';
    for (const [i, site] of sites.entries()) {
      const [x, y] = project(site.lon, site.lat);
      if (x < 0 || x > width || y < 0 || y > height) continue;
      context.beginPath();
      context.roundRect(x - 7, y - 7, 14, 14, 3);
      context.fillStyle = site.fixed ? '#9c531c' : '#2149d6';
      context.fill();
      context.strokeStyle = '#fff';
      context.lineWidth = 2;
      context.stroke();
      context.fillStyle = '#182a50';
      context.textAlign = x > width - 110 ? 'right' : 'left';
      const labelX = x > width - 110 ? x - 10 : x + 10;
      const label = site.name || `Clinic ${i + 1}`;
      context.lineWidth = 3;
      context.strokeText(label, labelX, y, 100);
      context.fillText(label, labelX, y, 100);
    }
  }

  canvas.addEventListener('click', event => {
    if (!projection || !canvas.hasAttribute('data-placing')) return;
    const bounds = canvas.getBoundingClientRect();
    place(...projection(event.clientX - bounds.left, event.clientY - bounds.top));
  });
  new ResizeObserver(render).observe(canvas);
  return (nextCounty, nextSites, nextResult) => {
    county = nextCounty;
    sites = nextSites;
    result = nextResult;
    render();
  };
}
