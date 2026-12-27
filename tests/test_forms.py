from datetime import timedelta

from django.contrib.contenttypes.models import ContentType
from django.core import signing
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from guardian.shortcuts import assign_perm

from ephios.core.models import UserProfile
from ephios.modellogging.models import LogEntry
from ephios_vehicles.forms import VehicleForm
from ephios_vehicles.models import Booking, BookingType, Vehicle, VehicleBooking, VehicleLog
from ephios_vehicles.views.vehiclelog import TRIP_SALT
from tests.conftest import enable_vehicles_plugin, seed_default_types


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class VehicleFormTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        enable_vehicles_plugin()
        seed_default_types()
        cls.user = UserProfile.objects.create(email="vehicle-editor@example.test")
        cls.car = Vehicle.objects.create(
            name="Tracked car",
            sender="123456789012345",
            mileage=1000,
            fuel=80,
            fuel_limit=20,
        )
        cls.other = Vehicle.objects.create(name="Another car")
        assign_perm("vehicles.change_vehicle", cls.user)

    def test_vehicle_selector_lists_only_editable_vehicles(self):
        self.client.force_login(self.user)
        page = self.client.get(reverse("vehicles:vehicle_edit", args=[self.car.pk]))
        self.assertContains(page, 'id="details-vehicle"')
        self.assertContains(
            page, f'value="{reverse("vehicles:vehicle_edit", args=[self.car.pk])}" selected'
        )
        self.assertContains(
            page, f'value="{reverse("vehicles:vehicle_edit", args=[self.other.pk])}"'
        )
        self.assertQuerySetEqual(page.context["vehicles"], Vehicle.objects.all(), ordered=False)

    def test_vehicle_page_is_a_short_card_with_the_bookings_below(self):
        self.client.force_login(self.user)
        page = self.client.get(reverse("vehicles:vehicle_detail", args=[self.car.pk]))
        self.assertNotIn("form", page.context)
        self.assertContains(page, reverse("vehicles:vehicle_edit", args=[self.car.pk]))
        self.assertContains(page, "Upcoming bookings")
        self.assertContains(page, "Maintenance history")
        self.client.force_login(UserProfile.objects.create(email="no-change@example.test"))
        self.assertEqual(
            self.client.get(reverse("vehicles:vehicle_detail", args=[self.car.pk])).status_code,
            403,
        )

    def test_tracked_readings_are_visible_disabled_and_ignore_posted_values(self):
        self.client.force_login(self.user)
        url = reverse("vehicles:vehicle_edit", args=[self.car.pk])
        form = self.client.get(url).context["form"]
        for name, value in (("mileage", 1000), ("fuel", 80)):
            with self.subTest(field=name):
                self.assertEqual(form[name].value(), value)
                self.assertIn("disabled", str(form[name]))
        self.assertFalse(form.fields["fuel_limit"].disabled)
        response = self.client.post(
            url,
            {
                "name": self.car.name,
                "type": Vehicle.CAR,
                "sender": self.car.sender,
                "mileage": "9999",
                "fuel": "1",
                "fuel_limit": "30",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.car.refresh_from_db()
        self.assertEqual((self.car.mileage, self.car.fuel, self.car.fuel_limit), (1000, 80, 30))

    def test_saving_details_preserves_tracker_updates_after_form_validation(self):
        form = VehicleForm(
            instance=self.car,
            data={
                "name": "Renamed car",
                "type": Vehicle.CAR,
                "sender": self.car.sender,
                "fuel_limit": 30,
            },
        )
        self.assertTrue(form.is_valid(), form.errors)
        Vehicle.objects.filter(pk=self.car.pk).update(mileage=1020, fuel=75)
        vehicle = form.save()
        self.assertEqual((vehicle.mileage, vehicle.fuel), (1020, 75))
        vehicle.refresh_from_db()
        self.assertEqual((vehicle.mileage, vehicle.fuel), (1020, 75))
        self.assertEqual((vehicle.name, vehicle.fuel_limit), ("Renamed car", 30))

    def test_manual_readings_follow_whether_a_tracker_imei_is_set(self):
        for vehicle_type, sender, typed in (
            (Vehicle.CAR, "", True),
            (Vehicle.CAR, "123456789012346", False),
            (Vehicle.ATV, "", True),
            (Vehicle.BOAT, "257790191", True),
        ):
            with self.subTest(vehicle_type=vehicle_type, sender=sender):
                vehicle = Vehicle.objects.create(
                    name=f"Manual {vehicle_type} {sender or 'none'}",
                    type=vehicle_type,
                    sender=sender,
                    mileage=40,
                    fuel=50,
                )
                form = VehicleForm(
                    instance=vehicle,
                    data={
                        "name": vehicle.name,
                        "type": vehicle.type,
                        "sender": sender,
                        "mileage": 100,
                        "fuel": 70,
                        "fuel_limit": 20,
                    },
                )
                for name in ("mileage", "fuel"):
                    self.assertEqual(form.fields[name].disabled, not typed)
                self.assertFalse(form.fields["fuel_limit"].disabled)
                self.assertTrue(form.is_valid(), form.errors)
                form.save()
                vehicle.refresh_from_db()
                self.assertEqual(
                    (vehicle.mileage, vehicle.fuel, vehicle.fuel_limit),
                    (100, 70, 20) if typed else (40, 50, 20),
                )

    def test_vehicle_form_toggles_tracking_by_imei(self):
        vehicle = Vehicle.objects.create(name="Toggle car", type=Vehicle.CAR, sender="", mileage=50)
        self.assertTrue(vehicle.manual_readings)
        self.assertFalse(vehicle.sends_telemetry)

        form = VehicleForm(
            instance=vehicle,
            data={
                "name": vehicle.name,
                "type": Vehicle.CAR,
                "sender": " 350000000000099 ",
                "mileage": 50,
            },
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.sender, "350000000000099")
        self.assertTrue(vehicle.sends_telemetry)
        self.assertFalse(vehicle.manual_readings)

        form = VehicleForm(
            instance=vehicle,
            data={"name": vehicle.name, "type": Vehicle.CAR, "sender": ""},
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.sender, "")
        self.assertFalse(vehicle.sends_telemetry)
        self.assertTrue(vehicle.manual_readings)

        for bad in ("12345", "12345678901234a"):
            with self.subTest(bad=bad):
                bad_form = VehicleForm(
                    instance=vehicle,
                    data={"name": vehicle.name, "type": Vehicle.CAR, "sender": bad},
                )
                self.assertFalse(bad_form.is_valid())
                self.assertIn("sender", bad_form.errors)

    def test_a_log_snapshot_cannot_overwrite_newer_tracker_readings(self):
        Vehicle.objects.filter(pk=self.car.pk).update(mileage=1020, fuel=75)
        entry = VehicleLog.objects.create(
            vehicle=self.car,
            driver=self.user,
            stage=VehicleLog.BEFORE,
            purpose="Training",
            mileage=self.car.mileage,
            fuel=self.car.fuel,
        )
        self.car.refresh_from_db()
        self.assertEqual((self.car.mileage, self.car.fuel), (1020, 75))
        entry.refresh_from_db()
        self.assertEqual((entry.mileage, entry.fuel), (1000, 80))

    def test_vehicle_and_booking_forms_place_save_on_the_right_like_stock(self):
        for perm in (
            "vehicles.view_vehicle",
            "vehicles.delete_vehicle",
            "vehicles.view_booking",
            "vehicles.add_booking",
            "vehicles.change_booking",
            "vehicles.delete_booking",
        ):
            assign_perm(perm, self.user)
        booking = Booking.objects.create(
            title="Shift drive",
            booked_by=self.user,
            vehicle=self.car,
            starts_at=timezone.now() + timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=1, hours=2),
        )
        self.client.force_login(self.user)
        for url in (
            reverse("vehicles:vehicle_edit", args=[self.car.pk]),
            reverse("vehicles:booking_edit", args=[booking.pk]),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertRegex(
                    response.content.decode(),
                    r'(?s)<a [^>]*>Back</a>\s*<a [^>]*btn-danger[^>]*>.*?Delete</a>\s*<input type="submit" class="btn btn-primary float-end"',
                )


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class TripFormTests(TestCase):
    def setUp(self):
        enable_vehicles_plugin()
        seed_default_types()
        self.car = Vehicle.objects.create(name="Vehicle 52", type=Vehicle.CAR, mileage=16095)
        self.url = reverse("vehicles:trip", args=[signing.Signer(salt=TRIP_SALT).sign(self.car.pk)])

    def test_before_puts_the_vehicle_in_use_and_after_ends_the_drive(self):
        self.assertContains(self.client.get(self.url), "Før/etter kjøring")
        response = self.client.post(self.url, {"driver_name": "Kari", "stage": "before"})
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        drive = VehicleBooking.objects.get(vehicle=self.car, closed_at__isnull=True)
        response = self.client.post(self.url, {"driver_name": "Ola", "stage": "before"})
        self.assertContains(response, "Unable to complete this action.")
        self.client.post(self.url, {"driver_name": "Kari", "stage": "after", "purpose": "Exercise"})
        drive.refresh_from_db()
        self.assertIsNotNone(drive.closed_at)
        self.assertEqual(
            list(
                VehicleLog.objects.filter(booking=drive).values_list(
                    "stage", "driver_name", "mileage"
                )
            ),
            [("after", "Kari", 16095), ("before", "Kari", 16095)],
        )

    def test_a_car_with_a_tracker_logs_a_qr_drive_like_one_started_in_the_portal(self):
        Vehicle.objects.filter(pk=self.car.pk).update(sender="000000000000000", fuel=80)
        self.client.post(self.url, {"driver_name": "Kari", "stage": "before"})
        drive = VehicleBooking.objects.get(vehicle=self.car)
        self.assertFalse(VehicleLog.objects.filter(vehicle=self.car).exists())
        self.client.post(self.url, {"driver_name": "Kari", "stage": "after"})
        self.assertFalse(VehicleLog.objects.filter(vehicle=self.car).exists())
        self.client.post(self.url, {"driver_name": "Kari", "stage": "after", "purpose": "Exercise"})
        drive.refresh_from_db()
        self.assertEqual(drive.purpose, "Exercise")
        self.assertEqual(
            list(
                VehicleLog.objects.filter(vehicle=self.car).values_list(
                    "booking", "stage", "driver_name", "mileage", "fuel"
                )
            ),
            [(drive.pk, "after", "Kari", 16095, 80)],
        )
        ended, started = LogEntry.objects.filter(
            content_type=ContentType.objects.get_for_model(VehicleBooking)
        )
        start = {
            line["label"]: line["value"]
            for record in started.records
            for line in record.value_statements()
            if line["value"] not in (None, "")
        }
        self.assertTrue(start.pop("Started"))
        self.assertEqual(start, {"Current driver": "Kari"})
        lines = [
            (line["label"], line.get("old_value"), line["value"])
            for record in ended.records
            for line in record.change_statements()
        ]
        self.assertEqual([label for label, *__ in lines[:2]], ["Ended", "Current driver"])
        self.assertEqual(lines[1][2], "Kari")
        self.assertCountEqual(lines[2:], [("Mileage", None, 16095), ("Fuel (%)", None, 80)])

    def test_after_leaves_a_members_drive_running(self):
        member = UserProfile.objects.create(email="member@example.test", display_name="Member")
        drive = VehicleBooking.objects.create(
            vehicle=self.car, current_driver=member, purpose="Exercise"
        )
        response = self.client.post(
            self.url, {"driver_name": "Kari", "stage": "after", "purpose": "Exercise"}
        )
        self.assertContains(response, "Unable to complete this action.")
        self.assertFalse(VehicleLog.objects.filter(vehicle=self.car).exists())
        drive.refresh_from_db()
        self.assertIsNone(drive.closed_at)

    def test_public_link_blocks_a_start_during_maintenance_but_still_ends_its_trip(self):
        now = timezone.now()
        Booking.objects.create(
            type=BookingType.objects.get(name="Maintenance"),
            title="Private workshop details",
            starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(hours=1),
            vehicle=self.car,
        )
        response = self.client.post(self.url, {"driver_name": "Kari", "stage": "before"})
        self.assertContains(response, "Unable to complete this action.")
        self.assertFalse(VehicleBooking.objects.exists())

        drive = VehicleBooking.objects.create(vehicle=self.car, purpose="Exercise")
        response = self.client.post(
            self.url, {"driver_name": "Kari", "stage": "after", "purpose": "Exercise"}
        )
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        drive.refresh_from_db()
        self.assertIsNotNone(drive.closed_at)

    def test_an_unsigned_or_forged_code_is_not_found(self):
        for token in (str(self.car.pk), signing.Signer(salt="other").sign(self.car.pk)):
            self.assertEqual(
                self.client.get(reverse("vehicles:trip", args=[token])).status_code, 404
            )

    def test_the_vehicle_page_shows_the_code(self):
        admin = UserProfile.objects.create(
            email="qr-admin@example.test", is_superuser=True, is_staff=True
        )
        self.client.force_login(admin)
        response = self.client.get(reverse("vehicles:vehicle_edit", args=[self.car.pk]))
        self.assertEqual(
            response.context["trip_url"],
            self.client.get(reverse("vehicles:vehicle_edit", args=[self.car.pk])).context[
                "trip_url"
            ],
        )
        self.assertContains(response, 'src="data:image/png;base64,')

    def test_a_renamed_car_keeps_its_code(self):
        self.car.name = "Vehicle 53"
        self.car.save()
        self.assertContains(self.client.get(self.url), "Før/etter kjøring")

    def test_only_cars_have_a_code(self):
        other = Vehicle.objects.create(name="Other boat", type=Vehicle.BOAT, mileage=10)
        url = reverse("vehicles:trip", args=[signing.Signer(salt=TRIP_SALT).sign(other.pk)])
        self.assertEqual(self.client.get(url).status_code, 404)
