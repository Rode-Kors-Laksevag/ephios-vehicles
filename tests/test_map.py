from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import Group
from django.contrib.staticfiles import finders
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone, translation
from dynamic_preferences.registries import global_preferences_registry
from guardian.shortcuts import assign_perm

from ephios.core.forms.users import GroupForm
from ephios.core.models import UserProfile
from ephios_vehicles.dynamic_preferences_registry import (
    DEFAULT_MAP_LATITUDE,
    DEFAULT_MAP_LONGITUDE,
    DEFAULT_MAP_TILE_ATTRIBUTION,
    DEFAULT_MAP_TILE_URL,
    DEFAULT_MAP_ZOOM,
    DEFAULT_SEA_TILE_URL,
)
from ephios_vehicles.models import Vehicle, VehicleTracker
from ephios_vehicles.receivers import report_vehicles
from ephios_vehicles.views.map import (
    geozone,
    map_default_center,
    map_default_zoom,
    map_sea_tile_url,
    map_tile_attribution,
    map_tile_origin,
    map_tile_url,
    moment,
    point,
)
from tests.conftest import enable_vehicles_plugin


def fix(imei, recorded, latitude, longitude=10.75):
    return VehicleTracker.objects.create(
        imei=imei, recorded_at=recorded, latitude=latitude, longitude=longitude
    )


def milliseconds(moment_dt):
    return round(moment_dt.timestamp() * 1000)


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class MapTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        enable_vehicles_plugin()
        cls.booker = UserProfile.objects.create(email="booker@example.test", display_name="Booker")
        group = Group.objects.create(name="Bookers")
        assign_perm("vehicles.view_vehicle", group)
        assign_perm("vehicles.view_position_vehicle", group)
        cls.booker.groups.add(group)

        cls.viewer = UserProfile.objects.create(email="viewer@example.test", display_name="Viewer")
        cls.staff = UserProfile.objects.create(
            email="staff@example.test", display_name="Staff", is_staff=True
        )
        cls.car = Vehicle.objects.create(
            name="Vehicle 51",
            type=Vehicle.CAR,
            model="Station Wagon",
            sender="000000000000000",
        )
        cls.car2 = Vehicle.objects.create(
            name="Vehicle 52",
            type=Vehicle.CAR,
            model="Transport Van",
        )
        cls.boat = Vehicle.objects.create(
            name="Boat 66",
            type=Vehicle.BOAT,
            sender="257790190",
        )

    def feed(self, start=None, **query):
        if start is not None:
            query["from"] = milliseconds(start)
        response = self.client.get(reverse("vehicles:map_positions"), query)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def track(self, start=None, **query):
        points = self.feed(start, **query)["tracks"][str(self.car.pk)]
        return [latitude for latitude, longitude, recorded in points]

    def every_vehicle(self):
        return {str(pk) for pk in Vehicle.objects.values_list("pk", flat=True)}

    def test_static_assets_and_helpers(self):
        for asset in (
            "vehicles/map.css",
            "vehicles/map.js",
            "vehicles/leaflet/leaflet.css",
            "vehicles/leaflet/leaflet.js",
        ):
            self.assertIsNotNone(finders.find(asset), asset)
        fallback = datetime(2026, 1, 1, tzinfo=UTC)
        self.assertEqual(moment("0", fallback), datetime(1970, 1, 1, tzinfo=UTC))
        self.assertEqual(moment("invalid", fallback), fallback)
        self.assertIsNone(point(None))
        reading = SimpleNamespace(
            latitude=52.52,
            longitude=13.405,
            recorded_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        )
        self.assertEqual(
            point(reading), [52.52, 13.405, round(reading.recorded_at.timestamp() * 1000)]
        )
        self.assertEqual(map_tile_url(), DEFAULT_MAP_TILE_URL)
        self.assertEqual(map_tile_attribution(), DEFAULT_MAP_TILE_ATTRIBUTION)
        self.assertEqual(map_sea_tile_url(), DEFAULT_SEA_TILE_URL)
        self.assertEqual(map_default_center(), (DEFAULT_MAP_LATITUDE, DEFAULT_MAP_LONGITUDE))
        self.assertEqual(map_default_zoom(), DEFAULT_MAP_ZOOM)
        self.assertIsNone(geozone())
        self.assertEqual(
            map_tile_origin("https://{s}.tile.example.org/{z}/{x}/{y}.png"),
            "https://*.tile.example.org",
        )

    def test_the_page_carries_the_controls_the_script_reads(self):
        self.client.force_login(self.booker)
        page = self.client.get(reverse("vehicles:map"))
        hooks = [
            'id="vehicle-map"',
            f'data-positions-url="{reverse("vehicles:map_positions")}"',
            f'data-tiles-url="{DEFAULT_MAP_TILE_URL}"',
            f'data-tiles-attribution="{DEFAULT_MAP_TILE_ATTRIBUTION}"',
            f'data-default-lat="{DEFAULT_MAP_LATITUDE}"',
            f'data-default-lng="{DEFAULT_MAP_LONGITUDE}"',
            f'data-default-zoom="{DEFAULT_MAP_ZOOM}"',
            "vehicles/leaflet/leaflet.css",
            "vehicles/leaflet/leaflet.js",
            "vehicles/map.css",
            "vehicles/map.js",
            'id="vehicle-map-filter"',
            'name="period"',
            f'name="track" value="{self.car.pk}"',
        ]
        hooks += [f'<option value="{value}">' for value in ("1", "6", "24", "168")]
        for hook in hooks:
            self.assertContains(page, hook)
        self.assertIn("https://tile.openstreetmap.org", page["Content-Security-Policy"])
        self.assertNotIn("tile.openstreetmap.org", self.client.get("/")["Content-Security-Policy"])

    def test_custom_map_and_geozone_preferences_via_settings_view_and_dynamic_csp(self):
        settings_url = reverse("vehicles:map_settings")
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(settings_url).status_code, 403)

        self.client.force_login(self.staff)
        instance_settings = self.client.get(reverse("core:settings_instance"))
        self.assertContains(instance_settings, settings_url)

        post_response = self.client.post(
            settings_url,
            {
                "map__tile_url": (
                    "https://cache.kartverket.no/v1/wmts/1.0.0/topo/default/webmercator/{z}/{y}/{x}.png"
                ),
                "map__tile_attribution": "© Kartverket",
                "map__sea_tile_url": "https://sea.example.org/{z}/{x}/{y}.png",
                "map__default_latitude": "59.9139",
                "map__default_longitude": "10.7522",
                "map__default_zoom": "10",
                "map__geozone_latitude": "60.387",
                "map__geozone_longitude": "5.298",
                "map__geozone_radius_meters": "500",
            },
        )
        self.assertRedirects(post_response, settings_url)
        self.assertEqual(map_sea_tile_url(), "https://sea.example.org/{z}/{x}/{y}.png")
        self.assertIsNotNone(geozone())

        invalid_response = self.client.post(
            settings_url,
            {
                "map__tile_url": "https://tiles.example.org/{z}/{x}/{y}.png",
                "map__tile_attribution": "",
                "map__sea_tile_url": "",
                "map__default_latitude": "999",
                "map__default_longitude": "10.0",
                "map__default_zoom": "25",
                "map__geozone_latitude": "999",
                "map__geozone_longitude": "5.298",
                "map__geozone_radius_meters": "300",
            },
        )
        self.assertEqual(invalid_response.status_code, 200)
        self.assertEqual(map_default_zoom(), 10)

        self.client.force_login(self.booker)
        with translation.override("de"):
            page = self.client.get(reverse("vehicles:map"))
            self.assertContains(page, 'data-tiles-url="https://cache.kartverket.no/')
            self.assertContains(page, 'data-tiles-attribution="© Kartverket"')
            self.assertContains(page, 'data-default-lat="59.9139"')
            self.assertContains(page, 'data-default-lng="10.7522"')
            self.assertContains(page, 'data-default-zoom="10"')
            self.assertIn("https://cache.kartverket.no", page["Content-Security-Policy"])
            self.assertNotIn("tile.openstreetmap.org", page["Content-Security-Policy"])

        preferences = global_preferences_registry.manager()
        preferences["map__tile_url"] = "https://{s}.tiles.example.test/{z}/{x}/{y}.png"
        page = self.client.get(reverse("vehicles:map"))
        self.assertIn("https://*.tiles.example.test", page["Content-Security-Policy"])

    def test_the_feed_has_each_visible_vehicles_position_and_track(self):
        now = timezone.now()
        fix(self.car.sender, now - timedelta(minutes=30), 60.2)
        fix(self.car.sender, now, 60.3)
        VehicleTracker.objects.create(imei=self.car.sender, recorded_at=now - timedelta(minutes=1))
        self.client.force_login(self.booker)
        data = self.feed(now - timedelta(hours=1))
        car, boat = str(self.car.pk), str(self.boat.pk)
        self.assertEqual(data["positions"][car], [60.3, 10.75, milliseconds(now)])
        self.assertEqual(
            data["tracks"][car],
            [
                [60.2, 10.75, milliseconds(now - timedelta(minutes=30))],
                [60.3, 10.75, milliseconds(now)],
            ],
        )
        self.assertIsNone(data["positions"][boat])
        self.assertEqual(data["tracks"][boat], [])
        self.assertEqual(self.feed()["tracks"][car], [])

        self.client.force_login(self.viewer)
        assign_perm("vehicles.view_position_vehicle", self.viewer)
        self.assertEqual(self.feed()["positions"], {})
        assign_perm("vehicles.view_vehicle", self.viewer)
        self.assertEqual(set(self.feed()["positions"]), self.every_vehicle())

    def test_tracks_run_from_the_start_until_now_and_reach_back_at_most_eight_days(self):
        now = timezone.now()
        fix(self.car.sender, now - timedelta(days=9), 59.9)
        fix(self.car.sender, now - timedelta(days=1), 60.1)
        fix(self.car.sender, now - timedelta(hours=2), 60.2)
        fix(self.car.sender, now, 60.3)
        self.client.force_login(self.booker)
        self.assertEqual(self.track(now - timedelta(hours=3)), [60.2, 60.3])
        self.assertEqual(self.track(now - timedelta(days=2)), [60.1, 60.2, 60.3])
        self.assertEqual(self.track(now - timedelta(days=30)), [60.1, 60.2, 60.3])
        self.assertEqual(self.track(now + timedelta(hours=1)), [])

    def test_bad_input_is_ignored_rather_than_an_error(self):
        fix(self.car.sender, timezone.now(), 60.3)
        self.client.force_login(self.booker)
        for value in ("abc", "", "1e3", "99999999999999999999", "-99999999999999999", "2026-10-01"):
            self.assertEqual(self.track(**{"from": value}), [])
        self.assertEqual(self.track(**{"from": "-62135596800001"}), [])
        for value in ("0", "-62135596800000"):
            self.assertEqual(self.track(**{"from": value}), [60.3])

    def test_where_a_vehicle_is_asks_its_own_permission(self):
        self.assertEqual(self.client.get(reverse("vehicles:map")).status_code, 302)

        self.client.force_login(self.viewer)
        assign_perm("vehicles.view_vehicle", self.viewer)
        self.assertNotContains(self.client.get("/"), reverse("vehicles:map"))
        self.assertNotContains(
            self.client.get(reverse("vehicles:vehicle_list")), reverse("vehicles:map")
        )
        self.assertEqual(self.client.get(reverse("vehicles:map")).status_code, 403)
        self.assertEqual(self.client.get(reverse("vehicles:map_positions")).status_code, 403)
        assign_perm("vehicles.view_position_vehicle", self.viewer)
        page = self.client.get(reverse("vehicles:map"))
        self.assertContains(page, f'name="track" value="{self.car.pk}"')
        self.assertContains(self.client.get("/"), reverse("vehicles:map"))
        self.assertEqual(set(self.feed()["positions"]), self.every_vehicle())

    def test_a_vehicle_name_is_text_on_the_page(self):
        self.car.name = "<b>Unit 51</b>"
        self.car.save(update_fields=["name"])
        self.client.force_login(self.booker)
        page = self.client.get(reverse("vehicles:map"))
        self.assertContains(page, "&lt;b&gt;Unit 51&lt;/b&gt;")
        self.assertNotContains(page, "<b>Unit 51</b>")

    def test_a_boat_is_placed_by_its_ais_fix_and_never_geocoded(self):
        self.boat.sender = "257790190"
        self.boat.save(update_fields=["sender"])
        fix(self.boat.sender, timezone.now(), 59.9139, 10.7522)
        self.client.force_login(self.booker)
        with mock.patch("ephios_vehicles.models.requests.get") as untouched:
            position = self.feed()["positions"][str(self.boat.pk)]
            untouched.assert_not_called()
        self.assertEqual(position[:2], [59.9139, 10.7522])

    def test_group_permission_field_assigns_and_removes_view_position_vehicle(self):
        group = Group.objects.create(name="Dispatchers")
        form = GroupForm(instance=group)
        self.assertIn("vehicle_position_view", form.fields)
        self.assertFalse(form.fields["vehicle_position_view"].initial)

        save_form = GroupForm(
            data={"name": "Dispatchers", "vehicle_position_view": True},
            instance=group,
        )
        self.assertTrue(save_form.is_valid(), save_form.errors)
        save_form.save()
        self.assertTrue(
            group.permissions.filter(
                content_type__app_label="vehicles", codename="view_position_vehicle"
            ).exists()
        )

        revoke_form = GroupForm(
            data={"name": "Dispatchers", "vehicle_position_view": False},
            instance=group,
        )
        self.assertTrue(revoke_form.is_valid(), revoke_form.errors)
        revoke_form.save()
        self.assertFalse(
            group.permissions.filter(
                content_type__app_label="vehicles", codename="view_position_vehicle"
            ).exists()
        )

    def test_geozone_monitoring_is_a_noop_when_unconfigured(self):
        fix(self.car.sender, timezone.now(), 60.5, 5.5)
        report_vehicles(None)
