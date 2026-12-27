from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.forms import model_to_dict
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views.generic import DeleteView, DetailView, UpdateView

from ephios.core.models import Consequence
from ephios.extra.csp import csp_allow_unsafe_eval
from ephios.extra.mixins import CustomCheckPermissionMixin
from ephios_vehicles.forms import BookingForm, booking_times
from ephios_vehicles.models import Booking, BookingType


class BookingDetailView(LoginRequiredMixin, DetailView):
    def get_queryset(self):
        return Booking.objects.viewable_by(self.request.user).standalone()

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            can_change=self.object.may_change(self.request.user),
            can_delete=self.object.may_delete(self.request.user),
            **kwargs,
        )


@csp_allow_unsafe_eval
class BookingUpdateView(LoginRequiredMixin, CustomCheckPermissionMixin, UpdateView):
    model = Booking
    form_class = BookingForm

    def get_queryset(self):
        return Booking.objects.viewable_by(self.request.user).standalone()

    def has_permission(self):
        return self.get_object().may_change(self.request.user)

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "user": self.request.user}

    def form_valid(self, form):
        try:
            return super().form_valid(form)
        except ValidationError as error:
            form.add_error(None, error.messages)
            return self.form_invalid(form)

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            can_delete=bool(self.object and self.object.may_delete(self.request.user)), **kwargs
        )


class BookingCreateView(BookingUpdateView):
    success_url = reverse_lazy("vehicles:vehicle_list")

    def has_permission(self):
        # Without add_booking, seeing the vehicles is enough to send a request.
        user = self.request.user
        return user.has_perm("vehicles.add_booking") or user.has_perm("vehicles.view_vehicle")

    def get_object(self, queryset=None):
        return None

    def form_valid(self, form):
        response = super().form_valid(form)
        if isinstance(self.object, Consequence):
            messages.success(self.request, _("Your request has been submitted."))
        return response

    def get_initial(self):
        copied = self.request.GET.get("copy", "")
        if copied.isdecimal() and (booking := self.get_queryset().filter(pk=copied).first()):
            fields = ["vehicle", "type", "title", "description", "repeats"]
            return {**model_to_dict(booking, fields), **booking_times(booking)}
        booking_type = self.request.GET.get("type")
        if not (booking_type and booking_type.isdecimal()):
            default = BookingType.objects.default_booking_type()
            booking_type = default.pk if default else None
        return {
            "vehicle": self.request.GET.get("vehicle"),
            "type": booking_type,
            "title": self.request.GET.get("title", ""),
            "start_date": timezone.localdate(),
            "end_date": timezone.localdate(),
        }


class BookingDeleteView(LoginRequiredMixin, CustomCheckPermissionMixin, DeleteView):
    success_url = reverse_lazy("vehicles:vehicle_list")
    get_queryset = BookingUpdateView.get_queryset

    def has_permission(self):
        return self.get_object().may_delete(self.request.user)

    def form_valid(self, form):
        try:
            self.object.cancel(self.request.user)
        except ValidationError as error:
            form.add_error(None, error.messages)
            return self.form_invalid(form)
        return redirect(self.success_url)
