from django.contrib.messages.views import SuccessMessageMixin
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import FormView
from dynamic_preferences.forms import global_preference_form_builder

from ephios.extra.mixins import StaffRequiredMixin
from ephios_vehicles.models import DriveType


class VehicleSettingsView(StaffRequiredMixin, SuccessMessageMixin, FormView):
    template_name = "vehicles/settings.html"
    success_message = _("Settings saved successfully.")

    def get_form_class(self):
        return global_preference_form_builder(
            preferences=[
                ("map_default_latitude", "vehicles"),
                ("map_default_longitude", "vehicles"),
                ("map_tiles_url", "vehicles"),
                ("inspection_api_key", "custom_services"),
                ("barentswatch_client_id", "custom_services"),
                ("barentswatch_client_secret", "custom_services"),
            ]
        )

    def get_context_data(self, **kwargs):
        kwargs.setdefault("drivetype_list", DriveType.objects.all())
        return super().get_context_data(**kwargs)

    def form_valid(self, form):
        form.update_preferences()
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("vehicles:settings")
