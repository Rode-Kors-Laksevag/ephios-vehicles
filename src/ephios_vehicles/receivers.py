from datetime import timedelta
from urllib.parse import urljoin

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.db.models.signals import post_delete, pre_save
from django.dispatch import receiver
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from dynamic_preferences.registries import global_preferences_registry

from ephios.core import ical as core_ical
from ephios.core import signals as core_signals
from ephios.core.dynamic import dynamic_settings
from ephios.core.signals import (
    HTML_HOMEPAGE_INFO,
    HTML_SHIFT_INFO,
    insert_html,
    nav_link,
    periodic_signal,
    register_consequence_handlers,
    register_group_permission_fields,
    register_notification_types,
    settings_sections,
    shift_copy,
    shift_forms,
)
from ephios.core.views.settings import SETTINGS_MANAGEMENT_SECTION_KEY
from ephios.extra.bootstrap import render_alert
from ephios.extra.permissions import PermissionField
from ephios.modellogging.log import log_request
from ephios_vehicles._compat import HTML_TYPE_FORM
from ephios_vehicles.approvals import VehicleBookingHandler
from ephios_vehicles.forms import ShiftVehicleForm
from ephios_vehicles.models import (
    SESSION_KEY,
    Booking,
    BookingType,
    DriveType,
    Vehicle,
    VehicleBooking,
    VehicleTracker,
    crew_qualification_pks,
)
from ephios_vehicles.notifications import VehicleInspectionNotification

PERMISSION_FIELDS = {
    "vehicle_view": (
        _("Can view vehicles and bookings"),
        _("If checked, users in this group can view vehicles."),
        ["vehicles.view_vehicle", "vehicles.view_booking"],
    ),
    "vehicle_change": (
        _("Can manage vehicles"),
        _("If checked, users in this group can add, edit and delete vehicles."),
        ["vehicles.add_vehicle", "vehicles.change_vehicle", "vehicles.delete_vehicle"],
    ),
    "vehicle_log_add": (
        _("Can use vehicles"),
        _("If checked, users in this group can start, take over and end trips."),
        ["vehicles.add_vehicle_log", "vehicles.change_vehicle_booking"],
    ),
    "vehicle_log_view": (
        _("Can view driving log"),
        _("If checked, users in this group can view the driving log."),
        ["vehicles.view_vehicle_log"],
    ),
    "booking_change": (
        _("Can manage bookings"),
        _(
            "If checked, users in this group can create bookings and edit and delete "
            "everyone's bookings."
        ),
        ["vehicles.add_booking", "vehicles.change_booking", "vehicles.delete_booking"],
    ),
}


def _safe_delete_file(storage, name):
    try:
        storage.delete(name)
    except FileNotFoundError:
        pass


@receiver(
    pre_save,
    sender=Vehicle,
    dispatch_uid="ephios_vehicles.receivers.cleanup_replaced_vehicle_photo",
)
def cleanup_replaced_vehicle_photo(sender, instance, **kwargs):
    if not instance.pk:
        return
    old_name = Vehicle.objects.filter(pk=instance.pk).values_list("photo", flat=True).first()
    new_name = instance.photo.name if instance.photo else ""
    if old_name and old_name != new_name:
        storage = instance.photo.storage
        transaction.on_commit(lambda: _safe_delete_file(storage, old_name))


@receiver(
    post_delete,
    sender=Vehicle,
    dispatch_uid="ephios_vehicles.receivers.cleanup_deleted_vehicle_photo",
)
def cleanup_deleted_vehicle_photo(sender, instance, **kwargs):
    if instance.photo and instance.photo.name:
        name = instance.photo.name
        storage = instance.photo.storage
        transaction.on_commit(lambda: _safe_delete_file(storage, name))


@receiver(nav_link, dispatch_uid="ephios_vehicles.receivers.nav_link")
def add_nav_link(sender, request, **kwargs):
    if not request.user.has_perm("vehicles.view_vehicle"):
        return []
    match = request.resolver_match
    return [
        {
            "label": _("Vehicles"),
            "url": reverse("vehicles:vehicle_list"),
            "active": bool(match and match.app_name == "vehicles"),
        }
    ]


@receiver(
    register_notification_types,
    dispatch_uid="ephios_vehicles.receivers.register_vehicle_notification_types",
)
def register_vehicle_notification_types(sender, **kwargs):
    return [VehicleInspectionNotification]


@receiver(
    register_consequence_handlers,
    dispatch_uid="ephios_vehicles.receivers.consequence_handlers",
)
def consequence_handlers(sender, **kwargs):
    return [VehicleBookingHandler]


@receiver(periodic_signal, dispatch_uid="ephios_vehicles.receivers.store_vessel_positions")
def store_vessel_positions(sender, **kwargs):
    VehicleTracker.objects.refresh_from_ais()


@receiver(periodic_signal, dispatch_uid="ephios_vehicles.receivers.delete_old_positions")
def delete_old_positions(sender, **kwargs):
    # Only rows a newer fix has replaced are deleted, so each tracker's last known position stays.
    newer_fix = VehicleTracker.objects.filter(
        imei=OuterRef("imei"), recorded_at__gt=OuterRef("recorded_at"), latitude__isnull=False
    )
    VehicleTracker.objects.filter(
        Exists(newer_fix), recorded_at__lt=timezone.now() - timedelta(days=365)
    ).delete()


@receiver(periodic_signal, dispatch_uid="ephios_vehicles.receivers.update_due_inspections")
def update_due_inspections(sender, **kwargs):
    # Statens vegvesen is only asked once a day, and only about a deadline that has run out.
    preferences = global_preferences_registry.manager()
    today = timezone.localdate()
    if (
        not preferences.get("custom_services__inspection_api_key", no_cache=True)
        or preferences["internal__vehicles_last_inspection_lookup"] >= today
    ):
        return
    preferences["internal__vehicles_last_inspection_lookup"] = today
    for vehicle in Vehicle.objects.exclude(registration=""):
        inspection = Booking.inspection_for(vehicle.pk)
        if inspection is None or timezone.localdate(inspection.starts_at) <= today:
            vehicle.update_inspection()


@receiver(settings_sections, dispatch_uid="ephios_vehicles.receivers.settings_sections")
def add_settings_section(sender, request, **kwargs):
    if not request.user.is_staff:
        return []
    return [
        {
            "label": label,
            "url": reverse(f"vehicles:{name}_list"),
            "group": SETTINGS_MANAGEMENT_SECTION_KEY,
            "active": request.resolver_match.url_name.startswith(name),
        }
        for label, name in ((_("Booking types"), "bookingtype"), (_("Driving types"), "drivetype"))
    ]


@receiver(
    register_group_permission_fields,
    dispatch_uid="ephios_vehicles.receivers.group_permission_fields",
)
def group_permission_fields(sender, **kwargs):
    return [
        (key, PermissionField(label=label, help_text=help_text, permissions=permissions))
        for key, (label, help_text, permissions) in PERMISSION_FIELDS.items()
    ]


@receiver(shift_forms, dispatch_uid="ephios_vehicles.receivers.vehicle_shift_form")
def vehicle_shift_form(sender, shift, request, **kwargs):
    return [ShiftVehicleForm(request.POST or None, shift=shift, request=request)]


@receiver(
    insert_html,
    sender=HTML_SHIFT_INFO,
    dispatch_uid="ephios_vehicles.receivers.shift_vehicles",
)
def shift_vehicles(sender, shift, request, **kwargs):
    return render_to_string(
        "vehicles/shift_vehicles.html",
        {"shift": shift, "items": Booking.objects.vehicles_for(shift)},
    )


@receiver(shift_copy, dispatch_uid="ephios_vehicles.receivers.copy_shift_vehicles")
def copy_shift_vehicles(sender, shift, copies, **kwargs):
    vehicle_ids = set(Booking.objects.vehicles_for(shift).values_list("vehicle_id", flat=True))
    if not vehicle_ids:
        return
    request = log_request.get(None)
    if request is None:
        raise PermissionDenied("A booking user is required to copy booked vehicles.")
    for created in copies:
        Booking.objects.reserve_shift_vehicles(request.user, created, vehicle_ids)


@receiver(
    insert_html,
    sender=HTML_TYPE_FORM,
    dispatch_uid="ephios_vehicles.receivers.type_warning",
)
def type_warning(sender, request, object, **kwargs):
    if isinstance(object, DriveType) and object == DriveType.objects.sar_drive_type():
        message = _("This driving type is used by SAR mode. We advise to not change its meaning.")
    elif type(object) is BookingType and object in (
        BookingType.objects.default_booking_type(),
        BookingType.objects.inspection_booking_type(),
    ):
        message = _("This booking type is used automatically. We advise to not change its meaning.")
    else:
        return ""
    return render_alert(message, "warning", dismissible=False)


# --- Optional hooks (guarded so pure stock ephios==0.27.1 never fails) ---


def offer_buttons(sender, request, page, **kwargs):
    # The call-out opens the vehicle list, which asks for the right to view vehicles.
    if page != "home" or not request.user.has_perm("vehicles.view_vehicle"):
        return []
    sar = DriveType.objects.sar_drive_type()
    return [
        {
            "label": sar.name if sar else "AKSJON",
            "icon": f"fa-{sar.icon}" if sar and sar.icon else "fa-satellite-dish",
            "critical": True,
            "url": reverse("vehicles:vehicle_list") + "?sar=1",
            "permission": "vehicles.add_vehicle_log",
        }
    ]


def page_after(sender, request, after, **kwargs):
    if after not in {"packed", "packing_back"}:
        return None
    # Packing for a drive on a boat leads to boat mode; going back returns to the vehicle list.
    drive = VehicleBooking.objects.drive_of(request.user) if after == "packed" else None
    if (
        drive
        and drive.vehicle_id
        and drive.vehicle.type == Vehicle.BOAT
        and request.user.has_perm("vehicles.add_vehicle_log")
    ):
        return reverse("vehicles:boat", args=[drive.vehicle_id])
    return reverse("vehicles:vehicle_list")


def booked_occurrences(sender, user, start, end, **kwargs):
    CalendarEntry = getattr(core_ical, "CalendarEntry", None)
    if CalendarEntry is None:
        return []
    entries = []
    for occurrence in Vehicle.objects.for_vehicle_calendar(user).occurrences_between(start, end):
        booking = occurrence.event
        kind = booking.get_type_display()
        what = f"{booking.title} ({kind})" if booking.title and kind else (booking.title or kind)
        stamp = int(occurrence.start.timestamp())
        entries.append(
            CalendarEntry(
                guid=f"vehicle-{booking.pk}-{stamp}@{dynamic_settings.SITE_URL}",
                title=f"{booking.vehicle.name}: {what}",
                description=booking.description,
                start=occurrence.start,
                end=occurrence.end,
                link=urljoin(dynamic_settings.SITE_URL, booking.get_absolute_url()),
            )
        )
    return entries


def qualification_warning(sender, request, qualification, **kwargs):
    if qualification.pk in crew_qualification_pks():
        return render_alert(
            _("This qualification is used by boat mode. We advise to not change its meaning."),
            "warning",
            dismissible=False,
        )
    return ""


def leave_sar_mode(sender, request, **kwargs):
    # Coming home without driving leaves SAR mode.
    if (
        request.method == "GET"
        and request.user.is_authenticated
        and request.session.get(SESSION_KEY)
        and VehicleBooking.objects.drive_of(request.user) is None
    ):
        del request.session[SESSION_KEY]


def homepage_sar_shortcut(sender, request, **kwargs):
    """Stock-ephios fallback for the SAR call-out button and leaving SAR mode on the home page."""
    leave_sar_mode(sender, request, **kwargs)
    if not (
        request.user.has_perm("vehicles.view_vehicle")
        and request.user.has_perm("vehicles.add_vehicle_log")
    ):
        return ""
    sar = DriveType.objects.sar_drive_type()
    if sar is None:
        return ""
    icon = f"fa-{sar.icon}" if sar.icon else "fa-satellite-dish"
    return format_html(
        '<div class="mb-3"><a class="btn btn-danger" href="{}?sar=1">'
        '<span class="fas {} me-1" aria-hidden="true"></span>{}</a></div>',
        reverse("vehicles:vehicle_list"),
        icon,
        sar.name,
    )


if (_page_buttons := getattr(core_signals, "page_buttons", None)) is not None:
    _page_buttons.connect(offer_buttons, dispatch_uid="ephios_vehicles.receivers.offer_buttons")
else:
    insert_html.connect(
        homepage_sar_shortcut,
        sender=HTML_HOMEPAGE_INFO,
        dispatch_uid="ephios_vehicles.receivers.homepage_sar_shortcut",
    )

if (_next_page := getattr(core_signals, "next_page", None)) is not None:
    _next_page.connect(page_after, dispatch_uid="ephios_vehicles.receivers.page_after")

if (
    (_calendar_occurrences := getattr(core_signals, "calendar_occurrences", None)) is not None
    and getattr(core_ical, "CalendarEntry", None) is not None
):
    _calendar_occurrences.connect(
        booked_occurrences, dispatch_uid="ephios_vehicles.receivers.booked_occurrences"
    )

if (_html_qual_form := getattr(core_signals, "HTML_QUALIFICATION_FORM", None)) is not None:
    insert_html.connect(
        qualification_warning,
        sender=_html_qual_form,
        dispatch_uid="ephios_vehicles.receivers.qualification_warning",
    )

if (_home_view := getattr(core_signals, "home_view", None)) is not None:
    _home_view.connect(leave_sar_mode, dispatch_uid="ephios_vehicles.receivers.leave_sar_mode")
