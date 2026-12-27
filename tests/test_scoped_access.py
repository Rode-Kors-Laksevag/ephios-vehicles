from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.http import Http404
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from dynamic_preferences.registries import global_preferences_registry
from guardian.shortcuts import assign_perm

from ephios.core.models import Notification, UserProfile
from ephios_vehicles.models import (
    BoatLogEntry,
    Booking,
    BookingType,
    DriveType,
    Vehicle,
    VehicleBooking,
    VehicleLog,
)
from ephios_vehicles.notifications import VehicleInspectionNotification
from ephios_vehicles.views.drive import BookingSwitchDriverView
from tests.conftest import enable_vehicles_plugin, seed_default_types


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class ScopedAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        enable_vehicles_plugin()
        seed_default_types()
        cls.user = UserProfile.objects.create(
            email="scoped-driver@example.test", display_name="Scoped driver"
        )
        cls.car = Vehicle.objects.create(name="Scoped car", registration="SC12345")
        cls.other = Vehicle.objects.create(name="Other car", registration="OT12345")

    def test_driver_switch_does_not_reopen_a_trip_closed_while_the_form_was_open(self):
        assign_perm("vehicles.change_vehicle_booking", self.user)
        booking = VehicleBooking.objects.create(
            vehicle=self.car, current_driver=self.user, purpose="Mission"
        )
        request = RequestFactory().post("/")
        request.user = self.user
        view = BookingSwitchDriverView()
        view.setup(request, pk=booking.pk)
        VehicleBooking.objects.filter(pk=booking.pk).update(closed_at=timezone.now())
        with self.assertRaises(Http404):
            view.post(request)
        booking.refresh_from_db()
        self.assertIsNotNone(booking.closed_at)

    def test_sar_is_only_offered_and_accepted_through_the_sar_mission_button(self):
        sar = DriveType.objects.sar_drive_type()
        assign_perm("vehicles.view_vehicle", self.user)
        assign_perm("vehicles.add_vehicle_log", self.user)
        self.client.force_login(self.user)
        start = reverse("vehicles:drive_start")
        self.assertNotIn(
            sar, self.client.get(reverse("vehicles:vehicle_list")).context["drive_types"]
        )
        self.assertEqual(
            self.client.post(start, {"vehicle": self.car.pk, "purpose": sar.pk}).status_code, 404
        )
        self.assertFalse(VehicleBooking.objects.exists())
        self.client.get(reverse("vehicles:vehicle_list"), {"sar": "1"})
        self.assertIn(sar, self.client.get(reverse("vehicles:vehicle_list")).context["drive_types"])
        self.assertEqual(
            self.client.post(start, {"vehicle": self.car.pk, "purpose": sar.pk}).status_code, 302
        )
        self.assertEqual(VehicleBooking.objects.get().drive_type, sar)

    def test_a_reason_typed_under_other_is_plain_text_even_when_it_says_sar(self):
        assign_perm("vehicles.view_vehicle", self.user)
        assign_perm("vehicles.add_vehicle_log", self.user)
        self.client.force_login(self.user)
        started = self.client.post(
            reverse("vehicles:drive_start"),
            {"vehicle": self.car.pk, "purpose": "other", "comment": "SAR MISSION"},
        )
        self.assertRedirects(
            started, reverse("vehicles:vehicle_list"), fetch_redirect_response=False
        )
        drive = VehicleBooking.objects.get()
        self.assertEqual((drive.purpose, drive.drive_type), ("SAR MISSION", None))

    def test_sar_is_listed_editable_and_not_chosen_for_ordinary_driving(self):
        names = set(DriveType.objects.values_list("name", flat=True))
        self.assertIn("SAR MISSION", names)
        self.user.is_staff = True
        self.user.save()
        self.client.force_login(self.user)
        list_page = self.client.get(reverse("vehicles:drivetype_list"))
        listed = [drive_type.name for drive_type in list_page.context["object_list"]]
        self.assertIn("SAR MISSION", listed)
        self.assertNotContains(list_page, "<form")
        sar = DriveType.objects.sar_drive_type()
        for name in ("drivetype_edit", "drivetype_delete"):
            self.assertContains(
                list_page,
                f'href="{reverse(f"vehicles:{name}", args=[sar.pk])}"',
            )
            self.assertEqual(
                self.client.get(reverse(f"vehicles:{name}", args=[sar.pk])).status_code, 200
            )
        assign_perm("vehicles.view_vehicle", self.user)
        assign_perm("vehicles.add_vehicle_log", self.user)
        offered = self.client.get(reverse("vehicles:vehicle_list")).context["drive_types"]
        self.assertNotIn(sar, offered)
        self.assertIn(DriveType.objects.get(name="Course"), offered)
        self.client.post(
            reverse("vehicles:drive_start"),
            {"vehicle": self.car.pk, "purpose": "other", "comment": "sar"},
        )
        self.assertIsNone(VehicleBooking.objects.get().drive_type)

    def test_an_aksjon_tells_every_card_which_vehicle_is_out(self):
        sar = DriveType.objects.sar_drive_type()
        assign_perm("vehicles.view_vehicle", self.user)
        assign_perm("vehicles.add_vehicle_log", self.user)
        self.client.force_login(self.user)
        self.client.get(reverse("vehicles:vehicle_list"), {"sar": "1"})
        started = self.client.post(
            reverse("vehicles:drive_start"), {"vehicle": self.car.pk, "purpose": sar.pk}
        )
        self.assertEqual(started.status_code, 302)
        trip = VehicleBooking.objects.get(vehicle=self.car, closed_at__isnull=True)
        self.assertEqual(trip.current_driver, self.user)

        watcher = UserProfile.objects.create(email="aksjon-watcher@example.test")
        assign_perm("vehicles.view_vehicle", watcher)
        self.client.force_login(watcher)
        cards = {
            vehicle.pk: vehicle
            for vehicle in self.client.get(reverse("vehicles:vehicle_list")).context["vehicles"]
        }
        self.assertEqual(cards[self.car.pk].open_mission, trip)

        self.client.force_login(self.user)
        self.client.post(reverse("vehicles:drive_end"), {"mileage": "120", "fuel": "70"})
        self.assertFalse(
            VehicleBooking.objects.filter(vehicle=self.car, closed_at__isnull=True).exists()
        )

    def test_visible_booking_does_not_require_edit_permission(self):
        assign_perm("vehicles.view_vehicle", self.user)
        assign_perm("vehicles.view_booking", self.user)
        now = timezone.now()
        booking = Booking.objects.create(
            title="In progress",
            starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(hours=1),
            vehicle=self.car,
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse("vehicles:vehicle_list"))
        self.assertContains(response, booking.title)
        self.assertNotContains(response, reverse("vehicles:booking_edit", args=[booking.pk]))

    def test_hidden_current_maintenance_exposes_only_that_the_vehicle_is_unavailable(self):
        assign_perm("vehicles.view_vehicle", self.user)
        now = timezone.now()
        booking = Booking.objects.create(
            type=BookingType.objects.get(name="Maintenance"),
            title="Private workshop details",
            description="Secret repair notes",
            starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(hours=1),
            vehicle=self.car,
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse("vehicles:vehicle_list"))
        card = next(vehicle for vehicle in response.context["vehicles"] if vehicle == self.car)
        self.assertFalse(card.can_start_drive)
        self.assertIsNone(card.current)
        self.assertNotContains(response, booking.title)
        self.assertNotContains(response, booking.description)
        self.assertNotContains(response, booking.get_absolute_url())
        self.assertNotContains(response, f'name="vehicle" value="{self.car.pk}"')

    def test_scoped_inspection_notice_opens_booking_and_survives_deleted_vehicle(self):
        self.addCleanup(cache.clear)
        global_preferences_registry.manager()["custom_services__inspection_api_key"] = "test-key"
        assign_perm("vehicles.change_booking", self.user)
        assign_perm("vehicles.view_booking", self.user)
        with patch(
            "ephios_vehicles.models.Vehicle.fetch_inspection_deadline",
            return_value=timezone.localdate(),
        ):
            self.car.update_inspection()
        notice = Notification.objects.get(slug=VehicleInspectionNotification.slug)
        self.assertEqual(notice.user, self.user)
        self.assertFalse(notice.is_obsolete)
        self.client.force_login(self.user)
        [(_, url)] = VehicleInspectionNotification.get_actions(notice)
        self.assertEqual(self.client.get(url).status_code, 200)
        inspection = Booking.inspection_for(self.car.pk)
        self.assertTrue(url.endswith(reverse("vehicles:booking_detail", args=[inspection.pk])))
        url = reverse("vehicles:booking_edit", args=[inspection.pk])
        start, end = (
            timezone.localtime(inspection.starts_at),
            timezone.localtime(inspection.ends_at),
        )
        maintenance = BookingType.objects.get(name="Maintenance")
        normal = BookingType.objects.get(name="Booking")
        data = {
            "vehicle": self.car.pk,
            "type": maintenance.pk,
            "title": "Inspection appointment",
            "start_date": start.date().isoformat(),
            "start_time": start.time().isoformat(),
            "end_date": end.date().isoformat(),
            "end_time": end.time().isoformat(),
        }
        response = self.client.post(url, {**data, "type": normal.pk})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)
        inspection.refresh_from_db()
        self.assertEqual(inspection.title, "Inspection appointment")
        self.assertIsNone(inspection.booked_by)
        inspection.delete()
        self.car.delete()
        self.assertTrue(notice.is_obsolete)
        self.assertEqual(VehicleInspectionNotification.get_actions(notice), [])

    def test_bad_calendar_and_sar_vehicle_values_are_client_errors(self):
        assign_perm("vehicles.view_vehicle", self.user)
        self.client.force_login(self.user)
        for value in ("0001-01-01", "9999-12-31"):
            self.assertEqual(
                self.client.get(
                    reverse("vehicles:vehicle_list"), {"mode": "calendar", "date": value}
                ).status_code,
                404,
            )
        self.assertEqual(
            self.client.post(reverse("vehicles:drive_start"), {"vehicle": "invalid"}).status_code,
            404,
        )

    def test_vehicle_with_trip_history_cannot_be_deleted(self):
        assign_perm("vehicles.delete_vehicle", self.user)
        VehicleBooking.objects.create(
            vehicle=self.car, current_driver=self.user, purpose="Recorded trip"
        )
        self.client.force_login(self.user)
        response = self.client.post(reverse("vehicles:vehicle_delete", args=[self.car.pk]))
        self.assertContains(response, "recorded history")
        self.assertTrue(Vehicle.objects.filter(pk=self.car.pk).exists())

    def test_vehicle_with_only_log_lines_outside_a_drive_cannot_be_deleted(self):
        assign_perm("vehicles.delete_vehicle", self.user)
        BoatLogEntry.objects.create(vehicle=self.car, kind=VehicleLog.Kind.LOG, text="Maintenance")
        self.client.force_login(self.user)
        response = self.client.post(reverse("vehicles:vehicle_delete", args=[self.car.pk]))
        self.assertContains(response, "recorded history")
        self.assertTrue(Vehicle.objects.filter(pk=self.car.pk).exists())

    def test_booking_changed_during_cancellation_keeps_a_reviewable_error(self):
        assign_perm("vehicles.view_booking", self.user)
        assign_perm("vehicles.delete_booking", self.user)
        now = timezone.now()
        booking = Booking.objects.create(
            starts_at=now, ends_at=now + timedelta(hours=1), vehicle=self.car
        )
        self.client.force_login(self.user)
        with patch(
            "ephios_vehicles.models.Booking.cancel",
            side_effect=ValidationError("This booking changed. Reload and try again."),
        ):
            response = self.client.post(reverse("vehicles:booking_delete", args=[booking.pk]))
        self.assertContains(
            response,
            '<div class="alert alert-block alert-danger">'
            '<ul class="m-0"><li>This booking changed. Reload and try again.</li></ul></div>',
            html=True,
        )
        self.assertTrue(Booking.objects.filter(pk=booking.pk).exists())
