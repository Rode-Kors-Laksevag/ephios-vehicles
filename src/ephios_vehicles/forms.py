import json
from datetime import datetime
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.validators import RegexValidator
from django.db import transaction
from django.db.models import Q
from django.forms.utils import from_current_timezone
from django.template.defaultfilters import filesizeformat
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django_select2.forms import Select2MultipleWidget
from guardian.shortcuts import assign_perm, remove_perm
from PIL import Image, ImageOps

from ephios.core.forms.events import BasePluginFormMixin
from ephios.core.models import Qualification
from ephios.core.widgets import MultiUserProfileWidget, UserProfileWidget
from ephios.extra.widgets import CustomDateInput, CustomTimeInput
from ephios.modellogging.log import add_log_recorder, update_log
from ephios.modellogging.recorders import InstanceActionType, PermissionLogRecorder
from ephios_vehicles.approvals import VehicleBookingHandler
from ephios_vehicles.models import (
    BoatLogEntry,
    Booking,
    BookingType,
    CrewMember,
    CrewRole,
    DriveType,
    Vehicle,
    VehicleLog,
    qualified_for,
)
from ephios_vehicles.repeats import RepeatsField, fit

MAX_FILE_SIZE = 30 * 1024 * 1024


def validate_uploads(uploads):
    uploads = [upload for upload in uploads if upload]
    if not uploads:
        return
    if any(upload.size > MAX_FILE_SIZE for upload in uploads):
        raise ValidationError(
            _("Files can be up to %(limit)s."),
            params={"limit": filesizeformat(MAX_FILE_SIZE)},
        )
    _used, free = settings.GET_USERCONTENT_QUOTA()
    if sum(upload.size for upload in uploads) > free:
        raise ValidationError(
            _("The file is too large. There are only %(quota)s available."),
            params={"quota": filesizeformat(free)},
        )


def booking_times(booking):
    """A booking's start and end as the booking form's date and time fields."""
    start, end = timezone.localtime(booking.starts_at), timezone.localtime(booking.ends_at)
    return {
        "start_date": start.date(),
        "start_time": start.time(),
        "end_date": end.date(),
        "end_time": end.time(),
    }


def booking_period(form, repeats, zone):
    """The start and end of the form's date and time fields, or None when they are missing or wrong.

    The repeat schedule is fitted to that start in the zone it repeats in (see repeats.fit).
    """
    data = form.cleaned_data
    period = None
    if all(data.get(name) for name in ["start_date", "start_time", "end_date", "end_time"]):
        start = from_current_timezone(datetime.combine(data["start_date"], data["start_time"]))
        end = from_current_timezone(datetime.combine(data["end_date"], data["end_time"]))
        if end > start:
            period = start, end
        else:
            target = "end_date" if form.fields["end_time"].widget.is_hidden else "end_time"
            form.add_error(target, _("The end must be after the start."))
    if period and data.get(repeats) is not None:
        try:
            data[repeats] = fit(data[repeats], period[0].astimezone(zone))
        except ValidationError as error:
            form.add_error(repeats, error)
    return period


class BookingForm(forms.ModelForm):
    vehicle = forms.ModelChoiceField(queryset=Vehicle.objects.none(), label=_("Vehicle"))
    type = forms.ModelChoiceField(
        queryset=BookingType.objects.all(), label=_("Type"), empty_label=None
    )
    start_date = forms.DateField(widget=CustomDateInput, label=_("Start date"))
    start_time = forms.TimeField(widget=CustomTimeInput, label=_("Start time"))
    end_date = forms.DateField(widget=CustomDateInput, label=_("End date"))
    end_time = forms.TimeField(widget=CustomTimeInput, label=_("End time"))
    repeats = RepeatsField()

    class Meta:
        model = Booking
        fields = ["type", "title", "repeats", "description"]
        labels = {"title": _("Title"), "description": _("Description")}
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["title"].required = True
        # Without add_booking a new booking is sent as a request (see approvals.py).
        self.asks = not self.instance.pk and not user.has_perm("vehicles.add_booking")
        self.fields["vehicle"].queryset = Vehicle.objects.permitted(
            user, "vehicles.view_vehicle" if self.asks else "vehicles.add_booking"
        )
        types = BookingType.objects.all()
        self.fields["type"].queryset = types
        if self.instance.pk and not self.instance.type_id:
            self.fields["type"].empty_label = "---------"
        descriptions = {str(pk): desc for pk, desc in types.values_list("pk", "default_description")}
        self.fields["type"].widget.attrs["data-descriptions"] = json.dumps(descriptions)
        if not self.instance.pk and "description" not in self.initial:
            self.initial["description"] = descriptions.get(str(self.initial.get("type") or ""), "")
        if self.instance.pk:
            if self.instance.may_change(user):
                self.fields["vehicle"].queryset |= Vehicle.objects.filter(
                    pk=self.instance.vehicle_id
                )
            self.initial.update(vehicle=self.instance.vehicle_id, **booking_times(self.instance))

    def clean(self):
        cleaned_data = super().clean()
        if period := booking_period(self, "repeats", ZoneInfo(self.instance.repeat_timezone)):
            self.instance.starts_at, self.instance.ends_at = period
        return cleaned_data

    def save(self, commit=True):
        booking = super().save(commit=False)
        vehicle = self.cleaned_data["vehicle"]
        if commit and self.asks:
            booking.validate_series(vehicle)
            return VehicleBookingHandler.create(self.user, booking, vehicle)
        return booking.book(self.user, vehicle=vehicle) if commit else booking


def process_vehicle_photo(photo):
    """Turn a vehicle photo upright, fit within 1000x1000 px, and save as JPEG."""
    photo.seek(0)
    with Image.open(photo) as image:
        image = ImageOps.exif_transpose(image)
        if image.mode != "RGB":
            image = image.convert("RGB")
        image.thumbnail((1000, 1000), Image.Resampling.LANCZOS)
        output = BytesIO()
        image.save(output, format="JPEG", quality=78, optimize=True, progressive=True)
    return ContentFile(output.getvalue(), name=Path(photo.name).stem[:60] + ".jpg")


class VehicleForm(forms.ModelForm):
    # Bound decoded image memory before processing an upload.
    PHOTO_MAX_PIXELS = 80_000_000
    required_qualifications = forms.ModelMultipleChoiceField(
        queryset=Qualification.objects.all(),
        required=False,
        label=_("Required qualifications"),
        help_text=_(
            "Optional. Drivers must hold at least one of these qualifications (or one that "
            "includes it) to start a drive."
        ),
        widget=Select2MultipleWidget,
    )

    class Meta:
        model = Vehicle
        fields = [
            "name",
            "type",
            "model",
            "registration",
            "sender",
            "mileage",
            "fuel",
            "fuel_limit",
            "photo",
            "required_qualifications",
            "captain_qualification",
            "second_in_command_qualification",
            "deckhand_qualification",
        ]
        help_texts = {
            "sender": _(
                "Leave empty for manual driving log. Enter a 15-digit IMEI for GPS tracking, or a 9-digit MMSI for AIS."
            )
        }
        widgets = {"mileage": forms.TextInput, "fuel": forms.TextInput, "photo": forms.FileInput}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["mileage"].label = self.instance.meter_label
        if not self.instance.manual_readings:
            self.fields["mileage"].disabled = self.fields["fuel"].disabled = True
        self.fields["sender"].validators.append(
            RegexValidator(
                r"^(?:[0-9]{9}|[0-9]{15})\Z",
                _("Enter a 15-digit tracker IMEI, a 9-digit AIS MMSI, or leave empty."),
            )
        )

    def clean_photo(self):
        photo = self.cleaned_data["photo"]
        # Only a fresh upload is re-encoded; an unchanged photo comes back as its stored file.
        if not hasattr(photo, "image"):
            return photo
        if photo.image.width * photo.image.height > self.PHOTO_MAX_PIXELS:
            raise forms.ValidationError(
                _("That image has too many pixels to process. Scale it down first.")
            )
        photo = process_vehicle_photo(photo)
        validate_uploads([photo])
        return photo

    @transaction.atomic
    def save(self, commit=True):
        vehicle = super().save(commit=False)
        if vehicle.pk and self.fields["mileage"].disabled:
            # Keeps the tracker's latest readings.
            vehicle.mileage, vehicle.fuel = (
                Vehicle.objects
                .select_for_update()
                .values_list("mileage", "fuel")
                .get(pk=vehicle.pk)
            )
        if commit:
            super().save()  # django-cleanup deletes a replaced photo once this commits
            self.save_m2m()
        return vehicle


class BookingTypeForm(forms.ModelForm):
    visible_for = forms.ModelMultipleChoiceField(
        queryset=Group.objects.all(),
        required=False,
        label=_("Bookings of this type should be visible for"),
        widget=Select2MultipleWidget,
    )
    responsible_users = forms.ModelMultipleChoiceField(
        queryset=get_user_model().objects.all(),
        required=False,
        label=_("Users that are responsible for this booking type"),
        widget=MultiUserProfileWidget,
    )
    responsible_groups = forms.ModelMultipleChoiceField(
        queryset=Group.objects.all(),
        required=False,
        label=_("Groups that are responsible for this booking type"),
        widget=Select2MultipleWidget,
    )

    class Meta:
        model = BookingType
        fields = ["name", "color", "use_for_shifts", "use_for_inspections", "default_description"]
        labels = {"name": _("Title")}
        widgets = {
            "color": forms.ColorInput,
            "default_description": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial.update(
                visible_for=self.instance.visible_for,
                responsible_users=self.instance.responsible_users,
                responsible_groups=self.instance.responsible_groups,
            )

    @transaction.atomic
    def save(self, commit=True):
        kind = super().save(commit=commit)
        add_log_recorder(
            kind, PermissionLogRecorder(BookingType.VISIBLE, self.fields["visible_for"].label)
        )
        add_log_recorder(kind, PermissionLogRecorder(BookingType.RESPONSIBLE, _("Responsibles")))
        for codename, current, wanted in (
            (BookingType.VISIBLE, kind.visible_for, self.cleaned_data["visible_for"]),
            (
                BookingType.RESPONSIBLE,
                kind.responsible_groups,
                self.cleaned_data["responsible_groups"],
            ),
            (
                BookingType.RESPONSIBLE,
                kind.responsible_users,
                self.cleaned_data["responsible_users"],
            ),
        ):
            for holder in current.exclude(pk__in=wanted):
                remove_perm(codename, holder, kind)
            assign_perm(codename, wanted, kind)
        update_log(kind, InstanceActionType.CHANGE)
        return kind


class SearchDateFilterForm(forms.Form):
    query = forms.CharField(
        label=_("Search"),
        widget=forms.TextInput(attrs={"placeholder": _("Search for…")}),
        required=False,
    )
    date_from = forms.DateField(widget=CustomDateInput, required=False, label=_("Date"))
    date_to = forms.DateField(
        widget=CustomDateInput(attrs={"aria-label": _("To")}), required=False, label=_("To")
    )

    def filter_date(self, queryset, field):
        if self.cleaned_data["date_from"]:
            queryset = queryset.filter(**{f"{field}__gte": self.cleaned_data["date_from"]})
        if self.cleaned_data["date_to"]:
            queryset = queryset.filter(**{f"{field}__lte": self.cleaned_data["date_to"]})
        return queryset


class VehicleLogFilterForm(SearchDateFilterForm):
    purpose = forms.MultipleChoiceField(
        label=_("Purpose"),
        required=False,
        widget=forms.SelectMultiple(attrs={"class": "flex-grow-1 h-0"}),
    )
    driver = forms.ModelMultipleChoiceField(
        queryset=get_user_model().objects.none(),
        label=_("Users"),
        required=False,
        widget=MultiUserProfileWidget,
    )

    def __init__(self, *args, entries, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["purpose"].choices = [
            *((str(dt.pk), dt.name) for dt in DriveType.objects.all()),
            (VehicleLogForm.OTHER, _("Other")),
        ]
        self.fields["driver"].queryset = (
            get_user_model()
            .objects.filter(pk__in=entries.values("driver"))
            .order_by("display_name", "pk")
        )

    def filter(self, entries):
        if not self.is_valid():
            return entries
        data = self.cleaned_data
        if purposes := data["purpose"]:
            chosen = Q()
            if type_ids := [int(p) for p in purposes if p.isdecimal()]:
                chosen |= Q(drive_type_id__in=type_ids)
            if VehicleLogForm.OTHER in purposes:
                chosen |= Q(drive_type__isnull=True)
            entries = entries.filter(chosen)
        if data["driver"]:
            entries = entries.filter(driver__in=data["driver"])
        if query := data["query"]:
            entries = entries.filter(
                Q(purpose__icontains=query)
                | Q(drive_type__name__icontains=query)
                | Q(driver__display_name__icontains=query)
                | Q(driver_name__icontains=query)
                | Q(location__icontains=query)
            )
        return self.filter_date(entries, "recorded_at__date")


class TripForm(forms.ModelForm):
    # The purpose is hidden before the drive, so the browser must not require it.
    use_required_attribute = False
    stage = forms.ChoiceField(
        label=_("Før/etter kjøring"),
        choices=[(VehicleLog.BEFORE, _("Før")), (VehicleLog.AFTER, _("Etter"))],
    )
    driver_name = forms.CharField(label=_("Navn"), max_length=150)

    class Meta:
        model = VehicleLog
        fields = ["stage", "driver_name", "purpose"]
        labels = {"purpose": _("Formål")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["purpose"].required = self.data.get("stage") != VehicleLog.BEFORE


class VehicleLogForm(forms.ModelForm):
    OTHER = "other"

    class Meta:
        model = VehicleLog
        fields = ["mileage", "fuel"]

    def __init__(self, *args, drive, user, **kwargs):
        super().__init__(*args, **kwargs)
        entry = self.instance
        entry.vehicle, entry.booking, entry.driver, entry.stage, entry.purpose, entry.drive_type = (
            drive.vehicle,
            drive,
            user,
            VehicleLog.AFTER,
            drive.purpose_display,
            drive.drive_type,
        )


class ShiftVehicleForm(BasePluginFormMixin, forms.Form):
    vehicles = forms.ModelMultipleChoiceField(
        queryset=Vehicle.objects.none(),
        required=False,
        label=_("Vehicles"),
        widget=Select2MultipleWidget,
    )
    heading = _("Vehicles")

    def __init__(self, *args, shift, request, **kwargs):
        kwargs.setdefault("prefix", "shift_vehicles")
        super().__init__(*args, **kwargs)
        self.shift, self.request = shift, request
        self.held = set(Booking.objects.vehicles_for(shift).values_list("vehicle_id", flat=True))
        self.fields["vehicles"].queryset = Vehicle.objects.permitted(
            request.user, "vehicles.add_booking"
        )
        self.fields["vehicles"].initial = list(self.held)

    def chosen(self):
        # A vehicle the user may not book stays on the shift; it is not theirs to take off.
        bookable = set(self.fields["vehicles"].queryset.values_list("pk", flat=True))
        return (self.held - bookable) | {vehicle.pk for vehicle in self.cleaned_data["vehicles"]}

    def clean(self):
        data = super().clean()
        if (
            not self.errors
            and self.shift is not None
            and self.shift.start_time
            and self.shift.end_time
        ):
            Vehicle.objects.filter(pk__in=self.chosen()).check_shift_capacity(self.shift)
        return data

    def save(self):
        Booking.objects.reserve_shift_vehicles(self.request.user, self.shift, self.chosen())

    def is_function_active(self):
        return bool(self.held)


class CrewSlotForm(forms.Form):
    """One crew card: the person on a seat of a role."""

    role = forms.TypedChoiceField(
        choices=CrewRole.choices, coerce=CrewRole, widget=forms.HiddenInput
    )
    user = forms.ModelChoiceField(
        queryset=get_user_model().objects.all(),
        required=False,
        label="",
        widget=UserProfileWidget(attrs={"data-minimum-input-length": 0}),
    )

    def __init__(self, *args, role=None, aboard=(), boat=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.boat = boat
        if role is not None:
            self.fields["user"].queryset = qualified_for(role, boat=boat).exclude(pk__in=aboard)
            self.fields["role"].initial = role.value
            self.fields["user"].widget.attrs["data-placeholder"] = str(role.label)

    def clean(self):
        cleaned_data = super().clean()
        role, user = cleaned_data.get("role"), cleaned_data.get("user")
        if role and user and not qualified_for(role, boat=self.boat).filter(pk=user.pk).exists():
            raise forms.ValidationError(_("Unable to complete this action."))
        return cleaned_data


class RadioLogLineForm(forms.ModelForm):
    class Meta:
        model = BoatLogEntry
        fields = ["station_calling", "station_called", "frequency", "text", "routine"]
        widgets = {
            "station_calling": forms.TextInput(attrs={"class": "bm-cell"}),
            "station_called": forms.TextInput(attrs={"class": "bm-cell"}),
            "frequency": forms.TextInput(attrs={"class": "bm-cell"}),
            "text": forms.Textarea(attrs={"rows": 2, "class": "bm-cell"}),
            "routine": forms.HiddenInput,
        }

    def clean(self):
        cleaned_data = super().clean()
        if not any(
            cleaned_data.get(name)
            for name in ("station_calling", "station_called", "frequency", "text")
        ):
            raise forms.ValidationError(_("Check the form and try again."))
        return cleaned_data


class BoatLogEntryForm(forms.ModelForm):
    class Meta:
        model = BoatLogEntry
        fields = ["recorded_at", "text"]
        labels = {"recorded_at": _("Tidspunkt"), "text": _("Hendelse")}
        widgets = {
            "recorded_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
            ),
            "text": forms.Textarea(attrs={"rows": 5}),
        }

    def __init__(self, *args, boat, user, running, **kwargs):
        super().__init__(*args, **kwargs)
        self.boat, self.user, self.running = boat, user, running
        self.fields["text"].required = True

    def save(self, commit=True):
        entry = super().save(commit=False)
        entry.vehicle, entry.driver = self.boat, self.user
        if self.running is not None:
            entry.booking, entry.drive_type = self.running, self.running.drive_type
        if commit:
            entry.save()
        return entry


class BoatLogFilterForm(SearchDateFilterForm):
    NO_DRIVE = "none"

    drive_type = forms.ChoiceField(label=_("Oppdragstype"), required=False)
    fartoysjef = forms.ModelMultipleChoiceField(
        queryset=get_user_model().objects.none(),
        label=_("Fartøysjef"),
        required=False,
        widget=forms.SelectMultiple(attrs={"class": "flex-grow-1 h-0"}),
    )

    def __init__(self, *args, boat=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["drive_type"].choices = [
            ("", _("Alle")),
            *((str(drive_type.pk), drive_type.name) for drive_type in DriveType.objects.all()),
            (self.NO_DRIVE, _("Annet")),
        ]
        self.fields["fartoysjef"].queryset = qualified_for(
            CrewRole.FARTOYSJEF, boat=boat
        ).order_by("display_name")

    def filter(self, entries):
        """The log lines; a fartøysjef is only on drives, so picking one leaves no loose lines."""
        data = self.cleaned_data
        if data["fartoysjef"]:
            return entries.none()
        if query := data["query"]:
            entries = entries.filter(
                Q(text__icontains=query)
                | Q(booking__purpose__icontains=query)
                | Q(drive_type__name__icontains=query)
                | Q(driver__display_name__icontains=query)
            )
        if data["drive_type"] == self.NO_DRIVE:
            entries = entries.filter(booking__isnull=True, drive_type__isnull=True)
        elif data["drive_type"]:
            entries = entries.filter(
                Q(drive_type_id=data["drive_type"]) | Q(booking__drive_type_id=data["drive_type"])
            )
        return self.filter_date(entries, "recorded_at__date")

    def filter_drives(self, drives):
        data = self.cleaned_data
        if query := data["query"]:
            drives = drives.filter(purpose__icontains=query)
        if data["drive_type"] == self.NO_DRIVE:
            drives = drives.filter(drive_type__isnull=True)
        elif data["drive_type"]:
            drives = drives.filter(drive_type_id=data["drive_type"])
        if data["fartoysjef"]:
            masters = CrewMember.objects.filter(
                role=CrewRole.FARTOYSJEF, driver__in=data["fartoysjef"]
            )
            drives = drives.filter(pk__in=masters.values("booking_id"))
        return self.filter_date(drives, "opened_at__date")
