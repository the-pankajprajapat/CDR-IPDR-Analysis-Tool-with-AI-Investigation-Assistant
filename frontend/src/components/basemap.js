import L from 'leaflet'
import { api } from '../api.js'

// Background maps. Tile images send only the site origin as Referer (OpenStreetMap blocks requests
// without one, and MapTiler uses it to check the key's allowed origins); the rest of the app keeps
// "Referrer-Policy: no-referrer".
const COMMON = { maxZoom: 19, referrerPolicy: 'strict-origin-when-cross-origin' }
const MT_ATTR = '<a href="https://www.maptiler.com/copyright/" target="_blank" rel="noopener">© MapTiler</a> <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">© OpenStreetMap contributors</a>'

// free fall-backs (used when no MapTiler key is configured, or the key is rejected)
const FREE = {
  street: { label: 'Street map (CARTO)', url: 'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png', opts: { subdomains: 'abcd', attribution: '© OpenStreetMap contributors © CARTO' } },
  osm: { label: 'OpenStreetMap', url: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png', opts: { attribution: '© OpenStreetMap contributors' } },
  light: { label: 'Light (CARTO)', url: 'https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png', opts: { subdomains: 'abcd', attribution: '© OpenStreetMap contributors © CARTO' } },
  esri_sat: { label: 'Satellite (Esri)', url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', opts: { maxZoom: 18, attribution: 'Imagery © Esri, Maxar, Earthstar Geographics' } },
}

export function maptilerUrl(style, key) {
  const ext = style === 'satellite' || style === 'hybrid' ? 'jpg' : 'png'
  return `https://api.maptiler.com/maps/${style}/256/{z}/{x}/{y}{r}.${ext}?key=${encodeURIComponent(key)}`
}

let cfgPromise = null
export function getMapConfig() {
  if (!cfgPromise) cfgPromise = api.get('/api/config').then((c) => c.map).catch(() => ({ provider: 'free' }))
  return cfgPromise
}
export function resetMapConfig() { cfgPromise = null }

const KEY = 'cdr_basemap'
const saved = () => { try { return localStorage.getItem(KEY) } catch { return null } }

/** Add the background map + a "map style" switcher (top-right) to a Leaflet map. */
export function addBasemap(map) {
  let alive = true
  map.on('unload', () => { alive = false })
  getMapConfig().then((cfg) => {
    if (!alive || !map._container) return
    const defs = {}
    if (cfg.provider === 'maptiler' && cfg.maptiler_key) {
      // the configured style first, then the most useful other MapTiler styles
      const order = [cfg.style, 'streets-v2', 'hybrid', 'satellite', 'topo-v2'].filter((s, i, a) => s && a.indexOf(s) === i)
      for (const s of order) defs['mt:' + s] = { label: (cfg.styles || {})[s] || s, url: maptilerUrl(s, cfg.maptiler_key), opts: { attribution: MT_ATTR, tileSize: 256 }, maptiler: true }
    }
    for (const [k, v] of Object.entries(FREE)) defs[k] = v
    const layers = {}
    const byLabel = {}
    for (const [k, d] of Object.entries(defs)) {
      const layer = L.tileLayer(d.url, { ...COMMON, ...d.opts })
      layers[d.label] = layer
      byLabel[d.label] = k
      if (d.maptiler) watchKey(map, layer, layers[FREE.street.label] || null)
    }
    layers['No background (offline)'] = L.layerGroup()
    byLabel['No background (offline)'] = 'none'
    const first = Object.keys(defs)[0]
    const want = saved()
    const startKey = want && (defs[want] || want === 'none') ? want : first
    const start = startKey === 'none' ? layers['No background (offline)'] : layers[defs[startKey].label]
    start.addTo(map)
    L.control.layers(layers, null, { position: 'topright', collapsed: true }).addTo(map)
    map.on('baselayerchange', (e) => { try { localStorage.setItem(KEY, byLabel[e.name] || 'none') } catch { /* ignore */ } })
  })
}

// If MapTiler rejects the key (wrong key, quota, or origin not allowed) no tile ever loads:
// switch to the free street map and tell the user why.
function watchKey(map, layer, fallback) {
  let ok = 0
  let bad = 0
  layer.on('tileload', () => { ok += 1 })
  layer.on('tileerror', () => {
    bad += 1
    if (ok === 0 && bad === 4 && map.hasLayer(layer) && fallback) {
      map.removeLayer(layer)
      fallback.addTo(map)
      const note = L.control({ position: 'bottomright' })
      note.onAdd = () => {
        const d = L.DomUtil.create('div', 'map-note')
        d.innerHTML = 'MapTiler did not accept the API key (check the key, its allowed origins or quota under Admin → Settings) – showing the free street map.'
        return d
      }
      note.addTo(map)
    }
  })
}
