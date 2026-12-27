from contextlib import ExitStack
from datetime import timedelta
from unittest import mock

import requests
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from dynamic_preferences.registries import global_preferences_registry

from ephios.core.signals import periodic_signal
from ephios_vehicles.models import Vehicle, VehicleLog, VehicleTracker
from ephios_vehicles.receivers import store_vessel_positions
from tests.conftest import VehicleTestCase


def ais_feed(*features, broadcast="2026-09-22T14:47:24+00:00"):
    reports = [
        {
            "mmsi": mmsi,
            "latitude": latitude,
            "longitude": longitude,
            "speedOverGround": speed,
            "courseOverGround": 181.0,
            "msgtime": broadcast,
        }
        for mmsi, latitude, longitude, speed in features
    ]
    answers = {
        "https://id.barentswatch.no/connect/token": {"access_token": "token"},
        "https://live.ais.barentswatch.no/live/v1/latest/combined": reports,
    }
    stack = ExitStack()
    global_preferences_registry.manager()["custom_services__barentswatch_client_id"] = "client"
    global_preferences_registry.manager()["custom_services__barentswatch_client_secret"] = "secret"
    stack.callback(cache.clear)
    stack.enter_context(
        mock.patch(
            "ephios_vehicles.models.requests.post",
            side_effect=lambda url, data=None, **kwargs: mock.Mock(
                json=lambda: {} if data and data["client_secret"] != "secret" else answers[url]
            ),
        )
    )
    return stack


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class VehiclePositionTests(VehicleTestCase):
    def test_vehicle_cards_do_not_lookup_or_show_addresses(self):
        self.client.force_login(self.booker)
        now = timezone.now()
        VehicleTracker.objects.create(
            imei="000000000000000", recorded_at=now, latitude=60.3, longitude=5.2
        )
        with mock.patch("ephios_vehicles.models.requests.get") as lookup:
            lookup.return_value.json.return_value = {
                "adresser": [{"adressenavn": "Testgata", "poststed": "BERGEN"}]
            }
            response = self.client.get(reverse("vehicles:vehicle_list"))
            self.assertContains(response, self.car.name)
            self.assertNotContains(response, "Testgata")
            self.assertNotContains(response, "fa-map-marker-alt")
            lookup.assert_not_called()

    def test_a_fix_belongs_to_the_vehicle_whose_sender_it_names(self):
        other = Vehicle.objects.create(name="Untracked car")
        now = timezone.now()
        VehicleTracker.objects.create(
            imei="000000000000000", recorded_at=now, latitude=60.3, longitude=5.2
        )
        VehicleTracker.objects.create(
            imei="000000000000000", recorded_at=now + timedelta(seconds=1)
        )
        self.assertEqual(self.car.position.latitude, 60.3)
        self.assertIsNone(other.position)
        other.sender = self.car.sender
        with self.assertRaises(IntegrityError), transaction.atomic():
            other.save(update_fields=["sender"])

    def test_without_a_barentswatch_client_nothing_is_asked(self):
        with mock.patch("ephios_vehicles.models.requests.post") as post:
            store_vessel_positions(None)
        post.assert_not_called()

    def test_the_boats_are_logged_from_ais_into_the_same_reading_log(self):
        self.client.force_login(self.booker)
        with ais_feed((257790190, 60.38779, 5.29825, 7.5)):
            store_vessel_positions(None)
            store_vessel_positions(None)
        self.assertEqual(VehicleTracker.objects.filter(imei="257790190").count(), 1)
        boat = Vehicle.objects.get(pk=self.boat.pk)
        self.assertEqual((boat.position.latitude, boat.position.longitude), (60.38779, 5.29825))

        with ais_feed((257790190, 60.4, 5.31, 12.0), broadcast="2026-09-22T15:01:00+00:00"):
            store_vessel_positions(None)
        self.assertEqual(VehicleTracker.objects.filter(imei="257790190").count(), 2)
        self.assertEqual(Vehicle.objects.get(pk=self.boat.pk).position.latitude, 60.4)

    def test_an_unreachable_ais_feed_stores_nothing(self):
        offline = requests.ConnectionError("offline")
        with (
            ais_feed(),
            mock.patch("ephios_vehicles.models.requests.post", side_effect=offline),
            self.assertLogs("ephios_vehicles.models", "WARNING"),
        ):
            store_vessel_positions(None)
        self.assertFalse(VehicleTracker.objects.exists())

    def test_invalid_ais_coordinates_leave_the_last_valid_position(self):
        now = timezone.now()
        self.client.force_login(self.booker)
        with ais_feed((257790190, 60.4, 5.3, 0), broadcast=now.isoformat()):
            store_vessel_positions(None)
        invalid = [(91, 5), (-91, 5), (60, 181), (60, -181), (None, 5), (60, None)]
        invalid += [(float("nan"), 5), (60, float("inf"))]
        for offset, (latitude, longitude) in enumerate(invalid, start=1):
            with (
                self.subTest(latitude=latitude, longitude=longitude),
                ais_feed(
                    (257790190, latitude, longitude, 0),
                    broadcast=(now + timedelta(seconds=offset)).isoformat(),
                ),
            ):
                store_vessel_positions(None)
        boat = Vehicle.objects.get(pk=self.boat.pk)
        self.assertEqual((boat.position.latitude, boat.position.longitude), (60.4, 5.3))
        self.assertEqual(VehicleTracker.objects.filter(imei=boat.sender).count(), 1)

    def test_ais_accepts_zero_and_boundary_coordinates(self):
        now = timezone.now()
        for offset, coordinates in enumerate(((0, 0), (-90, -180), (90, 180))):
            with (
                self.subTest(coordinates=coordinates),
                ais_feed(
                    (257790190, *coordinates, 0),
                    broadcast=(now + timedelta(seconds=offset)).isoformat(),
                ),
            ):
                store_vessel_positions(None)
                position = Vehicle.objects.get(pk=self.boat.pk).position
                self.assertEqual((position.latitude, position.longitude), coordinates)
        self.assertEqual(VehicleTracker.objects.filter(imei="257790190").count(), 3)

    def test_positions_over_a_year_old_are_deleted_but_not_a_vehicles_last_known_one(self):
        self.addCleanup(cache.clear)
        now = timezone.now()
        old, recent = now - timedelta(days=366), now - timedelta(days=364)
        for imei, recorded_at in (
            (self.car.sender, old),
            (self.car.sender, recent),
            (self.car.sender, now),
            (self.boat.sender, old - timedelta(days=1)),
            (self.boat.sender, old),
        ):
            VehicleTracker.objects.create(
                imei=imei, recorded_at=recorded_at, latitude=60.3, longitude=5.2
            )
        reading = VehicleLog.objects.create(vehicle=self.car, mileage=1000, recorded_at=old)
        periodic_signal.send(None)
        self.assertCountEqual(
            VehicleTracker.objects.values_list("imei", "recorded_at"),
            [(self.car.sender, recent), (self.car.sender, now), (self.boat.sender, old)],
        )
        self.assertTrue(VehicleLog.objects.filter(pk=reading.pk).exists())
