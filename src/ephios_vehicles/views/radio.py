from datetime import UTC
from itertools import groupby

from django.urls import reverse
from django.utils import timezone
from django.views.generic import CreateView

from ephios_vehicles.forms import RadioLogLineForm
from ephios_vehicles.models import BoatLogEntry, active_drive
from ephios_vehicles.views.boat import BoatPermissionMixin

# The three checks of procedure 003, each as the line it writes in the radio log.
ROUTINE_LINES = {
    BoatLogEntry.Routine.DAILY: {
        "frequency": "DSC",
        "text": "Daglig test OK: DSC-testprogram, radiobatterier og lader, papir i skriver.",
    },
    BoatLogEntry.Routine.WEEKLY: {
        "station_called": "Kystradio Sør",
        "frequency": "VHF k. 70",
        "text": "Ukentlig test OK: test call, VHF håndapparater, radiobatterier og koblinger.",
    },
    BoatLogEntry.Routine.MONTHLY: {
        "frequency": "406 MHz / 9 GHz",
        "text": "Månedlig test OK: EPIRB og SART, antenner og isolatorer.",
    },
}


class RadioLogView(BoatPermissionMixin, CreateView):
    """The radio log: one page per month, with the next line ready to write at the bottom."""

    template_name = "vehicles/boat/radio_log.html"
    form_class = RadioLogLineForm

    def get_initial(self):
        routine = self.request.GET.get("routine", "")
        if routine not in BoatLogEntry.Routine.values:
            routine = ""
        return {
            "station_calling": self.boat.name,
            "routine": routine,
            **ROUTINE_LINES.get(routine, {}),
        }

    def get_context_data(self, **kwargs):
        lines = BoatLogEntry.objects.filter(vehicle=self.boat, kind=BoatLogEntry.Kind.RADIO)
        now = timezone.now()
        current = now.astimezone(UTC).date().replace(day=1)
        pages = [
            {"month": month, "lines": list(group)}
            for month, group in groupby(lines, key=lambda line: line.month)
        ]
        if not pages or pages[-1]["month"] != current:
            pages.append({"month": current, "lines": []})
        pages[-1]["current"] = True
        return super().get_context_data(pages=pages, now=now, **kwargs)

    def form_valid(self, form):
        line = form.instance
        line.vehicle, line.driver, line.kind = self.boat, self.request.user, BoatLogEntry.Kind.RADIO
        line.booking = active_drive(self.boat)
        line.recorded_at = timezone.now()
        return super().form_valid(form)

    def get_success_url(self):
        return f"{reverse('vehicles:boat_radio_log', args=[self.boat.pk])}#new-line"
