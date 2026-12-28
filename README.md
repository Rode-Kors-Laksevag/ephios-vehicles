# ephios-vehicles

Standalone **Vehicle Management** plugin for stock [ephios](https://ephios.de/) (`>= 0.27`).

## Features

- **Fleet management**: Manage cars, ATVs, boats, and trailers with automatic photo EXIF orientation & resizing (pure Pillow), odometer/engine-hour tracking, fuel levels, and low-fuel thresholds.
- **Bookings & calendar**: List, month calendar, and day column views; recurring bookings using stock `django-recurrence` (`RecurrenceField` and built-in `RecurrenceWidget`); configurable booking types with custom colors (via stock `ephios.extra.colors`), default descriptions, group visibility, and responsible users/groups; approval requests via ephios Consequences for users without direct booking permissions; maintenance & unavailability blocking.
- **Shift integration**: Reserve vehicles directly on shifts (`shift_forms`), show reserved vehicles on shift pages (`HTML_SHIFT_INFO`), and preserve vehicle reservations when copying shifts (`shift_copy`).
- **Driving log & QR trip registration**: Start/take over/end drives for fleet vehicles or private cars, full searchable/filterable driving log per car, and signed public QR links (generated with pure-Python `segno`, no extra `INSTALLED_APPS` required).
- **Periodic inspections (EU-kontroll)**: Optional daily lookup against Statens vegvesen (`custom_services__inspection_api_key`) with automatic inspection deadline bookings and notifications.
- **GPS & AIS telemetry**:
  - Teltonika Codec 8 Extended TCP receiver (`python -m ephios receive_telemetry` on port 5027) for 15-digit IMEI GPS trackers.
  - BarentsWatch AIS integration (`custom_services__barentswatch_client_id` / `custom_services__barentswatch_client_secret`) for 9-digit MMSI vessels.
- **Live vehicle map & geozone monitoring (`/map/`)**:
  - Interactive Leaflet map (assets bundled locally) showing real-time GPS/AIS vehicle positions and historical route tracks (up to 8 days) with time window and vehicle filters, gated by **Can view vehicle locations** (`vehicles.view_position_vehicle`).
  - Configurable map tiles, attribution, nautical chart tile URL, default center/zoom, and home-base geozone coordinates/radius under **Settings -> Management -> Map** (`/map/settings/`), with automatic dynamic CSP `img-src` updates.
  - Optional automatic geozone (unregistered driving) and low-fuel deviation reporting when `ephios-deviations` is also installed and enabled.
- **Boat & SAR mode**: Dedicated boat operations UI with crew seating by configured ephios qualifications, engine hour timer, find markers, boat logbook, monthly UTC radio log, interactive Leaflet mission planner with live AIS SSE relay, homepage SAR call-out shortcut (`HTML_HOMEPAGE_INFO`), and optional OpenDrift Leeway drift simulation.

## Installation

Install into your ephios Python environment:

```bash
pip install ephios-vehicles
```

For optional OpenDrift SAR drift simulation support:

```bash
pip install "ephios-vehicles[sar]"
```

Run migrations and enable **Vehicle Management** (`ephios_vehicles`) under ephios Settings -> Plugins:

```bash
python -m ephios migrate
```

No edits to `ephios.settings`, `INSTALLED_APPS`, `MIDDLEWARE`, or `urls.py` are required.

## Configuration

### Settings (UI)

Staff users configure everything in the stock ephios Settings UI under **Management**:

- **Settings -> Vehicles** (`/vehicles/settings/`):
  - **Add vehicle** (`/vehicles/create/`): Adding new vehicles is accessed from Settings rather than the main vehicle list.
  - `custom_services__inspection_api_key`: Statens vegvesen EU-kontroll API key.
  - `custom_services__barentswatch_client_id` / `custom_services__barentswatch_client_secret`: BarentsWatch AIS API credentials.
  - **Vehicle bindings**: Shift booking type, inspection booking type, SAR drive type (activates the homepage SAR shortcut), boat crew role qualifications, and (when `ephios-deviations` is enabled) default vehicle deviation category.
  - Driving types management (create, edit, delete driving types).
- **Settings -> Booking types** (`/vehicles/booking-types/`)
- **Settings -> Map** (`/map/settings/`):
  - `map__tile_url` / `map__tile_attribution`: Slippy-map tile template URL and attribution for `/map/`.
  - `map__sea_tile_url`: Nautical chart tile template URL for the boat mission planner and OpenDrift maps (default: Kartverket sea chart WMTS).
  - `map__default_latitude` / `map__default_longitude` / `map__default_zoom`: Default map center and zoom level.
  - `map__geozone_latitude` / `map__geozone_longitude` / `map__geozone_radius_meters`: Optional home-base geozone bounding box for automatic vehicle geozone and low-fuel deviation reporting.

### Internal dynamic preferences

Optional internal bindings configured via **Settings -> Vehicles** (`/vehicles/settings/`) for automatic bookings, SAR mode, boat crew roles, and optional vehicle deviations:
- `internal__vehicles_shift_booking_type`
- `internal__vehicles_inspection_booking_type`
- `internal__vehicles_sar_drive_type`
- `internal__vehicles_deviation_type`
- `internal__vehicles_crew_fartoysjef_qualification`
- `internal__vehicles_crew_nestkommanderende_qualification`
- `internal__vehicles_crew_matros_qualification`

### Teltonika telemetry daemon

```bash
python -m ephios receive_telemetry
```

## Compatibility

Built strictly on stock `ephios==0.27.1` plugin signals, mixins, preferences, and templates with zero core modifications.
