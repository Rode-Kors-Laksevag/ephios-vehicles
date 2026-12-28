import json
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import Group
from django.contrib.staticfiles import finders
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone, translation
from guardian.shortcuts import assign_perm

from ephios.core.forms.users import GroupForm
from ephios.core.models import UserProfile
from ephios_vehicles.models import Geozone, MapProvider, Vehicle, VehicleTracker
from ephios_vehicles.receivers import report_vehicles
from ephios_vehicles.views.map import (
    geozone,
    map_config_for,
    map_default_center,
    map_default_zoom,
    map_tile_origin,
    map_tile_origins,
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


def extract_json_script(response, script_id):
    pattern = rf'<script id="{re.escape(script_id)}" type="application/json">(.*?)</script>'
    match = re.search(pattern, response.content.decode(), re.DOTALL)
    assert match is not None, f"Missing json_script #{script_id}"
    return json.loads(match.group(1))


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
            "vehicles/map_layers.js",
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
        self.assertEqual(map_default_center(), (None, None))
        self.assertIsNone(map_default_zoom())
        self.assertIsNone(geozone())
        self.assertEqual(map_tile_origins(), [])
        self.assertEqual(
            map_tile_origin("https://{s}.tile.example.org/{z}/{x}/{y}.png"),
            "https://*.tile.example.org",
        )
        self.assertEqual(map_tile_origin("javascript:alert(1)"), "")
        layers_js = open(finders.find("vehicles/map_layers.js"), encoding="utf-8").read()
        self.assertIn("escapeHtml", layers_js)
        self.assertIn("textContent = zone.name", layers_js)

    def test_map_settings_blank_by_default(self):
        settings_url = reverse("vehicles:map_settings")
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(settings_url).status_code, 403)

        self.client.force_login(self.staff)
        instance_settings = self.client.get(reverse("core:settings_instance"))
        self.assertContains(instance_settings, settings_url)

        page = self.client.get(settings_url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, reverse("vehicles:mapprovider_create"))
        self.assertContains(page, reverse("vehicles:geozone_create"))
        self.assertContains(page, "No map providers configured")
        self.assertContains(page, "No geozones configured")
        self.assertNotContains(page, "tile.openstreetmap.org")
        self.assertNotContains(page, "kartverket.no")
        self.assertNotContains(page, "51.1657")

    def test_mapprovider_crud_and_exclusive_defaults(self):
        self.client.force_login(self.staff)
        create_url = reverse("vehicles:mapprovider_create")
        settings_url = reverse("vehicles:map_settings")

        # Reject unsafe or malformed tile URLs
        for bad_url in (
            "javascript:alert(1)",
            "data:image/png;base64,abc",
            "https://tiles.example.test/{z}/{x}/{y}.png; script-src 'unsafe-inline'",
            "https://a.example.test,b.test/{z}/{x}/{y}.png",
            "https://{s}/{z}/{x}/{y}.png",
            "https://user:pass@tiles.example.test/{z}/{x}/{y}.png",
            "https://a{s}.example.test/{z}/{x}/{y}.png",
            "not-a-url",
        ):
            bad = self.client.post(
                create_url,
                {
                    "name": "Bad",
                    "tile_url": bad_url,
                    "layer_type": MapProvider.LayerType.BASE,
                    "min_zoom": 0,
                    "max_zoom": 18,
                    "is_active": True,
                },
            )
            self.assertEqual(bad.status_code, 200, bad_url)
            self.assertEqual(MapProvider.objects.count(), 0, bad_url)
            self.assertEqual(map_tile_origin(bad_url), "", bad_url)

        # Reject overlay marked as default
        bad_overlay = self.client.post(
            create_url,
            {
                "name": "Radar",
                "tile_url": "https://radar.example.test/{z}/{x}/{y}.png",
                "layer_type": MapProvider.LayerType.OVERLAY,
                "min_zoom": 0,
                "max_zoom": 18,
                "is_default_map": True,
                "is_active": True,
            },
        )
        self.assertEqual(bad_overlay.status_code, 200)
        self.assertEqual(MapProvider.objects.count(), 0)

        # Create first base provider as default for map
        resp1 = self.client.post(
            create_url,
            {
                "name": "Topo",
                "tile_url": "https://topo.example.test/{z}/{x}/{y}.png",
                "attribution": "Topo Inc",
                "layer_type": MapProvider.LayerType.BASE,
                "subdomains": "abc",
                "min_zoom": 2,
                "max_zoom": 18,
                "is_default_map": True,
                "is_default_boat": False,
                "is_active": True,
            },
        )
        self.assertRedirects(resp1, settings_url)
        topo = MapProvider.objects.get(name="Topo")
        self.assertTrue(topo.is_default_map)

        # Creating second base provider with is_default_map clears the first
        resp2 = self.client.post(
            create_url,
            {
                "name": "Satellite",
                "tile_url": "https://sat.example.test/{z}/{x}/{y}.png",
                "attribution": "Sat Co",
                "layer_type": MapProvider.LayerType.BASE,
                "min_zoom": 0,
                "max_zoom": 19,
                "is_default_map": True,
                "is_default_boat": True,
                "is_active": True,
            },
        )
        self.assertRedirects(resp2, settings_url)
        topo.refresh_from_db()
        sat = MapProvider.objects.get(name="Satellite")
        self.assertFalse(topo.is_default_map)
        self.assertTrue(sat.is_default_map)
        self.assertTrue(sat.is_default_boat)

        # Edit provider
        edit_url = reverse("vehicles:mapprovider_edit", args=[topo.pk])
        edit_resp = self.client.post(
            edit_url,
            {
                "name": "Topo Updated",
                "tile_url": "https://topo.example.test/{z}/{x}/{y}.png",
                "attribution": "Topo Inc",
                "layer_type": MapProvider.LayerType.BASE,
                "subdomains": "abc",
                "min_zoom": 2,
                "max_zoom": 18,
                "is_default_map": False,
                "is_default_boat": False,
                "is_active": True,
            },
        )
        self.assertRedirects(edit_resp, settings_url)
        topo.refresh_from_db()
        self.assertEqual(topo.name, "Topo Updated")

        # Delete provider
        del_url = reverse("vehicles:mapprovider_delete", args=[topo.pk])
        self.assertEqual(self.client.get(del_url).status_code, 200)
        self.assertRedirects(self.client.post(del_url), settings_url)
        self.assertFalse(MapProvider.objects.filter(pk=topo.pk).exists())

    def test_geozone_crud_and_multi_zone_query(self):
        self.client.force_login(self.staff)
        create_url = reverse("vehicles:geozone_create")
        settings_url = reverse("vehicles:map_settings")

        # Invalid coordinate rejected
        invalid = self.client.post(
            create_url,
            {
                "name": "Bad Zone",
                "latitude": "999",
                "longitude": "5.3",
                "radius_meters": "300",
                "is_active": True,
                "show_on_map": True,
            },
        )
        self.assertEqual(invalid.status_code, 200)
        self.assertEqual(Geozone.objects.count(), 0)

        # Create two geozones (one active, one inactive)
        self.assertRedirects(
            self.client.post(
                create_url,
                {
                    "name": "Main Station",
                    "latitude": "60.387",
                    "longitude": "5.298",
                    "radius_meters": "500",
                    "is_active": True,
                    "show_on_map": True,
                },
            ),
            settings_url,
        )
        self.assertRedirects(
            self.client.post(
                create_url,
                {
                    "name": "North Boathouse",
                    "latitude": "60.500",
                    "longitude": "5.400",
                    "radius_meters": "400",
                    "is_active": False,
                    "show_on_map": True,
                },
            ),
            settings_url,
        )
        main = Geozone.objects.get(name="Main Station")
        boathouse = Geozone.objects.get(name="North Boathouse")

        now = timezone.now()
        at_main = fix("111111111111111", now, 60.387, 5.298)
        at_boathouse = fix("222222222222222", now, 60.500, 5.400)
        away = fix("333333333333333", now, 61.0, 6.0)

        zone_q = geozone()
        self.assertIsNotNone(zone_q)
        matched = set(VehicleTracker.objects.filter(zone_q).values_list("pk", flat=True))
        self.assertEqual(matched, {at_main.pk})

        # Activate second geozone via edit -> both stations match
        self.assertRedirects(
            self.client.post(
                reverse("vehicles:geozone_edit", args=[boathouse.pk]),
                {
                    "name": "North Boathouse",
                    "latitude": "60.500",
                    "longitude": "5.400",
                    "radius_meters": "400",
                    "is_active": True,
                    "show_on_map": True,
                },
            ),
            settings_url,
        )
        matched = set(VehicleTracker.objects.filter(geozone()).values_list("pk", flat=True))
        self.assertEqual(matched, {at_main.pk, at_boathouse.pk})
        self.assertNotIn(away.pk, matched)

        # Delete both -> geozone() returns None
        self.assertRedirects(
            self.client.post(reverse("vehicles:geozone_delete", args=[main.pk])), settings_url
        )
        self.assertRedirects(
            self.client.post(reverse("vehicles:geozone_delete", args=[boathouse.pk])), settings_url
        )
        self.assertIsNone(geozone())

    def test_default_map_view_optional_and_validated(self):
        self.client.force_login(self.staff)
        settings_url = reverse("vehicles:map_settings")

        resp = self.client.post(
            settings_url,
            {
                "map__default_latitude": "59.9139",
                "map__default_longitude": "10.7522",
                "map__default_zoom": "10",
            },
        )
        self.assertRedirects(resp, settings_url)
        self.assertEqual(map_default_center(), (59.9139, 10.7522))
        self.assertEqual(map_default_zoom(), 10)

        # Invalid values rejected and previous values kept
        invalid = self.client.post(
            settings_url,
            {
                "map__default_latitude": "999",
                "map__default_longitude": "10.0",
                "map__default_zoom": "99",
            },
        )
        self.assertEqual(invalid.status_code, 200)
        self.assertEqual(map_default_zoom(), 10)

        # Clearing back to blank works
        cleared = self.client.post(
            settings_url,
            {
                "map__default_latitude": "",
                "map__default_longitude": "",
                "map__default_zoom": "",
            },
        )
        self.assertRedirects(cleared, settings_url)
        self.assertEqual(map_default_center(), (None, None))
        self.assertIsNone(map_default_zoom())

    def test_map_unconfigured_shows_setup_notice(self):
        # Even with an overlay-only provider, there are 0 active base layers -> unconfigured
        MapProvider.objects.create(
            name="Overlay Only",
            tile_url="https://overlay.example.test/{z}/{x}/{y}.png",
            layer_type=MapProvider.LayerType.OVERLAY,
            is_active=True,
        )

        self.client.force_login(self.booker)
        page = self.client.get(reverse("vehicles:map"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "No map provider is configured")
        self.assertNotContains(page, reverse("vehicles:map_settings"))
        self.assertNotContains(page, 'id="vehicle-map"')
        self.assertNotIn("tile.openstreetmap.org", page["Content-Security-Policy"])

        # Staff user with map permission gets a direct link to Settings -> Map
        assign_perm("vehicles.view_position_vehicle", self.staff)
        self.client.force_login(self.staff)
        staff_page = self.client.get(reverse("vehicles:map"))
        self.assertContains(staff_page, reverse("vehicles:map_settings"))

    def test_map_multi_provider_csp_and_fallback(self):
        base1 = MapProvider.objects.create(
            name="Topo",
            tile_url="https://{s}.topo.example.test/{z}/{x}/{y}.png",
            attribution="© Topo",
            layer_type=MapProvider.LayerType.BASE,
            subdomains="abc",
            min_zoom=3,
            max_zoom=18,
            is_default_map=True,
            is_active=True,
        )
        base2 = MapProvider.objects.create(
            name="Photo",
            tile_url="https://photo.example.test/{z}/{x}/{y}.png",
            attribution="© Photo",
            layer_type=MapProvider.LayerType.BASE,
            is_active=True,
        )
        MapProvider.objects.create(
            name="Weather",
            tile_url="https://weather.example.test/{z}/{x}/{y}.png",
            layer_type=MapProvider.LayerType.OVERLAY,
            is_active=True,
        )
        Geozone.objects.create(
            name="Base", latitude=60.387, longitude=5.298, radius_meters=500, show_on_map=True
        )
        Geozone.objects.create(
            name="Hidden", latitude=60.4, longitude=5.3, radius_meters=200, show_on_map=False
        )

        self.client.force_login(self.booker)
        with translation.override("de"):
            page = self.client.get(reverse("vehicles:map"))
        self.assertContains(page, 'id="vehicle-map"')
        self.assertContains(page, f'data-positions-url="{reverse("vehicles:map_positions")}"')
        self.assertContains(page, f'name="track" value="{self.car.pk}"')
        self.assertIn("https://*.topo.example.test", page["Content-Security-Policy"])
        self.assertIn("https://photo.example.test", page["Content-Security-Policy"])
        self.assertIn("https://weather.example.test", page["Content-Security-Policy"])
        self.assertNotIn("topo.example.test", self.client.get("/")["Content-Security-Policy"])

        config = extract_json_script(page, "vehicle-map-config")
        self.assertEqual(config["default_provider_id"], base1.pk)
        self.assertEqual([p["name"] for p in config["base_layers"]], ["Photo", "Topo"])
        self.assertEqual([p["name"] for p in config["overlays"]], ["Weather"])
        self.assertEqual(len(config["geozones"]), 1)
        self.assertEqual(config["geozones"][0]["name"], "Base")

        # Deactivating default base provider falls back to remaining active base provider
        base1.is_active = False
        base1.save(update_fields=["is_active"])
        fallback_config = map_config_for("map")
        self.assertEqual(fallback_config["default_provider_id"], base2.pk)
        self.assertEqual([p["id"] for p in fallback_config["base_layers"]], [base2.pk])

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
        MapProvider.objects.create(
            name="Base",
            tile_url="https://tiles.example.test/{z}/{x}/{y}.png",
            layer_type=MapProvider.LayerType.BASE,
            is_active=True,
        )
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
        MapProvider.objects.create(
            name="Base",
            tile_url="https://tiles.example.test/{z}/{x}/{y}.png",
            layer_type=MapProvider.LayerType.BASE,
            is_active=True,
        )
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
