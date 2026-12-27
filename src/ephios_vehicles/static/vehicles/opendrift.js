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
const defaultLat = Number(mapEl.dataset.defaultLat) || 59.91;
const defaultLon = Number(mapEl.dataset.defaultLon) || 10.75;
const map = L.map("opendrift-map").setView([+field("lat").value || defaultLat, +field("lon").value || defaultLon], 11);
L.tileLayer(map.getContainer().dataset.tilesUrl, {attribution: "© Kartverket"}).addTo(map);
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
