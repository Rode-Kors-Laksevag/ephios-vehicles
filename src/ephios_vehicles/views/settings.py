from django import forms
from django.contrib import messages
from django.contrib.messages.views import SuccessMessageMixin
from django.urls import reverse, reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views.generic import CreateView, DeleteView, TemplateView, UpdateView

from ephios.extra.mixins import StaffRequiredMixin
from ephios_vehicles.models import DriveType, VehicleIntegration


class VehicleIntegrationForm(forms.ModelForm):
    class Meta:
        model = VehicleIntegration
        fields = ["name", "service", "api_key", "client_id", "client_secret", "is_active"]
        widgets = {
            "api_key": forms.PasswordInput(render_value=True),
            "client_secret": forms.PasswordInput(render_value=True),
        }


class VehicleSettingsView(StaffRequiredMixin, TemplateView):
    template_name = "vehicles/settings.html"

    def get_context_data(self, **kwargs):
        kwargs.setdefault("drivetype_list", DriveType.objects.all())
        kwargs.setdefault("integration_list", VehicleIntegration.objects.all())
        return super().get_context_data(**kwargs)


class VehicleIntegrationCreateView(StaffRequiredMixin, SuccessMessageMixin, CreateView):
    model = VehicleIntegration
    form_class = VehicleIntegrationForm
    template_name = "vehicles/integration_form.html"
    success_url = reverse_lazy("vehicles:settings")
    success_message = _("Integration saved successfully.")


class VehicleIntegrationUpdateView(StaffRequiredMixin, SuccessMessageMixin, UpdateView):
    model = VehicleIntegration
    form_class = VehicleIntegrationForm
    template_name = "vehicles/integration_form.html"
    success_url = reverse_lazy("vehicles:settings")
    success_message = _("Integration saved successfully.")


class VehicleIntegrationDeleteView(StaffRequiredMixin, DeleteView):
    model = VehicleIntegration
    template_name = "vehicles/integration_confirm_delete.html"

    def get_success_url(self):
        messages.info(
            self.request,
            _("Integration {integration} successfully deleted.").format(integration=self.object),
        )
        return reverse("vehicles:settings")
