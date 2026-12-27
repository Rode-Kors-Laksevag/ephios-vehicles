from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import View

from ephios.extra.mixins import CustomPermissionRequiredMixin
from ephios_vehicles._compat import next_page_url
from ephios_vehicles.forms import VehicleLogForm
from ephios_vehicles.models import (
    SESSION_KEY,
    Booking,
    DriveType,
    Vehicle,
    VehicleBooking,
    may_drive,
)


class BookingSwitchDriverView(CustomPermissionRequiredMixin, View):
    permission_required = "vehicles.change_vehicle_booking"
    http_method_names = ["post"]

    def get_object(self):
        drives = VehicleBooking.objects.unfinished().exclude(vehicle=None)
        if not self.request.user.has_perm("vehicles.change_vehicle_booking"):
            drives = drives.none()
        return get_object_or_404(drives, pk=self.kwargs["pk"])

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        drive = self.get_object()
        Vehicle.objects.select_for_update().get(pk=drive.vehicle_id)
        drive = get_object_or_404(
            VehicleBooking.objects.select_for_update().unfinished(), pk=drive.pk
        )
        if not may_drive(request.user, drive.vehicle):
            raise PermissionDenied
        if (
            drive.vehicle_id in Booking.objects.unavailable_vehicles()
            or VehicleBooking.objects.drive_of(request.user) is not None
        ):
            messages.error(request, _("Unable to complete this action."))
        else:
            drive.current_driver = request.user
            drive.save(update_fields=["current_driver"])
        return redirect("vehicles:vehicle_list")


class DriveStartView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        return redirect("vehicles:vehicle_list")

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        posted = request.POST.get("vehicle", "")
        if posted and not posted.isdecimal():
            raise Http404
        vehicles = Vehicle.objects.permitted(request.user, "vehicles.view_vehicle")
        vehicle = get_object_or_404(vehicles, pk=posted) if posted else None
        purpose = request.POST.get("purpose", "")
        drive_type = None
        if vehicle is not None and request.session.get(SESSION_KEY):
            drive_type = DriveType.objects.sar_drive_type()
            purpose = drive_type.name if drive_type else ""
        elif purpose == VehicleLogForm.OTHER:
            purpose = request.POST.get("comment", "")
        elif purpose:
            if not purpose.isdecimal():
                raise Http404
            drive_type = get_object_or_404(
                DriveType.objects.selectable(request.session.get(SESSION_KEY)), pk=purpose
            )
            purpose = drive_type.name
        try:
            VehicleBooking.objects.start(
                request.user,
                vehicle,
                purpose=purpose,
                drive_type=drive_type,
                comment=request.POST.get("comment", ""),
            )
        except ValidationError as error:
            messages.error(request, error.messages[0])
            return redirect("vehicles:vehicle_list")
        if (vehicle is not None or request.session.get(SESSION_KEY)) and (
            url := next_page_url(request, "sar_drive_started")
        ):
            return redirect(url)
        if vehicle and vehicle.type == Vehicle.BOAT:
            return redirect("vehicles:boat", vehicle.pk)
        return redirect("vehicles:vehicle_list")


class DriveEndView(LoginRequiredMixin, View):
    get = DriveStartView.get

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        drive = VehicleBooking.objects.drive_of(request.user, lock=True)
        if drive is None:
            raise PermissionDenied
        try:
            with transaction.atomic():
                if drive.vehicle is not None and not self.record_readings(drive):
                    return redirect("vehicles:vehicle_list")
                drive.end()
        except ValidationError as error:
            messages.error(request, error.messages[0])
            return redirect("vehicles:vehicle_list")
        request.session.pop(SESSION_KEY, None)
        return redirect(next_page_url(request, "drive_ended", reverse("vehicles:vehicle_list")))

    def record_readings(self, drive):
        """A driver without log permission may end the drive without recording a reading."""
        if not drive.vehicle.manual_readings or not self.request.user.has_perm(
            "vehicles.add_vehicle_log"
        ):
            return True
        form = VehicleLogForm(data=self.request.POST, drive=drive, user=self.request.user)
        if not form.is_valid():
            for errors in form.errors.values():
                messages.error(self.request, errors[0])
            return False
        form.save()
        return True
