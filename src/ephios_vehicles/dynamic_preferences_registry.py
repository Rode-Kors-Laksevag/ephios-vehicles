from datetime import date

from django.utils.translation import gettext_lazy as _
from dynamic_preferences.registries import global_preferences_registry
from dynamic_preferences.types import DatePreference, StringPreference

from ephios.core.dynamic_preferences_registry import internal_section


@global_preferences_registry.register
class LastInspectionLookup(DatePreference):
    name = "vehicles_last_inspection_lookup"
    verbose_name = _("Last EU-kontroll lookup")
    section = internal_section
    required = False
    default = date(1970, 1, 1)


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
