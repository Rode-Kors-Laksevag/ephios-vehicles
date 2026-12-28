from django import forms
from django.contrib import messages
from django.contrib.messages.views import SuccessMessageMixin
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse, reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.generic import CreateView, DeleteView, TemplateView, UpdateView
from dynamic_preferences.registries import global_preferences_registry

from ephios.extra.mixins import CustomPermissionRequiredMixin, StaffRequiredMixin
from ephios_vehicles.models import DriveType, VehicleIntegration
from ephios_vehicles.receivers import _get_deviation_models, _get_vehicle_deviation_type


class VehicleIntegrationForm(forms.ModelForm):
    class Meta:
        model = VehicleIntegration
        fields = ["name", "service", "api_key", "client_id", "client_secret"]
        widgets = {
            "api_key": forms.PasswordInput(render_value=True),
            "client_secret": forms.PasswordInput(render_value=True),
        }


class VehicleSettingsView(StaffRequiredMixin, TemplateView):
    template_name = "vehicles/settings.html"

    def get_context_data(self, **kwargs):
        kwargs.setdefault("drivetype_list", DriveType.objects.all())
        return super().get_context_data(**kwargs)


class VehicleIntegrationListView(StaffRequiredMixin, TemplateView):
    template_name = "vehicles/integration_list.html"

    def get_context_data(self, **kwargs):
        kwargs.setdefault("integration_list", VehicleIntegration.objects.all())
        return super().get_context_data(**kwargs)


class VehicleIntegrationCreateView(StaffRequiredMixin, SuccessMessageMixin, CreateView):
    model = VehicleIntegration
    form_class = VehicleIntegrationForm
    template_name = "vehicles/integration_form.html"
    success_url = reverse_lazy("vehicles:integration_list")
    success_message = _("External service saved successfully.")


class VehicleIntegrationUpdateView(StaffRequiredMixin, SuccessMessageMixin, UpdateView):
    model = VehicleIntegration
    form_class = VehicleIntegrationForm
    template_name = "vehicles/integration_form.html"
    success_url = reverse_lazy("vehicles:integration_list")
    success_message = _("External service saved successfully.")


class VehicleIntegrationDeleteView(StaffRequiredMixin, DeleteView):
    model = VehicleIntegration
    template_name = "vehicles/integration_confirm_delete.html"

    def get_success_url(self):
        messages.info(
            self.request,
            _("External service {integration} successfully deleted.").format(
                integration=self.object
            ),
        )
        return reverse("vehicles:integration_list")


class VehicleDeviationCategoryForm(forms.Form):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        models = _get_deviation_models()
        if models is not None:
            _deviation_model, DeviationType = models
            self.fields["vehicle_deviation_type"] = forms.ModelChoiceField(
                queryset=DeviationType.objects.all(),
                required=False,
                label=_("Default vehicle deviation category"),
                help_text=_(
                    "Assigned automatically to vehicle geozone, low-fuel, and maintenance deviations."
                ),
                initial=_get_vehicle_deviation_type(),
            )

    def save(self):
        if "vehicle_deviation_type" not in self.fields:
            return
        chosen = self.cleaned_data.get("vehicle_deviation_type")
        global_preferences_registry.manager()["internal__vehicles_deviation_type"] = (
            str(chosen.pk) if chosen is not None else ""
        )


class VehicleDeviationCategoryView(CustomPermissionRequiredMixin, View):
    permission_required = "deviations.change_deviation"
    accept_object_perms = False
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        if _get_deviation_models() is None:
            raise Http404
        form = VehicleDeviationCategoryForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, _("Default vehicle deviation category saved."))
        return redirect("deviations:deviationtype_list")
