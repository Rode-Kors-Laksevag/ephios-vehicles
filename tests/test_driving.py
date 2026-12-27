from datetime import timedelta

from django.test import override_settings
from django.urls import reverse
from guardian.shortcuts import assign_perm

from ephios.core.models import UserProfile
from ephios_vehicles.forms import BookingForm
from ephios_vehicles.models import (
    Booking,
    BookingType,
    DriveType,
    Vehicle,
    VehicleBooking,
    VehicleLog,
)
from tests.conftest import DrivingTestCase


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class DrivingFlowTests(DrivingTestCase):
    def test_a_sar_mission_in_a_registered_vehicle_starts_and_ends_cleanly(self):
        sar = DriveType.objects.sar_drive_type()
        self.start(vehicle=self.vehicle.pk, purpose=sar.pk)
        drive = VehicleBooking.objects.drive_of(self.user)
        self.assertEqual(drive.vehicle, self.vehicle)
        self.assertEqual((drive.purpose, drive.drive_type), (sar.name, sar))
        # Packing plan IDs can be attached and updated standalone without resourcekits.
        drive.set_packing_plans([10, 20])
        self.assertCountEqual(drive.plan_ids(), [10, 20])
        drive.set_plans([20, 30])
        self.assertCountEqual(drive.plan_ids(), [20, 30])
        self.assertEqual(
            self.end(mileage=1050, fuel=70)["Location"], reverse("vehicles:vehicle_list")
        )
        self.assertIsNone(VehicleBooking.objects.drive_of(self.user))

    def test_opening_the_start_or_end_address_goes_back_to_the_vehicles(self):
        sar = DriveType.objects.sar_drive_type()
        self.start(vehicle=self.vehicle.pk, purpose=sar.pk)
        for name in ("vehicles:drive_start", "vehicles:drive_end"):
            answer = self.client.get(reverse(name))
            self.assertRedirects(answer, reverse("vehicles:vehicle_list"))
        self.assertIsNotNone(VehicleBooking.objects.drive_of(self.user))

    def test_a_sar_mission_in_a_private_car_asks_for_no_readings(self):
        sar = DriveType.objects.sar_drive_type()
        self.assertEqual(self.start(vehicle="", purpose=sar.pk).status_code, 302)
        self.assertIsNone(VehicleBooking.objects.drive_of(self.user))
        self.start(vehicle="", purpose=sar.pk, comment="Own Volvo")
        drive = VehicleBooking.objects.drive_of(self.user)
        self.assertIsNone(drive.vehicle)
        self.assertEqual(drive.drive_type, sar)
        self.assertEqual(self.end()["Location"], reverse("vehicles:vehicle_list"))
        self.assertEqual(VehicleLog.objects.count(), 0)

    def test_a_vehicle_with_a_tracker_registers_its_own_readings(self):
        tracked = self.tracked_car
        self.start(vehicle=tracked.pk)
        self.assertFalse(VehicleLog.objects.filter(vehicle=tracked).exists())
        card = self.client.get(reverse("vehicles:vehicle_list"))
        self.assertNotContains(card, f'id="end-mileage-{tracked.pk}"')
        self.assertNotContains(card, f'id="end-fuel-{tracked.pk}"')
        Vehicle.objects.filter(pk=tracked.pk).update(mileage=752, fuel=64)
        self.assertEqual(self.end()["Location"], reverse("vehicles:vehicle_list"))
        after = VehicleLog.objects.get(vehicle=tracked, stage=VehicleLog.AFTER)
        self.assertEqual((after.mileage, after.fuel), (752, 64))

    def test_a_car_without_a_tracker_takes_typed_readings_and_writes_the_driving_log(self):
        self.start(vehicle=self.vehicle.pk)
        card = self.client.get(reverse("vehicles:vehicle_list"))
        self.assertContains(card, f'id="end-mileage-{self.vehicle.pk}"')
        self.assertContains(card, f'id="end-fuel-{self.vehicle.pk}"')
        self.end(mileage="", fuel="70")
        self.assertIsNotNone(VehicleBooking.objects.drive_of(self.user))
        self.assertEqual(
            self.end(mileage="1050", fuel="70")["Location"], reverse("vehicles:vehicle_list")
        )
        self.assertIsNone(VehicleBooking.objects.drive_of(self.user))
        entry = VehicleLog.objects.get(vehicle=self.vehicle, stage=VehicleLog.AFTER)
        self.assertEqual((entry.mileage, entry.fuel), (1050, 70))
        self.vehicle.refresh_from_db()
        self.assertEqual((self.vehicle.mileage, self.vehicle.fuel), (1050, 70))

    def test_an_atv_is_asked_for_its_hours(self):
        Vehicle.objects.filter(pk=self.vehicle.pk).update(type=Vehicle.ATV)
        self.start(vehicle=self.vehicle.pk)
        self.assertContains(
            self.client.get(reverse("vehicles:vehicle_list")), f'id="end-mileage-{self.vehicle.pk}"'
        )
        self.end(mileage="", fuel="70")
        self.assertIsNotNone(VehicleBooking.objects.drive_of(self.user))
        self.end(mileage="1150", fuel="70")
        self.assertIsNone(VehicleBooking.objects.drive_of(self.user))
        self.assertEqual(
            VehicleLog.objects.get(vehicle=self.vehicle, stage=VehicleLog.AFTER).mileage, 1150
        )

    def test_a_drive_is_never_a_booking(self):
        transport = DriveType.objects.create(name="Transport")
        self.start(vehicle=self.vehicle.pk, purpose=transport.pk)
        drive = VehicleBooking.objects.drive_of(self.user)
        self.assertEqual(
            (drive.drive_type, drive.purpose, drive.vehicle), (transport, "Transport", self.vehicle)
        )
        self.end(mileage=1050, fuel=70)
        self.assertFalse(Booking.objects.exists())
        drive.refresh_from_db()
        self.assertIsNotNone(drive.closed_at)

    def test_sar_is_a_driving_type_and_no_booking_type(self):
        sar = DriveType.objects.sar_drive_type()
        self.assertNotIn(
            sar.name,
            BookingForm(user=self.user).fields["type"].queryset.values_list("name", flat=True),
        )
        self.assertNotIn(
            sar, self.client.get(reverse("vehicles:vehicle_list")).context["drive_types"]
        )
        self.assertEqual(
            self.client.post(
                reverse("vehicles:drive_start"), {"vehicle": self.vehicle.pk, "purpose": sar.pk}
            ).status_code,
            404,
        )
        self.assertIsNone(VehicleBooking.objects.drive_of(self.user))
        unavailable = BookingType.objects.get(name="Unavailable")
        self.assertEqual(
            self.client.post(
                reverse("vehicles:drive_start"),
                {"vehicle": self.vehicle.pk, "purpose": unavailable.pk},
            ).status_code,
            404,
        )
        self.assertIsNone(VehicleBooking.objects.drive_of(self.user))
        self.sar_mode()
        self.assertIn(sar, self.client.get(reverse("vehicles:vehicle_list")).context["drive_types"])

    def test_other_purpose_starts_and_ends_cleanly(self):
        Vehicle.objects.filter(pk=self.vehicle.pk).update(sender="350000000000009")
        started = self.start(
            vehicle=self.vehicle.pk, purpose="other", comment="Collect donated equipment"
        )
        self.assertEqual(started["Location"], reverse("vehicles:vehicle_list"))
        drive = VehicleBooking.objects.drive_of(self.user)
        self.assertEqual(drive.purpose, "Collect donated equipment")
        self.assertEqual(self.end()["Location"], reverse("vehicles:vehicle_list"))
        entry = VehicleLog.objects.get(booking=drive, stage=VehicleLog.AFTER)
        self.assertEqual(entry.purpose, "Collect donated equipment")
        self.assertIsNone(VehicleBooking.objects.drive_of(self.user))

    def unavailable(self, type_name="Unavailable", **fields):
        return Booking.objects.create(
            type=BookingType.objects.get(name=type_name),
            title="Workshop",
            booked_by=self.user,
            vehicle=self.vehicle,
            **{
                "starts_at": self.now - timedelta(hours=1),
                "ends_at": self.now + timedelta(days=2),
                **fields,
            },
        )

    def test_an_unavailable_booking_blocks_start_driving_for_its_whole_period(self):
        booking = self.unavailable("Maintenance")
        card = next(
            one
            for one in self.client.get(reverse("vehicles:vehicle_list")).context["vehicles"]
            if one == self.vehicle
        )
        self.assertEqual((card.can_start_drive, card.current.event), (False, booking))
        self.start(vehicle=self.vehicle.pk)
        self.assertIsNone(VehicleBooking.objects.drive_of(self.user))
        Booking.objects.filter(pk=booking.pk).update(ends_at=self.now - timedelta(minutes=1))
        self.unavailable("Maintenance", is_vehicle_inspection=True, blocks_capacity=False)
        self.start(vehicle=self.vehicle.pk)
        self.assertIsNotNone(VehicleBooking.objects.drive_of(self.user))

    def test_only_whoever_returns_vehicles_to_service_changes_an_unavailable_booking(self):
        booking = self.unavailable()
        self.assertFalse(booking.may_change(self.user) or booking.may_delete(self.user))
        assign_perm("vehicles.return_vehicle_to_service", self.user)
        user = UserProfile.objects.get(pk=self.user.pk)
        self.assertTrue(booking.may_change(user) and booking.may_delete(user))

    def test_picking_an_unavailable_type_says_what_it_means(self):
        warning = "This will make the vehicle unavailable for the entire booking period."
        unavailable = BookingType.objects.get(name="Unavailable")
        maintenance = BookingType.objects.get(name="Maintenance")
        page = self.client.get(reverse("vehicles:booking_create"))
        self.assertContains(page, warning)
        self.assertContains(page, 'id="unavailable-warning" hidden')
        self.assertContains(
            page,
            f'data-unavailable="[&quot;{maintenance.pk}&quot;, &quot;{unavailable.pk}&quot;]"',
        )
        self.assertNotContains(
            self.client.get(reverse("vehicles:booking_create"), {"type": unavailable.pk}),
            'id="unavailable-warning" hidden',
        )

    def test_invalid_purpose_does_not_open_a_drive_or_booking(self):
        for payload in (
            {},
            {"purpose": "other"},
            {"purpose": "other", "comment": " "},
            {"purpose": "other", "comment": "x" * 101},
        ):
            response = self.client.post(
                reverse("vehicles:drive_start"), {"vehicle": self.vehicle.pk, **payload}
            )
            self.assertEqual(response.status_code, 302)
            self.assertIsNone(VehicleBooking.objects.drive_of(self.user))
            self.assertFalse(Booking.objects.exists())

    def test_the_end_snapshots_fresh_gps_readings_without_reverting_vehicle(self):
        self.vehicle.sender = "350000000000008"
        self.vehicle.save(update_fields=["sender"])
        Vehicle.objects.filter(pk=self.vehicle.pk).update(mileage=1300, fuel=60)
        drive = VehicleBooking.objects.start(self.user, self.vehicle, purpose="Course")
        drive.end()
        entry = VehicleLog.objects.get(booking=drive)
        self.vehicle.refresh_from_db()
        self.assertEqual((entry.mileage, entry.fuel), (1300, 60))
        self.assertEqual((self.vehicle.mileage, self.vehicle.fuel), (1300, 60))

    def test_an_ordinary_private_car_needs_a_comment_and_no_readings(self):
        self.assertEqual(self.start(vehicle="").status_code, 302)
        self.assertIsNone(VehicleBooking.objects.drive_of(self.user))
        self.start(vehicle="", comment="Own Volvo")
        drive = VehicleBooking.objects.drive_of(self.user)
        self.assertIsNone(drive.vehicle)
        self.assertEqual((drive.purpose, drive.drive_type), ("", None))
        self.assertEqual(self.end()["Location"], reverse("vehicles:vehicle_list"))

    def test_two_drivers_take_their_own_cars_at_the_same_time(self):
        other = self.driver("second@example.test")
        self.start(vehicle="", comment="Own Volvo")
        self.client.force_login(other)
        self.start(vehicle="", comment="Own Saab")
        self.assertEqual(VehicleBooking.objects.filter(vehicle__isnull=True).count(), 2)

    def test_a_trip_the_log_opened_can_be_ended_from_the_card(self):
        VehicleBooking.objects.create(
            vehicle=self.vehicle, current_driver=self.user, purpose="Course"
        )
        cards = {
            row.pk: row
            for row in self.client.get(reverse("vehicles:vehicle_list")).context["vehicles"]
        }
        self.assertTrue(cards[self.vehicle.pk].drive_mine)
        self.assertEqual(
            self.end(mileage=1050, fuel=70)["Location"], reverse("vehicles:vehicle_list")
        )
        self.assertIsNone(VehicleBooking.objects.drive_of(self.user))

    def test_a_driver_who_is_out_does_not_take_a_second_trip_over(self):
        other = self.driver("second@example.test")
        assign_perm("vehicles.change_vehicle_booking", self.user)
        second = Vehicle.objects.create(name="Rescue 2")
        sar = DriveType.objects.sar_drive_type()
        self.start(vehicle=self.vehicle.pk, purpose=sar.pk)
        self.client.force_login(other)
        self.start(vehicle=second.pk, purpose=sar.pk)

        theirs = VehicleBooking.objects.get(vehicle=second, closed_at__isnull=True)
        self.client.force_login(self.user)
        self.client.post(reverse("vehicles:booking_switch_driver", args=[theirs.pk]))
        theirs.refresh_from_db()
        self.assertEqual(theirs.current_driver, other)

    def test_current_maintenance_blocks_driver_takeover(self):
        other = self.driver("second@example.test")
        assign_perm("vehicles.change_vehicle_booking", self.user)
        drive = VehicleBooking.objects.start(other, self.vehicle, purpose="Course")
        self.unavailable("Maintenance")
        response = self.client.post(reverse("vehicles:booking_switch_driver", args=[drive.pk]))
        self.assertEqual(response.status_code, 302)
        drive.refresh_from_db()
        self.assertEqual(drive.current_driver, other)

    def test_a_private_drive_cannot_be_taken_over(self):
        other = self.driver("second@example.test")
        assign_perm("vehicles.change_vehicle_booking", self.user)
        drive = VehicleBooking.objects.start(other, None, comment="Own car")
        response = self.client.post(reverse("vehicles:booking_switch_driver", args=[drive.pk]))
        self.assertEqual(response.status_code, 404)
        drive.refresh_from_db()
        self.assertEqual(drive.current_driver, other)

    def test_sar_is_selectable_only_in_sar_mode(self):
        sar = DriveType.objects.sar_drive_type()
        kurs = DriveType.objects.get(name="Course")
        for sar_mode, expected in ((True, True), (False, False), (None, False)):
            selectable = list(DriveType.objects.selectable(sar_mode))
            self.assertEqual((sar in selectable, kurs in selectable), (expected, True))
