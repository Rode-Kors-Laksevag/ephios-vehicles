import contextvars
from datetime import timedelta
from unittest import mock
from unittest.mock import patch

from django.contrib.auth.models import Group
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from dynamic_preferences.models import GlobalPreferenceModel
from dynamic_preferences.registries import global_preferences_registry

from ephios.core.models import Notification, UserProfile
from ephios_vehicles.models import Booking, BookingType, Vehicle
from ephios_vehicles.receivers import update_due_inspections
from tests.conftest import VehicleTestCase, enable_vehicles_plugin, grant, seed_default_types


def vegvesen(deadline):
    data = {
        "kjoretoydataListe": [
            {"periodiskKjoretoyKontroll": {"kontrollfrist": deadline.isoformat()}}
        ]
    }
    return mock.patch(
        "ephios_vehicles.models.requests.get",
        return_value=mock.Mock(status_code=200, json=lambda: data),
    )


class InspectionIdentityTests(TestCase):
    def setUp(self):
        enable_vehicles_plugin()
        seed_default_types()
        self.addCleanup(cache.clear)
        global_preferences_registry.manager()["custom_services__inspection_api_key"] = "test-key"
        self.vehicle = Vehicle.objects.create(name="Car", registration="AB12345")
        self.deadline = timezone.localdate() + timedelta(days=30)

    def test_renamed_inspection_is_updated_without_creating_a_duplicate(self):
        with patch(
            "ephios_vehicles.models.Vehicle.fetch_inspection_deadline",
            return_value=self.deadline,
        ):
            self.vehicle.update_inspection()
        inspection = Booking.inspection_for(self.vehicle.pk)
        self.assertTrue(inspection.is_vehicle_inspection)
        inspection.title = "Annual inspection deadline"
        inspection.save(update_fields=["title"])
        renewed = self.deadline + timedelta(days=365)
        with patch(
            "ephios_vehicles.models.Vehicle.fetch_inspection_deadline", return_value=renewed
        ):
            self.vehicle.update_inspection()
        self.assertEqual(Booking.inspection_for(self.vehicle.pk).pk, inspection.pk)
        inspection.refresh_from_db()
        self.assertEqual(inspection.title, "Annual inspection deadline")
        self.assertEqual(timezone.localdate(inspection.starts_at), renewed)
        self.assertEqual(Booking.objects.filter(vehicle_id=self.vehicle.pk).count(), 1)

    def test_manual_maintenance_with_same_title_is_not_an_automatic_deadline(self):
        start = timezone.now()
        maintenance = BookingType.objects.get(name="Maintenance")
        manual = Booking.objects.create(
            type=maintenance,
            title="EU-kontroll",
            blocks_capacity=False,
            starts_at=start,
            ends_at=start + timedelta(hours=1),
            vehicle=self.vehicle,
        )
        self.assertIsNone(Booking.inspection_for(self.vehicle.pk))
        with patch(
            "ephios_vehicles.models.Vehicle.fetch_inspection_deadline",
            return_value=self.deadline,
        ):
            self.vehicle.update_inspection()
        self.assertNotEqual(Booking.inspection_for(self.vehicle.pk).pk, manual.pk)
        manual.refresh_from_db()
        self.assertEqual(manual.starts_at, start)
        self.assertFalse(manual.is_vehicle_inspection)

    def test_the_deadline_stays_one_row_and_rejects_a_non_maintenance_type(self):
        start = timezone.now()
        maintenance = BookingType.objects.get(name="Maintenance")
        normal = BookingType.objects.get(name="Booking")
        fields = {
            "type": maintenance,
            "is_vehicle_inspection": True,
            "blocks_capacity": False,
            "starts_at": start,
            "ends_at": start + timedelta(hours=1),
        }
        booking = Booking.objects.create(vehicle=self.vehicle, **fields)
        with patch(
            "ephios_vehicles.models.Vehicle.fetch_inspection_deadline",
            return_value=self.deadline,
        ):
            self.vehicle.update_inspection()
        self.assertEqual(Booking.objects.filter(is_vehicle_inspection=True).count(), 1)
        booking.type = normal
        with self.assertRaises(ValidationError):
            booking.full_clean()


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class InspectionLookupTests(VehicleTestCase):
    def test_without_an_api_key_statens_vegvesen_is_not_asked(self):
        self.addCleanup(cache.clear)
        preferences = global_preferences_registry.manager()
        last_lookup = preferences["internal__vehicles_last_inspection_lookup"]
        self.car.registration = "EK12345"
        with vegvesen(timezone.localdate()) as lookup:
            update_due_inspections(None)
            self.car.update_inspection()
        lookup.assert_not_called()
        self.assertEqual(preferences["internal__vehicles_last_inspection_lookup"], last_lookup)

    def test_a_key_changed_in_the_database_is_used_at_once(self):
        self.addCleanup(cache.clear)
        global_preferences_registry.manager()["custom_services__inspection_api_key"] = "old-key"
        GlobalPreferenceModel.objects.filter(
            section="custom_services", name="inspection_api_key"
        ).update(raw_value="new-key")
        self.car.registration = "EK12345"
        with vegvesen(timezone.localdate()) as lookup:
            self.car.update_inspection()
        self.assertEqual(lookup.call_args.kwargs["headers"]["SVV-Authorization"], "Apikey new-key")

    def test_eu_kontroll_follows_statens_vegvesen(self):
        self.addCleanup(cache.clear)
        global_preferences_registry.manager()["custom_services__inspection_api_key"] = "test-key"
        manager = UserProfile.objects.create(email="manager@example.test", display_name="Manager")
        group = Group.objects.create(name="Managers")
        grant(
            group,
            "vehicles.view_vehicle",
            "vehicles.add_vehicle",
            "vehicles.change_vehicle",
            "vehicles.view_booking",
            "vehicles.add_booking",
            "vehicles.change_booking",
        )
        manager.groups.add(group)
        self.client.force_login(manager)
        today = timezone.localdate()

        with vegvesen(today) as lookup:
            self.client.post(
                reverse("vehicles:vehicle_edit", args=[self.car.pk]),
                {
                    "name": "Vehicle 51",
                    "type": "car",
                    "model": "",
                    "registration": "ek 12345",
                    "mileage": "",
                    "fuel": "",
                },
            )
            self.car.refresh_from_db()
            self.car.update_inspection()
        self.assertEqual(lookup.call_args.kwargs["params"], {"kjennemerke": "EK12345"})
        self.assertEqual(lookup.call_args.kwargs["headers"]["SVV-Authorization"], "Apikey test-key")
        self.assertEqual(timezone.localdate(Booking.inspection_for(self.car.pk).starts_at), today)
        notification = Notification.objects.get(slug="vehicles_inspection")
        self.assertEqual(
            (notification.user, notification.data["acting_user"]), (manager, manager.pk)
        )

        renewed = today + timedelta(days=730)
        with vegvesen(renewed) as lookup:
            update_due_inspections(None)
            update_due_inspections(None)
        lookup.assert_called_once()
        self.assertEqual(timezone.localdate(Booking.inspection_for(self.car.pk).starts_at), renewed)
        self.assertEqual(Booking.objects.filter(title="EU-kontroll").count(), 1)
        self.assertTrue(contextvars.Context().run(lambda: notification.is_obsolete))

        global_preferences_registry.manager()["internal__vehicles_last_inspection_lookup"] = (
            today - timedelta(days=1)
        )
        with vegvesen(renewed) as lookup:
            update_due_inspections(None)
        lookup.assert_not_called()
