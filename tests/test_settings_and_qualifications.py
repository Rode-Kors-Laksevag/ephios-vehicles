from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from guardian.shortcuts import assign_perm

from ephios.core.models import (
    Qualification,
    QualificationCategory,
    QualificationGrant,
    UserProfile,
)
from ephios_vehicles.models import (
    Booking,
    BookingType,
    CrewRole,
    DriveType,
    Vehicle,
    VehicleBooking,
    VehicleIntegration,
    qualified_for,
)
from tests.conftest import enable_vehicles_plugin


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class VehicleSettingsAndQualificationsTests(TestCase):
    def setUp(self):
        enable_vehicles_plugin()
        self.addCleanup(cache.clear)
        self.staff = UserProfile.objects.create(
            email="staff@example.test", display_name="Staff", is_staff=True
        )
        self.driver = UserProfile.objects.create(
            email="driver@example.test", display_name="Driver"
        )
        assign_perm("vehicles.view_vehicle", self.driver)
        assign_perm("vehicles.add_vehicle_log", self.driver)
        self.other = UserProfile.objects.create(
            email="other@example.test", display_name="Other"
        )
        assign_perm("vehicles.view_vehicle", self.other)
        assign_perm("vehicles.add_vehicle_log", self.other)

    def test_vehicle_settings_has_no_global_wall_or_external_services(self):
        url = reverse("vehicles:settings")
        self.client.force_login(self.driver)
        self.assertEqual(self.client.get(url).status_code, 403)

        self.client.force_login(self.staff)
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, reverse("vehicles:drivetype_create"))
        self.assertNotContains(page, reverse("vehicles:integration_create"))
        self.assertNotContains(page, "External integrations")
        for removed in (
            "custom_services__inspection_api_key",
            "custom_services__barentswatch_client_id",
            "shift_booking_type",
            "inspection_booking_type",
            "sar_drive_type",
            "crew_fartoysjef_qualification",
            "crew_nestkommanderende_qualification",
            "crew_matros_qualification",
            "vehicle_deviation_type",
        ):
            self.assertNotContains(page, removed)

        services_url = reverse("vehicles:integration_list")
        self.assertContains(page, services_url)
        self.client.force_login(self.driver)
        self.assertEqual(self.client.get(services_url).status_code, 403)

        self.client.force_login(self.staff)
        services_page = self.client.get(services_url)
        self.assertEqual(services_page.status_code, 200)
        self.assertContains(services_page, reverse("vehicles:integration_create"))
        self.assertContains(services_page, "No external services configured")

        create_page = self.client.get(reverse("vehicles:integration_create"))
        self.assertEqual(create_page.status_code, 200)
        self.assertContains(create_page, "vehicles/integration_form.js")
        self.assertNotContains(create_page, 'name="is_active"')
        from django.contrib.staticfiles import finders

        for asset in ("vehicles/vehicle_form.js", "vehicles/integration_form.js"):
            js = open(finders.find(asset), encoding="utf-8").read()
            self.assertIn("DOMContentLoaded", js, asset)

    def test_unconfigured_boat_is_startable_and_configured_vehicle_enforces_qualifications(self):
        cat = QualificationCategory.objects.create(title="Vehicles")
        car_qual = Qualification.objects.create(title="C1 License", abbreviation="C1", category=cat)
        captain_qual = Qualification.objects.create(
            title="Captain", abbreviation="FS", category=cat
        )
        deckhand_qual = Qualification.objects.create(
            title="Deckhand", abbreviation="MAT", category=cat
        )
        captain_qual.includes.add(deckhand_qual)

        boat = Vehicle.objects.create(name="Rescue Boat", type=Vehicle.BOAT)
        car = Vehicle.objects.create(name="Ambulance", type=Vehicle.CAR)

        # Fresh unconfigured boat and car: both are startable by any user with add_vehicle_log
        self.assertIn(boat, Vehicle.objects.startable_by(self.driver))
        self.assertIn(car, Vehicle.objects.startable_by(self.driver))
        self.assertIn(self.driver, qualified_for(CrewRole.FARTOYSJEF, boat=boat))

        # Assign required qualification on car -> only qualified driver may start it
        car.required_qualifications.add(car_qual)
        self.assertNotIn(car, Vehicle.objects.startable_by(self.driver))
        QualificationGrant.objects.create(user=self.driver, qualification=car_qual)
        self.assertIn(car, Vehicle.objects.startable_by(self.driver))
        self.assertNotIn(car, Vehicle.objects.startable_by(self.other))

        # Assign boat crew qualifications directly on boat -> enforced per boat (with includes)
        boat.captain_qualification = captain_qual
        boat.deckhand_qualification = deckhand_qual
        boat.save(update_fields=["captain_qualification", "deckhand_qualification"])
        self.assertNotIn(boat, Vehicle.objects.startable_by(self.driver))
        self.assertNotIn(self.driver, qualified_for(CrewRole.FARTOYSJEF, boat=boat))
        self.assertNotIn(self.driver, qualified_for(CrewRole.MATROS, boat=boat))

        # Captain qualification satisfies both captain and deckhand (via includes)
        QualificationGrant.objects.create(user=self.driver, qualification=captain_qual)
        self.assertIn(boat, Vehicle.objects.startable_by(self.driver))
        self.assertIn(self.driver, qualified_for(CrewRole.FARTOYSJEF, boat=boat))
        self.assertIn(self.driver, qualified_for(CrewRole.MATROS, boat=boat))
        self.assertNotIn(boat, Vehicle.objects.startable_by(self.other))

        # Another unconfigured boat remains startable for other driver
        open_boat = Vehicle.objects.create(name="Open Dinghy", type=Vehicle.BOAT)
        self.assertIn(open_boat, Vehicle.objects.startable_by(self.other))

        # Vehicle create and edit forms expose sectioned qualification fields and boat toggle
        assign_perm("vehicles.add_vehicle", self.staff)
        assign_perm("vehicles.change_vehicle", self.staff)
        self.client.force_login(self.staff)
        create_page = self.client.get(reverse("vehicles:vehicle_create"))
        self.assertEqual(create_page.status_code, 200)
        self.assertContains(create_page, 'id="boat-qualifications-section"')
        self.assertContains(create_page, "vehicles/vehicle_form.js")
        self.assertContains(create_page, 'name="required_qualifications"')
        edit_url = reverse("vehicles:vehicle_edit", args=[open_boat.pk])
        edit_page = self.client.get(edit_url)
        self.assertContains(edit_page, 'name="required_qualifications"')
        self.assertContains(edit_page, 'name="captain_qualification"')
        resp = self.client.post(
            edit_url,
            {
                "name": "Open Dinghy",
                "type": Vehicle.BOAT,
                "model": "",
                "registration": "",
                "sender": "",
                "mileage": "",
                "fuel": "",
                "fuel_limit": "",
                "deckhand_qualification": str(deckhand_qual.pk),
            },
        )
        self.assertEqual(resp.status_code, 302)
        open_boat.refresh_from_db()
        self.assertEqual(open_boat.deckhand_qualification, deckhand_qual)

    def test_booking_type_and_drive_type_role_flags_are_exclusive(self):
        self.client.force_login(self.staff)
        bt_url = reverse("vehicles:bookingtype_create")
        self.assertRedirects(
            self.client.post(
                bt_url,
                {
                    "name": "Shift Booking",
                    "color": BookingType.DEFAULT_COLOR,
                    "use_for_shifts": True,
                },
            ),
            reverse("vehicles:bookingtype_list"),
        )
        first = BookingType.objects.get(name="Shift Booking")
        self.assertEqual(BookingType.objects.default_booking_type(), first)

        self.assertRedirects(
            self.client.post(
                bt_url,
                {
                    "name": "New Shift Booking",
                    "color": BookingType.DEFAULT_COLOR,
                    "use_for_shifts": True,
                    "use_for_inspections": True,
                },
            ),
            reverse("vehicles:bookingtype_list"),
        )
        first.refresh_from_db()
        second = BookingType.objects.get(name="New Shift Booking")
        self.assertFalse(first.use_for_shifts)
        self.assertTrue(second.use_for_shifts)
        self.assertTrue(second.use_for_inspections)
        self.assertEqual(BookingType.objects.default_booking_type(), second)
        self.assertEqual(BookingType.objects.inspection_booking_type(), second)

        dt_url = reverse("vehicles:drivetype_create")
        self.assertRedirects(
            self.client.post(dt_url, {"name": "SAR 1", "use_for_sar": True}),
            reverse("vehicles:settings"),
        )
        self.assertRedirects(
            self.client.post(dt_url, {"name": "SAR 2", "use_for_sar": True}),
            reverse("vehicles:settings"),
        )
        sar1 = DriveType.objects.get(name="SAR 1")
        sar2 = DriveType.objects.get(name="SAR 2")
        self.assertFalse(sar1.use_for_sar)
        self.assertTrue(sar2.use_for_sar)
        self.assertEqual(DriveType.objects.sar_drive_type(), sar2)

    def test_vehicle_integration_crud_and_api_lookup(self):
        self.client.force_login(self.staff)
        create_url = reverse("vehicles:integration_create")
        list_url = reverse("vehicles:integration_list")

        # Validation rejects missing required credential for chosen service
        bad = self.client.post(
            create_url,
            {
                "name": "SVV",
                "service": VehicleIntegration.Service.STATENS_VEGVESEN,
                "api_key": "",
            },
        )
        self.assertEqual(bad.status_code, 200)
        self.assertEqual(VehicleIntegration.objects.count(), 0)

        # Create Statens vegvesen service and verify update_inspection uses it
        self.assertRedirects(
            self.client.post(
                create_url,
                {
                    "name": "Norway SVV",
                    "service": VehicleIntegration.Service.STATENS_VEGVESEN,
                    "api_key": "svv-secret-key",
                },
            ),
            list_url,
        )
        integration = VehicleIntegration.objects.get(name="Norway SVV")
        car = Vehicle.objects.create(name="Patrol", registration="AB12345")
        today = timezone.localdate()
        payload = {"kjoretoydataListe": [{"periodiskKjoretoyKontroll": {"kontrollfrist": today.isoformat()}}]}
        with mock.patch(
            "ephios_vehicles.models.requests.get",
            return_value=mock.Mock(status_code=200, json=lambda: payload),
        ) as lookup:
            car.update_inspection()
        self.assertEqual(lookup.call_args.kwargs["headers"]["SVV-Authorization"], "Apikey svv-secret-key")
        self.assertIsNotNone(Booking.inspection_for(car.pk))

        # Edit and delete service (switching service clears unrelated credentials)
        self.assertRedirects(
            self.client.post(
                reverse("vehicles:integration_edit", args=[integration.pk]),
                {
                    "name": "Norway AIS",
                    "service": VehicleIntegration.Service.BARENTSWATCH_AIS,
                    "api_key": "svv-secret-key",
                    "client_id": "bw-id",
                    "client_secret": "bw-secret",
                },
            ),
            list_url,
        )
        integration.refresh_from_db()
        self.assertEqual(integration.name, "Norway AIS")
        self.assertEqual(integration.api_key, "")
        self.assertEqual(integration.client_id, "bw-id")

        self.assertRedirects(
            self.client.post(reverse("vehicles:integration_delete", args=[integration.pk])),
            list_url,
        )
        self.assertFalse(VehicleIntegration.objects.filter(pk=integration.pk).exists())
