import * as THREE from 'three';
import { OrbitControls } from '/static/vendor/OrbitControls.js';
import { GLTFLoader } from '/static/vendor/GLTFLoader.js';

// ---------------------------------------------------------------------------
// Palette (6 Filaments) & Application State
// ---------------------------------------------------------------------------
const SPOOL_COLORS = {
  black:   { hex: '#18181b', label: 'Чёрный',     dark: true  },
  white:   { hex: '#f4f4f5', label: 'Белый',      dark: false },
  brown:   { hex: '#4a2c18', label: 'Орех',       dark: true  },
  emerald: { hex: '#0c6e58', label: 'Изумрудный', dark: true  },
  blue:    { hex: '#2b9ed8', label: 'Голубой',    dark: false },
  red:     { hex: '#d92027', label: 'Красный',    dark: true  },
};

const MAP_STYLES = {
  light: '/static/styles/earth-light.json',
  dark: '/static/styles/earth-dark.json',
};

const SLICE_MAX_MM = 18.8;
const MAX_FRAME_THRESHOLD_MM = 160.0;

const state = {
  centerLat: 59.9440,
  centerLon: 30.3065,
  heartLat: 59.9440,
  heartLon: 30.3065,
  heartPinnedManually: false,
  captureSizeM: 650,
  rotationDeg: 0,
  mapTheme: 'light',
  drawerCollapsed: false,
  fontKey: 'modern',
  frameColor: 'black',
  textColor: 'white',
  markerColor: 'red',
  lastJobId: null,
  lastPreviewPayloadKey: null,
  lastGlbBlobUrl: null,
  exploded: false,
  showA1Bed: false,
  sliceZ: SLICE_MAX_MM,
  nfcSlicePreviewZ: null,
  activeCameraView: 'iso',
  frameCy: -7,
  frameOuterW: 126,
  frameOuterH: 144,
  isSyncingMapCenter: false,
  mobileTab: 'map',
  userOrbited: false,
  lastMarkerKey: '',
};

let previewAbortCtrl = null;
let previewSeq = 0;
let searchAbortCtrl = null;
let searchSeq = 0;
let deferredSearchTimer = null;

const MOBILE_MQ = window.matchMedia('(max-width: 920px)');
function isMobileViewport() {
  return MOBILE_MQ.matches;
}

// ---------------------------------------------------------------------------
// DOM References
// ---------------------------------------------------------------------------
const el = {
  workspace: document.getElementById('workspace'),
  btnToggleDrawer: document.getElementById('btn-toggle-drawer'),
  headerThemeSwitch: document.getElementById('header-theme-switch'),
  mapStyleSwitch: document.getElementById('map-style-switch'),
  btnCompassNorth: document.getElementById('btn-compass-north'),
  compassNeedle: document.getElementById('compass-needle'),

  searchInput: document.getElementById('search-input'),
  btnSearch: document.getElementById('btn-search'),
  searchResults: document.getElementById('search-results'),

  inpCapture: document.getElementById('inp-capture'),
  valCapture: document.getElementById('val-capture'),
  inpRotation: document.getElementById('inp-rotation'),
  inpRotationNum: document.getElementById('inp-rotation-num'),
  btnRotReset: document.getElementById('btn-rot-reset'),
  btnHeartCenter: document.getElementById('btn-heart-center'),
  captureLiveBadge: document.getElementById('capture-live-badge'),
  mapPane: document.getElementById('map-pane'),

  inpTopText: document.getElementById('inp-top-text'),
  inpBottomText: document.getElementById('inp-bottom-text'),
  btnFillCoords: document.getElementById('btn-fill-coords'),
  btnFillDateCoords: document.getElementById('btn-fill-date-coords'),
  fontGrid: document.getElementById('font-grid'),
  inpSubtitleFont: document.getElementById('inp-subtitle-font'),

  presetChips: document.getElementById('preset-chips'),
  swatchesFrame: document.getElementById('swatches-frame'),
  swatchesText: document.getElementById('swatches-text'),
  swatchesMarker: document.getElementById('swatches-marker'),
  swatchRowMarker: document.getElementById('swatch-row-marker'),
  contrastHint: document.getElementById('contrast-hint'),
  inpBackplate: document.getElementById('inp-backplate'),
  inpExcludeMarker: document.getElementById('inp-exclude-marker'),
  rowExcludeMarker: document.getElementById('row-exclude-marker'),
  amsNoteBox: document.getElementById('ams-note-box'),

  markerControls: document.getElementById('marker-controls'),
  inpHeartSize: document.getElementById('inp-heart-size'),
  valHeartSize: document.getElementById('val-heart-size'),
  inpWindowMm: document.getElementById('inp-window-mm'),
  btnSelectMax: document.getElementById('btn-select-max'),
  inpBldgMult: document.getElementById('inp-bldg-mult'),
  valBldgMult: document.getElementById('val-bldg-mult'),
  inpRoadMm: document.getElementById('inp-road-mm'),
  valRoadMm: document.getElementById('val-road-mm'),
  inpMinorPaths: document.getElementById('inp-minor-paths'),

  inpNfcEnabled: document.getElementById('inp-nfc-enabled'),
  nfcControls: document.getElementById('nfc-controls'),
  nfcUnderHeartLabel: document.getElementById('nfc-under-heart-label'),
  nfcPauseBadge: document.getElementById('nfc-pause-badge'),
  nfcIconRow: document.getElementById('nfc-icon-row'),
  inpNfcIcon: document.getElementById('inp-nfc-icon'),
  nfcHint: document.getElementById('nfc-hint'),
  btnNfcInspect: document.getElementById('btn-nfc-inspect'),

  physScale: document.getElementById('phys-scale'),
  physTwoStory: document.getElementById('phys-two-story'),
  physStreet: document.getElementById('phys-street'),
  physBedBadge: document.getElementById('phys-bed-badge'),
  physBedText: document.getElementById('phys-bed-text'),

  btnGenerate: document.getElementById('btn-generate'),
  btnGenerateMobile: document.getElementById('btn-generate-mobile'),
  genSpinner: document.getElementById('gen-spinner'),
  btnDl3mf: document.getElementById('btn-dl-3mf'),
  btnDlZip: document.getElementById('btn-dl-zip'),
  btnDl3mfMobile: document.getElementById('btn-dl-3mf-mobile'),
  btnDlZipMobile: document.getElementById('btn-dl-zip-mobile'),

  mobileTabbar: document.getElementById('mobile-tabbar'),
  mobile3dBadge: document.getElementById('mobile-3d-badge'),
  metaThemeColor: document.getElementById('meta-theme-color'),
  mapTopBar: document.querySelector('.map-top-bar'),
  mapBottomDock: document.querySelector('.map-bottom-dock'),

  viewerContainer: document.getElementById('viewer-3d'),
  viewerOverlay: document.getElementById('viewer-overlay'),
  inpLayerSlice: document.getElementById('inp-layer-slice'),
  btnSliceReset: document.getElementById('btn-slice-reset'),

  btnCamIso: document.getElementById('btn-cam-iso'),
  btnCamFront: document.getElementById('btn-cam-front'),
  btnCamBack: document.getElementById('btn-cam-back'),
  btnCamExplode: document.getElementById('btn-cam-explode'),
  btnBedToggle: document.getElementById('btn-bed-toggle'),
  btnSnapshot: document.getElementById('btn-snapshot'),

  stDims: document.getElementById('st-dims'),
  stObjects: document.getElementById('st-objects'),
  stWeight: document.getElementById('st-weight'),
  stTime: document.getElementById('st-time'),
  stSwaps: document.getElementById('st-swaps'),
  partsLegend: document.getElementById('parts-legend'),
  warningsBox: document.getElementById('warnings-box'),
};

// ---------------------------------------------------------------------------
// Utility Helpers
// ---------------------------------------------------------------------------
function getSelectedValue(name, fallback) {
  const checked = document.querySelector(`input[name="${name}"]:checked`);
  return checked ? checked.value : fallback;
}

function setRadioValue(containerId, name, value) {
  const grp = document.getElementById(containerId);
  if (!grp) return;
  grp.querySelectorAll('.seg-btn').forEach((btn) => {
    const radio = btn.querySelector(`input[name="${name}"]`);
    const match = Boolean(radio && radio.value === value);
    btn.classList.toggle('active', match);
    if (radio) radio.checked = match;
  });
}

function formatSpacesInt(n) {
  return Math.round(n)
    .toString()
    .replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
}

function formatDMS(deg, posHem, negHem) {
  const hem = deg >= 0 ? posHem : negHem;
  const abs = Math.abs(deg);
  const d = Math.floor(abs);
  const mFloat = (abs - d) * 60;
  const m = Math.floor(mFloat);
  const s = Math.round((mFloat - m) * 60);
  const sClamped = s === 60 ? 59 : s;
  return `${d}°${String(m).padStart(2, '0')}'${String(sClamped).padStart(2, '0')}" ${hem}`;
}

function formatTodayDate() {
  const now = new Date();
  const dd = String(now.getDate()).padStart(2, '0');
  const mm = String(now.getMonth() + 1).padStart(2, '0');
  const yyyy = now.getFullYear();
  return `${dd}.${mm}.${yyyy}`;
}

function clamp(val, min, max) {
  return Math.max(min, Math.min(max, val));
}

// ---------------------------------------------------------------------------
// Capture Geometry Math (Exact match with backend geo_processor.py)
// Returns 4 corners in GeoJSON [lon, lat] order: [SW, SE, NE, NW]
// ---------------------------------------------------------------------------
function computeCaptureCornersLngLat(lat, lon, sizeM, rotDeg) {
  const phi = (lat * Math.PI) / 180.0;
  const mPerDegLat = 111132.92 - 559.82 * Math.cos(2 * phi) + 1.175 * Math.cos(4 * phi);
  const mPerDegLon = 111412.84 * Math.cos(phi) - 93.5 * Math.cos(3 * phi);
  const half = sizeM * 0.5;
  const theta = (rotDeg * Math.PI) / 180.0;
  const cosT = Math.cos(theta);
  const sinT = Math.sin(theta);

  // Local metric frame: X east, Y north
  const pts = [
    [-half, -half], // 0: SW
    [half, -half],  // 1: SE
    [half, half],   // 2: NE
    [-half, half],  // 3: NW
  ];

  return pts.map(([x, y]) => {
    const east = x * cosT + y * sinT;
    const north = -x * sinT + y * cosT;
    return [lon + east / mPerDegLon, lat + north / mPerDegLat];
  });
}

function buildCaptureGeoJSON() {
  const corners = computeCaptureCornersLngLat(
    state.centerLat,
    state.centerLon,
    state.captureSizeM,
    state.rotationDeg
  );
  const ring = [...corners, corners[0]];
  const topEdge = [corners[3], corners[2]]; // NW -> NE golden frame-top edge

  return {
    corners,
    squareFc: {
      type: 'FeatureCollection',
      features: [
        {
          type: 'Feature',
          geometry: {
            type: 'Polygon',
            coordinates: [ring],
          },
          properties: {},
        },
      ],
    },
    topEdgeFc: {
      type: 'FeatureCollection',
      features: [
        {
          type: 'Feature',
          geometry: {
            type: 'LineString',
            coordinates: topEdge,
          },
          properties: {},
        },
      ],
    },
    cornersFc: {
      type: 'FeatureCollection',
      features: corners.map((coord, idx) => ({
        type: 'Feature',
        geometry: {
          type: 'Point',
          coordinates: coord,
        },
        properties: { idx },
      })),
    },
  };
}

// ---------------------------------------------------------------------------
// Live Print Physics Card & Map Floating Badge (exact match with backend!)
// ---------------------------------------------------------------------------
function computeFrameDims(windowMm, frameStyle, nfcFront, nfcDiamMm) {
  const isMax = windowMm >= MAX_FRAME_THRESHOLD_MM;
  let side = isMax ? 15.0 : 8.0;
  let top = isMax ? 16.0 : 10.0;
  let bottom = isMax ? 38.0 : 24.0;
  if (frameStyle === 'symmetric_minimal') {
    side = isMax ? 15.0 : 8.5;
    top = isMax ? 20.0 : 14.0;
    bottom = isMax ? 20.0 : 14.0;
  }
  if (nfcFront) {
    bottom = Math.max(bottom, Math.round((nfcDiamMm + 6.0) * 10) / 10);
  }
  const outerW = Math.round((windowMm + side * 2.0) * 100) / 100;
  const outerH = Math.round((windowMm + top + bottom) * 100) / 100;
  const cyFrame = Math.round((top - bottom) * 0.5 * 100) / 100;
  return { side, top, bottom, outerW, outerH, cyFrame };
}

function updateWindowOptionLabels() {
  if (!el.inpWindowMm) return;
  const frameStyle = getSelectedValue('frame_style', 'gallery_minimal');
  const nfcFront = Boolean(
    el.inpNfcEnabled && el.inpNfcEnabled.checked && getSelectedValue('nfc_placement', 'under_heart') === 'front'
  );
  const nfcDiam = Number(getSelectedValue('nfc_diameter', '25')) || 25;
  const names = { 90: 'Компакт', 110: 'Стандарт', 130: 'Крупная' };
  for (const opt of el.inpWindowMm.options) {
    const w = Number(opt.value);
    if (!Number.isFinite(w)) continue;
    const d = computeFrameDims(w, frameStyle, nfcFront, nfcDiam);
    if (w >= MAX_FRAME_THRESHOLD_MM) {
      opt.textContent = `★ ${w} мм — МАКС • ХИТ (${Math.round(d.outerW)}×${Math.round(d.outerH)} мм • стол A1)`;
    } else {
      opt.textContent = `${w} мм — ${names[w] || `${w} мм`} (${Math.round(d.outerW)}×${Math.round(d.outerH)} мм)`;
    }
  }
  if (el.btnSelectMax) {
    const isMaxSelected = Number(el.inpWindowMm.value) >= MAX_FRAME_THRESHOLD_MM;
    el.btnSelectMax.classList.toggle('active', isMaxSelected);
    el.btnSelectMax.setAttribute('aria-pressed', isMaxSelected ? 'true' : 'false');
  }
}

function updatePhysicsAndBadge(serverStats = null) {
  const windowMm = Number(el.inpWindowMm.value) || 110;
  const sizeM = state.captureSizeM;
  const bldgMult = Number(el.inpBldgMult.value) || 1.0;
  const minRoadMm = Number(el.inpRoadMm.value) || 0.85;
  const frameStyle = getSelectedValue('frame_style', 'gallery_minimal');
  const nfcEnabled = Boolean(el.inpNfcEnabled && el.inpNfcEnabled.checked);
  const nfcPlacement = getSelectedValue('nfc_placement', 'under_heart');
  const nfcFront = nfcEnabled && nfcPlacement === 'front';
  const nfcUnderHeart = nfcEnabled && nfcPlacement === 'under_heart';
  const nfcDiam = Number(getSelectedValue('nfc_diameter', '25')) || 25;

  const dims = computeFrameDims(windowMm, frameStyle, nfcFront, nfcDiam);
  state.frameCy = dims.cyFrame;

  const scaleMmPerM = windowMm / sizeM;
  const maxReliefMm = nfcUnderHeart ? 5.2 : 6.2;

  const scaleRatio =
    serverStats && Number.isFinite(serverStats.scale_ratio)
      ? serverStats.scale_ratio
      : Math.round((sizeM * 1000) / windowMm);

  const twoStoryMm =
    serverStats && Number.isFinite(serverStats.two_story_mm)
      ? serverStats.two_story_mm
      : Number(clamp(1.8 + 6.0 * scaleMmPerM * 1.35 * bldgMult, 2.0, maxReliefMm).toFixed(2));

  const streetWidthMm =
    serverStats && Number.isFinite(serverStats.street_width_mm)
      ? serverStats.street_width_mm
      : Number(Math.min(1.5, Math.max(minRoadMm, 5.0 * scaleMmPerM)).toFixed(2));

  const outerW =
    serverStats && Number.isFinite(serverStats.frame_outer_width_mm)
      ? serverStats.frame_outer_width_mm
      : dims.outerW;
  const outerH =
    serverStats && Number.isFinite(serverStats.frame_outer_height_mm)
      ? serverStats.frame_outer_height_mm
      : dims.outerH;

  state.frameOuterW = outerW;
  state.frameOuterH = outerH;
  updateSliceGuideScale();

  const fitsA1 =
    serverStats && typeof serverStats.fits_a1_bed === 'boolean'
      ? serverStats.fits_a1_bed
      : outerW <= 250 && outerH <= 250;

  if (el.physScale) el.physScale.textContent = `1:${formatSpacesInt(scaleRatio)}`;
  if (el.physTwoStory) el.physTwoStory.textContent = `${twoStoryMm.toFixed(2)} мм`;
  if (el.physStreet) el.physStreet.textContent = `${streetWidthMm.toFixed(2)} мм`;

  if (el.physBedBadge && el.physBedText) {
    el.physBedBadge.classList.toggle('bed-ok', fitsA1);
    el.physBedBadge.classList.toggle('bed-warn', !fitsA1);
    el.physBedText.textContent = fitsA1
      ? 'Помещается на стол A1 (256×256 мм)'
      : `Превышает стол A1 (${Math.round(outerW)}×${Math.round(outerH)} мм)`;
  }

  if (el.captureLiveBadge) {
    const kmStr = (sizeM / 1000).toFixed(2);
    el.captureLiveBadge.textContent = `${kmStr} × ${kmStr} км · ${windowMm} × ${windowMm} мм · 1:${formatSpacesInt(scaleRatio)}`;
  }

  updateWindowOptionLabels();
}

// ---------------------------------------------------------------------------
// MapLibre GL 2D/2.5D Studio Map (Zero Flags, 60 FPS Capture Square)
// ---------------------------------------------------------------------------
const maplibregl = window.maplibregl;

const map = new maplibregl.Map({
  container: 'map',
  style: MAP_STYLES[state.mapTheme],
  center: [state.centerLon, state.centerLat],
  zoom: window.innerWidth <= 520 ? 13.85 : 14.6,
  pitch: 0,
  bearing: 0,
  attributionControl: false,
  antialias: true,
});

function createCornerSquareImage() {
  const size = 18;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, size, size);
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(1, 1, size - 2, size - 2);
  ctx.fillStyle = '#00ae42';
  ctx.fillRect(3.5, 3.5, size - 7, size - 7);
  return ctx.getImageData(0, 0, size, size);
}

function ensureCaptureLayers() {
  if (!map.hasImage('mf-corner-sq')) {
    map.addImage('mf-corner-sq', createCornerSquareImage(), { pixelRatio: 2 });
  }

  const geo = buildCaptureGeoJSON();

  if (!map.getSource('capture-square-src')) {
    map.addSource('capture-square-src', {
      type: 'geojson',
      data: geo.squareFc,
    });
  }
  if (!map.getSource('capture-top-edge-src')) {
    map.addSource('capture-top-edge-src', {
      type: 'geojson',
      data: geo.topEdgeFc,
    });
  }
  if (!map.getSource('capture-corners-src')) {
    map.addSource('capture-corners-src', {
      type: 'geojson',
      data: geo.cornersFc,
    });
  }

  if (!map.getLayer('capture-square-fill')) {
    map.addLayer({
      id: 'capture-square-fill',
      type: 'fill',
      source: 'capture-square-src',
      paint: {
        'fill-color': '#00ae42',
        'fill-opacity': state.mapTheme === 'dark' ? 0.14 : 0.10,
      },
    });
  }

  if (!map.getLayer('capture-square-halo')) {
    map.addLayer({
      id: 'capture-square-halo',
      type: 'line',
      source: 'capture-square-src',
      paint: {
        'line-color': state.mapTheme === 'dark' ? '#090b0e' : '#ffffff',
        'line-width': 4.6,
        'line-opacity': 0.65,
      },
    });
  }

  if (!map.getLayer('capture-square-outline')) {
    map.addLayer({
      id: 'capture-square-outline',
      type: 'line',
      source: 'capture-square-src',
      paint: {
        'line-color': '#00ae42',
        'line-width': 2.5,
      },
    });
  }

  if (!map.getLayer('capture-top-edge-line')) {
    map.addLayer({
      id: 'capture-top-edge-line',
      type: 'line',
      source: 'capture-top-edge-src',
      layout: {
        'line-cap': 'round',
      },
      paint: {
        'line-color': '#eab308',
        'line-width': 3.6,
      },
    });
  }

  if (!map.getLayer('capture-corners-sym')) {
    map.addLayer({
      id: 'capture-corners-sym',
      type: 'symbol',
      source: 'capture-corners-src',
      layout: {
        'icon-image': 'mf-corner-sq',
        'icon-size': 1.0,
        'icon-allow-overlap': true,
        'icon-ignore-placement': true,
        'icon-rotation-alignment': 'map',
        'icon-rotate': state.rotationDeg,
      },
    });
  }
}

// Custom Draggable MapLibre Marker
function buildMarkerSvg(style, hex) {
  const stroke = hex.toLowerCase() === '#f4f4f5' ? '#18181b' : '#ffffff';
  if (style === 'pin_minimal') {
    return `<svg viewBox="0 0 32 38" width="32" height="38" aria-hidden="true">
      <path d="M16 2C9.37 2 4 7.37 4 14c0 8.5 12 21 12 21s12-12.5 12-21c0-6.63-5.37-12-12-12z" fill="${hex}" stroke="${stroke}" stroke-width="2.2"/>
      <circle cx="16" cy="14" r="4.5" fill="${stroke}"/>
    </svg>`;
  }
  return `<svg viewBox="0 0 34 34" width="34" height="34" aria-hidden="true">
    <path d="M17 30.2l-2.1-1.9C7.4 21.5 2.6 17.1 2.6 11.7 2.6 7.3 6 3.8 10.4 3.8c2.5 0 4.9 1.2 6.6 3.1 1.7-1.9 4.1-3.1 6.6-3.1 4.4 0 7.8 3.5 7.8 7.9 0 5.4-4.8 9.8-12.3 16.6L17 30.2z" fill="${hex}" stroke="${stroke}" stroke-width="2.2" stroke-linejoin="round"/>
  </svg>`;
}

const markerDom = document.createElement('div');
markerDom.className = 'mf-map-marker';
markerDom.innerHTML = buildMarkerSvg('heart_modern', SPOOL_COLORS[state.markerColor].hex);

const mapMarker = new maplibregl.Marker({
  element: markerDom,
  draggable: true,
  anchor: 'bottom',
})
  .setLngLat([state.heartLon, state.heartLat])
  .addTo(map);

mapMarker.on('drag', () => {
  const ll = mapMarker.getLngLat();
  state.heartLat = ll.lat;
  state.heartLon = ll.lng;
  state.heartPinnedManually = true;
});

mapMarker.on('dragend', () => {
  const ll = mapMarker.getLngLat();
  state.heartLat = ll.lat;
  state.heartLon = ll.lng;
  state.heartPinnedManually = true;
});

function positionFloatingBadge(corners) {
  if (!el.captureLiveBadge || !el.mapPane) return;
  const paneRect = el.mapPane.getBoundingClientRect();
  if (paneRect.width < 10 || paneRect.height < 10) return;

  let minX = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;

  for (const coord of corners) {
    const pt = map.project(coord);
    if (pt.x < minX) minX = pt.x;
    if (pt.x > maxX) maxX = pt.x;
    if (pt.y > maxY) maxY = pt.y;
  }

  let topLimit = 98;
  if (el.mapTopBar) {
    const topRect = el.mapTopBar.getBoundingClientRect();
    if (topRect.height > 0) {
      topLimit = Math.max(76, topRect.bottom - paneRect.top + 8);
    }
  }

  let bottomLimit = paneRect.height - 118;
  if (el.mapBottomDock) {
    const dockRect = el.mapBottomDock.getBoundingClientRect();
    if (dockRect.height > 0) {
      bottomLimit = Math.max(topLimit + 10, dockRect.top - paneRect.top - 42);
    }
  }

  const badgeHalfW = Math.min(130, paneRect.width * 0.44);
  const centerX = clamp((minX + maxX) * 0.5, badgeHalfW, paneRect.width - badgeHalfW);
  const badgeTop = clamp(maxY + 6, topLimit, bottomLimit);

  el.captureLiveBadge.style.left = `${Math.round(centerX)}px`;
  el.captureLiveBadge.style.top = `${Math.round(badgeTop)}px`;
}

function refreshCaptureOverlay(options = {}) {
  const skipPhysics = Boolean(options && options.skipPhysics);
  if (!state.heartPinnedManually) {
    state.heartLat = state.centerLat;
    state.heartLon = state.centerLon;
  }

  const geo = buildCaptureGeoJSON();

  const sqSrc = map.getSource('capture-square-src');
  const topSrc = map.getSource('capture-top-edge-src');
  const corSrc = map.getSource('capture-corners-src');

  if (sqSrc) sqSrc.setData(geo.squareFc);
  if (topSrc) topSrc.setData(geo.topEdgeFc);
  if (corSrc) corSrc.setData(geo.cornersFc);

  if (map.getLayer('capture-corners-sym')) {
    map.setLayoutProperty('capture-corners-sym', 'icon-rotate', state.rotationDeg);
  }

  // Sync marker visibility, position, and style/color (avoid rebuilding SVG 60x/sec on pan)
  const mStyle = getSelectedValue('marker_style', 'heart_modern');
  const markerVisible = mStyle !== 'none';
  markerDom.style.display = markerVisible ? 'grid' : 'none';
  if (el.markerControls) {
    el.markerControls.classList.toggle('hidden', !markerVisible);
  }
  if (el.swatchRowMarker) {
    el.swatchRowMarker.classList.toggle('hidden', !markerVisible);
  }
  if (el.rowExcludeMarker) {
    el.rowExcludeMarker.classList.toggle('hidden', !markerVisible);
  }
  if (markerVisible) {
    const hex = (SPOOL_COLORS[state.markerColor] || SPOOL_COLORS.red).hex;
    const mKey = `${mStyle}:${hex}`;
    if (state.lastMarkerKey !== mKey) {
      markerDom.innerHTML = buildMarkerSvg(mStyle, hex);
      state.lastMarkerKey = mKey;
    }
    mapMarker.setLngLat([state.heartLon, state.heartLat]);
  }

  positionFloatingBadge(geo.corners);
  if (!skipPhysics) {
    updatePhysicsAndBadge();
  }
}

map.on('style.load', () => {
  ensureCaptureLayers();
  refreshCaptureOverlay({ skipPhysics: true });
});

map.on('dragstart', () => {
  state.isSyncingMapCenter = false;
});

map.on('moveend', () => {
  state.isSyncingMapCenter = false;
});

map.on('move', () => {
  if (!state.isSyncingMapCenter) {
    const c = map.getCenter();
    state.centerLat = c.lat;
    state.centerLon = c.lng;
  }
  refreshCaptureOverlay({ skipPhysics: true });
  if (el.compassNeedle) {
    el.compassNeedle.style.transform = `rotate(${-map.getBearing()}deg)`;
  }
});

map.on('click', (e) => {
  if (e.originalEvent && e.originalEvent.target && e.originalEvent.target.closest('.mf-map-marker')) {
    return;
  }
  const mStyle = getSelectedValue('marker_style', 'heart_modern');
  if (mStyle === 'none') return;
  state.heartLat = e.lngLat.lat;
  state.heartLon = e.lngLat.lng;
  state.heartPinnedManually = true;
  refreshCaptureOverlay();
});

function setMapTheme(theme) {
  const normalized = theme === 'dark' ? 'dark' : 'light';
  if (state.mapTheme === normalized && document.documentElement.dataset.theme === normalized) {
    return;
  }
  state.mapTheme = normalized;
  document.documentElement.dataset.theme = normalized;
  if (el.metaThemeColor) {
    el.metaThemeColor.setAttribute('content', normalized === 'dark' ? '#16191e' : '#ffffff');
  }

  document.querySelectorAll('[data-map-theme]').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.mapTheme === normalized);
  });

  map.setStyle(MAP_STYLES[normalized]);
  updateThreeThemeLights();
}

// ---------------------------------------------------------------------------
// Three.js 3D Preview Studio + Virtual Bambu A1 Bed + Vertical Layer Slicer
// ---------------------------------------------------------------------------
const scene = new THREE.Scene();

const camera = new THREE.PerspectiveCamera(34, 1, 1, 2400);
camera.position.set(145, -110, 310);

const renderer = new THREE.WebGLRenderer({
  antialias: true,
  alpha: true,
  preserveDrawingBuffer: true,
});
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.06;
renderer.localClippingEnabled = true;
el.viewerContainer.appendChild(renderer.domElement);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.08;
controls.target.set(0, -6, 8);
controls.update();
controls.addEventListener('start', () => {
  state.userOrbited = true;
});

// Horizontal Clipping Plane for Vertical Layer Slicer (Z-up)
const sliceClipPlane = new THREE.Plane(new THREE.Vector3(0, 0, -1), SLICE_MAX_MM);

// Studio Lightbox Illumination
const hemiLight = new THREE.HemisphereLight(0xffffff, 0xc7c3b8, 1.15);
scene.add(hemiLight);

const keyLight = new THREE.DirectionalLight(0xfffaf0, 2.0);
keyLight.position.set(110, 140, 230);
keyLight.castShadow = true;
keyLight.shadow.mapSize.set(2048, 2048);
keyLight.shadow.camera.near = 20;
keyLight.shadow.camera.far = 720;
const shadowBounds = 210;
keyLight.shadow.camera.left = -shadowBounds;
keyLight.shadow.camera.right = shadowBounds;
keyLight.shadow.camera.top = shadowBounds;
keyLight.shadow.camera.bottom = -shadowBounds;
keyLight.shadow.bias = -0.0005;
keyLight.shadow.normalBias = 0.025;
scene.add(keyLight);

const fillLight = new THREE.DirectionalLight(0xe2e8f0, 0.85);
fillLight.position.set(-140, -50, 150);
scene.add(fillLight);

const backRimLight = new THREE.DirectionalLight(0xfffaf0, 1.15);
backRimLight.position.set(-60, 80, -210);
scene.add(backRimLight);

function updateThreeThemeLights() {
  const isDark = state.mapTheme === 'dark';
  hemiLight.intensity = isDark ? 1.0 : 1.15;
  wallPlane.material.opacity = isDark ? 0.28 : 0.14;
}

// Gallery Wall Shadow Catcher
const wallPlane = new THREE.Mesh(
  new THREE.PlaneGeometry(820, 820),
  new THREE.ShadowMaterial({ opacity: 0.14 })
);
wallPlane.position.z = -0.35;
wallPlane.receiveShadow = true;
scene.add(wallPlane);

// Virtual Textured 256×256 mm Bambu Lab A1 Build Plate with FRONT Label
function createBambuA1PlateTexture() {
  const size = 1024;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');

  // Textured PEI charcoal base
  ctx.fillStyle = '#23262c';
  ctx.fillRect(0, 0, size, size);

  // Subtle PEI micro-grain
  ctx.fillStyle = 'rgba(255,255,255,0.025)';
  for (let i = 0; i < 4200; i += 1) {
    const gx = (i * 197.3) % size;
    const gy = (i * 353.7) % size;
    ctx.fillRect(gx, gy, 2, 2);
  }

  const pxPerMm = size / 256.0;

  // 10 mm minor grid
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.07)';
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let mm = 0; mm <= 256; mm += 10) {
    const p = mm * pxPerMm;
    ctx.moveTo(p, 0);
    ctx.lineTo(p, size);
    ctx.moveTo(0, p);
    ctx.lineTo(size, p);
  }
  ctx.stroke();

  // 50 mm major grid
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.16)';
  ctx.lineWidth = 1.6;
  ctx.beginPath();
  for (let mm = 0; mm <= 256; mm += 50) {
    const p = mm * pxPerMm;
    ctx.moveTo(p, 0);
    ctx.lineTo(p, size);
    ctx.moveTo(0, p);
    ctx.lineTo(size, p);
  }
  ctx.stroke();

  // Center crosshair
  ctx.strokeStyle = 'rgba(0, 174, 66, 0.35)';
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(size / 2, 26);
  ctx.lineTo(size / 2, size - 54);
  ctx.moveTo(26, size / 2);
  ctx.lineTo(size - 26, size / 2);
  ctx.stroke();

  // Outer perimeter frame
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.42)';
  ctx.lineWidth = 4;
  ctx.strokeRect(4, 4, size - 8, size - 8);

  // Corner green accent brackets
  ctx.strokeStyle = '#00ae42';
  ctx.lineWidth = 5;
  const cLen = 34;
  const corners = [
    [10, 10, 1, 1],
    [size - 10, 10, -1, 1],
    [10, size - 10, 1, -1],
    [size - 10, size - 10, -1, -1],
  ];
  for (const [cx, cy, dx, dy] of corners) {
    ctx.beginPath();
    ctx.moveTo(cx + dx * cLen, cy);
    ctx.lineTo(cx, cy);
    ctx.lineTo(cx, cy + dy * cLen);
    ctx.stroke();
  }

  // Top subtle plate specification
  ctx.fillStyle = 'rgba(255, 255, 255, 0.42)';
  ctx.font = '600 20px Inter, Segoe UI, sans-serif';
  ctx.textAlign = 'center';
  ctx.fillText('BAMBU LAB A1 • TEXTURED PEI • 256 × 256 MM', size / 2, 42);

  // Crisp FRONT label on bottom (-Y) edge
  ctx.fillStyle = '#00ae42';
  ctx.fillRect(size / 2 - 90, size - 50, 180, 34);
  ctx.fillStyle = '#ffffff';
  ctx.font = '800 22px Inter, Segoe UI, sans-serif';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText('▲  FRONT  ▲', size / 2, size - 33);

  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 8;
  return tex;
}

const a1BedGroup = new THREE.Group();
const a1BedTex = createBambuA1PlateTexture();
const a1PlateMesh = new THREE.Mesh(
  new THREE.BoxGeometry(256, 256, 2.0),
  [
    new THREE.MeshStandardMaterial({ color: 0x1b1e23, roughness: 0.7 }),
    new THREE.MeshStandardMaterial({ color: 0x1b1e23, roughness: 0.7 }),
    new THREE.MeshStandardMaterial({ color: 0x1b1e23, roughness: 0.7 }),
    new THREE.MeshStandardMaterial({ color: 0x1b1e23, roughness: 0.7 }),
    new THREE.MeshStandardMaterial({ map: a1BedTex, roughness: 0.78, metalness: 0.12 }), // +Z top surface
    new THREE.MeshStandardMaterial({ color: 0x171a1f, roughness: 0.8 }),
  ]
);
a1PlateMesh.position.z = -1.06;
a1PlateMesh.receiveShadow = true;
a1BedGroup.add(a1PlateMesh);
a1BedGroup.position.set(0, -6, 0);
a1BedGroup.visible = false;
scene.add(a1BedGroup);

// Translucent Green Slice Indicator Plane (visible only while slicing)
const sliceGuideMesh = new THREE.Mesh(
  new THREE.PlaneGeometry(1, 1),
  new THREE.MeshBasicMaterial({
    color: 0x00ae42,
    transparent: true,
    opacity: 0.11,
    side: THREE.DoubleSide,
    depthWrite: false,
  })
);
const sliceGuideBorder = new THREE.LineSegments(
  new THREE.EdgesGeometry(new THREE.PlaneGeometry(1, 1)),
  new THREE.LineBasicMaterial({ color: 0x00ae42, transparent: true, opacity: 0.8 })
);
sliceGuideMesh.add(sliceGuideBorder);
sliceGuideMesh.visible = false;
scene.add(sliceGuideMesh);

function updateSliceGuideScale() {
  const w = (state.frameOuterW || 126) + 32;
  const h = (state.frameOuterH || 144) + 32;
  sliceGuideMesh.scale.set(w, h, 1);
}
updateSliceGuideScale();

// Snapshot Lightbox Gradient
function createLightboxBgTexture() {
  const canvas = document.createElement('canvas');
  canvas.width = 512;
  canvas.height = 512;
  const ctx = canvas.getContext('2d');
  const grad = ctx.createRadialGradient(256, 215, 20, 256, 256, 360);
  grad.addColorStop(0, '#f4f2ed');
  grad.addColorStop(1, '#e1ded6');
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 512, 512);
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}
const snapshotBgTexture = createLightboxBgTexture();

let modelRoot = new THREE.Group();
scene.add(modelRoot);

const gltfLoader = new GLTFLoader();

function getFrameYCenter() {
  return Number.isFinite(state.frameCy) ? state.frameCy : -7;
}

function getPortraitCamScale() {
  return camera.aspect < 0.92 ? clamp(0.96 / camera.aspect, 1.0, 1.6) : 1.0;
}

function applyCameraPreset(viewKey) {
  const yCenter = getFrameYCenter();
  const s = getPortraitCamScale();
  const maxDim = Math.max(state.frameOuterW || 126, state.frameOuterH || 144);
  const fScale = clamp(maxDim / 144.0, 0.92, 1.85);
  const k = s * fScale;
  if (viewKey === 'front') {
    camera.position.set(0, yCenter, 340 * k);
    controls.target.set(0, yCenter, 8);
    setActiveCameraBtn('front');
  } else if (viewKey === 'back') {
    camera.position.set(85 * k, -24 * k, -300 * k);
    controls.target.set(0, yCenter, 8);
    setActiveCameraBtn('back');
  } else if (viewKey === 'bed') {
    const bScale = maxDim > 180 ? 1.18 : 1.0;
    const kb = s * bScale;
    camera.position.set(195 * kb, -205 * kb, 340 * kb);
    controls.target.set(0, yCenter, 4);
    setActiveCameraBtn('bed');
  } else {
    camera.position.set(145 * k, -110 * k, 310 * k);
    controls.target.set(0, yCenter, 8);
    setActiveCameraBtn('iso');
  }
  controls.update();
}

function resizeViewer() {
  const w = el.viewerContainer.clientWidth || 500;
  const h = el.viewerContainer.clientHeight || 400;
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  renderer.setSize(w, h);
  if (!state.userOrbited) {
    applyCameraPreset(state.activeCameraView || 'iso');
  }
}

// Observe layout resizes (drawer collapse, window resize) for BOTH MapLibre & Three.js
const resizeObserver = new ResizeObserver(() => {
  resizeViewer();
  map.resize();
  refreshCaptureOverlay({ skipPhysics: true });
});
if (el.viewerContainer) resizeObserver.observe(el.viewerContainer);
if (el.mapPane) resizeObserver.observe(el.mapPane);
resizeViewer();

function animate() {
  requestAnimationFrame(animate);
  if (document.hidden || (isMobileViewport() && state.mobileTab !== 'viewer')) {
    return;
  }
  controls.update();
  wallPlane.visible = !state.showA1Bed && camera.position.z >= 0;
  a1BedGroup.position.y = getFrameYCenter();
  renderer.render(scene, camera);
}
animate();

function matchesPartPrefix(obj, prefix) {
  if (!obj) return false;
  const ownName = obj.name || '';
  const parentName = (obj.parent && obj.parent.name) || '';
  return ownName.startsWith(prefix) || parentName.startsWith(prefix);
}

function isNfcGhostObject(obj) {
  return matchesPartPrefix(obj, 'NFC_Ghost');
}

function applyExplodedState() {
  const nfcPlace = getSelectedValue('nfc_placement', 'under_heart');
  modelRoot.traverse((obj) => {
    if (!obj.isMesh) return;
    if (obj.userData.origZ === undefined) {
      obj.userData.origZ = obj.position.z;
    }
    if (!state.exploded) {
      obj.position.z = obj.userData.origZ;
    } else if (matchesPartPrefix(obj, 'Frame_Backplate')) {
      obj.position.z = obj.userData.origZ - 52;
    } else if (matchesPartPrefix(obj, 'Map_')) {
      obj.position.z = obj.userData.origZ - 26;
    } else if (matchesPartPrefix(obj, 'Heart_Pin')) {
      obj.position.z = obj.userData.origZ + 28;
    } else if (matchesPartPrefix(obj, 'Frame_NFC_Plate') || matchesPartPrefix(obj, 'Frame_NFC_Text')) {
      obj.position.z = obj.userData.origZ + 34;
    } else if (isNfcGhostObject(obj)) {
      if (nfcPlace === 'under_heart') {
        obj.position.z = obj.userData.origZ - 26;
      } else if (nfcPlace === 'front') {
        obj.position.z = obj.userData.origZ + 18;
      } else {
        obj.position.z = obj.userData.origZ - 39;
      }
    } else {
      obj.position.z = obj.userData.origZ;
    }
  });
}

function resetLayerSlice() {
  state.sliceZ = SLICE_MAX_MM;
  if (el.inpLayerSlice) el.inpLayerSlice.value = String(SLICE_MAX_MM);
  applyLayerSlice();
}

function disposeObject3D(root) {
  if (!root) return;
  const texKeys = [
    'map', 'normalMap', 'roughnessMap', 'metalnessMap',
    'emissiveMap', 'aoMap', 'alphaMap', 'bumpMap', 'envMap',
  ];
  root.traverse((child) => {
    if (child.geometry && typeof child.geometry.dispose === 'function') {
      child.geometry.dispose();
    }
    if (child.material) {
      const mats = Array.isArray(child.material) ? child.material : [child.material];
      for (const mat of mats) {
        if (!mat) continue;
        for (const k of texKeys) {
          if (mat[k] && typeof mat[k].dispose === 'function') {
            mat[k].dispose();
          }
        }
        if (typeof mat.dispose === 'function') {
          mat.dispose();
        }
      }
    }
  });
}

function applyLayerSlice() {
  const isSlicing = state.sliceZ < SLICE_MAX_MM - 0.01;
  sliceClipPlane.constant = state.sliceZ;

  modelRoot.traverse((obj) => {
    if (!obj.isMesh || !obj.material) return;
    const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
    for (const mat of mats) {
      if (mat.userData.origSide === undefined) {
        mat.userData.origSide = mat.side;
      }
      mat.clippingPlanes = isSlicing ? [sliceClipPlane] : [];
      mat.clipShadows = isSlicing;
      mat.side = isSlicing ? THREE.DoubleSide : mat.userData.origSide;
      mat.needsUpdate = true;
    }
  });

  updateSliceGuideScale();
  sliceGuideMesh.visible = isSlicing;
  sliceGuideMesh.position.set(0, getFrameYCenter(), state.sliceZ);

  if (el.btnSliceReset) {
    el.btnSliceReset.textContent = `${state.sliceZ.toFixed(1)} мм`;
    el.btnSliceReset.classList.toggle('slicing', isSlicing);
  }
}

function loadGlbPreview(url, reqSeq, blobUrlToRevoke = null) {
  gltfLoader.load(
    url,
    (gltf) => {
      if (blobUrlToRevoke) {
        URL.revokeObjectURL(blobUrlToRevoke);
      }
      if (reqSeq !== previewSeq) {
        disposeObject3D(gltf.scene);
        return;
      }
      scene.remove(modelRoot);
      disposeObject3D(modelRoot);
      modelRoot = gltf.scene;
      modelRoot.traverse((child) => {
        if (child.isMesh) {
          if (isNfcGhostObject(child)) {
            child.castShadow = false;
            child.receiveShadow = false;
            if (child.material) {
              const mats = Array.isArray(child.material) ? child.material : [child.material];
              for (const mat of mats) {
                mat.transparent = true;
                mat.opacity = 0.65;
                mat.depthWrite = false;
                mat.needsUpdate = true;
              }
            }
          } else {
            child.castShadow = true;
            child.receiveShadow = true;
            if (child.material) {
              child.material.needsUpdate = true;
            }
          }
        }
      });
      scene.add(modelRoot);
      applyExplodedState();
      applyLayerSlice();
    },
    undefined,
    (err) => {
      if (blobUrlToRevoke) {
        URL.revokeObjectURL(blobUrlToRevoke);
      }
      console.error('GLB load failed:', err);
    }
  );
}

function setActiveCameraBtn(viewKey) {
  state.activeCameraView = viewKey;
  if (el.btnCamIso) el.btnCamIso.classList.toggle('active', viewKey === 'iso');
  if (el.btnCamFront) el.btnCamFront.classList.toggle('active', viewKey === 'front');
  if (el.btnCamBack) el.btnCamBack.classList.toggle('active', viewKey === 'back');
}

// ---------------------------------------------------------------------------
// Live 3x3 Font Preview Grid & 6-Spool Swatch UI Sync
// ---------------------------------------------------------------------------
function syncFontGridPreview() {
  if (!el.fontGrid) return;
  const rawText = (el.inpTopText.value || '').trim();
  const displayText = rawText || 'Парк Горького';
  const bgHex = (SPOOL_COLORS[state.frameColor] || SPOOL_COLORS.black).hex;
  const inkHex = (SPOOL_COLORS[state.textColor] || SPOOL_COLORS.white).hex;

  el.fontGrid.querySelectorAll('.font-card').forEach((card) => {
    const isSelected = card.dataset.font === state.fontKey;
    card.classList.toggle('active', isSelected);
    card.setAttribute('aria-checked', isSelected ? 'true' : 'false');
    const sample = card.querySelector('.font-sample');
    if (sample) {
      sample.textContent = displayText;
      sample.style.backgroundColor = bgHex;
      sample.style.color = inkHex;
    }
  });
}

function renderAmsNote(text, uniqueSpoolsCount) {
  if (!el.amsNoteBox) return;
  el.amsNoteBox.textContent = text;
  const isOverLimit = Number(uniqueSpoolsCount) >= 5;
  el.amsNoteBox.classList.toggle('ams-ok', !isOverLimit);
  el.amsNoteBox.classList.toggle('ams-warn', isOverLimit);
}

function updateLocalAmsPreview() {
  const mode = getSelectedValue('map_mode', 'classic_bw');
  const mStyle = getSelectedValue('marker_style', 'heart_modern');
  const spools = new Set(['black', 'white', state.frameColor, state.textColor]);

  if (mode === 'blue_rivers') {
    spools.add('blue');
  } else if (mode === 'emerald_rivers' || mode === 'emerald_parks') {
    spools.add('emerald');
  } else if (mode === 'parks_blue_water') {
    spools.add('blue');
    spools.add('emerald');
  }

  if (mStyle !== 'none' && !el.inpExcludeMarker.checked) {
    spools.add(state.markerColor);
  }

  const n = spools.size;
  if (n <= 4) {
    renderAmsNote(`AMS Lite: ${n} из 4 катушек • печать за 1 запуск без ручной замены`, n);
  } else {
    renderAmsNote(
      `${n} цветов (лимит AMS Lite — 4) • включите «Без метки в .3MF» или объедините цвета`,
      n
    );
  }
}

function syncPresetActiveState() {
  if (!el.presetChips) return;
  const currentMode = getSelectedValue('map_mode', 'classic_bw');
  el.presetChips.querySelectorAll('.preset-chip').forEach((chip) => {
    const match =
      chip.dataset.frame === state.frameColor &&
      chip.dataset.text === state.textColor &&
      chip.dataset.marker === state.markerColor &&
      chip.dataset.mode === currentMode;
    chip.classList.toggle('active', match);
  });
}

function showContrastHint(msg) {
  if (!el.contrastHint) return;
  if (!msg) {
    el.contrastHint.classList.add('hidden');
    el.contrastHint.textContent = '';
    return;
  }
  el.contrastHint.textContent = msg;
  el.contrastHint.classList.remove('hidden');
}

function syncSwatchUI() {
  const pairs = [
    [el.swatchesFrame, state.frameColor],
    [el.swatchesText, state.textColor],
    [el.swatchesMarker, state.markerColor],
  ];
  for (const [group, activeColor] of pairs) {
    if (!group) continue;
    group.querySelectorAll('.swatch-btn').forEach((btn) => {
      const c = btn.dataset.color;
      btn.classList.toggle('active', c === activeColor);
      if (group === el.swatchesText) {
        const isConflict = c === state.frameColor;
        btn.classList.toggle('swatch-conflict', isConflict);
        const baseLabel = (SPOOL_COLORS[c] && SPOOL_COLORS[c].label) || c;
        btn.title = isConflict ? `${baseLabel} (совпадает с цветом рамки)` : baseLabel;
      }
    });
  }
  syncPresetActiveState();
  syncFontGridPreview();
  refreshCaptureOverlay();
  updateLocalAmsPreview();
}

// ---------------------------------------------------------------------------
// API Contract: Preview, Search, Stateless Exports
// ---------------------------------------------------------------------------
function buildPayload() {
  const mStyle = getSelectedValue('marker_style', 'heart_modern');
  return {
    center_lat: Number(state.centerLat.toFixed(6)),
    center_lon: Number(state.centerLon.toFixed(6)),
    capture_size_m: Number(state.captureSizeM),
    rotation_deg: Number(state.rotationDeg),
    frame_style: getSelectedValue('frame_style', 'gallery_minimal'),
    marker_style: mStyle,
    map_mode: getSelectedValue('map_mode', 'classic_bw'),
    frame_color: state.frameColor,
    text_color: state.textColor,
    marker_color: state.markerColor,
    include_backplate: el.inpBackplate.checked,
    exclude_marker_from_3mf: el.inpExcludeMarker.checked,
    font_key: state.fontKey,
    subtitle_font_key: el.inpSubtitleFont.value || null,
    map_window_mm: Number(el.inpWindowMm.value),
    building_height_mult: Number(el.inpBldgMult.value),
    min_road_mm: Number(el.inpRoadMm.value),
    include_minor_paths: el.inpMinorPaths.checked,
    show_heart: mStyle !== 'none',
    heart_lat: Number(state.heartLat.toFixed(6)),
    heart_lon: Number(state.heartLon.toFixed(6)),
    heart_size_mm: Number(el.inpHeartSize.value),
    top_text: el.inpTopText.value,
    bottom_text: el.inpBottomText.value,
    nfc_enabled: Boolean(el.inpNfcEnabled && el.inpNfcEnabled.checked),
    nfc_placement: getSelectedValue('nfc_placement', 'under_heart'),
    nfc_diameter_mm: Number(getSelectedValue('nfc_diameter', '25')),
    nfc_icon_mark: Boolean(el.inpNfcIcon ? el.inpNfcIcon.checked : true),
  };
}

async function extractErrorDetail(resp) {
  const raw = await resp.text();
  if (!raw) return `HTTP ${resp.status}`;
  try {
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed.detail === 'string') return parsed.detail;
  } catch {
    // plain text fallback
  }
  return raw;
}

function setGenerating(busy) {
  el.btnGenerate.disabled = busy;
  if (el.btnGenerateMobile) el.btnGenerateMobile.disabled = busy;
  el.genSpinner.classList.toggle('hidden', !busy);
  el.viewerOverlay.classList.toggle('hidden', !busy);
  if (busy) {
    setExportButtonsDisabled(true);
  }
}

function setExportButtonsDisabled(disabled) {
  el.btnDl3mf.disabled = disabled;
  el.btnDlZip.disabled = disabled;
  if (el.btnDl3mfMobile) el.btnDl3mfMobile.disabled = disabled;
  if (el.btnDlZipMobile) el.btnDlZipMobile.disabled = disabled;
}

function setMobileTab(tab) {
  const normalized = tab === 'viewer' || tab === 'settings' ? tab : 'map';
  state.mobileTab = normalized;
  if (el.workspace) {
    el.workspace.dataset.mobileTab = normalized;
  }
  if (el.mobileTabbar) {
    el.mobileTabbar.querySelectorAll('.mobile-tab').forEach((btn) => {
      const isActive = btn.dataset.tab === normalized;
      btn.classList.toggle('active', isActive);
      btn.setAttribute('aria-selected', isActive ? 'true' : 'false');
    });
  }
  if (normalized === 'viewer' && el.mobile3dBadge) {
    el.mobile3dBadge.classList.add('hidden');
  }
  requestAnimationFrame(() => {
    map.resize();
    refreshCaptureOverlay({ skipPhysics: true });
    resizeViewer();
  });
}

function renderPartsLegend(parts) {
  if (!el.partsLegend) return;
  el.partsLegend.textContent = '';
  for (const p of parts || []) {
    const item = document.createElement('span');
    item.className = 'legend-item';
    const dot = document.createElement('span');
    dot.className = 'legend-dot';
    dot.style.background = p.color_hex || '#18181b';
    const label = document.createElement('span');
    label.textContent = `Слот ${p.extruder_slot}: ${p.display_name} (${p.weight_g} г)`;
    item.appendChild(dot);
    item.appendChild(label);
    el.partsLegend.appendChild(item);
  }
}

async function generatePreview() {
  if (previewAbortCtrl) {
    previewAbortCtrl.abort();
  }
  previewAbortCtrl = new AbortController();
  const seq = ++previewSeq;
  const payload = buildPayload();
  const payloadKey = JSON.stringify(payload);

  setGenerating(true);
  try {
    const resp = await fetch('/api/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: payloadKey,
      signal: previewAbortCtrl.signal,
    });
    if (!resp.ok) {
      throw new Error(await extractErrorDetail(resp));
    }
    const data = await resp.json();
    if (seq !== previewSeq) return;

    state.lastJobId = data.job_id;
    state.lastPreviewPayloadKey = payloadKey;
    const st = data.stats || {};

    state.nfcSlicePreviewZ = Number.isFinite(st.nfc_slice_preview_z_mm) ? st.nfc_slice_preview_z_mm : null;
    if (st.nfc_pause_layer != null && st.nfc_pause_z_mm != null && el.nfcPauseBadge) {
      el.nfcPauseBadge.textContent = `Пауза в Bambu Studio: перед слоем ${st.nfc_pause_layer} (Z = ${Number(st.nfc_pause_z_mm).toFixed(2)} мм) на 02_Карта.3mf`;
    }

    el.stDims.textContent = `${st.frame_outer_width_mm}×${st.frame_outer_height_mm}×${st.frame_depth_mm} мм`;

    let objectsStr = `${st.buildings_count ?? 0} д. / ${st.roads_count ?? 0} ул.`;
    if (st.has_water) {
      objectsStr += ' + вода';
    }
    if (st.has_parks) {
      const pct =
        typeof st.parks_area_pct === 'number' && st.parks_area_pct > 0
          ? ` ${Math.round(st.parks_area_pct)}%`
          : '';
      objectsStr += ` + парки${pct}`;
    }
    el.stObjects.textContent = objectsStr;

    el.stWeight.textContent = `~${st.estimated_weight_g ?? 0} г`;

    const totalMin = Number(st.estimated_time_min ?? 0);
    const hrs = Math.floor(totalMin / 60);
    const mins = totalMin % 60;
    el.stTime.textContent = hrs > 0 ? `~${hrs}ч ${mins}м` : `~${mins}м`;
    el.stSwaps.textContent = `${st.ams_swaps ?? 0}`;

    if (st.ams_note) {
      renderAmsNote(st.ams_note, st.unique_spools_count ?? 4);
    }

    updatePhysicsAndBadge(st);
    renderPartsLegend(st.parts);

    if (st.warnings && st.warnings.length > 0) {
      el.warningsBox.textContent = st.warnings.join(' • ');
      el.warningsBox.classList.remove('hidden');
    } else {
      el.warningsBox.classList.add('hidden');
    }

    setExportButtonsDisabled(false);

    if (isMobileViewport() && state.mobileTab !== 'viewer' && el.mobile3dBadge) {
      el.mobile3dBadge.classList.remove('hidden');
    }

    if (data.glb_base64) {
      const bin = atob(data.glb_base64);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i += 1) {
        bytes[i] = bin.charCodeAt(i);
      }
      const blob = new Blob([bytes], { type: 'model/gltf-binary' });
      const blobUrl = URL.createObjectURL(blob);
      state.lastGlbBlobUrl = blobUrl;
      loadGlbPreview(blobUrl, seq, blobUrl);
    } else if (data.glb_url) {
      loadGlbPreview(`${data.glb_url}?t=${Date.now()}`, seq);
    }
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (seq !== previewSeq) return;
    console.error('Preview error:', err);
    if (el.warningsBox) {
      el.warningsBox.textContent = `Ошибка генерации 3D: ${err.message}`;
      el.warningsBox.classList.remove('hidden');
    }
    setExportButtonsDisabled(!state.lastJobId);
  } finally {
    if (seq === previewSeq) {
      setGenerating(false);
    }
  }
}

async function runSearch(options = {}) {
  const autoSelectFirst = Boolean(options && options.autoSelectFirst === true);
  if (deferredSearchTimer) {
    clearTimeout(deferredSearchTimer);
    deferredSearchTimer = null;
  }
  const q = el.searchInput.value.trim();
  if (q.length < 2) {
    if (autoSelectFirst) generatePreview();
    return false;
  }

  if (searchAbortCtrl) {
    searchAbortCtrl.abort();
  }
  searchAbortCtrl = new AbortController();
  const seq = ++searchSeq;

  el.btnSearch.disabled = true;
  try {
    const resp = await fetch(`/api/search?q=${encodeURIComponent(q)}`, {
      signal: searchAbortCtrl.signal,
    });
    if (!resp.ok) throw new Error(await extractErrorDetail(resp));
    const payload = await resp.json();
    if (seq !== searchSeq) return false;
    const results = Array.isArray(payload) ? payload : payload.results || [];

    el.searchResults.innerHTML = '';
    if (!results.length) {
      const empty = document.createElement('div');
      empty.className = 'search-result-item';
      empty.textContent = 'Ничего не найдено';
      el.searchResults.appendChild(empty);
      el.searchResults.classList.remove('hidden');
      if (autoSelectFirst) generatePreview();
      return false;
    }

    const selectResult = (item) => {
      const lat = Number(item.lat);
      const lon = Number(item.lon);
      if (!Number.isFinite(lat) || !Number.isFinite(lon)) return;
      state.isSyncingMapCenter = true;
      state.heartPinnedManually = false;
      state.centerLat = lat;
      state.centerLon = lon;
      state.heartLat = lat;
      state.heartLon = lon;
      el.searchResults.classList.add('hidden');
      refreshCaptureOverlay();
      generatePreview();
      map.flyTo({ center: [lon, lat], zoom: window.innerWidth <= 520 ? 14.4 : 15.5, duration: 750 });
    };

    if (autoSelectFirst) {
      selectResult(results[0]);
      return true;
    }

    results.slice(0, 6).forEach((item) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'search-result-item';
      btn.textContent = item.display_name || `${item.lat}, ${item.lon}`;
      btn.addEventListener('click', () => selectResult(item));
      el.searchResults.appendChild(btn);
    });
    el.searchResults.classList.remove('hidden');
    return true;
  } catch (err) {
    if (err && err.name === 'AbortError') return false;
    console.error('Search error:', err);
    if (autoSelectFirst) generatePreview();
    return false;
  } finally {
    if (seq === searchSeq) {
      el.btnSearch.disabled = false;
    }
  }
}

async function downloadExportPost(url, btn, fallbackName) {
  const prevText = btn.textContent;
  btn.disabled = true;
  btn.textContent = 'Подготовка…';
  try {
    const payload = buildPayload();
    const payloadKey = JSON.stringify(payload);
    let resp = null;

    if (state.lastJobId && state.lastPreviewPayloadKey === payloadKey) {
      const cachedResp = await fetch(`${url}/${encodeURIComponent(state.lastJobId)}`);
      if (cachedResp.ok) {
        resp = cachedResp;
      }
    }

    if (!resp) {
      resp = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: payloadKey,
      });
    }

    if (!resp.ok) {
      throw new Error(await extractErrorDetail(resp));
    }
    const cd = resp.headers.get('content-disposition') || '';
    const match = cd.match(/filename="?([^";]+)"?/i);
    const filename = match ? match[1] : fallbackName;
    const blob = await resp.blob();
    const blobUrl = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = blobUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    setTimeout(() => URL.revokeObjectURL(blobUrl), 2500);
  } catch (err) {
    console.error('Export error:', err);
    if (el.warningsBox) {
      el.warningsBox.textContent = `Ошибка скачивания: ${err.message}`;
      el.warningsBox.classList.remove('hidden');
    }
  } finally {
    btn.textContent = prevText;
    btn.disabled = false;
  }
}

// ---------------------------------------------------------------------------
// Wire UI Interactions
// ---------------------------------------------------------------------------
// Collapsible Settings Drawer
if (el.btnToggleDrawer) {
  el.btnToggleDrawer.addEventListener('click', () => {
    state.drawerCollapsed = !state.drawerCollapsed;
    el.workspace.classList.toggle('drawer-collapsed', state.drawerCollapsed);
    el.btnToggleDrawer.setAttribute('aria-expanded', String(!state.drawerCollapsed));
    el.btnToggleDrawer.classList.toggle('active', !state.drawerCollapsed);
    setTimeout(() => {
      map.resize();
      resizeViewer();
      refreshCaptureOverlay();
    }, 240);
  });
}

// Synced Light / Dark Theme Switchers (Header + Map Floating Bar)
document.querySelectorAll('[data-map-theme]').forEach((btn) => {
  btn.addEventListener('click', () => {
    setMapTheme(btn.dataset.mapTheme);
  });
});

// Compass North Reset
if (el.btnCompassNorth) {
  el.btnCompassNorth.addEventListener('click', () => {
    map.easeTo({ bearing: 0, pitch: 0, duration: 400 });
  });
}

// Bottom Floating Frame Dock Controls
function setRotation(deg, syncNumInput = true) {
  const clamped = clamp(Math.round(Number(deg) || 0), -180, 180);
  state.rotationDeg = clamped;
  el.inpRotation.value = String(clamped);
  if (syncNumInput) {
    el.inpRotationNum.value = String(clamped);
  }
  refreshCaptureOverlay({ skipPhysics: true });
}

el.inpCapture.addEventListener('input', () => {
  state.captureSizeM = Number(el.inpCapture.value);
  el.valCapture.textContent = `${state.captureSizeM} м`;
  refreshCaptureOverlay();
});

el.inpRotation.addEventListener('input', () => {
  setRotation(el.inpRotation.value, true);
});

el.inpRotationNum.addEventListener('input', () => {
  const raw = el.inpRotationNum.value.trim();
  if (raw === '' || raw === '-') return;
  const parsed = Number(raw);
  if (!Number.isFinite(parsed)) return;
  setRotation(parsed, false);
});

el.inpRotationNum.addEventListener('change', () => {
  setRotation(el.inpRotationNum.value, true);
});

el.btnRotReset.addEventListener('click', () => {
  setRotation(0, true);
});

el.btnHeartCenter.addEventListener('click', () => {
  state.heartPinnedManually = false;
  refreshCaptureOverlay({ skipPhysics: true });
});

// Marker & Frame Controls
el.inpHeartSize.addEventListener('input', () => {
  el.valHeartSize.textContent = `${el.inpHeartSize.value} мм`;
});

el.inpWindowMm.addEventListener('change', () => {
  updatePhysicsAndBadge();
  state.userOrbited = false;
  applyCameraPreset(state.showA1Bed ? 'bed' : (state.activeCameraView || 'iso'));
  generatePreview();
});

if (el.btnSelectMax) {
  el.btnSelectMax.addEventListener('click', () => {
    if (el.inpWindowMm) {
      el.inpWindowMm.value = '190';
    }
    updatePhysicsAndBadge();
    state.userOrbited = false;
    applyCameraPreset(state.showA1Bed ? 'bed' : (state.activeCameraView || 'iso'));
    generatePreview();
  });
}

el.inpBldgMult.addEventListener('input', () => {
  el.valBldgMult.textContent = `${Number(el.inpBldgMult.value).toFixed(1)}×`;
  updatePhysicsAndBadge();
});

el.inpRoadMm.addEventListener('input', () => {
  el.valRoadMm.textContent = `${Number(el.inpRoadMm.value).toFixed(2)} мм`;
  updatePhysicsAndBadge();
});

if (el.inpMinorPaths) {
  el.inpMinorPaths.addEventListener('change', () => {
    generatePreview();
  });
}

// Typography & Coordinates Quick-Fill
el.inpTopText.addEventListener('input', () => {
  syncFontGridPreview();
});

function getActiveCoordsStr() {
  const mStyle = getSelectedValue('marker_style', 'heart_modern');
  const latRef = mStyle !== 'none' ? state.heartLat : state.centerLat;
  const lonRef = mStyle !== 'none' ? state.heartLon : state.centerLon;
  return `${formatDMS(latRef, 'N', 'S')} • ${formatDMS(lonRef, 'E', 'W')}`;
}

el.btnFillCoords.addEventListener('click', () => {
  el.inpBottomText.value = getActiveCoordsStr();
});

el.btnFillDateCoords.addEventListener('click', () => {
  el.inpBottomText.value = `${formatTodayDate()} • ${getActiveCoordsStr()}`;
});

// 3x3 Live Font Grid
if (el.fontGrid) {
  el.fontGrid.querySelectorAll('.font-card').forEach((card) => {
    card.addEventListener('click', () => {
      const key = card.dataset.font;
      if (!key || key === state.fontKey) return;
      state.fontKey = key;
      syncFontGridPreview();
      generatePreview();
    });
  });
}

el.inpSubtitleFont.addEventListener('change', () => {
  generatePreview();
});

// Segmented Controls (single delegated change listener: zero double-fires + full keyboard nav)
function wireSegmentedGroup(containerId, onSelect) {
  const grp = document.getElementById(containerId);
  if (!grp) return;
  grp.addEventListener('change', (e) => {
    const radio = e.target;
    if (!radio || radio.type !== 'radio') return;
    grp.querySelectorAll('.seg-btn').forEach((btn) => {
      const inp = btn.querySelector('input[type="radio"]');
      btn.classList.toggle('active', Boolean(inp && inp.checked));
    });
    if (onSelect) onSelect(radio.value);
  });
}

wireSegmentedGroup('frame-style-group', () => {
  updatePhysicsAndBadge();
  if (!state.userOrbited) {
    applyCameraPreset(state.showA1Bed ? 'bed' : (state.activeCameraView || 'iso'));
  }
  generatePreview();
});

wireSegmentedGroup('marker-style-group', () => {
  refreshCaptureOverlay({ skipPhysics: true });
  syncNfcUI();
  updateLocalAmsPreview();
  generatePreview();
});

wireSegmentedGroup('map-mode-group', () => {
  syncPresetActiveState();
  updateLocalAmsPreview();
  generatePreview();
});

// 4 Designer Presets
if (el.presetChips) {
  el.presetChips.querySelectorAll('.preset-chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      state.frameColor = chip.dataset.frame || 'black';
      state.textColor = chip.dataset.text || 'white';
      state.markerColor = chip.dataset.marker || 'red';
      if (chip.dataset.mode) {
        setRadioValue('map-mode-group', 'map_mode', chip.dataset.mode);
      }
      showContrastHint('');
      syncSwatchUI();
      generatePreview();
    });
  });
}

// 6-Spool Swatches with Auto-Contrast & Conflict Guard
if (el.swatchesFrame) {
  el.swatchesFrame.querySelectorAll('.swatch-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const color = btn.dataset.color;
      if (!color) return;
      state.frameColor = color;
      // Auto-contrast text ink against light vs dark frame
      state.textColor = color === 'white' ? 'black' : 'white';
      showContrastHint('');
      syncSwatchUI();
      generatePreview();
    });
  });
}

if (el.swatchesText) {
  el.swatchesText.querySelectorAll('.swatch-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const color = btn.dataset.color;
      if (!color) return;
      if (color === state.frameColor) {
        showContrastHint('Надпись совпадёт с цветом рамки — выберите контрастный цвет');
        return;
      }
      state.textColor = color;
      showContrastHint('');
      syncSwatchUI();
      generatePreview();
    });
  });
}

if (el.swatchesMarker) {
  el.swatchesMarker.querySelectorAll('.swatch-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const color = btn.dataset.color;
      if (!color) return;
      state.markerColor = color;
      syncSwatchUI();
      generatePreview();
    });
  });
}

function getDefaultNfcSliceZ() {
  const mode = getSelectedValue('map_mode', 'classic_bw');
  if (mode === 'parks_blue_water') return 5.15;
  if (mode === 'classic_bw') return 6.15;
  return 5.75;
}

function syncNfcUI() {
  if (!el.nfcControls || !el.inpNfcEnabled) return;
  el.nfcControls.classList.toggle('hidden', !el.inpNfcEnabled.checked);
  const placement = getSelectedValue('nfc_placement', 'under_heart');
  const mStyle = getSelectedValue('marker_style', 'heart_modern');
  const hasMarker = mStyle !== 'none';
  if (el.nfcUnderHeartLabel) {
    el.nfcUnderHeartLabel.textContent = hasMarker
      ? (mStyle === 'pin_minimal' ? 'Под пином' : 'Под сердцем')
      : 'Центр карты';
  }
  if (el.nfcPauseBadge) {
    el.nfcPauseBadge.classList.toggle('hidden', placement !== 'under_heart');
  }
  if (el.nfcIconRow) {
    el.nfcIconRow.classList.toggle('hidden', placement === 'under_heart');
  }
  if (el.nfcHint) {
    if (placement === 'under_heart') {
      if (hasMarker) {
        el.nfcHint.textContent =
          mStyle === 'pin_minimal'
            ? 'Полость между слоями карты прямо под меткой — рамка не меняется, сканируется спереди.'
            : 'Полость между слоями карты прямо под сердечком — рамка не меняется, сканируется спереди.';
      } else {
        el.nfcHint.textContent =
          'Метка отключена: полость между слоями разместится в центре карты — сканируется спереди.';
      }
    } else if (placement === 'front') {
      el.nfcHint.textContent =
        'Карман спереди под плашкой с текстом (0.8 мм) — без паузы печати, считывание спереди.';
    } else {
      el.nfcHint.textContent =
        'Скрытый карман изнутри задней крышки (0.6 мм) — без паузы печати, считывание сзади.';
    }
  }
  updatePhysicsAndBadge();
}

el.inpBackplate.addEventListener('change', () => {
  if (
    !el.inpBackplate.checked &&
    el.inpNfcEnabled &&
    el.inpNfcEnabled.checked &&
    getSelectedValue('nfc_placement', 'under_heart') === 'back'
  ) {
    el.inpNfcEnabled.checked = false;
    if (state.sliceZ < SLICE_MAX_MM - 0.05) {
      resetLayerSlice();
    }
    syncNfcUI();
  }
  generatePreview();
});

if (el.inpNfcEnabled) {
  el.inpNfcEnabled.addEventListener('change', () => {
    syncNfcUI();
    if (!el.inpNfcEnabled.checked) {
      if (state.sliceZ < SLICE_MAX_MM - 0.05) {
        resetLayerSlice();
      }
    } else {
      const placement = getSelectedValue('nfc_placement', 'under_heart');
      if (placement === 'back' && el.inpBackplate && !el.inpBackplate.checked) {
        el.inpBackplate.checked = true;
      }
      if (!isMobileViewport()) {
        state.userOrbited = false;
        applyCameraPreset(placement === 'back' ? 'back' : 'iso');
      }
    }
    generatePreview();
  });
}

wireSegmentedGroup('nfc-placement-group', (val) => {
  const placement = val || getSelectedValue('nfc_placement', 'under_heart');
  syncNfcUI();
  if (state.sliceZ < SLICE_MAX_MM - 0.05) {
    resetLayerSlice();
  }
  if (
    placement === 'back' &&
    el.inpNfcEnabled &&
    el.inpNfcEnabled.checked &&
    el.inpBackplate &&
    !el.inpBackplate.checked
  ) {
    el.inpBackplate.checked = true;
  }
  if (!isMobileViewport()) {
    state.userOrbited = false;
    applyCameraPreset(placement === 'back' ? 'back' : 'iso');
  }
  generatePreview();
});

wireSegmentedGroup('nfc-diameter-group', () => {
  updatePhysicsAndBadge();
  generatePreview();
});

if (el.inpNfcIcon) {
  el.inpNfcIcon.addEventListener('change', () => {
    generatePreview();
  });
}

if (el.btnNfcInspect) {
  el.btnNfcInspect.addEventListener('click', () => {
    if (isMobileViewport()) {
      setMobileTab('viewer');
    }
    const placement = getSelectedValue('nfc_placement', 'under_heart');
    if (placement === 'under_heart') {
      state.exploded = false;
      if (el.btnCamExplode) el.btnCamExplode.classList.remove('active');
      applyExplodedState();
      state.userOrbited = false;
      applyCameraPreset('iso');
      const targetZ = state.nfcSlicePreviewZ || getDefaultNfcSliceZ();
      state.sliceZ = targetZ;
      if (el.inpLayerSlice) el.inpLayerSlice.value = String(targetZ);
      applyLayerSlice();
    } else {
      resetLayerSlice();
      state.exploded = true;
      if (el.btnCamExplode) el.btnCamExplode.classList.add('active');
      applyExplodedState();
      state.userOrbited = false;
      applyCameraPreset(placement === 'back' ? 'back' : 'iso');
    }
  });
}

el.inpExcludeMarker.addEventListener('change', () => {
  updateLocalAmsPreview();
  generatePreview();
});

// Showcase Location Chips
document.querySelectorAll('.city-chip').forEach((btn) => {
  btn.addEventListener('click', () => {
    if (deferredSearchTimer) {
      clearTimeout(deferredSearchTimer);
      deferredSearchTimer = null;
    }
    const lat = Number(btn.dataset.lat);
    const lon = Number(btn.dataset.lon);
    el.inpTopText.value = btn.dataset.top || el.inpTopText.value;
    el.inpBottomText.value = btn.dataset.bot || el.inpBottomText.value;
    if (btn.dataset.mode) {
      setRadioValue('map-mode-group', 'map_mode', btn.dataset.mode);
    }
    state.isSyncingMapCenter = true;
    state.heartPinnedManually = false;
    state.centerLat = lat;
    state.centerLon = lon;
    state.heartLat = lat;
    state.heartLon = lon;
    syncSwatchUI();
    generatePreview();
    map.flyTo({ center: [lon, lat], zoom: window.innerWidth <= 520 ? 14.3 : 15.2, duration: 750 });
  });
});

// Search Bar
el.btnSearch.addEventListener('click', () => runSearch());
el.searchInput.addEventListener('input', () => {
  if (deferredSearchTimer) {
    clearTimeout(deferredSearchTimer);
    deferredSearchTimer = null;
  }
});
el.searchInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') runSearch();
});

// Close search dropdown on outside click
document.addEventListener('click', (e) => {
  if (!el.searchResults.classList.contains('hidden')) {
    const wrap = el.searchInput.closest('.map-search-wrap');
    if (wrap && !wrap.contains(e.target)) {
      el.searchResults.classList.add('hidden');
    }
  }
});

// Mobile Bottom Tab Bar
if (el.mobileTabbar) {
  el.mobileTabbar.querySelectorAll('.mobile-tab').forEach((btn) => {
    btn.addEventListener('click', () => {
      setMobileTab(btn.dataset.tab);
    });
  });
}

window.addEventListener('orientationchange', () => {
  setTimeout(() => {
    map.resize();
    refreshCaptureOverlay();
    resizeViewer();
  }, 180);
});

// Primary Actions
function triggerManualGenerate() {
  if (isMobileViewport()) {
    setMobileTab('viewer');
  }
  generatePreview();
}

el.btnGenerate.addEventListener('click', triggerManualGenerate);
if (el.btnGenerateMobile) {
  el.btnGenerateMobile.addEventListener('click', triggerManualGenerate);
}

el.btnDl3mf.addEventListener('click', () => {
  downloadExportPost('/api/export/3mf', el.btnDl3mf, 'MapFrame3D.3mf');
});
el.btnDlZip.addEventListener('click', () => {
  downloadExportPost('/api/export/stl-zip', el.btnDlZip, 'MapFrame3D_PACK.zip');
});
if (el.btnDl3mfMobile) {
  el.btnDl3mfMobile.addEventListener('click', () => {
    downloadExportPost('/api/export/3mf', el.btnDl3mfMobile, 'MapFrame3D.3mf');
  });
}
if (el.btnDlZipMobile) {
  el.btnDlZipMobile.addEventListener('click', () => {
    downloadExportPost('/api/export/stl-zip', el.btnDlZipMobile, 'MapFrame3D_PACK.zip');
  });
}

// 3D Toolbar Controls
el.btnCamIso.addEventListener('click', () => {
  state.userOrbited = false;
  applyCameraPreset('iso');
});

el.btnCamFront.addEventListener('click', () => {
  state.userOrbited = false;
  applyCameraPreset('front');
});

el.btnCamBack.addEventListener('click', () => {
  state.userOrbited = false;
  applyCameraPreset('back');
});

el.btnCamExplode.addEventListener('click', () => {
  state.exploded = !state.exploded;
  el.btnCamExplode.classList.toggle('active', state.exploded);
  if (state.exploded && state.sliceZ < SLICE_MAX_MM - 0.01) {
    resetLayerSlice();
  }
  applyExplodedState();
});

el.btnBedToggle.addEventListener('click', () => {
  state.showA1Bed = !state.showA1Bed;
  el.btnBedToggle.classList.toggle('active', state.showA1Bed);
  a1BedGroup.visible = state.showA1Bed;
  if (state.showA1Bed) {
    state.userOrbited = false;
    applyCameraPreset('bed');
  } else if (state.activeCameraView === 'bed') {
    state.userOrbited = false;
    applyCameraPreset('iso');
  }
});

el.btnSnapshot.addEventListener('click', () => {
  const prevBg = scene.background;
  const prevGuideVis = sliceGuideMesh.visible;
  const hiddenGhosts = [];
  modelRoot.traverse((obj) => {
    if (obj.isMesh && isNfcGhostObject(obj) && obj.visible) {
      hiddenGhosts.push(obj);
      obj.visible = false;
    }
  });
  scene.background = snapshotBgTexture;
  sliceGuideMesh.visible = false;
  wallPlane.visible = !state.showA1Bed && camera.position.z >= 0;
  renderer.render(scene, camera);

  const dataUrl = renderer.domElement.toDataURL('image/png');

  for (const ghost of hiddenGhosts) {
    ghost.visible = true;
  }
  scene.background = prevBg;
  sliceGuideMesh.visible = prevGuideVis;
  renderer.render(scene, camera);

  const link = document.createElement('a');
  link.href = dataUrl;
  link.download = 'MapFrameStudio_v4.png';
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
});

// Vertical Layer Slicer
el.inpLayerSlice.addEventListener('input', () => {
  state.sliceZ = Number(el.inpLayerSlice.value);
  if (state.sliceZ < SLICE_MAX_MM - 0.01 && state.exploded) {
    state.exploded = false;
    if (el.btnCamExplode) el.btnCamExplode.classList.remove('active');
    applyExplodedState();
  }
  applyLayerSlice();
});

el.btnSliceReset.addEventListener('click', () => {
  resetLayerSlice();
});

// ---------------------------------------------------------------------------
// URL / CRM Query Params Bridge
// ---------------------------------------------------------------------------
function applyUrlParams() {
  const search = window.location.search;
  if (!search || search.length <= 1) return false;

  const params = new URLSearchParams(search);
  const supportedKeys = ['top_text', 'bottom_text', 'font', 'palette', 'map_mode', 'marker', 'size', 'address', 'theme', 'nfc', 'nfc_side'];
  if (!supportedKeys.some((k) => params.has(k))) return false;

  const themeParam = (params.get('theme') || '').trim().toLowerCase();
  if (themeParam === 'dark' || themeParam === 'light') {
    setMapTheme(themeParam);
  }

  const topText = params.get('top_text');
  if (topText && topText.trim()) el.inpTopText.value = topText.trim().slice(0, 55);

  const bottomText = params.get('bottom_text');
  if (bottomText && bottomText.trim()) el.inpBottomText.value = bottomText.trim().slice(0, 55);

  const rawFont = (params.get('font') || '').trim().toLowerCase();
  if (rawFont) {
    const fontMap = {
      modern: 'modern', montserrat: 'modern',
      oswald: 'oswald',
      classic: 'classic', georgia: 'classic',
      comfortaa: 'comfortaa',
      russo: 'russo', 'russo one': 'russo', russoone: 'russo',
      mono: 'mono', 'jetbrains mono': 'mono', jetbrainsmono: 'mono',
      pacifico: 'pacifico',
      caveat: 'caveat',
      romantic: 'romantic', lobster: 'romantic',
    };
    if (fontMap[rawFont]) state.fontKey = fontMap[rawFont];
  }

  // Apply palette BEFORE explicit map_mode so an explicit map_mode param always wins
  const rawPalette = (params.get('palette') || '').trim().toLowerCase().replace(/ё/g, 'е');
  if (rawPalette) {
    if (rawPalette.includes('голуб') && rawPalette.includes('парк')) {
      state.frameColor = 'black';
      state.textColor = 'white';
      setRadioValue('map-mode-group', 'map_mode', 'parks_blue_water');
    } else if (rawPalette.includes('голуб') || rawPalette.includes('blue')) {
      state.frameColor = 'black';
      state.textColor = 'white';
      setRadioValue('map-mode-group', 'map_mode', 'blue_rivers');
    } else if (rawPalette.includes('парк') || rawPalette.includes('parks')) {
      state.frameColor = rawPalette.includes('бел') || rawPalette.includes('white') ? 'white' : 'black';
      state.textColor = state.frameColor === 'white' ? 'black' : 'white';
      setRadioValue('map-mode-group', 'map_mode', 'emerald_parks');
    } else if (rawPalette.includes('чб') || rawPalette.includes('bw')) {
      state.frameColor = rawPalette.includes('бел') || rawPalette.includes('white') ? 'white' : 'black';
      state.textColor = state.frameColor === 'white' ? 'black' : 'white';
      setRadioValue('map-mode-group', 'map_mode', 'classic_bw');
    }
  }

  const rawMode = (params.get('map_mode') || '').trim().toLowerCase();
  const validModes = ['classic_bw', 'blue_rivers', 'emerald_rivers', 'emerald_parks', 'parks_blue_water'];
  if (validModes.includes(rawMode)) {
    setRadioValue('map-mode-group', 'map_mode', rawMode);
  }

  const rawMarker = (params.get('marker') || '').trim().toLowerCase().replace(/ё/g, 'е');
  if (rawMarker) {
    if (rawMarker.includes('сердц') || rawMarker.includes('heart')) {
      setRadioValue('marker-style-group', 'marker_style', 'heart_modern');
    } else if (rawMarker.includes('пин') || rawMarker.includes('pin')) {
      setRadioValue('marker-style-group', 'marker_style', 'pin_minimal');
    } else if (rawMarker === 'none' || rawMarker.includes('без')) {
      setRadioValue('marker-style-group', 'marker_style', 'none');
    }
  }

  const rawSize = (params.get('size') || '').trim().toLowerCase();
  if (rawSize && el.inpWindowMm) {
    let winMm = null;
    if (rawSize.includes('компакт') || rawSize.includes('compact') || rawSize === '90') winMm = '90';
    else if (rawSize.includes('стандарт') || rawSize.includes('standard') || rawSize === '110') winMm = '110';
    else if (rawSize.includes('крупн') || rawSize.includes('large') || rawSize === '130') winMm = '130';
    else if (
      rawSize.includes('макс') ||
      rawSize.includes('max') ||
      rawSize === 'xl' ||
      rawSize === '190' ||
      rawSize === '245'
    ) {
      winMm = '190';
    }
    if (winMm) el.inpWindowMm.value = winMm;
  }

  const rawNfcSide = (params.get('nfc_side') || '').trim().toLowerCase();
  let nfcPlacement = 'under_heart';
  if (rawNfcSide === 'back' || rawNfcSide === 'rear') {
    nfcPlacement = 'back';
  } else if (rawNfcSide === 'front' || rawNfcSide === 'podium') {
    nfcPlacement = 'front';
  } else if (rawNfcSide === 'under_heart' || rawNfcSide === 'heart') {
    nfcPlacement = 'under_heart';
  }
  if (rawNfcSide) {
    setRadioValue('nfc-placement-group', 'nfc_placement', nfcPlacement);
  }

  const rawNfc = (params.get('nfc') || '').trim().toLowerCase();
  if (rawNfc) {
    let nfcDiam = null;
    if (rawNfc === '1' || rawNfc === 'true' || rawNfc === 'yes' || rawNfc === '25') nfcDiam = '25';
    else if (rawNfc === '20') nfcDiam = '20';
    else if (rawNfc === '30') nfcDiam = '30';
    if (nfcDiam) {
      if (el.inpNfcEnabled) el.inpNfcEnabled.checked = true;
      setRadioValue('nfc-placement-group', 'nfc_placement', nfcPlacement);
      if (nfcPlacement === 'back' && el.inpBackplate) el.inpBackplate.checked = true;
      setRadioValue('nfc-diameter-group', 'nfc_diameter', nfcDiam);
    }
  }

  let deferredPreview = false;
  const rawAddress = (params.get('address') || '').trim();
  if (rawAddress) {
    el.searchInput.value = rawAddress;
    const coordMatch = rawAddress.match(/^\s*(-?\d{1,2}(?:\.\d+)?)\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*$/);
    if (coordMatch) {
      const lat = Number(coordMatch[1]);
      const lon = Number(coordMatch[2]);
      if (Number.isFinite(lat) && Number.isFinite(lon) && Math.abs(lat) <= 90 && Math.abs(lon) <= 180) {
        state.heartPinnedManually = false;
        state.centerLat = lat;
        state.centerLon = lon;
        state.heartLat = lat;
        state.heartLon = lon;
        map.jumpTo({ center: [lon, lat], zoom: 15.2 });
      }
    } else if (rawAddress.length >= 2) {
      deferredPreview = true;
      deferredSearchTimer = setTimeout(() => {
        deferredSearchTimer = null;
        runSearch({ autoSelectFirst: true });
      }, 220);
    }
  }

  return deferredPreview;
}

// ---------------------------------------------------------------------------
// Initial Bootstrap
// ---------------------------------------------------------------------------
const deferredBySearch = applyUrlParams();
syncNfcUI();
syncSwatchUI();
updatePhysicsAndBadge();
if (!state.userOrbited) {
  applyCameraPreset(state.showA1Bed ? 'bed' : (state.activeCameraView || 'iso'));
}

if (!deferredBySearch) {
  setTimeout(generatePreview, 350);
}
