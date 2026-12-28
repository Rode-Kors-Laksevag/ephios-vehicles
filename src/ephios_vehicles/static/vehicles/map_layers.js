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
    const node = document.getElementById(scriptId);
    if (!node) {
        return {
            base_layers: [],
            overlays: [],
            default_provider_id: null,
            default_lat: null,
            default_lng: null,
            default_zoom: null,
            geozones: [],
        };
    }
    try {
        return JSON.parse(node.textContent);
    } catch {
        return {
            base_layers: [],
            overlays: [],
            default_provider_id: null,
            default_lat: null,
            default_lng: null,
            default_zoom: null,
            geozones: [],
        };
    }
}

function buildTileLayer(provider) {
    const options = {
        attribution: escapeHtml(provider.attribution || ""),
        minZoom: Number.isFinite(provider.min_zoom) ? provider.min_zoom : 0,
        maxZoom: Number.isFinite(provider.max_zoom) ? provider.max_zoom : 18,
    };
    if (provider.subdomains) {
        options.subdomains = provider.subdomains;
    }
    return L.tileLayer(provider.tile_url, options);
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
