const element = document.getElementById("vehicle-map");
const filter = document.getElementById("vehicle-map-filter");
const HOUR = 36e5;
let data = {positions: {}, tracks: {}};

const defaultLat = Number.parseFloat(element.dataset.defaultLat);
const defaultLng = Number.parseFloat(element.dataset.defaultLng);
const defaultZoom = Number.parseInt(element.dataset.defaultZoom, 10);
const center = [
    Number.isFinite(defaultLat) ? defaultLat : 0,
    Number.isFinite(defaultLng) ? defaultLng : 0,
];
const zoom = Number.isFinite(defaultZoom) ? defaultZoom : 12;

const map = L.map(element, {maxZoom: 18}).setView(center, zoom);
L.tileLayer(element.dataset.tilesUrl, {attribution: element.dataset.tilesAttribution ?? ""}).addTo(map);
const vehicles = [...filter.querySelectorAll("[name=track]")].map(box => {
    const label = L.DomUtil.create("span", "position-absolute top-50 start-100 translate-middle-y ms-1 px-1 rounded bg-white text-dark small text-nowrap");
    label.textContent = box.parentElement.textContent.trim();
    const icon = L.divIcon({className: "bg-dark border border-2 border-white rounded-circle", html: label, iconSize: [12, 12]});
    const marker = L.marker([0, 0], {icon});
    return {box, marker, line: L.polyline([], {color: "#ff00ff", weight: 5, opacity: 1, interactive: false}).addTo(map)};
});

async function reload() {
    const start = Date.now() - filter.elements.period.value * HOUR;
    const response = await fetch(`${element.dataset.positionsUrl}?from=${start}`);
    if (!response.ok) {
        return;
    }
    data = await response.json();
    draw();
}

function draw() {
    for (const {box, marker, line} of vehicles) {
        const shown = box.checked;
        const point = data.positions[box.value];
        line.setLatLngs(shown ? (data.tracks[box.value] ?? []) : []);
        if (point) {
            marker.setLatLng(point).addTo(map);
        } else {
            marker.remove();
        }
    }
}

filter.addEventListener("change", draw);
filter.elements.period.addEventListener("change", reload);
reload();
setInterval(reload, 30000);
