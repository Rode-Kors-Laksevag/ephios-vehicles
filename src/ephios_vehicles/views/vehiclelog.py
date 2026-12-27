from django.contrib import messages
from django.core import signing
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from django.views.generic import CreateView, ListView

from ephios.extra.mixins import CustomPermissionRequiredMixin
from ephios.modellogging.log import add_log_recorder
from ephios.modellogging.recorders import DerivedFieldsLogRecorder
from ephios_vehicles.forms import TripForm, VehicleLogFilterForm
from ephios_vehicles.models import Booking, Vehicle, VehicleBooking, VehicleLog

TRIP_SALT = "vehicles.trip"


class VehicleLogListView(CustomPermissionRequiredMixin, ListView):
    permission_required = "vehicles.view_vehicle_log"
    context_object_name = "entries"
    paginate_by = 50

    @cached_property
    def vehicle(self):
        return get_object_or_404(Vehicle, pk=self.kwargs["pk"], type=Vehicle.CAR)

    @cached_property
    def filter_form(self):
        return VehicleLogFilterForm(
            self.request.GET or None,
            entries=self.vehicle.log_entries.filter(stage=VehicleLog.AFTER),
        )

    def get_queryset(self):
        return self.filter_form.filter(
            self.vehicle.log_entries.filter(stage=VehicleLog.AFTER).select_related(
                "vehicle", "driver", "drive_type"
            )
        )

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            vehicle=self.vehicle, filter_form=self.filter_form, **kwargs
        )


class TripView(CreateView):
    """Trip registration behind a vehicle's QR code: anyone with the link may add a trip."""

    form_class = TripForm
    template_name = "vehicles/trip_form.html"

    def dispatch(self, request, *args, **kwargs):
        try:
            pk = signing.Signer(salt=TRIP_SALT).unsign(kwargs["token"])
        except signing.BadSignature:
            raise Http404()
        self.vehicle = get_object_or_404(Vehicle, pk=pk, type=Vehicle.CAR, mileage__isnull=False)
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        return super().get_context_data(vehicle=self.vehicle, **kwargs)

    def get_success_url(self):
        return self.request.path

    @transaction.atomic
    def form_valid(self, form):
        self.vehicle = Vehicle.objects.select_for_update().get(pk=self.vehicle.pk)
        entry = form.instance
        entry.vehicle, entry.mileage, entry.fuel = (
            self.vehicle,
            self.vehicle.mileage,
            self.vehicle.fuel,
        )
        if entry.stage == VehicleLog.BEFORE:
            if (
                self.vehicle.pk in Booking.objects.unavailable_vehicles()
                or VehicleBooking.objects.unfinished().filter(vehicle=self.vehicle).exists()
            ):
                messages.error(self.request, _("Unable to complete this action."))
                return self.form_invalid(form)
            entry.booking = VehicleBooking(vehicle=self.vehicle)
            # The entry of the start names the typed driver.
            shown = {str(_("Current driver")): entry.driver_name}
            add_log_recorder(entry.booking, DerivedFieldsLogRecorder(lambda __: shown))
            entry.booking.save()
            if self.vehicle.sends_telemetry:
                # Like a drive started in the portal: its one entry is made when it ends.
                messages.success(self.request, _("Changes saved."))
                return redirect(self.get_success_url())
        else:
            # Only a drive this form opened; a member's drive ends through the member's own log.
            drive = (
                VehicleBooking.objects
                .unfinished()
                .filter(vehicle=self.vehicle, current_driver__isnull=True)
                .first()
            )
            if not drive:
                messages.error(self.request, _("Unable to complete this action."))
                return self.form_invalid(form)
            entry.booking = drive
            drive.closed_at, drive.purpose = timezone.now(), entry.purpose
            drive.record_reading(entry)
            drive.save(update_fields=["closed_at", "purpose"])
        messages.success(self.request, _("Changes saved."))
        return super().form_valid(form)
