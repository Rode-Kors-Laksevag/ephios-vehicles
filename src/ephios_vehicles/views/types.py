from django.contrib import messages
from django.contrib.messages.views import SuccessMessageMixin
from django.forms import modelform_factory
from django.urls import reverse, reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views.generic import CreateView, DeleteView, ListView, UpdateView

from ephios.extra.mixins import StaffRequiredMixin
from ephios_vehicles.forms import BookingTypeForm
from ephios_vehicles.models import BookingType, DriveType

DriveTypeForm = modelform_factory(DriveType, fields=["name"], labels={"name": _("Title")})


class BookingTypeListView(StaffRequiredMixin, ListView):
    model = BookingType
    template_name = "vehicles/bookingtype_list.html"


class BookingTypeCreateView(StaffRequiredMixin, SuccessMessageMixin, CreateView):
    model = BookingType
    form_class = BookingTypeForm
    template_name = "vehicles/bookingtype_form.html"
    success_url = reverse_lazy("vehicles:bookingtype_list")
    success_message = _("Booking type saved successfully.")


class BookingTypeUpdateView(StaffRequiredMixin, SuccessMessageMixin, UpdateView):
    model = BookingType
    form_class = BookingTypeForm
    template_name = "vehicles/bookingtype_form.html"
    success_url = reverse_lazy("vehicles:bookingtype_list")
    success_message = _("Booking type saved successfully.")

    def get_context_data(self, **kwargs):
        if self.object in (
            BookingType.objects.default_booking_type(),
            BookingType.objects.inspection_booking_type(),
        ):
            kwargs["warning_message"] = _(
                "This booking type is used automatically. We advise to not change its meaning."
            )
        return super().get_context_data(**kwargs)


class BookingTypeDeleteView(StaffRequiredMixin, DeleteView):
    model = BookingType
    template_name = "vehicles/bookingtype_confirm_delete.html"

    def get_success_url(self):
        messages.info(
            self.request,
            _("Booking type {type} successfully deleted.").format(type=self.object),
        )
        return reverse("vehicles:bookingtype_list")


class DriveTypeListView(StaffRequiredMixin, ListView):
    model = DriveType
    template_name = "vehicles/drivetype_list.html"


class DriveTypeCreateView(StaffRequiredMixin, SuccessMessageMixin, CreateView):
    model = DriveType
    form_class = DriveTypeForm
    template_name = "vehicles/drivetype_form.html"
    success_url = reverse_lazy("vehicles:drivetype_list")
    success_message = _("Driving type saved successfully.")


class DriveTypeUpdateView(StaffRequiredMixin, SuccessMessageMixin, UpdateView):
    model = DriveType
    form_class = DriveTypeForm
    template_name = "vehicles/drivetype_form.html"
    success_url = reverse_lazy("vehicles:drivetype_list")
    success_message = _("Driving type saved successfully.")

    def get_context_data(self, **kwargs):
        if self.object == DriveType.objects.sar_drive_type():
            kwargs["warning_message"] = _(
                "This driving type is used by SAR mode. We advise to not change its meaning."
            )
        return super().get_context_data(**kwargs)


class DriveTypeDeleteView(StaffRequiredMixin, DeleteView):
    model = DriveType
    template_name = "vehicles/drivetype_confirm_delete.html"

    def get_success_url(self):
        messages.info(
            self.request,
            _("Driving type {type} successfully deleted.").format(type=self.object),
        )
        return reverse("vehicles:drivetype_list")
