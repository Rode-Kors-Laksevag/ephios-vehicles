import hashlib
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

from dateutil.relativedelta import relativedelta
from django.core import signing
from django.db import transaction
from django.db.models import ProtectedError
from django.http import FileResponse, Http404, HttpResponseNotModified
from django.shortcuts import redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.utils.timezone import get_current_timezone
from django.utils.translation import gettext_lazy as _
from django.views.generic import DeleteView, DetailView, TemplateView, UpdateView

from ephios.core.views.event import EventListView
from ephios.extra.mixins import CustomPermissionRequiredMixin
from ephios_vehicles.calendar import VehicleCalendar
from ephios_vehicles.forms import VehicleForm
from ephios_vehicles.models import (
    SESSION_KEY,
    Booking,
    BookingType,
    DriveType,
    Vehicle,
    VehicleBooking,
)
from ephios_vehicles.signals import maintenance_due
from ephios_vehicles.views.vehiclelog import TRIP_SALT

DAY_VIEW_MINIMUM = timedelta(hours=1)


class VehicleListView(CustomPermissionRequiredMixin, TemplateView):
    permission_required = "vehicles.view_vehicle"
    template_name = "vehicles/vehicle_list.html"

    def get(self, request, *args, **kwargs):
        if request.GET.get("sar"):
            request.session[SESSION_KEY] = True
            return redirect("vehicles:vehicle_list")
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if (new_mode := self.request.GET.get("mode")) in {"list", "calendar", "day"}:
            self.request.session["vehicle_list_view_mode"] = new_mode
        context["mode"] = self.request.session.get("vehicle_list_view_mode", "list")
        # A SAR flag left in the session narrows the page only for someone who may drive.
        has_vehicles = Vehicle.objects.exists()
        context["sar_mode"] = (
            bool(self.request.session.get(SESSION_KEY))
            and self.request.user.has_perm("vehicles.add_vehicle_log")
            and has_vehicles
        )
        context["can_book_vehicle"] = has_vehicles
        if context["sar_mode"]:
            context["mode"] = "list"
        entries = Vehicle.objects.for_vehicle_calendar(self.request.user)
        if context["mode"] == "calendar":
            context.update(self._get_calendar_context(entries))
        elif context["mode"] == "day":
            context.update(self._get_day_context(entries))
        else:
            context.update(self._get_list_context(entries, context["sar_mode"]))
        return context

    def _get_list_context(self, entries, sar_mode):
        now = timezone.now()
        default_type = BookingType.objects.default_booking_type()
        default_booking_type_id = default_type.pk if default_type else None
        occurrences = entries.occurrences_between(now, now + timedelta(days=365))
        upcoming = [occurrence for occurrence in occurrences if occurrence.start > now]
        vehicles = self._get_vehicles_for_list(occurrences, now, default_booking_type_id)
        drive = VehicleBooking.objects.drive_of(self.request.user)
        for vehicle in vehicles:
            vehicle.drive_mine = drive is not None and drive.vehicle_id == vehicle.pk
        return {
            "drive": drive,
            "sar_type": DriveType.objects.sar_drive_type(),
            "default_booking_type_id": default_booking_type_id,
            "drive_types": list(DriveType.objects.selectable(sar_mode)),
            "vehicles": vehicles,
            # A booking of a maintenance type is a booking: the maintenance card is a plugin's.
            "bookings": upcoming[:5],
        }

    def _get_vehicles_for_list(self, occurrences, now, default_booking_type_id):
        vehicles = list(Vehicle.objects.permitted(self.request.user, "vehicles.view_vehicle"))
        startable = set(
            Vehicle.objects.startable_by(self.request.user).values_list("pk", flat=True)
        )
        switchable = self.request.user.has_perm("vehicles.change_vehicle_booking")
        out_of_use = Booking.objects.unavailable_vehicles()
        running = {
            booking.vehicle_id: booking
            for booking in VehicleBooking.objects.unfinished().select_related(
                "current_driver", "drive_type"
            )
        }
        busy = running.keys() | out_of_use.keys()
        answers = maintenance_due.send(sender=Vehicle, vehicles=vehicles)
        due = [days for __, days in answers if days]
        by_vehicle = defaultdict(list)
        for occurrence in occurrences:
            by_vehicle[occurrence.event.vehicle_id].append(occurrence)
        for vehicle in vehicles:
            mission = vehicle.open_mission = running.get(vehicle.pk)
            vehicle.can_start_drive = vehicle.pk in startable and vehicle.pk not in busy
            vehicle.can_open_boat = bool(
                vehicle.type == Vehicle.BOAT
                and mission
                and (vehicle.pk in startable or mission.current_driver_id == self.request.user.pk)
            )
            vehicle.can_switch_driver = bool(mission and switchable and vehicle.pk in startable)
            own = by_vehicle[vehicle.pk]
            current = [occurrence for occurrence in own if occurrence.start <= now]
            # Only show details of bookings this user may view.
            vehicle.current = min(
                current,
                key=lambda o: (
                    not (o.event.makes_unavailable or o.event.is_maintenance),
                    o.event.is_maintenance,
                    o.event.type_id != default_booking_type_id,
                ),
                default=None,
            )
            upcoming = [occurrence for occurrence in own if occurrence.start > now]
            # A booking of a maintenance type is a booking; one that only blocks the vehicle is not.
            vehicle.next_booking = next(
                (
                    occurrence
                    for occurrence in upcoming
                    if occurrence.event.is_maintenance or not occurrence.event.makes_unavailable
                ),
                None,
            )
            # The maintenance a plugin keeps.
            vehicle.next_maintenance = min(
                (days[vehicle.pk] for days in due if vehicle.pk in days), default=None
            )
        return vehicles

    def _get_date(self, default=""):
        try:
            this_date = date.fromisoformat(self.request.GET.get("date") or default)
        except ValueError:
            this_date = timezone.localdate()
        if not 1 < this_date.year < 9999:
            raise Http404
        return this_date

    def _get_calendar_context(self, entries):
        this_date = self._get_date()
        start = datetime.combine(this_date.replace(day=1), time.min, tzinfo=get_current_timezone())
        step = relativedelta(months=1)
        occurrences = entries.occurrences_between(start, start + step)
        calendar = VehicleCalendar(occurrences, request=self.request)
        return {
            "calendar": mark_safe(calendar.formatmonth(this_date.year, this_date.month)),  # nosec B308 B703
            "date": this_date,
            "previous_date": start - step,
            "next_date": start + step,
        }

    def _get_day_context(self, entries):
        this_date = self._get_date(self.request.session.get("vehicle_day_calendar_last_date", ""))
        self.request.session["vehicle_day_calendar_last_date"] = this_date.isoformat()
        start = datetime.combine(this_date, time.min, tzinfo=get_current_timezone())
        end = start + timedelta(days=1, hours=3)
        occurrences = [
            occurrence
            for occurrence in entries.occurrences_between(start, end)
            if start <= occurrence.start <= end
        ]
        bookings_by_vehicle = {}
        for number, occurrence in enumerate(occurrences):
            # The card's CSS class takes this number where stock's takes the shift's pk.
            occurrence.pk, occurrence.start_time = number, occurrence.start
            # At least an hour tall, so a short booking does not set the scale of the whole day.
            occurrence.end_time = max(occurrence.end, occurrence.start + DAY_VIEW_MINIMUM)
            bookings_by_vehicle.setdefault(occurrence.event.vehicle, []).append(occurrence)
        # Stock's day layout reads each column owner's shifts through shifts.all().
        for vehicle, bookings in bookings_by_vehicle.items():
            vehicle.shifts = SimpleNamespace(all=bookings.copy)
        vehicles = list(bookings_by_vehicle)
        return {
            "vehicle_columns": vehicles,
            **EventListView._build_day_css_context(self, vehicles, occurrences),
            "date": this_date,
            "previous_date": start - relativedelta(days=1),
            "next_date": start + relativedelta(days=1),
        }


def vehicle_context(request, vehicle):
    """A vehicle's bookings either side of now, and the address its trip QR code opens."""
    entries, maintenance_history = vehicle.bookings_around_now(request.user)
    context = {
        "entries": entries,
        "maintenance_history": maintenance_history,
        "maintenance_type": BookingType.objects.inspection_booking_type(),
    }
    if vehicle.type == Vehicle.CAR:
        context["trip_url"] = request.build_absolute_uri(
            reverse("vehicles:trip", args=[signing.Signer(salt=TRIP_SALT).sign(vehicle.pk)])
        )
    return context


class VehicleDetailView(CustomPermissionRequiredMixin, DetailView):
    permission_required = "vehicles.change_vehicle"
    model = Vehicle

    def get_context_data(self, **kwargs):
        kwargs.update(vehicle_context(self.request, self.object))
        return super().get_context_data(**kwargs)


class VehicleUpdateView(CustomPermissionRequiredMixin, UpdateView):
    permission_required = "vehicles.change_vehicle"
    model = Vehicle
    form_class = VehicleForm
    success_url = reverse_lazy("vehicles:vehicle_list")

    def form_valid(self, form):
        response = super().form_valid(form)
        if "registration" in form.changed_data:
            self.object.update_inspection(acting_user=self.request.user)
        return response

    def get_context_data(self, **kwargs):
        if self.object:
            kwargs.update(vehicle_context(self.request, self.object))
            kwargs["vehicles"] = Vehicle.objects.permitted(
                self.request.user, "vehicles.change_vehicle"
            )
        return super().get_context_data(**kwargs)


class VehicleCreateView(VehicleUpdateView):
    accept_object_perms = False
    permission_required = "vehicles.add_vehicle"

    def get_object(self, queryset=None):
        return None


class VehiclePhotoView(CustomPermissionRequiredMixin, DetailView):
    permission_required = "vehicles.view_vehicle"
    model = Vehicle

    def render_to_response(self, context, **response_kwargs):
        if not self.object.photo:
            raise Http404()
        etag = f'"{hashlib.sha256(self.object.photo.name.encode()).hexdigest()[:16]}"'
        if self.request.headers.get("If-None-Match") == etag:
            return HttpResponseNotModified()
        response = FileResponse(self.object.photo.open(), content_type="image/jpeg")
        # The URL changes whenever the photo does, so the bytes behind it never change.
        response["Cache-Control"] = "private, max-age=31536000, immutable"
        response["ETag"] = etag
        return response


class VehicleDeleteView(CustomPermissionRequiredMixin, DeleteView):
    permission_required = "vehicles.delete_vehicle"
    model = Vehicle
    success_url = reverse_lazy("vehicles:vehicle_list")

    @transaction.atomic
    def form_valid(self, form):
        Vehicle.objects.select_for_update().get(pk=self.object.pk)
        try:
            with transaction.atomic():
                return super().form_valid(form)
        except ProtectedError:
            form.add_error(
                None, _("This vehicle has bookings or recorded history and cannot be deleted.")
            )
            return self.form_invalid(form)
