from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy as _
from recurrence import deserialize, serialize

from ephios.core.consequences import BaseConsequenceHandler, ConsequenceError
from ephios.core.models import Consequence
from ephios_vehicles.models import Booking, BookingType, Vehicle


def period(start, end):
    """A period written as the booking page writes it."""
    start, end = timezone.localtime(start), timezone.localtime(end)
    text = f"{date_format(start, 'D')}, {date_format(start, 'SHORT_DATE_FORMAT')}"
    text = f"{text} {date_format(start, 'TIME_FORMAT')} –"
    if start.date() != end.date():
        text = f"{text} {date_format(end, 'D')}, {date_format(end, 'SHORT_DATE_FORMAT')}"
    return f"{text} {date_format(end, 'TIME_FORMAT')}"


class VehicleBookingHandler(BaseConsequenceHandler):
    """A booking request from BookingForm; approving it books the vehicle in the member's name."""

    slug = "vehicles.book_vehicle"

    @classmethod
    def create(cls, user, booking, vehicle):
        return Consequence.objects.create(
            slug=cls.slug,
            user=user,
            data={
                "kind": booking.get_type_display(),
                "booking_type": booking.type_id,
                "title": booking.title,
                "description": booking.description,
                "date": timezone.localdate(booking.starts_at),
                "start": booking.starts_at,
                "end": booking.ends_at,
                "repeats": serialize(booking.repeats),
                "objects_from": "vehicles.vehicle",
                "products": [{"id": vehicle.pk, "name": str(vehicle)}],
            },
        )

    @classmethod
    def booking(cls, consequence):
        data = consequence.data
        return Booking(
            type=BookingType.objects.filter(pk=data.get("booking_type")).first(),
            title=data["title"],
            description=data["description"],
            starts_at=data["start"],
            ends_at=data["end"],
            repeats=deserialize(data["repeats"]),
        )

    @classmethod
    def execute(cls, consequence):
        vehicle = Vehicle(pk=consequence.data["products"][0]["id"])
        try:
            cls.booking(consequence).book(consequence.user, vehicle=vehicle, authorised=True)
        except ValidationError as error:
            raise ConsequenceError(" ".join(error.messages)) from error

    @classmethod
    def render(cls, consequence):
        booking = cls.booking(consequence)
        vehicle = consequence.data["products"][0]["name"]
        kind_label = booking.get_type_display() or consequence.data.get("kind", "")
        message = _("{user} submitted {kind} for {title} on {date}").format(
            user=consequence.user.get_full_name(),
            kind=kind_label.lower(),
            title=f"{vehicle} ({booking.title})" if booking.title else vehicle,
            date=period(booking.starts_at, booking.ends_at),
        )
        return f"{message} ({booking.repeats_text})" if booking.repeats else message

    @classmethod
    def filter_queryset(cls, qs, user):
        return qs if user.has_perm("vehicles.change_booking") else qs.exclude(slug=cls.slug)
