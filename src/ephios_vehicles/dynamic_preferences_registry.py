from datetime import date

from django import forms
from django.utils.translation import gettext_lazy as _
from dynamic_preferences.preferences import Section
from dynamic_preferences.registries import global_preferences_registry
from dynamic_preferences.types import DatePreference, StringPreference

from ephios.core.dynamic_preferences_registry import internal_section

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


def _validate_zoom(value):
    text = (value or "").strip()
    if not text:
        return
    try:
        zoom = int(text)
    except ValueError:
        raise forms.ValidationError(_("Enter a whole number.")) from None
    if not (0 <= zoom <= 22):
        raise forms.ValidationError(
            _("Ensure this value is between %(min)s and %(max)s.") % {"min": 0, "max": 22}
        )


@global_preferences_registry.register
class LastInspectionLookup(DatePreference):
    name = "vehicles_last_inspection_lookup"
    verbose_name = _("Last EU-kontroll lookup")
    section = internal_section
    required = False
    default = date(1970, 1, 1)


@global_preferences_registry.register
class MapDefaultLatitude(StringPreference):
    name = "default_latitude"
    verbose_name = _("Default latitude")
    help_text=_("Optional initial map center latitude (leave empty to auto-fit vehicles/geozones).")
    section = map_global_section
    default = ""
    required = False

    def validate(self, value):
        _validate_coordinate(value, -90.0, 90.0)


@global_preferences_registry.register
class MapDefaultLongitude(StringPreference):
    name = "default_longitude"
    verbose_name = _("Default longitude")
    help_text=_("Optional initial map center longitude (leave empty to auto-fit vehicles/geozones).")
    section = map_global_section
    default = ""
    required = False

    def validate(self, value):
        _validate_coordinate(value, -180.0, 180.0)


@global_preferences_registry.register
class MapDefaultZoom(StringPreference):
    name = "default_zoom"
    verbose_name = _("Default zoom")
    help_text=_("Optional initial Leaflet zoom level (0 to 22).")
    section = map_global_section
    default = ""
    required = False

    def validate(self, value):
        _validate_zoom(value)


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
