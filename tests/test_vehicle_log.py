from datetime import datetime, timedelta

from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.db.models import ProtectedError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from guardian.shortcuts import assign_perm

from ephios.core.models import UserProfile
from ephios.modellogging.models import LogEntry
from ephios_vehicles.models import DriveType, Vehicle, VehicleBooking, VehicleLog
from tests.conftest import VehicleTestCase, derived, enable_vehicles_plugin, grant


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class VehicleLogTests(VehicleTestCase):
    def test_vehicle_visibility_and_meter_history(self):
        self.car.sender = ""
        self.car.save(update_fields=["sender"])
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("vehicles:vehicle_list")).status_code, 403)
        assign_perm("vehicles.view_vehicle", self.viewer)
        response = self.client.get(reverse("vehicles:vehicle_list"))
        self.assertContains(response, self.car.name)
        self.assertContains(response, self.boat.name)
        entry = VehicleLog.objects.create(
            vehicle=self.car,
            mileage=500,
            fuel=70,
            stage=VehicleLog.AFTER,
            purpose="Test",
            driver=self.booker,
        )
        self.car.refresh_from_db()
        self.assertEqual((self.car.mileage, self.car.fuel), (500, 70))
        with self.assertRaises(ProtectedError):
            self.car.delete()
        VehicleLog.objects.create(
            vehicle=self.car,
            mileage=400,
            fuel=90,
            stage=VehicleLog.BEFORE,
            purpose="Earlier reading",
            recorded_at=entry.recorded_at - timedelta(hours=1),
        )
        self.car.refresh_from_db()
        self.assertEqual((self.car.mileage, self.car.fuel), (500, 70))
        VehicleLog.objects.create(
            vehicle=self.car,
            mileage=323,
            fuel=60,
            stage=VehicleLog.AFTER,
            purpose="Meter misread",
            recorded_at=entry.recorded_at + timedelta(hours=1),
        )
        self.car.refresh_from_db()
        self.assertEqual((self.car.mileage, self.car.fuel), (323, 60))

    def test_the_manual_log_entry_page_is_gone(self):
        self.client.force_login(self.booker)
        self.assertEqual(self.client.get("/vehicles/log/new/").status_code, 404)
        self.assertEqual(self.client.post("/vehicles/log/new/").status_code, 404)

    def test_a_finished_drive_shows_only_its_end_reading(self):
        grant(Group.objects.get(name="Bookers"), "vehicles.view_vehicle_log")
        self.client.force_login(self.booker)
        drive = VehicleBooking.objects.create(vehicle=self.car, purpose="Training")
        for stage, mileage, fuel in (
            (VehicleLog.BEFORE, 16180, 100),
            (VehicleLog.AFTER, 16230, 75),
        ):
            VehicleLog.objects.create(
                vehicle=self.car,
                booking=drive,
                stage=stage,
                mileage=mileage,
                fuel=fuel,
                purpose="Training",
            )
        page = self.client.get(reverse("vehicles:vehiclelog_list", args=[self.car.pk]))
        self.assertEqual(len(page.context["entries"]), 1)
        self.assertContains(page, '<li class="list-group-item">', count=1)
        self.assertNotContains(page, "Before driving")
        self.assertNotContains(page, "After driving")
        self.assertNotContains(page, "<li>Mileage: 16180 km</li>", html=True)
        self.assertContains(page, "<li>Mileage: 16230 km</li>", html=True)
        self.assertNotContains(page, "<li>Fuel (%): 100</li>", html=True)
        self.assertContains(page, "<li>Fuel (%): 75</li>", html=True)

    def test_a_card_appears_only_when_the_drive_ends(self):
        grant(Group.objects.get(name="Bookers"), "vehicles.view_vehicle_log")
        self.client.force_login(self.booker)
        drive = VehicleBooking.objects.start(self.booker, self.car, purpose="Training")
        url = reverse("vehicles:vehiclelog_list", args=[self.car.pk])
        self.assertEqual(list(self.client.get(url).context["entries"]), [])
        self.car.mileage, self.car.fuel = 16230, 75
        self.car.save(update_fields=["mileage", "fuel"])
        drive.end()
        page = self.client.get(url)
        entry = drive.entries.get(stage=VehicleLog.AFTER)
        self.assertEqual(list(page.context["entries"]), [entry])
        self.assertEqual((entry.driver, entry.mileage, entry.fuel), (self.booker, 16230, 75))
        drive.refresh_from_db()
        self.assertGreaterEqual(entry.recorded_at, drive.closed_at)
        self.assertContains(page, '<li class="list-group-item">', count=1)

    def test_the_history_lists_the_start_time_and_then_what_the_drive_ended_on(self):
        Vehicle.objects.filter(pk=self.car.pk).update(mileage=16824, fuel=99)
        self.client.force_login(self.booker)
        self.client.post(
            reverse("vehicles:drive_start"),
            {"vehicle": self.car.pk, "purpose": DriveType.objects.get(name="Course").pk},
        )
        self.assertFalse(VehicleLog.objects.filter(vehicle=self.car).exists())
        self.client.post(reverse("vehicles:drive_end"))
        ended, started = LogEntry.objects.filter(
            content_type=ContentType.objects.get_for_model(VehicleBooking)
        )
        self.assertEqual(
            [
                line["label"]
                for record in started.records
                for line in record.value_statements()
                if line["value"] not in (None, "")
            ],
            ["Started"],
        )
        lines = [
            (line["label"], line.get("old_value"), line["value"])
            for record in ended.records
            for line in record.change_statements()
        ]
        self.assertEqual(lines[0][:2], ("Ended", None))
        self.assertEqual(lines[1], ("Current driver", None, "Booker"))
        self.assertCountEqual(lines[2:], [("Mileage", None, 16824), ("Fuel (%)", None, 99)])

    def test_the_history_of_a_drive_without_a_tracker_names_its_driver_at_the_start(self):
        Vehicle.objects.filter(pk=self.car.pk).update(sender="", mileage=16824)
        self.client.force_login(self.booker)
        self.client.post(
            reverse("vehicles:drive_start"),
            {"vehicle": self.car.pk, "purpose": DriveType.objects.get(name="Course").pk},
        )
        self.client.post(reverse("vehicles:drive_end"), {"mileage": 16850, "fuel": 80})
        ended, started = LogEntry.objects.filter(
            content_type=ContentType.objects.get_for_model(VehicleBooking)
        )
        self.assertCountEqual(
            [
                line["label"]
                for record in started.records
                for line in record.value_statements()
                if line["value"] not in (None, "")
            ],
            ["Current driver", "Started"],
        )
        self.assertEqual(
            [line["label"] for record in ended.records for line in record.change_statements()],
            ["Ended"],
        )
        entry = VehicleLog.objects.get(vehicle=self.car, stage=VehicleLog.AFTER)
        self.assertEqual((entry.mileage, entry.fuel), (16850, 80))

    def test_imported_end_readings_remain_visible(self):
        grant(Group.objects.get(name="Bookers"), "vehicles.view_vehicle_log")
        self.client.force_login(self.booker)
        VehicleLog.objects.create(vehicle=self.car, stage=VehicleLog.BEFORE, mileage=16180)
        unlinked = VehicleLog.objects.create(
            vehicle=self.car, stage=VehicleLog.AFTER, mileage=16180
        )
        page = self.client.get(reverse("vehicles:vehiclelog_list", args=[self.car.pk]))
        self.assertEqual(list(page.context["entries"]), [unlinked])
        self.assertContains(page, '<li class="list-group-item">', count=1)

    def test_switching_driver_mid_mission_does_not_end_the_trip(self):
        other = UserProfile.objects.create(email="switch@example.test", display_name="Switch")
        other.groups.add(Group.objects.get(name="Bookers"))
        booking = VehicleBooking.objects.create(
            vehicle=self.car, current_driver=other, purpose="Mission"
        )
        self.client.force_login(self.booker)

        page = self.client.get(reverse("vehicles:vehicle_list"))
        self.assertContains(page, "Driving now: Mission")
        self.assertContains(page, "Take over as driver")

        response = self.client.post(reverse("vehicles:booking_switch_driver", args=[booking.pk]))
        self.assertEqual(response.status_code, 302)
        booking.refresh_from_db()
        self.assertEqual(booking.current_driver, self.booker)
        self.assertIsNone(booking.closed_at)

    def test_the_log_is_a_tab_of_the_car_and_takes_the_log_permission_alone(self):
        group = Group.objects.create(name="Log readers")
        grant(group, "vehicles.view_vehicle_log")
        self.viewer.groups.add(group)
        self.viewer = UserProfile.objects.get(pk=self.viewer.pk)
        self.client.force_login(self.viewer)
        log = reverse("vehicles:vehiclelog_list", args=[self.car.pk])
        page = self.client.get(log)
        self.assertContains(page, self.car.name)
        self.assertContains(page, f'class="nav-link active" href="{log}"')
        self.assertNotContains(page, reverse("vehicles:vehicle_edit", args=[self.car.pk]))
        self.assertNotContains(page, 'id="actionDropdownButton"')
        self.assertEqual(
            self.client.get(reverse("vehicles:vehiclelog_list", args=[self.boat.pk])).status_code,
            404,
        )
        assign_perm("modellogging.view_logentry", self.viewer)
        self.assertNotContains(self.client.get(log), 'id="actionDropdownButton"')
        self.assertNotContains(self.client.get(reverse("core:log")), "Vehicle Log")
        self.assertNotContains(self.client.get(reverse("core:event_list")), log)

    def test_the_car_page_has_a_tab_per_view(self):
        grant(Group.objects.get(name="Bookers"), "vehicles.view_vehicle_log")
        self.client.force_login(self.booker)
        detail = reverse("vehicles:vehicle_detail", args=[self.car.pk])
        page = self.client.get(detail)
        self.assertContains(page, f'class="nav-link active" href="{detail}"')
        self.assertContains(page, reverse("vehicles:vehiclelog_list", args=[self.car.pk]))
        self.assertContains(page, "Upcoming maintenance")
        self.assertContains(page, "Maintenance history")
        boat = self.client.get(reverse("vehicles:vehicle_detail", args=[self.boat.pk]))
        self.assertNotContains(boat, reverse("vehicles:vehiclelog_list", args=[self.boat.pk]))

    def test_the_log_lists_car_registrations_like_the_edit_history_and_filters_them(self):
        grant(Group.objects.get(name="Bookers"), "vehicles.view_vehicle_log")
        self.client.force_login(self.booker)
        when = datetime(2026, 10, 2, 9, 12, tzinfo=timezone.get_current_timezone())
        car_entry = VehicleLog.objects.create(
            vehicle=self.car,
            driver=self.booker,
            stage=VehicleLog.AFTER,
            mileage=48270,
            fuel=75,
            purpose="Training",
            location="Depot",
            recorded_at=when,
        )
        other_car_entry = VehicleLog.objects.create(
            vehicle=self.car2,
            driver_name="Ola Nordmann",
            stage=VehicleLog.AFTER,
            mileage=1204,
            purpose="SAR",
            recorded_at=when + timedelta(days=1),
        )
        VehicleLog.objects.create(
            vehicle=self.boat,
            driver=self.booker,
            stage=VehicleLog.AFTER,
            mileage=7,
            purpose="SAR",
            recorded_at=when,
        )

        log = reverse("vehicles:vehiclelog_list", args=[self.car.pk])
        page = self.client.get(log)
        self.assertContains(page, '<ul class="list-group list-group-flush">')
        self.assertNotContains(page, "Before driving")
        self.assertNotContains(page, "After driving")
        self.assertContains(page, "<li>Mileage: 48270 km</li>", html=True)
        self.assertNotContains(page, "<li>Location: Depot</li>", html=True)
        self.assertContains(page, "Fuel (%)", count=1)
        self.assertNotContains(page, self.boat.name)
        self.assertNotContains(page, "Ola Nordmann")
        self.assertEqual(list(page.context["filter_form"].fields["driver"].queryset), [self.booker])
        other_log = reverse("vehicles:vehiclelog_list", args=[other_car_entry.vehicle.pk])
        self.assertContains(self.client.get(other_log), "Ola Nordmann")

        def shown(**query):
            return list(self.client.get(log, query).context["entries"])

        self.assertEqual(shown(driver=self.booker.pk), [car_entry])
        self.assertEqual(shown(date_from="2026-10-03"), [])
        self.assertEqual(shown(date_to="2026-10-02"), [car_entry])
        self.assertEqual(shown(), [car_entry])


class VehicleLogFilterTests(VehicleTestCase):
    def setUp(self):
        grant(Group.objects.get(name="Bookers"), "vehicles.view_vehicle_log")
        self.client.force_login(self.booker)
        self.url = reverse("vehicles:vehiclelog_list", args=[self.car.pk])
        self.sar_dt = DriveType.objects.create(name="SAR")
        self.training_dt = DriveType.objects.create(name="Training")
        midnight = datetime(2026, 10, 21, tzinfo=timezone.get_current_timezone())
        self.earlier = self.entry(
            midnight - timedelta(days=1), self.booker, "SAR", drive_type=self.sar_dt
        )
        self.first = self.entry(midnight, self.booker, "Training", drive_type=self.training_dt)
        self.last = self.entry(
            midnight + timedelta(hours=23, minutes=59), self.viewer, "SAR", drive_type=self.sar_dt
        )
        self.later = self.entry(
            midnight + timedelta(days=1),
            None,
            "Course",
            driver_name="Ola Nordmann",
            location="Harbor",
        )

    def entry(self, when, driver, purpose, **kwargs):
        return VehicleLog.objects.create(
            vehicle=self.car,
            driver=driver,
            purpose=purpose,
            stage=VehicleLog.AFTER,
            recorded_at=when,
            mileage=100,
            **kwargs,
        )

    def shown(self, **filters):
        page = self.client.get(self.url, filters)
        self.assertEqual(page.status_code, 200)
        self.assertTrue(page.context["filter_form"].is_valid())
        return list(page.context["entries"])

    def test_date_bounds_include_the_entire_selected_day(self):
        self.assertEqual(
            self.shown(date_to="2026-10-21"),
            [self.last, self.first, self.earlier],
        )
        self.assertEqual(
            self.shown(date_from="2026-10-21"),
            [self.later, self.last, self.first],
        )
        self.assertEqual(
            self.shown(date_from="2026-10-21", date_to="2026-10-21"), [self.last, self.first]
        )

    def test_purpose_users_and_date_can_be_combined(self):
        self.assertEqual(
            self.shown(purpose=str(self.sar_dt.pk), driver=[self.booker.pk, self.viewer.pk]),
            [self.last, self.earlier],
        )
        self.assertEqual(
            self.shown(driver=[self.booker.pk], date_from="2026-10-21"),
            [self.first],
        )
        self.assertEqual(self.shown(purpose=str(self.training_dt.pk), driver=[self.viewer.pk]), [])
        self.assertEqual(self.shown(purpose="other"), [self.later])

        self.training_dt.name = "Exercise"
        self.training_dt.save()
        self.assertEqual(self.shown(purpose=str(self.training_dt.pk)), [self.first])
        self.assertEqual(self.shown(query="Exercise"), [self.first])
        self.assertContains(self.client.get(self.url), "Purpose: Exercise")

    def test_search_includes_imported_drivers_and_choices_stay_on_this_vehicle(self):
        foreign_user = UserProfile.objects.create(
            email="foreign@example.test", display_name="Foreign"
        )
        VehicleLog.objects.create(
            vehicle=self.car2,
            driver=foreign_user,
            purpose="Foreign purpose",
            stage=VehicleLog.AFTER,
            mileage=100,
        )
        self.assertEqual(self.shown(query="nordmann"), [self.later])
        self.assertEqual(self.shown(query="harbor"), [self.later])
        self.assertEqual(self.shown(query="TRAIN"), [self.first])
        self.assertEqual(self.shown(query="viewer"), [self.last])
        page = self.client.get(self.url)
        form = page.context["filter_form"]
        choices = list(form.fields["purpose"].choices)
        self.assertEqual(choices[-1], ("other", "Other"))
        self.assertIn((str(self.training_dt.pk), "Training"), choices)
        self.assertNotIn(("Course", "Course"), choices)
        self.assertEqual(list(form.fields["driver"].queryset), [self.booker, self.viewer])
        self.assertNotContains(page, "Foreign")


class MeterLogLabelTests(TestCase):
    def setUp(self):
        enable_vehicles_plugin()

    def test_the_log_names_the_meter_by_vehicle_type(self):
        car = Vehicle.objects.create(
            name="Test car", type=Vehicle.CAR, sender="1" * 15, mileage=123
        )
        boat = Vehicle.objects.create(
            name="Test boat", type=Vehicle.BOAT, sender="2" * 15, mileage=123
        )
        for vehicle, label in ((car, "Mileage"), (boat, "Hours")):
            drive = VehicleBooking.objects.create(vehicle=vehicle, purpose="Test")
            drive.end()
            entry = LogEntry.objects.filter(
                content_type=ContentType.objects.get_for_model(VehicleBooking),
                content_object_id=drive.pk,
            ).latest("pk")
            self.assertEqual(derived(entry), {label: [None, 123]})
            self.assertNotIn("field-vehicle", entry.data)
            self.assertFalse(
                LogEntry.objects.filter(
                    content_type=ContentType.objects.get_for_model(VehicleLog)
                ).exists()
            )
            vehicle.mileage = 456
            vehicle.save()
            entry = LogEntry.objects.filter(
                content_type=ContentType.objects.get_for_model(Vehicle),
                content_object_id=vehicle.pk,
            ).latest("pk")
            self.assertEqual(entry.data["field-mileage"]["data"]["verbose_name"], label)
