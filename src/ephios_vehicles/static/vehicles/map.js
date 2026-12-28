import {
    DEFAULT_MAX_ZOOM,
    FALLBACK_CENTER,
    FALLBACK_ZOOM,
    initMapLayers,
    readMapConfig,
} from "./map_layers.js?v=2";

const element = document.getElementById("vehicle-map");
const filter = document.getElementById("vehicle-map-filter");
if (element && filter) {
    const config = readMapConfig("vehicle-map-config");
    const HOUR = 36e5;
    const DEFAULT_ZOOM = 12;
    let data = {positions: {}, tracks: {}};
    let fitted = false;

    const map = L.map(element, {maxZoom: DEFAULT_MAX_ZOOM}).setView(FALLBACK_CENTER, FALLBACK_ZOOM);
    initMapLayers(map, config, {
        position: "topleft",
        geozoneLabel: element.dataset.geozonesLabel || "Geozones",
    });

    if ((config.geozones ?? []).length) {
        const bounds = L.latLngBounds(
            config.geozones.map((zone) => [zone.latitude, zone.longitude])
        );
        map.fitBounds(bounds.pad(0.25), {maxZoom: DEFAULT_ZOOM});
    }

    const vehicles = [...filter.querySelectorAll("[name=track]")].map((box) => {
        const label = L.DomUtil.create(
            "span",
            "position-absolute top-50 start-100 translate-middle-y ms-1 px-1 rounded bg-white text-dark small text-nowrap"
        );
        label.textContent = box.parentElement.textContent.trim();
        const icon = L.divIcon({
            className: "bg-dark border border-2 border-white rounded-circle",
            html: label,
            iconSize: [12, 12],
        });
        const marker = L.marker([0, 0], {icon});
        return {
            box,
            marker,
            line: L.polyline([], {
                color: "#ff00ff",
                weight: 5,
                opacity: 1,
                interactive: false,
            }).addTo(map),
        };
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
        const activePoints = [];
        for (const {box, marker, line} of vehicles) {
            const shown = box.checked;
            const point = data.positions[box.value];
            line.setLatLngs(shown ? (data.tracks[box.value] ?? []) : []);
            if (point) {
                marker.setLatLng(point).addTo(map);
                activePoints.push([point[0], point[1]]);
            } else {
                marker.remove();
            }
        }
        if (!fitted && activePoints.length) {
            fitted = true;
            if (activePoints.length === 1) {
                map.setView(activePoints[0], DEFAULT_ZOOM);
            } else {
                map.fitBounds(L.latLngBounds(activePoints).pad(0.2), {maxZoom: DEFAULT_ZOOM});
            }
        }
    }

    filter.addEventListener("change", draw);
    filter.elements.period.addEventListener("change", reload);
    reload();
    setInterval(reload, 30000);
}
