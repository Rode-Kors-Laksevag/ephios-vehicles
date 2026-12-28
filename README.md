# ephios-vehicles

Standalone **Vehicle Management** plugin for stock [ephios](https://ephios.de/) (`>= 0.27`).

## Features

- **Fleet management**: Manage cars, ATVs, boats, and trailers with automatic photo EXIF orientation & resizing (pure Pillow), odometer/engine-hour tracking, fuel levels, low-fuel thresholds, and optional per-vehicle driving / boat-crew qualifications.
- **Bookings & calendar**: List, month calendar, and day column views; recurring bookings using stock `django-recurrence` (`RecurrenceField` and built-in `RecurrenceWidget`); configurable booking types with custom colors (via stock `ephios.extra.colors`), default descriptions, role flags (shift reservations / periodic inspections), group visibility, and responsible users/groups; approval requests via ephios Consequences for users without direct booking permissions.
- **Shift integration**: Reserve vehicles directly on shifts (`shift_forms`), show reserved vehicles on shift pages (`HTML_SHIFT_INFO`), and preserve vehicle reservations when copying shifts (`shift_copy`).
- **Driving log & QR trip registration**: Start/take over/end drives for fleet vehicles or private cars, full searchable/filterable driving log per car, and signed public QR links (generated with pure-Python `segno`, no extra `INSTALLED_APPS` required).
- **Optional external services**: Supports optional Statens vegvesen (EU-kontroll periodic inspection lookup) and BarentsWatch AIS credentials provided via stock ephios's `provide_dynamic_settings` signal (for example by installing the standalone `ephios-services` plugin). Without a credentials provider enabled, external lookups remain disabled.
- **GPS & AIS telemetry**:
  - Teltonika Codec 8 Extended TCP receiver (`python -m ephios receive_telemetry` on port 5027) for 15-digit IMEI GPS trackers.
  - Optional BarentsWatch AIS integration for 9-digit MMSI vessels.
- **Live vehicle map & optional geozones (`/map/`)**:
  - Interactive Leaflet map (assets bundled locally) with a layer switcher across all user-configured base layers and overlays, real-time GPS/AIS vehicle positions, historical route tracks (up to 8 days), optional geozone circle overlays, and automatic dynamic CSP `img-src` updates.
  - Strictly unconfigured out of the box—administrators add their own **Map providers** and optional **Geozones** under **Settings -> Management -> Map** (`/map/settings/`).
  - Optional automatic geozone (unregistered driving) and low-fuel deviation reporting when `ephios-deviations` is also installed and enabled.
- **Boat & SAR mode**: Dedicated boat operations UI with optional per-boat crew qualifications, engine hour timer, find markers, boat logbook, monthly UTC radio log, interactive Leaflet mission planner with live AIS SSE relay, homepage SAR call-out shortcut (`HTML_HOMEPAGE_INFO`), and optional OpenDrift Leeway drift simulation.

## Installation

Install into your ephios Python environment:

```bash
pip install ephios-vehicles
```

For optional OpenDrift SAR drift simulation support:

```bash
pip install "ephios-vehicles[sar]"
```

Run migrations and enable **Vehicle Management** (`ephios_vehicles`) under ephios Settings -> General -> Enabled plugins:

```bash
python -m ephios migrate
```

No edits to `ephios.settings`, `INSTALLED_APPS`, `MIDDLEWARE`, or `urls.py` are required.

## Configuration

All settings start strictly unconfigured until an administrator adds them under **Settings -> Management**:

- **Settings -> Vehicles** (`/vehicles/settings/`):
  - **Add vehicle** (`/vehicles/create/`): Per-vehicle technical fields and optional driving / boat-crew qualifications live directly on the vehicle form.
  - **Driving types**: Create, edit, and delete driving types (mark one as **SAR / call-out driving type** if desired).
- **External APIs (optional)**: Install and enable the standalone `ephios-services` plugin to configure Statens vegvesen (EU-kontroll) or BarentsWatch AIS credentials via **Settings -> External services**.
- **Settings -> Booking types** (`/vehicles/booking-types/`): Configure booking types and optionally mark defaults for shift reservations or periodic inspections.
- **Settings -> Map** (`/map/settings/`):
  - **Map providers**: Add any number of slippy-map tile URL templates (base layers or overlays) with optional attribution and default selection for `/map/` and boat/drift maps. Zoom limits, `{s}` subdomains, and automatic initial map framing are handled with built-in defaults.
  - **Geozones**: Optionally add one or more named home-base geozones (name, center coordinates, radius). Configured geozones are monitored automatically and shown as a toggleable overlay on `/map/`.
- **Automatic deviation category** (when `ephios-deviations` is installed and at least one category exists): Configured directly under **Settings -> Deviation types**.

### Teltonika telemetry daemon

```bash
python -m ephios receive_telemetry
```

## Compatibility

Built strictly on stock `ephios==0.27.1` plugin signals, mixins, preferences, and templates with zero core modifications.
