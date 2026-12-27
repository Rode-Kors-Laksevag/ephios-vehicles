import sys
import time
import unittest
from unittest import mock

from django.utils import timezone

from ephios_vehicles import drift
from ephios_vehicles.views.opendrift import PIW, SETTINGS
from tests.test_boat_mode import BoatModeTestCase


class OpenDriftTests(BoatModeTestCase):
    def setUp(self):
        super().setUp()
        self.user.is_staff = True
        self.user.save()

    def test_only_admins_see_or_open_it(self):
        self.user.is_staff = False
        self.user.save()
        self.assertNotContains(self.client.get(self.url("boat")), self.url("boat_opendrift"))
        self.assertEqual(self.client.get(self.url("boat_opendrift")).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url("boat_opendrift")).status_code, 302)

    def test_graceful_handling_when_opendrift_is_not_installed(self):
        with mock.patch.object(drift, "is_available", return_value=False):
            self.assertContains(self.client.get(self.url("boat")), self.url("boat_opendrift"))
            page = self.client.get(self.url("boat_opendrift"))
            self.assertEqual(page.status_code, 200)
            self.assertContains(page, PIW)
            self.assertContains(page, "ephios-vehicles[sar]")
            self.assertFalse(page.context["opendrift_available"])
            post = self.client.post(self.url("boat_opendrift"), {})
            self.assertEqual(post.status_code, 503)
            self.assertIn("ephios-vehicles[sar]", post.json()["error"])

    def test_admins_open_it_with_drifty_settings_when_available(self):
        fake_spec = {
            key: {"type": "float", "description": key, "default": 0.0, "min": 0.0, "max": 100.0}
            for key in SETTINGS
        }
        fake_spec["general:coastline_action"] = {
            "type": "enum",
            "description": "coastline",
            "default": "stranding",
            "enum": ["stranding", "previous"],
        }
        with (
            mock.patch.object(drift, "is_available", return_value=True),
            mock.patch(
                "ephios_vehicles.views.opendrift.leeway",
                return_value=(fake_spec, ["https://thredds.met.no/example"]),
            ),
        ):
            self.assertContains(self.client.get(self.url("boat")), self.url("boat_opendrift"))
            page = self.client.get(self.url("boat_opendrift"))
            self.assertContains(page, PIW)
            self.assertContains(page, "seed:jibe_probability")
            self.assertContains(page, "thredds.met.no")
            invalid = self.client.post(self.url("boat_opendrift"), {})
            self.assertEqual(invalid.status_code, 400)
            self.assertNotIn("* ", invalid.json()["error"])

    @unittest.skipUnless(drift.is_available(), "optional SAR dependency opendrift is not installed")
    def test_a_run_draws_the_opendrift_plot_and_animation(self):
        now = timezone.localtime()
        started = self.client.post(
            self.url("boat_opendrift"),
            {
                "seed:number": 10,
                "environment:constant:x_wind": 10,
                "environment:constant:y_wind": 0,
                "environment:constant:x_sea_water_velocity": 0.5,
                "environment:constant:y_sea_water_velocity": 0,
                "general:time_step_output_minutes": 60,
                "object_type": PIW,
                "lat": 60.0,
                "lon": 4.5,
                "radius": 100,
                "time_0": now.strftime("%Y-%m-%d"),
                "time_1": now.strftime("%H:%M"),
                "hours": 1,
                "direction": "forwards",
                "forcing": "",
            },
        ).json()
        for _ in range(300):
            if result := self.client.get(started["url"]).json():
                break
            time.sleep(0.2)
        self.assertTrue(result["plot"].startswith("data:image/png;base64,"), result.get("error"))
        self.assertTrue(result["animation"].startswith("data:image/gif;base64,"))
        self.assertIsNone(sys.modules.get("opendrift"))
