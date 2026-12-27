import re

from django.urls import reverse

from ephios_vehicles.models import BookingType, DriveType, VehicleBooking, VehicleLog
from tests.conftest import CapabilityTestCase


class SarCapabilityTests(CapabilityTestCase):
    def test_registered_sar_cards_submit_sar_and_normal_cards_keep_the_drive_choices(self):
        self.grant("vehicles.view_vehicle", "vehicles.add_vehicle_log")
        url = reverse("vehicles:vehicle_list")
        ordinary = self.client.get(url)
        self.assertContains(ordinary, 'name="purpose" required')
        self.enter_sar_mode()
        page = self.client.get(url)
        forms = re.findall(r"<form\b.*?</form>", page.content.decode(), flags=re.DOTALL)
        vehicle = next(
            form for form in forms if f'name="vehicle" value="{self.vehicle.pk}"' in form
        )
        self.assertIn(f'type="hidden" name="purpose" value="{self.sar.pk}"', vehicle)
        self.assertRegex(vehicle, r"<select[^>]* hidden disabled>")
        self.assertContains(page, "Private car")
        self.assertContains(page, 'name="comment" required')

    def test_a_sar_drive_needs_to_use_vehicles_like_any_other(self):
        self.grant("vehicles.view_vehicle", "vehicles.change_vehicle")
        self.enter_sar_mode()
        url = reverse("vehicles:drive_start")
        payload = {"vehicle": self.vehicle.pk, "purpose": self.sar.pk}
        self.assertRefused(self.client.post(url, payload))
        self.assertFalse(VehicleBooking.objects.exists())
        self.grant("vehicles.add_vehicle_log")
        self.assertAllowed(self.client.post(url, payload))
        self.assertEqual(self.sar_drive().vehicle, self.vehicle)

    def test_registered_vehicles_in_sar_mode_cannot_submit_an_ordinary_purpose(self):
        kurs = DriveType.objects.get(name="Course")
        self.grant("vehicles.view_vehicle", "vehicles.add_vehicle_log")
        self.enter_sar_mode()
        self.client.post(
            reverse("vehicles:drive_start"), {"vehicle": self.vehicle.pk, "purpose": kurs.pk}
        )
        drive = VehicleBooking.objects.drive_of(self.user)
        self.assertEqual((drive.purpose, drive.drive_type), (self.sar.name, self.sar))

    def test_a_private_car_asks_for_a_comment_and_gives_no_readings(self):
        self.grant("vehicles.view_vehicle", "vehicles.add_vehicle_log")
        self.enter_sar_mode()
        self.client.post(reverse("vehicles:drive_start"), {"vehicle": "", "purpose": self.sar.pk})
        self.assertIsNone(VehicleBooking.objects.drive_of(self.user))
        self.assertAllowed(
            self.client.post(
                reverse("vehicles:drive_start"),
                {"vehicle": "", "purpose": self.sar.pk, "comment": "Own Volvo"},
            )
        )
        drive = VehicleBooking.objects.drive_of(self.user)
        self.assertEqual((drive.location, drive.vehicle), ("Own Volvo", None))
        self.assertAllowed(self.client.post(reverse("vehicles:drive_end"), {}))
        self.assertEqual(VehicleLog.objects.count(), 0)

    def test_mission_types_are_records_only_administrators_edit(self):
        self.grant("vehicles.view_vehicle")
        page = reverse("vehicles:bookingtype_list")
        self.assertRefused(self.client.get(page))
        self.user.is_staff = True
        self.user.save()
        self.assertAllowed(self.client.get(page))
        self.assertAllowed(
            self.client.post(
                reverse("vehicles:bookingtype_create"),
                {"name": "Exercise", "color": BookingType.DEFAULT_COLOR},
            )
        )
        self.assertAllowed(self.client.post(reverse("vehicles:drivetype_create"), {"name": "Duty"}))
        self.assertEqual(
            set(BookingType.objects.values_list("name", flat=True)),
            {"Booking", "Unavailable", "Maintenance", "Exercise"},
        )
        self.assertEqual(
            set(DriveType.objects.values_list("name", flat=True)),
            {"First aid duty", "Course", "SAR MISSION", "Duty"},
        )
        choices = [
            dt.name
            for dt in self.client.get(reverse("vehicles:vehicle_list")).context["drive_types"]
        ]
        self.assertIn("Duty", choices)
        self.assertNotIn("Exercise", choices)

    def test_ending_the_driving_leaves_sar_mode(self):
        self.grant("vehicles.view_vehicle", "vehicles.add_vehicle_log")
        self.enter_sar_mode()
        self.client.post(
            reverse("vehicles:drive_start"), {"vehicle": self.vehicle.pk, "purpose": self.sar.pk}
        )
        self.assertTrue(self.client.get(reverse("vehicles:vehicle_list")).context["sar_mode"])
        self.client.post(reverse("vehicles:drive_end"), {"mileage": 1050, "fuel": 70})
        self.assertFalse(self.client.get(reverse("vehicles:vehicle_list")).context["sar_mode"])

    def test_renaming_sar_drive_type_keeps_sar_mode_and_home_button_working(self):
        self.grant("vehicles.view_vehicle", "vehicles.add_vehicle_log")
        self.user.is_staff = True
        self.user.save()
        sar = DriveType.objects.get(name="SAR MISSION")
        self.assertNotContains(
            self.client.get(reverse("vehicles:drivetype_edit", args=[sar.pk])), 'name="icon"'
        )
        self.assertRedirects(
            self.client.post(
                reverse("vehicles:drivetype_edit", args=[sar.pk]), {"name": "Callout"}
            ),
            reverse("vehicles:drivetype_list"),
        )
        sar.refresh_from_db()
        self.assertContains(self.client.get(reverse("core:home")), "Callout")
        self.assertNotIn(sar, DriveType.objects.selectable(False))
        self.enter_sar_mode()
        self.client.post(
            reverse("vehicles:drive_start"), {"vehicle": self.vehicle.pk, "purpose": str(sar.pk)}
        )
        self.assertEqual(VehicleBooking.objects.drive_of(self.user).title, "Callout")
