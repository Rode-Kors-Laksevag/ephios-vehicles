from datetime import date

from django import forms
from django.utils.translation import gettext_lazy as _
from dynamic_preferences.preferences import Section
from dynamic_preferences.registries import global_preferences_registry
from dynamic_preferences.types import DatePreference, FloatPreference, IntegerPreference, StringPreference

from ephios.core.dynamic_preferences_registry import internal_section

DEFAULT_MAP_TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
DEFAULT_MAP_TILE_ATTRIBUTION = "© OpenStreetMap contributors"
DEFAULT_SEA_TILE_URL = (
    "https://cache.kartverket.no/v1/wmts/1.0.0/sjokartraster/default/webmercator/{z}/{y}/{x}.png"
)
DEFAULT_MAP_TILES_URL = DEFAULT_SEA_TILE_URL
DEFAULT_MAP_LATITUDE = 51.1657
DEFAULT_MAP_LONGITUDE = 10.4515
DEFAULT_MAP_ZOOM = 12
DEFAULT_GEOZONE_RADIUS_METERS = 300

map_global_section = Section("map", verbose_name=_("Map"))
custom_services_global_section = Section("custom_services")


def _validate_coordinate(value, minimum, maximum):
    text = (value or "").strip()
    if not text:
        return
    try:
        coord = float(text)
    except ValueError:
        raise forms.ValidationError(_("Enter a valid number.")) from None
    if not (minimum <= coord <= maximum):
        raise forms.ValidationError(
            _("Ensure this value is between %(min)s and %(max)s.")
            % {"min": minimum, "max": maximum}
        )


@global_preferences_registry.register
class LastInspectionLookup(DatePreference):
    name = "vehicles_last_inspection_lookup"
    verbose_name = _("Last EU-kontroll lookup")
    section = internal_section
    required = False
    default = date(1970, 1, 1)


@global_preferences_registry.register
class MapTileUrl(StringPreference):
    name = "tile_url"
    verbose_name = _("Tile URL")
    help_text = _(
        "Slippy-map tile URL template passed to Leaflet (e.g. "
        "https://tile.openstreetmap.org/{z}/{x}/{y}.png). Its origin is automatically added "
        "to the map view's Content-Security-Policy img-src header."
    )
    section = map_global_section
    default = DEFAULT_MAP_TILE_URL
    required = True


@global_preferences_registry.register
class MapTileAttribution(StringPreference):
    name = "tile_attribution"
    verbose_name = _("Tile attribution")
    help_text = _("Attribution text shown in the Leaflet attribution control.")
    section = map_global_section
    default = DEFAULT_MAP_TILE_ATTRIBUTION
    required = False


@global_preferences_registry.register
class MapSeaTileUrl(StringPreference):
    name = "sea_tile_url"
    verbose_name = _("Nautical chart tile URL")
    help_text = _(
        "Slippy-map tile URL template for nautical charts used by the boat mission planner "
        "and OpenDrift maps (leave empty for Kartverket sea chart WMTS)."
    )
    section = map_global_section
    default = DEFAULT_SEA_TILE_URL
    required = False


@global_preferences_registry.register
class MapDefaultLatitude(FloatPreference):
    name = "default_latitude"
    verbose_name = _("Default latitude")
    help_text = _("Initial map center latitude (also used as fallback for boat maps).")
    section = map_global_section
    default = DEFAULT_MAP_LATITUDE
    required = True
    field_kwargs = {"min_value": -90.0, "max_value": 90.0}


@global_preferences_registry.register
class MapDefaultLongitude(FloatPreference):
    name = "default_longitude"
    verbose_name = _("Default longitude")
    help_text = _("Initial map center longitude (also used as fallback for boat maps).")
    section = map_global_section
    default = DEFAULT_MAP_LONGITUDE
    required = True
    field_kwargs = {"min_value": -180.0, "max_value": 180.0}


@global_preferences_registry.register
class MapDefaultZoom(IntegerPreference):
    name = "default_zoom"
    verbose_name = _("Default zoom")
    help_text = _("Initial Leaflet zoom level (0 to 18).")
    section = map_global_section
    default = DEFAULT_MAP_ZOOM
    required = True
    field_kwargs = {"min_value": 0, "max_value": 18}


@global_preferences_registry.register
class GeozoneLatitude(StringPreference):
    name = "geozone_latitude"
    verbose_name = _("Geozone latitude")
    help_text = _(
        "Home base latitude in decimal degrees (for example 60.387) used for automatic "
        "vehicle geozone and low-fuel deviation reporting. Leave empty to disable."
    )
    section = map_global_section
    default = ""
    required = False

    def validate(self, value):
        _validate_coordinate(value, -90.0, 90.0)


@global_preferences_registry.register
class GeozoneLongitude(StringPreference):
    name = "geozone_longitude"
    verbose_name = _("Geozone longitude")
    help_text = _(
        "Home base longitude in decimal degrees (for example 5.298) used for automatic "
        "vehicle geozone and low-fuel deviation reporting. Leave empty to disable."
    )
    section = map_global_section
    default = ""
    required = False

    def validate(self, value):
        _validate_coordinate(value, -180.0, 180.0)


@global_preferences_registry.register
class GeozoneRadiusMeters(IntegerPreference):
    name = "geozone_radius_meters"
    verbose_name = _("Geozone radius (meters)")
    help_text = _(
        "Half-width in meters of the home base geozone box around the configured coordinates."
    )
    section = map_global_section
    default = DEFAULT_GEOZONE_RADIUS_METERS
    field_kwargs = {"min_value": 1}


class CustomServicePreference(StringPreference):
    default = ""
    section = custom_services_global_section
    required = False


@global_preferences_registry.register
class InspectionApiKey(CustomServicePreference):
    name = "inspection_api_key"
    verbose_name = _("EU-kontroll API key (Statens vegvesen)")


@global_preferences_registry.register
class BarentsWatchClientId(CustomServicePreference):
    name = "barentswatch_client_id"
    verbose_name = _("BarentsWatch AIS client ID")


@global_preferences_registry.register
class BarentsWatchClientSecret(CustomServicePreference):
    name = "barentswatch_client_secret"
    verbose_name = _("BarentsWatch AIS client secret")


for _name in (
    "vehicles_shift_booking_type",
    "vehicles_inspection_booking_type",
    "vehicles_sar_drive_type",
    "vehicles_deviation_type",
    "vehicles_crew_fartoysjef_qualification",
    "vehicles_crew_nestkommanderende_qualification",
    "vehicles_crew_matros_qualification",
):
    global_preferences_registry.register(
        type(
            _name,
            (StringPreference,),
            {"name": _name, "section": internal_section, "default": "", "required": False},
        )
    )
