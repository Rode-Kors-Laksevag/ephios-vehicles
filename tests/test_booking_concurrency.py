from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event

from django.core.exceptions import ValidationError
from django.db import connection, connections, transaction
from django.test import skipUnlessDBFeature

from ephios_vehicles.models import Booking, BookingType, Vehicle, VehicleBooking
from tests.conftest import ConcurrencyTestCase


@skipUnlessDBFeature("has_select_for_update")
class BookingConcurrencyTests(ConcurrencyTestCase):
    def setUp(self):
        super().setUp()
        self.vehicle = Vehicle.objects.create(name="Concurrency test vehicle")
        self.maintenance_type = BookingType.objects.create(
            name="Concurrent maintenance", in_maintenance=True, makes_unavailable=True
        )

    def book(self):
        Booking(starts_at=self.start, ends_at=self.start + timedelta(hours=1)).book(
            self.user, vehicle=self.vehicle
        )

    def test_simultaneous_bookings_cannot_overallocate(self):
        self.race(self.book, self.book)
        self.assertEqual(Booking.objects.filter(vehicle=self.vehicle).count(), 1)

    def test_current_maintenance_and_drive_start_are_serialized(self):
        def maintenance():
            Booking(
                type=self.maintenance_type,
                title="Workshop",
                starts_at=self.start - timedelta(minutes=1),
                ends_at=self.start + timedelta(hours=1),
            ).book(self.user, vehicle=self.vehicle)

        self.race(
            maintenance,
            lambda: VehicleBooking.objects.start(self.user, self.vehicle, purpose="Training"),
        )
        self.assertEqual(
            Booking.objects.filter(vehicle=self.vehicle).count()
            + VehicleBooking.objects.filter(vehicle=self.vehicle).count(),
            1,
        )

    def test_future_maintenance_can_be_booked_while_a_drive_is_active(self):
        VehicleBooking.objects.start(self.user, self.vehicle, purpose="Training")
        booking = Booking(
            type=self.maintenance_type,
            title="Next service",
            starts_at=self.start + timedelta(days=1),
            ends_at=self.start + timedelta(days=1, hours=1),
        ).book(self.user, vehicle=self.vehicle)
        self.assertEqual(booking.vehicle, self.vehicle)

    def test_cancellation_rejects_a_booking_moved_while_waiting_for_its_lock(self):
        booking = Booking(
            starts_at=self.start,
            ends_at=self.start + timedelta(hours=1),
        ).book(self.user, vehicle=self.vehicle)
        replacement = Vehicle.objects.create(name="Replacement vehicle")
        waiting = Event()

        def cancel():
            def observe_lock(execute, sql, params, many, context):
                if "FOR UPDATE" in sql and Vehicle._meta.db_table in sql:
                    waiting.set()
                return execute(sql, params, many, context)

            try:
                with connection.execute_wrapper(observe_lock):
                    booking.cancel(self.user)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as executor:
            with transaction.atomic():
                Vehicle.objects.select_for_update().get(pk=self.vehicle.pk)
                result = executor.submit(cancel)
                self.assertTrue(waiting.wait(timeout=10))
                booking.book(self.user, vehicle=replacement)
            with self.assertRaisesMessage(ValidationError, "Unable to complete this action."):
                result.result(timeout=10)
        self.assertEqual(Booking.objects.get(pk=booking.pk).vehicle_id, replacement.pk)
