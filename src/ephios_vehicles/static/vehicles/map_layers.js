export const DEFAULT_MAX_ZOOM = 20;
export const FALLBACK_CENTER = [0, 0];
export const FALLBACK_ZOOM = 2;

const DEFAULT_MIN_ZOOM = 0;
const DEFAULT_MAX_NATIVE_ZOOM = 18;

function escapeHtml(text) {
    return String(text ?? "").replace(/[&<>"']/g, (ch) => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
    }[ch]));
}

export function readMapConfig(scriptId) {
    const empty = {
        base_layers: [],
        overlays: [],
        default_provider_id: null,
        fallback_center: null,
        geozones: [],
    };
    const node = document.getElementById(scriptId);
    if (!node) {
        return empty;
    }
    try {
        return JSON.parse(node.textContent);
    } catch {
        return empty;
    }
}

export function validCenter(pair) {
    return (
        Array.isArray(pair) &&
        pair.length === 2 &&
        Number.isFinite(pair[0]) &&
        Number.isFinite(pair[1])
    );
}

function buildTileLayer(provider) {
    return L.tileLayer(provider.tile_url, {
        attribution: escapeHtml(provider.attribution || ""),
        minZoom: DEFAULT_MIN_ZOOM,
        maxNativeZoom: DEFAULT_MAX_NATIVE_ZOOM,
        maxZoom: DEFAULT_MAX_ZOOM,
    });
}

export function initMapLayers(map, config, {position = "topleft", geozoneLabel = "Geozones"} = {}) {
    const baseLayers = {};
    const overlays = {};
    let defaultLayer = null;

    for (const provider of config.base_layers ?? []) {
        const layer = buildTileLayer(provider);
        baseLayers[escapeHtml(provider.name)] = layer;
        if (provider.id === config.default_provider_id || !defaultLayer) {
            defaultLayer = layer;
        }
    }
    if (defaultLayer) {
        defaultLayer.addTo(map);
    }

    for (const provider of config.overlays ?? []) {
        overlays[escapeHtml(provider.name)] = buildTileLayer(provider);
    }

    const geozones = config.geozones ?? [];
    if (geozones.length) {
        const group = L.layerGroup(
            geozones.map((zone) => {
                const tip = document.createElement("span");
                tip.textContent = zone.name;
                return L.circle([zone.latitude, zone.longitude], {
                    radius: zone.radius_meters,
                    color: "#0d6efd",
                    weight: 2,
                    fillOpacity: 0.1,
                }).bindTooltip(tip);
            })
        );
        group.addTo(map);
        overlays[escapeHtml(geozoneLabel)] = group;
    }

    const baseCount = Object.keys(baseLayers).length;
    const overlayCount = Object.keys(overlays).length;
    if (baseCount > 1 || overlayCount > 0) {
        L.control.layers(baseLayers, overlays, {position}).addTo(map);
    }
}
