import L from 'leaflet'

// Background map styles. All are loaded directly by the browser; the rest of the app keeps
// "Referrer-Policy: no-referrer", but tile servers (OpenStreetMap in particular) require a Referer
// header and answer "Access blocked" without one - so tile images send only the site origin.
const COMMON = { maxZoom: 19, referrerPolicy: 'strict-origin-when-cross-origin', crossOrigin: false }
export const BASEMAPS = {
  street: {
    label: 'Street map',
    url: 'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png',
    opts: { subdomains: 'abcd', attribution: '© OpenStreetMap contributors © CARTO' },
  },
  osm: {
    label: 'OpenStreetMap',
    url: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
    opts: { attribution: '© OpenStreetMap contributors' },
  },
  light: {
    label: 'Light (grey)',
    url: 'https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png',
    opts: { subdomains: 'abcd', attribution: '© OpenStreetMap contributors © CARTO' },
  },
  satellite: {
    label: 'Satellite',
    url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
    opts: { maxZoom: 18, attribution: 'Imagery © Esri, Maxar, Earthstar Geographics' },
  },
}
const KEY = 'cdr_basemap'

/** Add the background map + a "map style" switcher (top-right) to a Leaflet map. */
export function addBasemap(map) {
  const saved = (() => { try { return localStorage.getItem(KEY) } catch { return null } })()
  const layers = {}
  for (const [k, b] of Object.entries(BASEMAPS)) layers[b.label] = L.tileLayer(b.url, { ...COMMON, ...b.opts })
  // offline / blocked fallback: no background, markers still work
  layers['No background (offline)'] = L.layerGroup()
  const startKey = saved && (BASEMAPS[saved] || saved === 'none') ? saved : 'street'
  const start = startKey === 'none' ? layers['No background (offline)'] : layers[BASEMAPS[startKey].label]
  start.addTo(map)
  L.control.layers(layers, null, { position: 'topright', collapsed: true }).addTo(map)
  map.on('baselayerchange', (e) => {
    const k = Object.keys(BASEMAPS).find((x) => BASEMAPS[x].label === e.name) || 'none'
    try { localStorage.setItem(KEY, k) } catch { /* ignore */ }
  })
  return layers
}
