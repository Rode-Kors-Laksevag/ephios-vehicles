import {initMapLayers, readMapConfig} from "./map_layers.js";

const form = document.getElementById("opendrift-form");
const status = document.getElementById("opendrift-status");
const messages = document.getElementById("messages");
const images = {
    animation: document.getElementById("opendrift-animation"),
    plot: document.getElementById("opendrift-plot"),
};

function showError(text) {
    status.textContent = messages ? "" : text;
    if (!messages) return;
    messages.replaceChildren();
    message("danger", text);
}

async function fetchJson(url, options) {
    const response = await fetch(url, options);
    const data = await response.json();
    return response.ok ? data : {...data, error: data.error || form.dataset.error};
}

form.addEventListener("submit", async event => {
    event.preventDefault();
    messages?.replaceChildren();
    status.textContent = form.dataset.running;
    try {
        const started = await fetchJson(form.action, {method: "POST", body: new FormData(form)});
        let result = started;
        while (!result.error && !result.plot) {
            await new Promise(resolve => setTimeout(resolve, 3000));
            result = await fetchJson(started.url);
        }
        if (result.error) {
            showError(result.error);
            return;
        }
        status.textContent = "";
        for (const [name, image] of Object.entries(images)) {
            image.hidden = !result[name];
            if (result[name]) image.src = result[name];
        }
    } catch {
        showError(form.dataset.error);
    }
});

// A tap on the chart puts the last known position there; a typed or pasted "lat, lon" moves it.
const field = (name) => form.elements[name];
const lkp = document.getElementById("op-lkp");
const mapEl = document.getElementById("opendrift-map");
const mapConfig = readMapConfig("boat-map-config");
const hasFieldPos = Boolean(field("lat").value && field("lon").value);
const hasDefaultCenter = Number.isFinite(mapConfig.default_lat) && Number.isFinite(mapConfig.default_lng);
const initLat = hasFieldPos ? +field("lat").value : (hasDefaultCenter ? mapConfig.default_lat : 0);
const initLon = hasFieldPos ? +field("lon").value : (hasDefaultCenter ? mapConfig.default_lng : 0);
const initZoom = Number.isFinite(mapConfig.default_zoom) ? mapConfig.default_zoom : (hasFieldPos || hasDefaultCenter ? 11 : 2);
const map = L.map(mapEl, {maxZoom: 22}).setView([initLat, initLon], initZoom);
initMapLayers(map, mapConfig, {position: "topright"});
const dot = L.marker(map.getCenter());

function setLkp(latlng, typed = false) {
    field("lat").value = latlng.lat.toFixed(5);
    field("lon").value = latlng.lng.toFixed(5);
    if (!typed) lkp.value = `${field("lat").value}, ${field("lon").value}`;
    dot.setLatLng(latlng).addTo(map);
}

if (field("lat").value && field("lon").value) setLkp(L.latLng(+field("lat").value, +field("lon").value));
map.on("click", (event) => setLkp(event.latlng));
lkp.addEventListener("input", () => {
    const [lat, lon] = lkp.value.split(",").map(Number);
    if (lat && lon) setLkp(L.latLng(lat, lon), true);
});
