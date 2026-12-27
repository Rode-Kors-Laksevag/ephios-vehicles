from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from ephios.core.models import Consequence
from ephios_vehicles.models import Booking, BookingType, DriveType, Vehicle, VehicleBooking
from tests.conftest import CapabilityTestCase


class VehicleCapabilityTests(CapabilityTestCase):
    def test_seeing_vehicles_needs_view_vehicle(self):
        self.assertRefused(self.client.get(reverse("vehicles:vehicle_list")))
        self.grant("vehicles.view_vehicle")
        self.assertAllowed(self.client.get(reverse("vehicles:vehicle_list")))

    def test_adding_a_vehicle_needs_add_vehicle(self):
        self.grant("vehicles.view_vehicle", "vehicles.change_vehicle", "vehicles.delete_vehicle")
        payload = {"name": "Testbil 99", "type": Vehicle.CAR, "model": "", "registration": ""}
        self.assertRefused(self.client.post(reverse("vehicles:vehicle_create"), payload))
        self.assertFalse(Vehicle.objects.filter(name="Testbil 99").exists())
        self.grant("vehicles.add_vehicle")
        self.assertAllowed(self.client.post(reverse("vehicles:vehicle_create"), payload))
        self.assertTrue(Vehicle.objects.filter(name="Testbil 99").exists())

    def test_changing_a_vehicle_needs_change_vehicle_and_covers_every_field(self):
        self.grant("vehicles.view_vehicle", "vehicles.add_booking", "vehicles.view_booking")
        url = reverse("vehicles:vehicle_edit", args=[self.vehicle.pk])
        payload = {
            "name": "Renamed",
            "type": Vehicle.CAR,
            "model": "Kodiaq",
            "registration": "AB12345",
            "fuel_limit": "20",
        }
        self.assertRefused(self.client.post(url, payload))
        self.grant("vehicles.change_vehicle")
        response = self.client.get(url)
        self.assertAllowed(response)
        for field in ("name", "type", "model", "registration", "fuel_limit", "photo"):
            self.assertIn(field, response.context["form"].fields)
        self.assertAllowed(self.client.post(url, payload))
        self.vehicle.refresh_from_db()
        self.assertEqual(self.vehicle.name, "Renamed")

    def test_deleting_a_vehicle_needs_delete_vehicle(self):
        spare = Vehicle.objects.create(name="Spare")
        self.grant("vehicles.view_vehicle", "vehicles.change_vehicle", "vehicles.add_vehicle")
        url = reverse("vehicles:vehicle_delete", args=[spare.pk])
        self.assertRefused(self.client.post(url))
        self.assertTrue(Vehicle.objects.filter(pk=spare.pk).exists())
        self.grant("vehicles.delete_vehicle")
        self.assertAllowed(self.client.post(url))
        self.assertFalse(Vehicle.objects.filter(pk=spare.pk).exists())

    def test_registering_driving_is_not_part_of_changing_a_vehicle(self):
        Vehicle.objects.filter(pk=self.vehicle.pk).update(sender="350000000000001")
        self.grant("vehicles.view_vehicle", "vehicles.change_vehicle")
        url = reverse("vehicles:drive_start")
        payload = {"vehicle": self.vehicle.pk, "purpose": DriveType.objects.get(name="Course").pk}
        self.assertRefused(self.client.post(url, payload))
        self.assertFalse(VehicleBooking.objects.exists())
        self.grant("vehicles.add_vehicle_log")
        self.assertAllowed(self.client.post(url, payload))
        self.assertTrue(VehicleBooking.objects.filter(vehicle=self.vehicle).exists())

    def test_position_permission_is_distinct_from_viewing_vehicles(self):
        self.grant("vehicles.view_vehicle", "vehicles.change_vehicle", "vehicles.add_vehicle_log")
        self.assertFalse(self.user.has_perm("vehicles.view_position_vehicle"))
        self.grant("vehicles.view_position_vehicle")
        self.user = type(self.user).objects.get(pk=self.user.pk)
        self.assertTrue(self.user.has_perm("vehicles.view_position_vehicle"))

    def test_reading_the_whole_log_is_its_own_permission(self):
        self.grant("vehicles.view_vehicle", "vehicles.add_vehicle_log")
        log = reverse("vehicles:vehiclelog_list", args=[self.vehicle.pk])
        self.assertRefused(self.client.get(log))
        self.grant("vehicles.view_vehicle_log")
        self.assertAllowed(self.client.get(log))

    def test_switching_the_driver_is_its_own_permission(self):
        booking = VehicleBooking.objects.create(
            vehicle=self.vehicle, current_driver=self.other, purpose="Mission"
        )
        self.grant("vehicles.view_vehicle", "vehicles.change_vehicle", "vehicles.add_vehicle_log")
        url = reverse("vehicles:booking_switch_driver", args=[booking.pk])
        self.assertHidden(self.client.post(url, {"current_driver": self.user.pk}))
        self.grant("vehicles.change_vehicle_booking")
        self.assertAllowed(self.client.post(url, {"current_driver": self.user.pk}))
        booking.refresh_from_db()
        self.assertEqual(booking.current_driver, self.user)


class BookingCapabilityTests(CapabilityTestCase):
    def booking_payload(self, **overrides):
        start = timezone.localtime(self.now + timedelta(days=2))
        payload = {
            "vehicle": self.vehicle.pk,
            "type": BookingType.objects.get(name="Booking").pk,
            "title": "Exercise",
            "repeats": "",
            "description": "",
            "start_date": start.date().isoformat(),
            "start_time": "08:00",
            "end_date": start.date().isoformat(),
            "end_time": "10:00",
        }
        payload.update(overrides)
        return payload

    def test_booking_needs_add_booking_even_with_full_vehicle_rights(self):
        self.grant(
            "vehicles.view_vehicle",
            "vehicles.change_vehicle",
            "vehicles.add_vehicle",
            "vehicles.delete_vehicle",
            "vehicles.view_booking",
        )
        self.assertAllowed(
            self.client.post(reverse("vehicles:booking_create"), self.booking_payload())
        )
        self.assertFalse(Booking.objects.filter(title="Exercise").exists())
        self.assertTrue(Consequence.objects.filter(slug="vehicles.book_vehicle").exists())
        self.grant("vehicles.add_booking")
        self.assertAllowed(
            self.client.post(reverse("vehicles:booking_create"), self.booking_payload())
        )
        self.assertTrue(Booking.objects.filter(title="Exercise").exists())

    def test_the_booking_service_refuses_a_direct_call(self):
        self.grant("vehicles.view_vehicle", "vehicles.view_booking")
        booking = Booking(
            starts_at=self.now + timedelta(days=3),
            ends_at=self.now + timedelta(days=3, hours=1),
            title="Direct",
        )
        with self.assertRaises(PermissionDenied):
            booking.book(self.user, vehicle=self.vehicle)
        theirs = self.booking_of(self.other)
        with self.assertRaises(PermissionDenied):
            theirs.cancel(self.user)
        self.assertTrue(Booking.objects.filter(pk=theirs.pk).exists())

    def test_own_bookings_are_managed_through_add_booking(self):
        self.grant("vehicles.view_vehicle", "vehicles.view_booking", "vehicles.add_booking")
        mine = self.booking_of(self.user)
        self.assertAllowed(self.client.post(reverse("vehicles:booking_delete", args=[mine.pk])))
        self.assertFalse(Booking.objects.filter(pk=mine.pk).exists())

    def test_losing_add_booking_also_loses_control_of_own_bookings(self):
        self.grant("vehicles.view_vehicle", "vehicles.view_booking", "vehicles.add_booking")
        mine = self.booking_of(self.user)
        self.revoke("vehicles.add_booking")
        self.assertRefused(self.client.post(reverse("vehicles:booking_delete", args=[mine.pk])))
        self.assertTrue(Booking.objects.filter(pk=mine.pk).exists())

    def test_other_peoples_bookings_need_change_and_delete(self):
        self.grant("vehicles.view_vehicle", "vehicles.view_booking", "vehicles.add_booking")
        theirs = self.booking_of(self.other)
        self.assertRefused(
            self.client.post(
                reverse("vehicles:booking_edit", args=[theirs.pk]),
                self.booking_payload(title="Taken over"),
            )
        )
        self.assertRefused(self.client.post(reverse("vehicles:booking_delete", args=[theirs.pk])))
        self.grant("vehicles.change_booking")
        self.assertAllowed(
            self.client.post(
                reverse("vehicles:booking_edit", args=[theirs.pk]),
                self.booking_payload(title="Taken over"),
            )
        )
        theirs.refresh_from_db()
        self.assertEqual(theirs.title, "Taken over")
        self.assertRefused(self.client.post(reverse("vehicles:booking_delete", args=[theirs.pk])))
        self.grant("vehicles.delete_booking")
        self.assertAllowed(self.client.post(reverse("vehicles:booking_delete", args=[theirs.pk])))
        self.assertFalse(Booking.objects.filter(pk=theirs.pk).exists())

    def test_seeing_bookings_is_separate_from_seeing_vehicles(self):
        booking = self.booking_of(self.other)
        self.grant("vehicles.view_vehicle")
        response = self.client.get(reverse("vehicles:vehicle_list"))
        self.assertAllowed(response)
        self.assertTrue(
            all(vehicle.next_booking is None for vehicle in response.context["vehicles"])
        )
        self.grant("vehicles.view_booking")
        response = self.client.get(reverse("vehicles:vehicle_list"))
        self.assertEqual(
            [
                vehicle.next_booking.event.pk
                for vehicle in response.context["vehicles"]
                if vehicle.next_booking
            ],
            [booking.pk],
        )


class ButtonVisibilityTests(CapabilityTestCase):
    """What a page draws follows the same rule that guards what it accepts."""

    def body(self, url):
        response = self.client.get(url)
        self.assertAllowed(response)
        return response.content.decode()

    def test_the_vehicle_page_draws_only_what_is_granted(self):
        self.grant("vehicles.view_vehicle")
        page = self.body(reverse("vehicles:vehicle_list"))
        detail_url = reverse("vehicles:vehicle_detail", args=[self.vehicle.pk])
        for hidden in (
            reverse("vehicles:vehicle_create"),
            reverse("vehicles:drive_start"),
            detail_url,
        ):
            self.assertNotIn(hidden, page)
        self.assertRefused(self.client.get(detail_url))
        self.assertIn(reverse("vehicles:booking_create"), page)
        self.grant(
            "vehicles.add_vehicle",
            "vehicles.change_vehicle",
            "vehicles.add_vehicle_log",
            "vehicles.view_booking",
            "vehicles.add_booking",
        )
        page = self.body(reverse("vehicles:vehicle_list"))
        self.assertNotIn(reverse("vehicles:vehicle_create"), page)
        for shown in (
            reverse("vehicles:drive_start"),
            detail_url,
            reverse("vehicles:booking_create"),
        ):
            self.assertIn(shown, page)
        self.assertIn(
            reverse("vehicles:vehicle_create"),
            self.body(reverse("core:settings_personal_data")),
        )
        self.user.is_staff = True
        self.user.save()
        self.assertIn(
            reverse("vehicles:vehicle_create"),
            self.body(reverse("vehicles:settings")),
        )
        self.assertIn(
            reverse("vehicles:vehicle_edit", args=[self.vehicle.pk]), self.body(detail_url)
        )

    def test_the_sar_shortcut_needs_to_use_vehicles(self):
        sar = DriveType.objects.sar_drive_type()
        self.grant("vehicles.view_vehicle", "vehicles.change_vehicle")
        self.enter_sar_mode()
        self.assertNotIn(
            f'<option value="{sar.pk}" selected>', self.body(reverse("vehicles:vehicle_list"))
        )
        self.grant("vehicles.add_vehicle_log")
        self.assertIn(
            f'<option value="{sar.pk}" selected>', self.body(reverse("vehicles:vehicle_list"))
        )

    def test_the_navigation_follows_the_permissions(self):
        events = reverse("core:event_list")
        page = self.body(events)
        self.assertNotIn(reverse("vehicles:vehicle_list"), page)
        self.grant("vehicles.view_vehicle")
        self.assertIn(reverse("vehicles:vehicle_list"), self.body(events))
