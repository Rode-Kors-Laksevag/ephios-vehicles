import threading
import uuid
from functools import cache
from itertools import groupby

from django import forms
from django.core.cache import cache as results
from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django.views.generic import FormView, View

from ephios.extra.mixins import StaffRequiredMixin
from ephios.extra.widgets import CustomSplitDateTimeWidget
from ephios_vehicles import drift
from ephios_vehicles.views.boat import BoatMapMixin

# A run's result is read once, right after it finishes.
KEPT = 60 * 60
STEPS = {"seed:jibe_probability": 0.01, "general:coastline_approximation_precision": 0.0001}
# The settings Drifty's Leeway form offers, in its order.
SETTINGS = [
    "environment:constant:land_binary_mask",
    "environment:constant:x_sea_water_velocity",
    "environment:constant:x_wind",
    "environment:constant:y_sea_water_velocity",
    "environment:constant:y_wind",
    "general:coastline_action",
    "general:coastline_approximation_precision",
    "general:time_step_minutes",
    "general:time_step_output_minutes",
    "seed:jibe_probability",
    "seed:number",
]
PIW = "Person-in-water (PIW), unknown state (mean values)"
OBJECTS = {
    PIW: _("Person i sjøen"),
    ">PIW, survival suit (face up)": _("Overlevelsesdrakt"),
    "Sea Kayak with person on aft deck": _("Kajakk"),
    "Skiff, V-hull": _("Liten båt"),
}
FIELDS = {
    "enum": forms.ChoiceField,
    "bool": forms.BooleanField,
    "str": forms.CharField,
    "int": forms.IntegerField,
    "float": forms.FloatField,
}


@cache
def leeway():
    """Every setting and the GUI's data sources."""
    return drift.run(drift.configuration)


def config_field(key, spec):
    options = {
        "label": key.rpartition(":")[2],
        "help_text": spec["description"],
        "initial": spec["default"],
        "required": False,
    }
    if spec["type"] == "enum":
        options["choices"] = [(value, value) for value in spec["enum"]]
    elif spec["type"] in ("int", "float"):
        notes = [
            f"{name}: {value}"
            for name, value in (
                ("Min", spec["min"]),
                ("Max", spec["max"]),
                ("Step", STEPS.get(key)),
                ("Default value", spec["default"]),
            )
            if value is not None
        ]
        options |= {
            "help_text": format_html("{}<br>{}", spec["description"], ", ".join(notes)),
            "min_value": spec["min"],
            "max_value": spec["max"],
            "widget": forms.NumberInput(
                attrs={"placeholder": "None", "step": STEPS.get(key, "any")}
            ),
        }
    return FIELDS[spec["type"]](**options)


class OpenDriftForm(forms.Form):
    object_type = forms.ChoiceField(choices=OBJECTS, initial=PIW)
    lat = forms.FloatField(min_value=-90, max_value=90, widget=forms.HiddenInput)
    lon = forms.FloatField(min_value=-180, max_value=180, widget=forms.HiddenInput)
    radius = forms.FloatField(label=_("Radius (m)"), min_value=0, initial=1000)
    time = forms.SplitDateTimeField(label=_("Sist sett"), widget=CustomSplitDateTimeWidget)
    end_lat = forms.FloatField(label=_("End latitude"), min_value=-90, max_value=90, required=False)
    end_lon = forms.FloatField(
        label=_("End longitude"), min_value=-180, max_value=180, required=False
    )
    end_radius = forms.FloatField(label=_("End radius [m]"), min_value=0, required=False)
    end_time = forms.SplitDateTimeField(
        label=_("End release"), widget=CustomSplitDateTimeWidget, required=False
    )
    hours = forms.IntegerField(label=_("Run simulation [hours]"), min_value=1)
    direction = forms.ChoiceField(
        label=_("Retning"),
        choices=[("forwards", _("Frem i tid")), ("backwards", _("Tilbake i tid"))],
    )
    forcing = forms.CharField(
        label=_("Forcing datasets, one per line"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 6}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.config = []
        if not drift.is_available():
            return
        spec, readers = leeway()
        self.fields["forcing"].initial = "\n".join(readers)
        for key in SETTINGS:
            self.fields[key] = config_field(key, spec[key])
        self.config = [
            (section, [self[key] for key in keys])
            for section, keys in groupby(SETTINGS, lambda key: key.rpartition(":")[0])
        ]


def simulate(key, data):
    try:
        results.set(f"opendrift:{key}", drift.run(drift.simulate, data), KEPT)
    except Exception as error:  # noqa: BLE001 - any failure is shown to the person who ran it
        results.set(f"opendrift:{key}", {"error": str(error)}, KEPT)


class OpenDriftView(StaffRequiredMixin, BoatMapMixin, FormView):
    template_name = "vehicles/boat/opendrift.html"
    form_class = OpenDriftForm

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            opendrift_available=drift.is_available(),
            opendrift_unavailable_message=drift.OPENDRIFT_UNAVAILABLE,
            **kwargs,
        )

    def get_initial(self):
        position = self.boat.position
        return {
            "time": timezone.now(),
            "lat": position.latitude if position else None,
            "lon": position.longitude if position else None,
        }

    def post(self, request, *args, **kwargs):
        if not drift.is_available():
            return JsonResponse({"error": str(drift.OPENDRIFT_UNAVAILABLE)}, status=503)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        key = uuid.uuid4().hex
        results.set(f"opendrift:{key}", {}, KEPT)
        threading.Thread(target=simulate, args=(key, form.cleaned_data), daemon=True).start()
        return JsonResponse({"url": reverse("vehicles:boat_opendrift_result", args=[key])})

    def form_invalid(self, form):
        parts = []
        for name, errors in form.errors.items():
            field = form.fields.get(name)
            label = field.label if field and field.label else name
            for error in errors:
                parts.append(str(error) if name == "__all__" else f"{label}: {error}")
        return JsonResponse({"error": " ".join(parts)}, status=400)


class OpenDriftResultView(StaffRequiredMixin, View):
    def get(self, request, key):
        return JsonResponse(
            results.get(f"opendrift:{key}", {"error": _("Unable to complete this action.")})
        )
