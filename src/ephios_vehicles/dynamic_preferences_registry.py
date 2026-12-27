from datetime import date

from django.utils.translation import gettext_lazy as _
from dynamic_preferences.preferences import Section
from dynamic_preferences.registries import global_preferences_registry
from dynamic_preferences.types import DatePreference, StringPreference

from ephios.core.dynamic_preferences_registry import internal_section

DEFAULT_MAP_LATITUDE = 59.91
DEFAULT_MAP_LONGITUDE = 10.75
DEFAULT_MAP_TILES_URL = (
    "https://cache.kartverket.no/v1/wmts/1.0.0/sjokartraster/default/webmercator/{z}/{y}/{x}.png"
)

custom_services_global_section = Section("custom_services")


@global_preferences_registry.register
class LastInspectionLookup(DatePreference):
    name = "vehicles_last_inspection_lookup"
    verbose_name = _("Last EU-kontroll lookup")
    section = internal_section
    required = False
    default = date(1970, 1, 1)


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
