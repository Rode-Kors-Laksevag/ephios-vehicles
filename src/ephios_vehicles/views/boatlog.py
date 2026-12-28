from django.db.models import OuterRef, Subquery
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from django.views.generic import CreateView, DetailView, ListView

from ephios_vehicles.forms import BoatLogEntryForm, BoatLogFilterForm
from ephios_vehicles.models import (
    BoatLogEntry,
    CrewMember,
    CrewRole,
    VehicleBooking,
    VehicleLog,
    active_drive,
)
from ephios_vehicles.views.boat import BoatPermissionMixin, time_aboard

LINES = [BoatLogEntry.Kind.LOG, BoatLogEntry.Kind.FIND]


class BoatLogListView(BoatPermissionMixin, ListView):
    """The boat's drives, each opening its own log, and the lines written outside a drive."""

    template_name = "vehicles/boat/logentry_list.html"
    context_object_name = "rows"
    paginate_by = 50

    @cached_property
    def filter_form(self):
        return BoatLogFilterForm(self.request.GET or None, boat=self.boat)

    def get_queryset(self):
        lines = BoatLogEntry.objects.filter(vehicle=self.boat, kind__in=LINES)
        drives = self.boat.bookings.all()
        if self.filter_form.is_valid():
            lines = self.filter_form.filter(lines)
            drives = self.filter_form.filter_drives(drives)
        drives |= VehicleBooking.objects.filter(pk__in=lines.values("booking_id"))
        masters = CrewMember.objects.filter(booking=OuterRef("pk"), role=CrewRole.FARTOYSJEF)
        readings = VehicleLog.objects.filter(booking=OuterRef("pk"), stage=VehicleLog.AFTER)
        drives = drives.select_related("drive_type").annotate(
            master=Subquery(masters.values("driver__display_name")[:1]),
            comment=Subquery(readings.values("text")[:1]),
        )
        loose = lines.filter(booking=None).select_related("drive_type", "driver")
        rows = [*drives, *loose]
        return sorted(
            rows, key=lambda row: getattr(row, "opened_at", None) or row.recorded_at, reverse=True
        )

    def get_context_data(self, **kwargs):
        return super().get_context_data(filter_form=self.filter_form, **kwargs)


class BoatLogCreateView(BoatPermissionMixin, CreateView):
    form_class = BoatLogEntryForm
    template_name = "vehicles/boat/logentry_form.html"

    def get_form_kwargs(self):
        return {
            **super().get_form_kwargs(),
            "boat": self.boat,
            "user": self.request.user,
            "running": active_drive(self.boat),
        }

    def get_initial(self):
        return {"recorded_at": timezone.localtime().replace(second=0, microsecond=0)}

    def get_success_url(self):
        return reverse("vehicles:boat_logentry_list", args=[self.boat.pk])


def drive_events(drive, reading):
    """The drive's start, end, crew changes, engine starts and stops and log lines, newest first."""
    status, crew = _("Status"), _("Mannskap")
    events = [
        (
            drive.opened_at,
            status,
            f"{_('Start oppdrag')} - {drive.title}",
            drive.opened_by,
            None,
        )
    ]
    for member in drive.crew.select_related("driver", "recorded_by", "ended_by"):
        name = member.driver.get_full_name() if member.driver else "-"
        role = member.get_role_display().lower()
        stint = [(member.recorded_at, _("er"), member.recorded_by)]
        if member.ended_at:
            stint.append((member.ended_at, _("er ikke"), member.ended_by))
        events += [(at, crew, f"{name} {verb} {role}", by, None) for at, verb, by in stint]
    for run in BoatLogEntry.objects.engine_runs(drive).select_related("driver", "ended_by"):
        events.append((run.recorded_at, status, _("Motor startet"), run.driver, None))
        if run.ended_at:
            events.append((run.ended_at, status, _("Motor stoppet"), run.ended_by, None))
    for line in BoatLogEntry.objects.filter(booking=drive, kind__in=LINES).select_related("driver"):
        events.append((line.recorded_at, line.kind_label, line.text, line.driver, line))
    if drive.closed_at:
        ended = str(_("Avslutt oppdrag"))
        if reading and reading.text:
            ended += f" - {reading.text}"
        events.append((drive.closed_at, status, ended, reading.driver if reading else None, None))
    events.sort(key=lambda event: event[0])
    return events[::-1]


class BoatDriveView(BoatPermissionMixin, DetailView):
    template_name = "vehicles/boat/drive.html"
    context_object_name = "drive"
    pk_url_kwarg = "drive"

    def get_queryset(self):
        return self.boat.bookings.select_related("vehicle", "opened_by")

    def get_context_data(self, **kwargs):
        drive = self.object
        stopped = drive.closed_at or timezone.now()
        readings = VehicleLog.objects.filter(booking=drive, stage=VehicleLog.AFTER)
        reading = readings.select_related("driver").first()
        return super().get_context_data(
            duration=int((stopped - drive.opened_at).total_seconds()),
            time_aboard=time_aboard(drive, until=stopped),
            events=drive_events(drive, reading),
            reading=reading,
            **kwargs,
        )
