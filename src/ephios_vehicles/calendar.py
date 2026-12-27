from datetime import datetime, timedelta

from django.template.loader import render_to_string
from django.utils import timezone

from ephios.core.calendar import ShiftCalendar


class VehicleCalendar(ShiftCalendar):
    def __init__(self, occurrences, request, *args, **kwargs):
        super().__init__([], request, *args, **kwargs)
        self.occurrences = occurrences

    def formatday(self, day, weekday):
        if day != 0:
            cssclass = self.cssclasses[weekday]
            day_start = datetime(self.year, self.month, day, tzinfo=timezone.get_current_timezone())
            occurrences = [
                occurrence
                for occurrence in self.occurrences
                if occurrence.start < day_start + timedelta(days=1) and occurrence.end > day_start
            ]
            if occurrences:
                cssclass += " filled"
            content = render_to_string(
                "vehicles/fragments/calendar_day.html",
                request=self.request,
                context={
                    "day": day,
                    "occurrences": occurrences,
                    "today": timezone.localdate() == day_start.date(),
                    "date": day_start.date().isoformat(),
                },
            )
            return self.day_cell(cssclass, content)
        return self.day_cell("noday", "&nbsp;")
