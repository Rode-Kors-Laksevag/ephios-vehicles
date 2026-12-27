from datetime import date

from django.utils.translation import gettext_lazy as _
from dynamic_preferences.preferences import Section
from dynamic_preferences.registries import global_preferences_registry
from dynamic_preferences.types import DatePreference, FloatPreference, StringPreference

from ephios.core.dynamic_preferences_registry import internal_section

DEFAULT_MAP_LATITUDE = 59.91
DEFAULT_MAP_LONGITUDE = 10.75
DEFAULT_MAP_TILES_URL = (
    "https://cache.kartverket.no/v1/wmts/1.0.0/sjokartraster/default/webmercator/{z}/{y}/{x}.png"
)

vehicles_global_section = Section("vehicles")
custom_services_global_section = Section("custom_services")


@global_preferences_registry.register
class LastInspectionLookup(DatePreference):
    name = "vehicles_last_inspection_lookup"
    verbose_name = _("Last EU-kontroll lookup")
    section = internal_section
    required = False
    default = date(1970, 1, 1)


@global_preferences_registry.register
class DefaultMapLatitude(FloatPreference):
    name = "map_default_latitude"
    verbose_name = _("Default map latitude")
    help_text = _(
        "Fallback latitude for the boat mission planner and OpenDrift maps when a boat has no recorded position."
    )
    section = vehicles_global_section
    default = DEFAULT_MAP_LATITUDE
    field_kwargs = {"min_value": -90.0, "max_value": 90.0}


@global_preferences_registry.register
class DefaultMapLongitude(FloatPreference):
    name = "map_default_longitude"
    verbose_name = _("Default map longitude")
    help_text = _(
        "Fallback longitude for the boat mission planner and OpenDrift maps when a boat has no recorded position."
    )
    section = vehicles_global_section
    default = DEFAULT_MAP_LONGITUDE
    field_kwargs = {"min_value": -180.0, "max_value": 180.0}


@global_preferences_registry.register
class MapTilesUrl(StringPreference):
    name = "map_tiles_url"
    verbose_name = _("Map tile URL")
    help_text = _(
        "Slippy map tile URL template for nautical charts (leave empty for Kartverket sea chart WMTS)."
    )
    section = vehicles_global_section
    default = DEFAULT_MAP_TILES_URL
    required = False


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
