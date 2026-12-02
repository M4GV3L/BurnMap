/* BurnScan UI */
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const B = window.BurnScan;
  const C = B.C;

  const PRESETS = [
    { name: 'Central Kalimantan peatlands, Indonesia (2019 haze season) — ~197,000 km²', bbox: [111.5, -3.6, 115.5, 0.4], before: '2019-07-31', after: '2019-10-25', note: 'Very large, crosses the equator and two UTM zones; runs at 160 m. Expect heavy cloud & smoke' },
    { name: 'Ogan Komering Ilir peat fires, South Sumatra (2023)', bbox: [105.2, -3.6, 106.0, -2.9], before: '2023-07-31', after: '2023-10-31', note: 'Peatland fires; runs at 40 m' },
    { name: 'Eaton Fire, California (Jan 2025)', bbox: [-118.19, 34.15, -118.01, 34.26], before: '2025-01-06', after: '2025-01-14', note: 'Official: 14,021 ac / 5,674 ha' },
    { name: 'Palisades Fire, California (Jan 2025)', bbox: [-118.73, 34.02, -118.48, 34.15], before: '2025-01-06', after: '2025-01-14', note: 'Official: 23,448 ac / 9,489 ha' },
    { name: 'Lahaina Fire, Hawaiʻi (Aug 2023)', bbox: [-156.70, 20.86, -156.63, 20.91], before: '2023-08-07', after: '2023-08-12', note: 'Official: ~2,170 ac / ~880 ha; frequent cloud' },
    { name: 'Jasper Fire, Alberta (Jul 2024)', bbox: [-118.25, 52.55, -117.75, 52.95], before: '2024-07-21', after: '2024-08-10', note: 'Official: ~32,700 ha' },
    { name: 'Park Fire, California (Jul 2024) — large', bbox: [-122.05, 39.70, -121.30, 40.45], before: '2024-07-23', after: '2024-08-20', note: 'Official: 429,603 ac / ~173,900 ha; slow (big area)' },
  ];

  /* ---------------------------------------------------------------- model */
  let model = window.BURNSCAN_MODEL;
  function showModel() {
    $('modelInfo').textContent = `${model.name}: ${model.provenance}`;
  }
  showModel();
  $('modelFile').addEventListener('change', async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    try {
      const m = JSON.parse(await f.text());
      for (const k of ['features', 'mean', 'std', 'coef', 'intercept']) if (!(k in m)) throw new Error(`missing "${k}"`);
      m.threshold ??= 0.5; m.name ??= f.name; m.provenance ??= 'custom model';
      model = m; showModel();
    } catch (err) { alert('Invalid model file: ' + err.message); }
  });

  /* ------------------------------------------------------------------ map */
  const map = L.map('map', { zoomControl: true }).setView([-2.5, 118], 5);
  const sat = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {
    maxZoom: 19, attribution: 'Imagery © Esri, Maxar, Earthstar Geographics',
  }).addTo(map);
  const osm = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19, attribution: '© OpenStreetMap contributors',
  });
  L.control.layers({ Satellite: sat, Streets: osm }, null, { position: 'topright' }).addTo(map);
  L.control.scale({ imperial: false }).addTo(map);

  const aoiLayer = L.featureGroup().addTo(map);
  let ring = null;       // [[lon,lat],...]
  let tooBig = false;
  let overlay = null, lookup = null, result = null, aoiRingForResult = null;

  const shapeStyle = { color: '#ff6a3d', weight: 2, fillOpacity: 0.04, dashArray: '5 4' };
  const drawers = {
    box: new L.Draw.Rectangle(map, { shapeOptions: shapeStyle }),
    poly: new L.Draw.Polygon(map, { shapeOptions: shapeStyle, allowIntersection: false, showArea: true }),
  };
  function startDraw(kind) {
    Object.values(drawers).forEach((d) => d.disable());
    $('drawBox').classList.toggle('active', kind === 'box');
    $('drawPoly').classList.toggle('active', kind === 'poly');
    drawers[kind].enable();
  }
  $('drawBox').onclick = () => startDraw('box');
  $('drawPoly').onclick = () => startDraw('poly');
  map.on(L.Draw.Event.DRAWSTOP, () => { $('drawBox').classList.remove('active'); $('drawPoly').classList.remove('active'); });
  map.on(L.Draw.Event.CREATED, (e) => setAoi(e.layer));

  function setAoi(layer) {
    aoiLayer.clearLayers();
    layer.setStyle?.(shapeStyle);
    aoiLayer.addLayer(layer);
    const ll = layer.getLatLngs()[0];
    ring = ll.map((p) => [p.lng, p.lat]);
    const km2 = L.GeometryUtil.geodesicArea(ll) / 1e6;
    tooBig = km2 > B.MAX_AREA_KM2;
    // rough guide; the engine picks the finest overview level that fits in memory
    const res = km2 <= 6000 ? 20 : km2 <= 24000 ? 40 : km2 <= 96000 ? 80 : 160;
    $('aoiInfo').className = tooBig ? 'muted err' : 'muted';
    $('aoiInfo').textContent = tooBig
      ? `Area is ${Math.round(km2).toLocaleString()} km², over the ${B.MAX_AREA_KM2.toLocaleString()} km² limit. Draw a smaller area.`
      : `Area selected: ${Math.round(km2 * 100).toLocaleString()} ha (${km2.toLocaleString(undefined, { maximumFractionDigits: 1 })} km²) · ~${res} m resolution`;
    updateRunState();
  }

  for (const [i, p] of PRESETS.entries()) {
    const o = document.createElement('option');
    o.value = i; o.textContent = p.name;
    $('preset').appendChild(o);
  }
  $('preset').onchange = (e) => {
    const p = PRESETS[e.target.value];
    if (!p) return;
    const [w, s, ee, n] = p.bbox;
    const rect = L.rectangle([[s, w], [n, ee]]);
    setAoi(rect);
    map.fitBounds(rect.getBounds(), { padding: [30, 30] });
    $('before').value = p.before; $('after').value = p.after;
    $('aoiInfo').textContent += ` · ${p.note}`;
    updateRunState();
  };

  $('searchForm').onsubmit = async (e) => {
    e.preventDefault();
    const q = $('search').value.trim();
    if (!q) return;
    try {
      const r = await fetch(`https://nominatim.openstreetmap.org/search?format=json&limit=1&q=${encodeURIComponent(q)}`);
      const [hit] = await r.json();
      if (!hit) return alert('Place not found.');
      const [s, n, w, ee] = hit.boundingbox.map(Number);
      map.fitBounds([[s, w], [n, ee]], { maxZoom: 12 });
    } catch { alert('Place search is unavailable right now.'); }
  };

  /* ---------------------------------------------------------------- dates */
  const today = new Date().toISOString().slice(0, 10);
  $('before').max = today; $('after').max = today;
  ['before', 'after'].forEach((id) => $(id).addEventListener('input', updateRunState));
  function updateRunState() {
    $('run').disabled = !(ring && !tooBig && $('before').value && $('after').value && $('before').value < $('after').value);
  }

  /* ------------------------------------------------------------------ run */
  const logEl = $('log');
  function log(msg, cls) {
    const line = document.createElement('div');
    line.textContent = msg;
    if (cls) line.className = cls;
    logEl.appendChild(line);
    logEl.scrollTop = logEl.scrollHeight;
  }

  let controller = null;
  $('cancel').onclick = () => controller?.abort();

  $('run').onclick = async () => {
    logEl.textContent = '';
    $('results').hidden = true;
    if (overlay) { map.removeLayer(overlay); overlay = null; }
    controller = new AbortController();
    $('run').disabled = true; $('run').textContent = 'Working…'; $('cancel').hidden = false;
    const t0 = performance.now();
    try {
      result = await B.run({
        ring, before: $('before').value, after: $('after').value, model,
        options: {
          windowDays: +$('windowDays').value, maxScenes: +$('maxScenes').value,
          aotThreshold: +$('aotThreshold').value, cloudBuffer: +$('cloudBuffer').value,
          smooth: $('smooth').checked,
        },
        log, signal: controller.signal,
      });
      aoiRingForResult = ring;
      window.__burnscan = result; // handy for debugging in the console
      log(`Finished in ${((performance.now() - t0) / 1000).toFixed(0)} s`);
      lookup = B.makeLookup(result, aoiRingForResult);
      showResults();
    } catch (err) {
      if (err.name === 'AbortError') log('Cancelled.', 'err');
      else { console.error(err); log('Error: ' + err.message, 'err'); }
    } finally {
      $('run').textContent = 'Map burned area'; $('cancel').hidden = true; updateRunState();
    }
  };

  /* -------------------------------------------------------------- results */
  const fmt = (v, d = 0) => v.toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d });
  const currentLayer = () => document.querySelector('input[name=layer]:checked').value;

  function drawOverlay() {
    if (!result) return;
    if (overlay) map.removeLayer(overlay);
    const canvas = B.renderLayer(result, lookup, currentLayer());
    overlay = L.imageOverlay(canvas.toDataURL(), lookup.bounds, { opacity: +$('opacity').value, interactive: false }).addTo(map);
    overlay.getElement()?.style.setProperty('image-rendering', 'pixelated');
    drawLegend();
  }
  document.querySelectorAll('input[name=layer]').forEach((r) => r.addEventListener('change', drawOverlay));
  $('opacity').addEventListener('input', () => overlay?.setOpacity(+$('opacity').value));

  function swatch(rgba, label) {
    return `<span><span class="sw" style="background:rgba(${rgba[0]},${rgba[1]},${rgba[2]},${rgba[3] / 255})"></span>${label}</span>`;
  }
  function drawLegend() {
    const L_ = currentLayer();
    const cls = [[C.CLOUD, 'Cloud / shadow'], [C.SMOKE, 'Smoke / haze'], [C.NODATA, 'No usable imagery'], [C.WATER, 'Water'], [C.SNOW, 'Snow']];
    let html = '';
    if (L_ === 'burn') html += swatch(B.CLASS_RGBA[C.BURNED], 'Burned') + swatch([255, 255, 255, 30], 'Unburned (clear)');
    if (L_ === 'dnbr') {
      const st = B.DNBR_STOPS, lo = st[0][0], hi = st[st.length - 1][0];
      const grad = st.map(([v, c]) => `rgb(${c}) ${(100 * (v - lo) / (hi - lo)).toFixed(1)}%`).join(',');
      html += `<div class="ramp" style="background:linear-gradient(90deg,${grad})"></div>
        <div class="ticks"><span>−0.5 regrowth</span><span>0.1</span><span>0.27 low</span><span>0.66 high</span><span>1.0</span></div>`;
    }
    html += cls.map(([c, l]) => swatch(B.CLASS_RGBA[c], l)).join('');
    $('legend').innerHTML = html;
  }

  function showResults() {
    const s = result.stats;
    $('results').hidden = false;
    $('kBurned').textContent = fmt(s.burnedHa);
    $('kAcres').textContent = `${fmt(s.burnedAcres)} acres · ${fmt(s.burnedPctOfJudged, 1)}% of judged area`;
    $('kObscured').textContent = fmt(s.obscuredPct, 1) + '%';
    $('kObsDetail').textContent = `${fmt(s.obscuredHa)} ha` +
      (s.obscuredPct > 0 ? ` · cloud ${fmt(s.cloudPct, 1)}% · smoke ${fmt(s.smokePct, 1)}% · other ${fmt(s.nodataPct, 1)}%` : '');

    const total = s.counts.reduce((a, b, i) => a + (i ? b : 0), 0) || 1;
    const segs = [[C.BURNED, '#e83e20'], [C.UNBURNED, '#4cc38a'], [C.WATER, '#3c82dc'], [C.CLOUD, '#cdd7e6'], [C.SMOKE, '#a88c6e'], [C.SNOW, '#eef5ff'], [C.NODATA, '#3c3c46']];
    $('coverBar').innerHTML = segs.map(([c, col]) => s.counts[c] ? `<span title="${B.CLASS_NAMES[c]}: ${fmt(100 * s.counts[c] / total, 1)}%" style="width:${100 * s.counts[c] / total}%;background:${col}"></span>` : '').join('');

    $('detail').innerHTML = [
      ['Area analysed', `${fmt(s.aoiHa)} ha`],
      ['Resolution', `${fmt(s.resolution)} m`],
      ['Judged (clear both dates)', `${fmt(s.judgedHa)} ha`],
      ['Water (excluded)', `${fmt(s.waterHa)} ha`],
      ['Sentinel-2 tile(s)', result.tile],
      ['Model', result.model.name],
    ].map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join('');

    const sceneList = (arr) => arr.length
      ? arr.map((x) => `<div>${x.date} · ${x.id} · ${fmt(100 * x.pixels / result.grid.aoiCount, 1)}% of area</div>`).join('')
      : '<div>none — all candidate scenes were obscured</div>';
    $('scenes').innerHTML = `<b>Before</b>${sceneList(result.scenes.pre)}<b>After</b>${sceneList(result.scenes.post)}`;

    drawOverlay();
    map.fitBounds(lookup.bounds, { padding: [30, 30] });
  }

  function download(blob, name) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = name; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }
  const baseName = () => `burnscan_${result.tile}_${result.before}_${result.after}`;
  $('dlClasses').onclick = () => download(B.exportGeoTIFF(result, 'classes'), baseName() + '_classes.tif');
  $('dlDnbr').onclick = () => download(B.exportGeoTIFF(result, 'dnbr'), baseName() + '_dnbr.tif');
  $('dlJson').onclick = () => {
    const out = {
      tile: result.tile, before: result.before, after: result.after,
      aoi: { type: 'Polygon', coordinates: [aoiRingForResult] },
      stats: result.stats, classes: B.CLASS_NAMES, scenes: result.scenes,
      options: result.options, model: result.model,
    };
    download(new Blob([JSON.stringify(out, null, 2)], { type: 'application/json' }), baseName() + '_summary.json');
  };
})();
