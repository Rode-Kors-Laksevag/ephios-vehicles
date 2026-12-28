from django import forms
from django.contrib.messages.views import SuccessMessageMixin
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import FormView
from dynamic_preferences.exceptions import NotFoundInRegistry
from dynamic_preferences.forms import GlobalPreferenceForm, preference_form_builder
from dynamic_preferences.registries import global_preferences_registry

from ephios.core.models import Qualification
from ephios.extra.mixins import StaffRequiredMixin
from ephios_vehicles.models import BookingType, DriveType
from ephios_vehicles.receivers import _get_deviation_models


def _parse_pref_pk(preferences, *keys):
    for key in keys:
        try:
            raw = preferences.get(key, no_cache=True)
        except (KeyError, NotFoundInRegistry):
            continue
        if raw and str(raw).isdigit():
            return int(raw)
    return None


def _build_vehicle_settings_form_class():
    deviation_models = _get_deviation_models()

    binding_specs = [
        (
            "shift_booking_type",
            ("internal__vehicles_shift_booking_type",),
            BookingType,
            _("Shift booking type"),
            _("Booking type used when vehicles are reserved on shifts."),
        ),
        (
            "inspection_booking_type",
            ("internal__vehicles_inspection_booking_type",),
            BookingType,
            _("Inspection booking type"),
            _("Booking type used for automatic periodic inspection (EU-kontroll) deadlines."),
        ),
        (
            "sar_drive_type",
            ("internal__vehicles_sar_drive_type",),
            DriveType,
            _("SAR drive type"),
            _("Driving type used for SAR mode and the homepage call-out shortcut."),
        ),
        (
            "crew_fartoysjef_qualification",
            ("internal__vehicles_crew_fartoysjef_qualification",),
            Qualification,
            _("Boat captain qualification"),
            _("Required qualification for the captain (fartøysjef) role in boat mode."),
        ),
        (
            "crew_nestkommanderende_qualification",
            ("internal__vehicles_crew_nestkommanderende_qualification",),
            Qualification,
            _("Second-in-command qualification"),
            _("Required qualification for the second-in-command role in boat mode."),
        ),
        (
            "crew_matros_qualification",
            ("internal__vehicles_crew_matros_qualification",),
            Qualification,
            _("Deckhand qualification"),
            _("Required qualification for the deckhand (matros) role in boat mode."),
        ),
    ]
    if deviation_models is not None:
        _deviation_model, DeviationType = deviation_models
        binding_specs.append(
            (
                "vehicle_deviation_type",
                ("internal__vehicles_deviation_type", "internal__depot_vehicle_deviation_type"),
                DeviationType,
                _("Vehicle deviation category"),
                _(
                    "Default deviation category used for automatic vehicle deviations "
                    "(geozone, low fuel, and maintenance runs)."
                ),
            )
        )

    class VehicleSettingsForm(GlobalPreferenceForm):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            preferences = global_preferences_registry.manager()
            for field_name, pref_keys, model, label, help_text in binding_specs:
                queryset = model.objects.all()
                current_pk = _parse_pref_pk(preferences, *pref_keys)
                initial_obj = queryset.filter(pk=current_pk).first() if current_pk else None
                self.fields[field_name] = forms.ModelChoiceField(
                    queryset=queryset,
                    required=False,
                    label=label,
                    help_text=help_text,
                    initial=initial_obj,
                )

        def update_preferences(self):
            super().update_preferences()
            preferences = global_preferences_registry.manager()
            for field_name, pref_keys, _model, _label, _help_text in binding_specs:
                if field_name not in self.data:
                    continue
                chosen = self.cleaned_data.get(field_name)
                preferences[pref_keys[0]] = str(chosen.pk) if chosen is not None else ""

    return preference_form_builder(
        VehicleSettingsForm,
        preferences=[
            ("inspection_api_key", "custom_services"),
            ("barentswatch_client_id", "custom_services"),
            ("barentswatch_client_secret", "custom_services"),
        ],
    )


class VehicleSettingsView(StaffRequiredMixin, SuccessMessageMixin, FormView):
    template_name = "vehicles/settings.html"
    success_message = _("Settings saved successfully.")

    def get_form_class(self):
        return _build_vehicle_settings_form_class()

    def get_context_data(self, **kwargs):
        kwargs.setdefault("drivetype_list", DriveType.objects.all())
        return super().get_context_data(**kwargs)

    def form_valid(self, form):
        form.update_preferences()
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("vehicles:settings")
