from datetime import time, timedelta

import segno
from django import template
from django.template.defaultfilters import floatformat
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.utils.timesince import TIME_STRINGS, timeuntil
from django.utils.translation import gettext, ngettext, npgettext_lazy

from ephios.extra.colors import calculate_luminance, get_text_color_for_background
from ephios_vehicles.models import Booking, BookingType, Occurrence

register = template.Library()

BOOKING_TIME_STRINGS = {
    **TIME_STRINGS,
    "month": npgettext_lazy("short duration", "%(num)d month", "%(num)d months", "num"),
}

# Bootstrap's subtle background and border tint a colour 80% and 60% in light mode
# (shade 80% and 40% in dark mode), its emphasis shades it 60% in light mode (tints 40% in dark).
SUBTLE = "color-mix(in srgb, var(--booking-type-color) 20%, var(--bt-tint, #fff))"
BORDER_SUBTLE = (
    "color-mix(in srgb, var(--booking-type-color) var(--bt-mix, 40%), var(--bt-tint, #fff))"
)
EMPHASIS = "color-mix(in srgb, var(--booking-type-color) var(--bt-mix, 40%), var(--bt-shade, #000))"
SHADES = (
    '[data-bs-theme="dark"]{--bt-tint:#000;--bt-shade:#fff;--bt-mix:60%}'
    f".booking-type{{--booking-type-color:{BookingType.DEFAULT_COLOR};--booking-type-text:#000000}}"
    ".booking-type-indicator{background-color:var(--booking-type-color)}"
    f".booking-type-subtle{{background-color:{SUBTLE}}}"
    f".booking-type-border-subtle{{border-color:{BORDER_SUBTLE}!important}}"
    f".booking-type-alert{{--bs-alert-bg:{SUBTLE};--bs-alert-border-color:{BORDER_SUBTLE};"
    f"--bs-alert-color:{EMPHASIS};--bs-alert-link-color:{EMPHASIS}}}"
    ".booking-type-badge{background-color:var(--booking-type-color);color:var(--booking-type-text)}"
)


@register.simple_tag(name="qr_png_data_uri")
def qr_png_data_uri(text, scale=6):
    """Render a QR code for ``text`` as a self-contained PNG data URI using pure-Python segno."""
    return segno.make(str(text)).png_data_uri(scale=scale)


def _get_dark_mode_background(hex_color: str):
    """Lift very dark badge colours (like default #343a40) so they separate from dark cards."""
    rgb = tuple(bytes.fromhex(hex_color[1:]))
    if calculate_luminance(rgb) >= 0.06:
        return None
    if max(rgb) - min(rgb) <= 20:
        return "var(--bs-border-color)"

    def tint(factor):
        return tuple(round(channel + (255 - channel) * factor) for channel in rgb)

    lo, hi = 0.0, 1.0
    for _ in range(16):
        mid = (lo + hi) / 2
        if calculate_luminance(tint(mid)) < 0.08:
            lo = mid
        else:
            hi = mid
    return f"#{bytes(tint(hi)).hex()}"


@register.simple_tag(name="booking_type_colors")
def booking_type_colors():
    css = SHADES
    for pk, color in BookingType.objects.values_list("pk", "color"):
        cls = BookingType.css_class(pk)
        rgb = (int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16))
        text = get_text_color_for_background(calculate_luminance(rgb))
        css += f".{cls}{{--booking-type-color:{color};--booking-type-text:{text}}}"
        if dark_bg := _get_dark_mode_background(color):
            # too dark for dots, borders and boxes on dark surfaces: those start from its 40% tint
            css += (
                f"[data-bs-theme=dark] .{cls}"
                f"{{--booking-type-color:color-mix(in srgb, {color} 60%, #fff)}}"
                f"[data-bs-theme=dark] .{cls}.booking-type-badge"
                f"{{background-color:{dark_bg};}}"
            )
    return mark_safe(css)  # nosec B308 B703 - colours are validated hex values and pks are integers


@register.filter
def hms(seconds):
    hours, rest = divmod(int(seconds), 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


@register.simple_tag
def booking_presentation(occurrence):
    """Use local dates for rows and calendar state, without claiming maintenance was performed."""
    if isinstance(occurrence, Booking):
        occurrence = Occurrence(occurrence, occurrence.starts_at, occurrence.ends_at)
    start = timezone.localtime(occurrence.start)
    end = timezone.localtime(occurrence.end)
    now = timezone.localtime()
    inspection = occurrence.event.is_vehicle_inspection
    all_day = inspection or (start.time() == time.min and end.time() == time.min)
    if all_day and end.time() == time.min:
        end -= timedelta(days=1)

    if occurrence.end <= now:
        status = gettext("Deadline passed") if inspection else gettext("Ended")
    elif start.date() == now.date() and (inspection or occurrence.start > now):
        status = gettext("Today")
    elif occurrence.start <= now:
        status = gettext("In progress")
    else:
        days = (start.date() - now.date()).days
        if days < 30:
            status = ngettext("In %(days)d day", "In %(days)d days", days) % {"days": days}
        else:
            status = gettext("In %(time)s") % {
                "time": timeuntil(
                    start.date(),
                    now.date(),
                    time_strings=BOOKING_TIME_STRINGS,
                    depth=1,
                )
            }
    if all_day:
        days = (end.date() - start.date()).days + 1
        length = ngettext("%(num)d day", "%(num)d days", days) % {"num": days}
    else:
        # Hours to the nearest half.
        hours = round((occurrence.end - occurrence.start) / timedelta(hours=1) * 2) / 2
        length = (
            ngettext("%(num)d hour", "%(num)d hours", int(hours)) % {"num": int(hours)}
            if hours == int(hours)
            else f"{floatformat(hours, -1)} {gettext('hours')}"
        )
    return {
        "start": start,
        "end": end,
        "all_day": all_day,
        "length": length,
        "status": status,
    }
