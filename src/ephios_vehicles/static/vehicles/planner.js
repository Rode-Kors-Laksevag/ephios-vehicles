import {
    DEFAULT_MAX_ZOOM,
    FALLBACK_CENTER,
    FALLBACK_ZOOM,
    initMapLayers,
    readMapConfig,
    validCenter,
} from "./map_layers.js?v=2";

const element = document.getElementById("op-map");
const mapConfig = readMapConfig("boat-map-config");
// The planner fills the window below the header, edge to edge, on every browser: the page gets a
// class and the card's height is measured here, not left to :has() and dvh, which older Android
// browsers do not know.
const card = element.closest(".op-plan");
document.documentElement.classList.add("op-full");
const fit = () => {
    card.style.height = `${Math.max(320, window.innerHeight - (card.getBoundingClientRect().top + window.scrollY))}px`;
};
fit();
// The route, the choices and the view are kept per boat, so a refresh brings the plan back.
const KEY = `planner:${element.dataset.boat}`;
const saved = (() => {
    try {
        return JSON.parse(localStorage.getItem(KEY)) || {};
    } catch (error) {
        return {};
    }
})();
const store = (changes) => {
    Object.assign(saved, changes);
    try {
        localStorage.setItem(KEY, JSON.stringify(saved));
    } catch (error) {
        /* no storage */
    }
};
for (const name of ["op-speed", "op-ring"]) {
    const radio = document.querySelector(`[name="${name}"][value="${saved[name]}"]`);
    if (radio) radio.checked = true;
}
// Plain lists of [lat, lng] in storage, Leaflet points on the map.
const plain = (list) => list.map((point) => [point.lat, point.lng]);
const latlngs = (list) => list.map(([lat, lng]) => L.latLng(lat, lng));
const checked = (name) => +document.querySelector(`[name="${name}"]:checked`).value;
const clock = (ms) => new Date(ms).toTimeString().slice(0, 5);
const duration = (hours) => (Math.round(hours * 60) < 60 ? `${Math.round(hours * 60)} min` : `${Math.floor(hours)} t ${Math.round(hours * 60) % 60} min`);
// NAIS's metres per second in a knot, its kind of vessel for each AIS ship type, and the minutes of
// the distance circles it draws around a chosen ship.
const KNOT = 0.514444;
const KINDS = {30: "Fishing", 31: "Tug", 32: "Tug", 33: "Dredging", 34: "Dive", 35: "Military", 36: "Sailing", 37: "Pleasurecraft", 50: "Pilot", 51: "SAR", 52: "Tug", 55: "Police", 58: "Medical"};
const DECADES = {4: "HighSpeedCraft", 6: "Passenger", 7: "Cargo", 8: "Tanker"};
const CIRCLES = [6, 12, 24, 36, 48, 60, 180, 360, 540];
// The point that far along that bearing in degrees, as turf's destination finds it on NAIS's sphere.
const offset = (from, metres, bearing) => {
    const [lat, angle, turn] = [(from.lat * Math.PI) / 180, metres / 6371008.8, (bearing * Math.PI) / 180];
    const to = Math.asin(Math.sin(lat) * Math.cos(angle) + Math.cos(lat) * Math.sin(angle) * Math.cos(turn));
    return L.latLng((to * 180) / Math.PI, from.lng + (Math.atan2(Math.sin(turn) * Math.sin(angle) * Math.cos(lat), Math.cos(angle) - Math.sin(lat) * Math.sin(to)) * 180) / Math.PI);
};
const DEFAULT_ZOOM = 13;
const hasBoatPos = Boolean(element.dataset.lat && element.dataset.lon);
const fallbackCenter = validCenter(mapConfig.fallback_center)
    ? mapConfig.fallback_center
    : FALLBACK_CENTER;
const hasCenter = hasBoatPos || validCenter(mapConfig.fallback_center);
const start = L.latLng(
    hasBoatPos ? +element.dataset.lat : fallbackCenter[0],
    hasBoatPos ? +element.dataset.lon : fallbackCenter[1]
);
const initialZoom = hasCenter ? DEFAULT_ZOOM : FALLBACK_ZOOM;
const map = L.map(element, {maxZoom: DEFAULT_MAX_ZOOM}).setView(saved.view?.center ?? start, saved.view?.zoom ?? initialZoom);
const own = L.marker(start, {icon: L.divIcon({className: "op-ship", html: `<img src="${element.dataset.vesselsUrl}vesselSAR.svg" alt="">`, iconSize: [40, 40]}), interactive: false}).addTo(map).on("move", draw);
const tappable = L.canvas({tolerance: 12});
const route = L.layerGroup().addTo(map);
const ships = {};
// Done and Edit route are plain buttons toggled here, not a checkbox read with :has(), which older
// Android browsers do not know.
let locked = Boolean(saved.locked);
const editing = () => !locked;
let points = latlngs(saved.points ?? []);
let history = (saved.history ?? []).map(latlngs);
let chosen = null;

// NAIS's distance circles around the chosen ship with its course and heading 6 minutes ahead, or else
// around the boat, the route with each point's arrival, and its length.
function draw() {
    const speed = checked("op-speed");
    const line = [own.getLatLng(), ...points];
    const ship = ships[chosen]?.speed ? ships[chosen] : null;
    const rings = ship ? CIRCLES.map((minutes) => [ship.at, ship.speed, minutes]) : [1, 2, 3, 4].filter(() => checked("op-ring")).map((k) => [line[0], speed, checked("op-ring") * k]);
    let distance = 0;
    route.clearLayers();
    for (const [centre, knots, minutes] of rings) {
        const radius = knots * KNOT * minutes * 60;
        // NAIS's 64-step circle, started in the south so its label reads upright along the top, with a
        // white edge so it stands out on the chart.
        const circle = Array.from({length: 65}, (_, i) => offset(centre, radius, 180 + (i * 360) / 64));
        L.polyline(circle, {color: "#fff", weight: 6, opacity: 0.9, interactive: false}).addTo(route);
        L.polyline(circle, {color: "#0c1012", weight: 2.5, dashArray: "10 8", interactive: false})
            .addTo(route)
            .setText(`Distanse etter ${minutes < 60 ? `${minutes}min` : `${minutes / 60}t`}: ${(radius / 1852).toLocaleString("nb-NO", {maximumFractionDigits: 1})}nm`, {center: true, offset: -8, attributes: {class: "op-ring"}});
    }
    for (const [bearing, name, color, dashArray] of ship ? [[ship.course, "Kurs", "#333"], [ship.heading, "Stevning", "rgba(100, 100, 100, 0.5)", "4 4"]] : []) {
        if (bearing == null) continue;
        const end = offset(ship.at, ship.speed * KNOT * 360, bearing);
        L.polyline([ship.at, end], {color, dashArray, weight: 2, interactive: false}).addTo(route).setText(map.getZoom() >= 10 ? name : "", {center: true, offset: name === "Kurs" ? -6 : 14, attributes: {class: "op-ring"}});
        const arrow = L.marker(end, {icon: L.divIcon({className: "op-arrow", html: "<i class=\"fas fa-chevron-up\"></i>"}), interactive: false}).addTo(route);
        Object.assign(arrow.getElement().firstChild.style, {rotate: `${bearing}deg`, color});
        if (name === "Kurs" && map.getZoom() >= 13) arrow.bindTooltip(`Forventet posisjon ${new Date(ship.time + 360e3).toLocaleTimeString("nb-NO")}`, {permanent: true, direction: "bottom"});
    }
    points.forEach((point, i) => {
        distance += map.distance(line[i], point) / 1852;
        L.circleMarker(point, {radius: 6, renderer: tappable, bubblingMouseEvents: false})
            .bindTooltip(clock(Date.now() + (distance / speed) * 36e5), {permanent: true})
            .on("click", () => editing() && change(points.filter((_, j) => j !== i)))
            .addTo(route);
    });
    L.polyline(line).addTo(route);
    element.style.setProperty("--zoom", map.getZoom());
    store({points: plain(points), history: history.map(plain), "op-speed": speed, "op-ring": checked("op-ring")});
    document.getElementById("op-undo").disabled = !history.length;
    document.getElementById("op-clear").disabled = !points.length;
    document.getElementById("op-distance").textContent = points.length ? `${distance.toFixed(1)} nm` : "–";
    document.getElementById("op-duration").textContent = points.length ? duration(distance / speed) : "–";
    document.getElementById("op-eta").textContent = points.length ? clock(Date.now() + (distance / speed) * 36e5) : "–";
}

function change(next) {
    history = [...history, points].slice(-50);
    points = next;
    draw();
}

function lock(on) {
    locked = on;
    store({locked: on});
    card.classList.toggle("op-is-locked", on);
}

initMapLayers(map, mapConfig, {position: "topright"});
window.addEventListener("resize", () => {
    fit();
    map.invalidateSize();
});
map.on("zoomend", draw);
map.on("click", (event) => editing() && change([...points, event.latlng]));
document.querySelectorAll("[name=op-speed], [name=op-ring]").forEach((radio) => radio.addEventListener("change", draw));
document.getElementById("op-undo").addEventListener("click", () => {
    points = history.pop() ?? points;
    draw();
});
document.getElementById("op-clear").addEventListener("click", () => change([]));
document.getElementById("op-done").addEventListener("click", () => lock(true));
document.getElementById("op-edit").addEventListener("click", () => lock(false));
// A tapped button lets go of its focus, so it does not stay looking pressed on a touch screen.
card.querySelector(".card-footer").addEventListener("click", (event) => event.target.closest("button")?.blur());
lock(locked);
map.on("moveend", () => store({view: {center: [map.getCenter().lat, map.getCenter().lng], zoom: map.getZoom()}}));
draw();

// Find the boat: the map centres on the boat and keeps it centred as it moves, until the chart is
// dragged. It starts that way, so the map opens on the boat.
const locate = L.control({position: "topleft"});
let following = false;
locate.onAdd = () => {
    const bar = L.DomUtil.create("div", "leaflet-bar leaflet-control");
    const button = L.DomUtil.create("a", "op-locate", bar);
    button.href = "#";
    button.role = "button";
    button.title = button.ariaLabel = "Sentrer på båten";
    button.innerHTML = '<i class="fas fa-location-arrow" aria-hidden="true"></i>';
    L.DomEvent.disableClickPropagation(bar);
    L.DomEvent.on(button, "click", (event) => {
        L.DomEvent.preventDefault(event);
        follow(true);
    });
    return bar;
};
locate.addTo(map);

function follow(on) {
    following = on;
    store({following: on});
    locate.getContainer().classList.toggle("op-following", on);
    if (on) map.setView(own.getLatLng(), Math.max(map.getZoom(), 13));
}

own.on("move", () => following && map.panTo(own.getLatLng()));
map.on("dragstart", () => following && follow(false));
follow(saved.following ?? true);

// The ships around the boat as NAIS draws them as BarentsWatch reports them: icon turned to heading,
// course 6 minutes ahead and track over the last 12 minutes; a tap chooses a ship, a second lets go.
const ais = new EventSource(`${element.dataset.shipsUrl}?bbox=${start.toBounds(150e3).toBBoxString()}`);
ais.addEventListener("message", (event) => {
    const {geometry, properties: ship} = JSON.parse(event.data);
    const at = L.latLng(geometry.coordinates[1], geometry.coordinates[0]);
    // AIS sends 511 for a heading it does not know; the ship then points along its course.
    const heading = ship.trueHeading === 511 ? null : ship.trueHeading;
    const pointing = `${heading ?? ship.courseOverGround ?? 0}deg`;
    if (String(ship.mmsi) === element.dataset.mmsi) {
        own.getElement().firstChild.style.rotate = pointing;
        return own.setLatLng(at);
    }
    const time = Date.parse(ship.msgtime);
    const ahead = offset(at, (ship.speedOverGround ?? 0) * KNOT * 360, ship.courseOverGround ?? 0);
    const kind = KINDS[ship.shipType] ?? DECADES[Math.floor(ship.shipType / 10)] ?? "Default";
    const marker = L.marker(at, {icon: L.divIcon({className: "op-ship", html: `<img src="${element.dataset.vesselsUrl}vessel${kind}.svg" alt=""><span></span>`, iconSize: [40, 40]})});
    const track = [...(ships[ship.mmsi]?.track ?? []).filter((point) => point.time > time - 720e3), {at, time}];
    ships[ship.mmsi]?.layer.remove();
    ships[ship.mmsi] = {at, time, track, speed: ship.speedOverGround, course: ship.courseOverGround, heading, layer: L.layerGroup([
        L.polyline(track.map((point) => point.at), {color: "#e38d09", weight: 2, dashArray: "5 5", interactive: false}),
        L.polyline([at, ahead], {color: "#333", weight: 1.5, interactive: false}),
        marker.bindTooltip(Object.assign(document.createElement("span"), {innerText: `${ship.name || ship.mmsi}\n${element.dataset.courseLabel} ${Math.round(ship.courseOverGround ?? 0)}° · ${element.dataset.speedLabel} ${ship.speedOverGround ?? 0} kn`})).on("click", () => {
            chosen = chosen === ship.mmsi ? null : ship.mmsi;
            draw();
        }),
    ]).addTo(map)};
    marker.getElement().firstChild.style.rotate = pointing;
    marker.getElement().lastChild.textContent = ship.name ?? "";
    if (chosen === ship.mmsi) draw();
});
