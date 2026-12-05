import { createFallbackMap } from './fallback-map.mjs';

const BASEMAP_STYLE = 'https://tiles.openfreemap.org/styles/positron';
const LIBRARY = new URL('./maplibre-6.21.0/', import.meta.url);
const NATIONAL_VIEW = { center: [-98.5, 39.5], zoom: 3 };
const dataSource = 'county-overlay';
const mapDeadline = 12000;

const collection = features => ({ type: 'FeatureCollection', features });
const feature = (type, coordinates, properties = {}) => ({
  type: 'Feature', geometry: { type, coordinates }, properties,
});

function overlays(county, result) {
  if (!county) return collection([]);
  const boundary = county.rings.filter(ring => ring.length > 1)
    .map(ring => feature('LineString', ring));
  const points = county.points.flatMap(([lon, lat, population], index) =>
    population > 0 ? [feature('Point', [lon, lat], { added: result?.extraDays[index] ?? 0 })] : []);
  return collection([...boundary, ...points]);
}

function countyBounds(county) {
  const center = county.points[0][0];
  const vertices = county.rings.length ? county.rings.flat() : county.points;
  const bounds = [Infinity, Infinity, -Infinity, -Infinity];
  for (const [lon, lat] of vertices) {
    const longitude = center + ((lon - center + 540) % 360 - 180);
    bounds[0] = Math.min(bounds[0], longitude);
    bounds[1] = Math.min(bounds[1], lat);
    bounds[2] = Math.max(bounds[2], longitude);
    bounds[3] = Math.max(bounds[3], lat);
  }
  return bounds;
}

function loadStylesheet() {
  return new Promise((resolve, reject) => {
    const stylesheet = document.createElement('link');
    stylesheet.rel = 'stylesheet';
    stylesheet.href = new URL('maplibre-gl.css', LIBRARY).href;
    stylesheet.onload = resolve;
    stylesheet.onerror = reject;
    document.head.append(stylesheet);
  });
}

function addOverlayLayers(map) {
  map.addSource(dataSource, { type: 'geojson', data: collection([]) });
  const before = map.getStyle().layers.find(layer => layer.type === 'symbol')?.id;
  map.addLayer({
    id: 'county-boundary-halo', type: 'line', source: dataSource,
    filter: ['==', ['geometry-type'], 'LineString'],
    paint: { 'line-color': '#fff', 'line-width': 4, 'line-opacity': .86 },
  }, before);
  map.addLayer({
    id: 'county-boundary', type: 'line', source: dataSource,
    filter: ['==', ['geometry-type'], 'LineString'],
    paint: { 'line-color': '#345582', 'line-width': 1.6, 'line-dasharray': [2, 1.5] },
  }, before);
  map.addLayer({
    id: 'county-coverage', type: 'circle', source: dataSource,
    filter: ['==', ['geometry-type'], 'Point'],
    paint: {
      'circle-color': ['case', ['>', ['get', 'added'], 0], '#12917b', '#879bc0'],
      'circle-radius': ['case', ['>', ['get', 'added'], 0], ['+', 2.6, ['*', .42, ['get', 'added']]], 2.4],
      'circle-opacity': ['case', ['>', ['get', 'added'], 0], .94, .68],
      'circle-stroke-color': '#fff',
      'circle-stroke-width': ['case', ['>', ['get', 'added'], 0], .65, 0],
    },
  }, before);
}

function pinElement(site, index) {
  const pin = document.createElement('div');
  pin.className = 'county-clinic-pin';
  pin.classList.toggle('is-fixed', site.fixed);
  pin.setAttribute('aria-hidden', 'true');
  const icon = document.createElement('span');
  icon.className = 'county-clinic-pin-icon';
  const label = document.createElement('span');
  label.className = 'county-clinic-pin-label';
  label.textContent = site.name || 'Clinic ' + (index + 1);
  pin.append(icon, label);
  return pin;
}

export function createCountyMap(canvas, place) {
  const fallback = createFallbackMap(canvas, place);
  const frame = canvas.parentElement;
  const surface = document.createElement('div');
  surface.className = 'county-basemap';
  surface.setAttribute('role', 'region');
  surface.setAttribute('aria-label', 'Interactive county map');
  surface.setAttribute('aria-hidden', 'true');
  canvas.after(surface);
  const notice = document.createElement('p');
  notice.className = 'county-map-notice';
  notice.hidden = true;
  notice.setAttribute('role', 'status');
  notice.textContent = 'The street map is unavailable. The county outline and clinic locations are still shown.';
  surface.after(notice);

  let county, result, fittedCounty;
  let drawnCounty, drawnResult;
  let sites = [];
  let markers = [];
  let map, maplibre, timer;
  let interactive = false;
  let unavailable = false;
  const fitButton = document.createElement('button');
  fitButton.type = 'button';
  fitButton.className = 'county-map-fit';
  fitButton.textContent = 'Fit county';
  fitButton.disabled = true;
  fitButton.addEventListener('click', fit);

  function fit() {
    if (!county || !map) return;
    const compact = frame.clientWidth < 480;
    map.fitBounds(countyBounds(county), {
      padding: { top: 48, right: compact ? 36 : 56, bottom: 54, left: compact ? 36 : 56 },
      maxZoom: 14, duration: 0,
    });
  }

  function renderMap() {
    if (county !== drawnCounty || result !== drawnResult) {
      map.getSource(dataSource).setData(overlays(county, result));
      drawnCounty = county;
      drawnResult = result;
    }
    markers.forEach(marker => marker.remove());
    markers = county ? sites.map((site, index) =>
      new maplibre.Marker({ element: pinElement(site, index), anchor: 'bottom' })
        .setLngLat([site.lon, site.lat]).addTo(map)) : [];
    fitButton.disabled = !county;
    if (county && county !== fittedCounty) {
      fit();
      fittedCounty = county;
    }
  }

  function showFallback() {
    if (unavailable) return;
    unavailable = true;
    clearTimeout(timer);
    interactive = false;
    canvas.removeAttribute('aria-hidden');
    surface.setAttribute('aria-hidden', 'true');
    frame.classList.remove('has-basemap');
    if (map) {
      map.remove();
      map = undefined;
    }
    notice.hidden = false;
    fallback(county, sites, result);
  }

  function updatePointer() {
    if (interactive) map.getCanvas().style.cursor = canvas.hasAttribute('data-placing') ? 'crosshair' : '';
  }

  new MutationObserver(updatePointer).observe(canvas, { attributes: true, attributeFilter: ['data-placing'] });

  timer = setTimeout(showFallback, mapDeadline);
  Promise.all([import(new URL('maplibre-gl.mjs', LIBRARY).href), loadStylesheet()])
    .then(([library]) => {
      if (unavailable) return;
      maplibre = library;
      maplibre.setWorkerUrl(new URL('maplibre-gl-worker.mjs', LIBRARY).href);
      map = new maplibre.Map({
        container: surface, style: BASEMAP_STYLE, ...NATIONAL_VIEW,
        attributionControl: { compact: true }, dragRotate: false, maxPitch: 0,
        scrollZoom: false, touchPitch: false, maxZoom: 18,
      });
      map.touchZoomRotate.disableRotation();
      map.getCanvas().setAttribute('aria-label', 'County map. Use arrow keys to pan and plus or minus to zoom.');
      map.addControl(new maplibre.NavigationControl({ showCompass: false }));
      surface.append(fitButton);
      map.on('click', ({ lngLat }) => {
        if (canvas.hasAttribute('data-placing')) place(lngLat.wrap().lng, lngLat.lat);
      });
      map.on('load', () => {
        try {
          addOverlayLayers(map);
          renderMap();
          clearTimeout(timer);
          interactive = true;
          surface.removeAttribute('aria-hidden');
          canvas.setAttribute('aria-hidden', 'true');
          frame.classList.add('has-basemap');
          updatePointer();
        } catch {
          showFallback();
        }
      });
      map.getCanvas().addEventListener('webglcontextlost', showFallback, { once: true });
      new ResizeObserver(() => map?.resize()).observe(surface);
    })
    .catch(showFallback);

  return (nextCounty, nextSites, nextResult) => {
    county = nextCounty;
    sites = nextSites;
    result = nextResult;
    if (interactive) renderMap();
    else fallback(county, sites, result);
  };
}
