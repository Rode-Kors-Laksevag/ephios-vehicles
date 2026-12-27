from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, connections, transaction
from django.http import Http404
from django.test import skipUnlessDBFeature

from ephios_vehicles.models import (
    BoatLogEntry,
    DriveType,
    Vehicle,
    VehicleBooking,
    VehicleLog,
)
from ephios_vehicles.views.boat import FindView
from ephios_vehicles.views.drive import BookingSwitchDriverView
from tests.conftest import ConcurrencyTestCase


@skipUnlessDBFeature("has_select_for_update")
class DriveConcurrencyTests(ConcurrencyTestCase):
    def run_together(self, *actions):
        barrier = Barrier(len(actions))

        def run(action):
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET statement_timeout TO '8s'")
                barrier.wait(timeout=10)
                return action()
            except (PermissionDenied, ValidationError, Http404):
                return "rejected"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(actions)) as executor:
            futures = [executor.submit(run, action) for action in actions]
            return [future.result(timeout=15) for future in futures]

    def take_over(self, user, drive):
        request = self.request(user, "vehicles:vehicle_list")
        return BookingSwitchDriverView.as_view()(request, pk=drive.pk).status_code

    def test_simultaneous_sar_starts_create_one_mission(self):
        sar = DriveType.objects.sar_drive_type() or DriveType.objects.create(
            name="SAR", driving=True
        )
        vehicle = Vehicle.objects.create(name="SAR response vehicle")
        self.race(
            lambda: VehicleBooking.objects.start(self.user, vehicle, drive_type=sar),
            lambda: VehicleBooking.objects.start(self.user, vehicle, drive_type=sar),
        )
        self.assertEqual(
            VehicleBooking.objects.filter(drive_type=sar, current_driver=self.user).count(), 1
        )

    def test_different_drivers_starting_the_same_vehicle_create_one_drive(self):
        other = self.driver("second-driver")
        vehicle = Vehicle.objects.create(name="Shared vehicle")
        results = self.run_together(
            lambda: VehicleBooking.objects.start(self.user, vehicle, purpose="Training"),
            lambda: VehicleBooking.objects.start(other, vehicle, purpose="Training"),
        )
        self.assertEqual(results.count("rejected"), 1)
        self.assertEqual(VehicleBooking.objects.filter(vehicle=vehicle).count(), 1)

    def test_one_driver_taking_over_two_vehicles_only_gets_one(self):
        second = self.driver("second-driver")
        incoming = self.driver("incoming-driver")
        first_drive = VehicleBooking.objects.start(
            self.user, Vehicle.objects.create(name="First"), purpose="Training"
        )
        second_drive = VehicleBooking.objects.start(
            second, Vehicle.objects.create(name="Second"), purpose="Training"
        )
        self.assertEqual(
            self.run_together(
                lambda: self.take_over(incoming, first_drive),
                lambda: self.take_over(incoming, second_drive),
            ),
            [302, 302],
        )
        self.assertEqual(
            VehicleBooking.objects.filter(current_driver=incoming, closed_at__isnull=True).count(),
            1,
        )

    def test_an_end_waiting_for_the_vehicle_cannot_end_a_taken_over_drive(self):
        incoming = self.driver("incoming-driver")
        vehicle = Vehicle.objects.create(name="Shared vehicle", mileage=100)
        drive = VehicleBooking.objects.start(self.user, vehicle, purpose="Training")
        waiting = Event()

        def end():
            def observe(execute, sql, params, many, context):
                if "FOR UPDATE" in sql and Vehicle._meta.db_table in sql:
                    waiting.set()
                return execute(sql, params, many, context)

            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET statement_timeout TO '8s'")
                with connection.execute_wrapper(observe):
                    return self.end_drive(self.user)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as executor:
            with transaction.atomic():
                Vehicle.objects.select_for_update().get(pk=vehicle.pk)
                result = executor.submit(end)
                self.assertTrue(waiting.wait(timeout=10))
                self.assertEqual(self.take_over(incoming, drive), 302)
            with self.assertRaises(PermissionDenied):
                result.result(timeout=10)
        drive.refresh_from_db()
        self.assertEqual(drive.current_driver_id, incoming.pk)
        self.assertIsNone(drive.closed_at)
        self.assertFalse(VehicleLog.objects.filter(booking=drive, stage=VehicleLog.AFTER).exists())

    def test_a_takeover_waiting_for_the_vehicle_cannot_reopen_an_ended_drive(self):
        incoming = self.driver("incoming-driver")
        vehicle = Vehicle.objects.create(
            name="Shared vehicle", mileage=100, fuel=70, sender="350000000000001"
        )
        drive = VehicleBooking.objects.start(self.user, vehicle, purpose="Training")
        waiting = Event()

        def take_over():
            def observe(execute, sql, params, many, context):
                if "FOR UPDATE" in sql and Vehicle._meta.db_table in sql:
                    waiting.set()
                return execute(sql, params, many, context)

            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET statement_timeout TO '8s'")
                with connection.execute_wrapper(observe):
                    return self.take_over(incoming, drive)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as executor:
            with transaction.atomic():
                Vehicle.objects.select_for_update().get(pk=vehicle.pk)
                result = executor.submit(take_over)
                self.assertTrue(waiting.wait(timeout=10))
                self.assertEqual(self.end_drive(self.user), 302)
            with self.assertRaises(Http404):
                result.result(timeout=10)
        drive.refresh_from_db()
        self.assertEqual(drive.current_driver_id, self.user.pk)
        self.assertIsNotNone(drive.closed_at)
        self.assertEqual(
            VehicleLog.objects.filter(booking=drive, stage=VehicleLog.AFTER).count(), 1
        )

    def test_a_boat_mutation_waiting_for_the_vehicle_rechecks_driver_ownership(self):
        incoming = self.driver("incoming-driver")
        boat = Vehicle.objects.create(name="Shared boat", type=Vehicle.BOAT)
        drive = VehicleBooking.objects.create(
            vehicle=boat, current_driver=self.user, purpose="Training"
        )
        waiting = Event()

        def mark_find():
            def observe(execute, sql, params, many, context):
                if "FOR UPDATE" in sql and Vehicle._meta.db_table in sql:
                    waiting.set()
                return execute(sql, params, many, context)

            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET statement_timeout TO '8s'")
                request = self.request(self.user, "vehicles:boat_find", boat.pk)
                with connection.execute_wrapper(observe):
                    return FindView.as_view()(request, pk=boat.pk)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as executor:
            with transaction.atomic():
                Vehicle.objects.select_for_update().get(pk=boat.pk)
                result = executor.submit(mark_find)
                self.assertTrue(waiting.wait(timeout=10))
                VehicleBooking.objects.filter(pk=drive.pk).update(current_driver=incoming)
            with self.assertRaises((PermissionDenied, Http404)):
                result.result(timeout=10)
        self.assertFalse(BoatLogEntry.objects.filter(kind=BoatLogEntry.Kind.FIND).exists())
