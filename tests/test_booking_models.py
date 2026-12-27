from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import ProtectedError
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from ephios.core.signals import shift_forms
from ephios_vehicles.models import Booking, BookingType, Vehicle
from tests.conftest import SharedResourceTestCase, enable_vehicles_plugin, seed_default_types


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class BookingConflictTests(SharedResourceTestCase):
    def booking(self, start, end):
        return Booking(
            starts_at=self.now + timedelta(hours=start), ends_at=self.now + timedelta(hours=end)
        )

    def test_conflict_rejected_and_back_to_back_allowed(self):
        vehicle = Vehicle.objects.create(name="Conflict test vehicle")
        self.booking(0, 2).book(self.user, vehicle=vehicle)
        with self.assertRaises(ValidationError):
            self.booking(1, 3).book(self.user, vehicle=vehicle)
        self.assertEqual(Booking.objects.count(), 1)
        self.booking(2, 4).book(self.user, vehicle=vehicle)
        self.assertEqual(Booking.objects.count(), 2)

    def test_maintenance_jobs_share_a_vehicle_but_keep_bookings_off_it(self):
        vehicle = Vehicle.objects.create(name="Maintenance test vehicle")
        maintenance = BookingType.objects.get(name="Maintenance")
        for repeats in ("", "RRULE:FREQ=MONTHLY"):
            job = self.booking(0, 2)
            job.type, job.repeats = maintenance, repeats
            job.book(self.user, vehicle=vehicle)
        with self.assertRaises(ValidationError):
            self.booking(1, 3).book(self.user, vehicle=vehicle)
        self.assertEqual(Booking.objects.count(), 2)

    def test_an_event_books_vehicles(self):
        request = RequestFactory().get("/")
        request.user = self.user
        forms = [
            form
            for __, answered in shift_forms.send(
                sender=None, shift=self.shift(0, 1), request=request
            )
            for form in answered
        ]
        self.assertTrue(any("vehicles" in form.fields for form in forms))

    def test_a_vehicle_is_booked_by_one_booking_at_a_time(self):
        vehicle = Vehicle.objects.create(name="Shared test vehicle")
        booking = Booking(
            starts_at=self.now,
            ends_at=self.now + timedelta(hours=1),
            repeats="RRULE:FREQ=WEEKLY",
            title="Weekly booking",
        )
        booking.book(self.user, vehicle=vehicle)
        repeated = booking.get_occurrences(
            self.now + timedelta(days=6), self.now + timedelta(days=8)
        )[0]
        overlap = Booking(
            starts_at=repeated.start,
            ends_at=repeated.start + timedelta(minutes=30),
            title="Clashes with the repeat",
        )
        with self.assertRaises(ValidationError):
            overlap.book(self.user, vehicle=vehicle)
        booking.delete()
        overlap.book(self.user, vehicle=vehicle)

    def test_stale_booking_cannot_recreate_a_deleted_reservation(self):
        vehicle = Vehicle.objects.create(name="Stale test vehicle")
        booking = Booking(starts_at=self.now, ends_at=self.now + timedelta(hours=1))
        booking.book(self.user, vehicle=vehicle)
        Booking.objects.get(pk=booking.pk).delete()
        with self.assertRaisesMessage(ValidationError, "no longer exists"):
            booking.book(self.user, vehicle=vehicle)
        self.assertFalse(Booking.objects.exists())

    def test_repeated_cancellation_of_a_stale_booking_is_safe(self):
        booking = Booking(starts_at=self.now, ends_at=self.now + timedelta(hours=1))
        booking.book(self.user, vehicle=Vehicle.objects.create(name="Cancel test vehicle"))
        booking.cancel(self.user)
        booking.cancel(self.user)
        self.assertFalse(Booking.objects.exists())


class BookingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        enable_vehicles_plugin()
        seed_default_types()

    def test_a_booking_that_holds_nothing_is_named_by_its_title_alone(self):
        start = timezone.now()
        booking = Booking.objects.create(
            title="Private car",
            type=BookingType.objects.get(name="Booking"),
            starts_at=start,
            ends_at=start + timedelta(hours=1),
        )
        self.assertEqual(str(booking), "Private car")

    def test_a_booking_names_what_it_holds_before_its_title(self):
        start = timezone.now()
        vehicle = Vehicle.objects.create(name="Vehicle 99")
        booking = Booking.objects.create(
            title="Course",
            type=BookingType.objects.get(name="Booking"),
            starts_at=start,
            ends_at=start + timedelta(hours=1),
            vehicle=vehicle,
        )
        booking.refresh_from_db()
        self.assertEqual(str(booking), "Vehicle 99 Course")

    def test_database_stores_meaning_and_calendar_keeps_its_colours(self):
        vehicle = Vehicle.objects.create(name="Colour test vehicle")
        start = timezone.now()
        for name in ["Booking", "Unavailable", "Maintenance"]:
            booking_type = BookingType.objects.get(name=name)
            booking = Booking.objects.create(
                type=booking_type,
                starts_at=start,
                ends_at=start + timedelta(hours=1),
                vehicle=vehicle,
            )
            booking.refresh_from_db()
            self.assertEqual(booking.type, booking_type)
            self.assertEqual(
                booking.color_class, f"booking-type {BookingType.css_class(booking_type.pk)}"
            )
        custom = BookingType.objects.create(name="Custom duty")
        booking = Booking.objects.create(
            type=custom, starts_at=start, ends_at=start + timedelta(hours=1)
        )
        self.assertEqual(booking.get_type_display(), "Custom duty")
        self.assertEqual(booking.color_class, f"booking-type {BookingType.css_class(custom.pk)}")

    def test_a_booking_protects_its_vehicle_from_deletion(self):
        vehicle = Vehicle.objects.create(name="Van")
        start = timezone.now()
        Booking.objects.create(starts_at=start, ends_at=start + timedelta(hours=1), vehicle=vehicle)
        with self.assertRaises(ProtectedError), transaction.atomic():
            vehicle.delete()
