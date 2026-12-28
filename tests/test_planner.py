from datetime import timedelta
from unittest import mock

from django.urls import reverse
from django.utils import timezone

from ephios.core.models import QualificationGrant
from ephios_vehicles.models import CrewRole, MapProvider
from tests.test_boat_mode import PERMISSIONS, BoatModeTestCase
from tests.test_map import extract_json_script
from tests.test_positions import ais_feed

SHIP = b'data: {"type":"Feature","properties":{"mmsi":257000000}}'


class PlannerTests(BoatModeTestCase):
    def test_every_boat_crew_role_opens_the_planner_without_opendrift(self):
        box = {"bbox": "5,60,6,61"}
        for role in CrewRole:
            with self.subTest(role=role):
                crew = self.member(f"{role.value}@example.test", str(role.label), *PERMISSIONS)
                self.qualify(crew, role)
                self.client.force_login(crew)
                boat_page = self.client.get(self.url("boat"))
                self.assertContains(boat_page, self.url("boat_planner"))
                self.assertNotContains(boat_page, self.url("boat_opendrift"))
                page = self.client.get(self.url("boat_planner"))
                self.assertContains(page, "Oppdragsplanlegger")
                self.assertContains(page, 'id="op-map"')
                self.assertContains(page, "No map provider is configured yet.")
                self.assertNotIn("kartverket.no", page["Content-Security-Policy"])
                self.assertNotContains(page, "opendrift-form")
                with mock.patch("ephios_vehicles.models.requests.post"):
                    self.assertEqual(
                        self.client.get(reverse("vehicles:boat_ships"), box).status_code, 204
                    )
                self.assertEqual(self.client.get(self.url("boat_opendrift")).status_code, 403)
                self.assertEqual(
                    self.client.get(
                        reverse("vehicles:boat_opendrift_result", args=["abc"])
                    ).status_code,
                    403,
                )

    def test_planner_and_ships_require_boat_mode_access(self):
        box = {"bbox": "5,60,6,61"}
        self.client.force_login(self.ingrid)
        self.assertEqual(self.client.get(self.url("boat_planner")).status_code, 403)
        self.assertEqual(self.client.get(reverse("vehicles:boat_ships"), box).status_code, 403)
        ola = self.member("ola@example.test", "Ola", *PERMISSIONS)
        self.client.force_login(ola)
        self.assertEqual(self.client.get(self.url("boat_planner")).status_code, 404)
        self.assertEqual(self.client.get(reverse("vehicles:boat_ships"), box).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url("boat_planner")).status_code, 302)
        self.assertEqual(self.client.get(reverse("vehicles:boat_ships"), box).status_code, 302)

    def test_an_expired_grant_still_allows_the_planner_during_a_running_boat_drive(self):
        self.start(self.kurs.pk)
        QualificationGrant.objects.filter(user=self.user).update(
            expires=timezone.now() - timedelta(minutes=1)
        )
        self.assertEqual(self.client.get(self.url("boat_planner")).status_code, 200)
        with mock.patch("ephios_vehicles.models.requests.post"):
            self.assertEqual(
                self.client.get(reverse("vehicles:boat_ships"), {"bbox": "5,60,6,61"}).status_code,
                204,
            )

    def test_the_map_streams_the_ships_barentswatch_reports_in_its_box(self):
        box = {"bbox": "5,60,6,61"}
        with ais_feed(), mock.patch("ephios_vehicles.models.requests.post") as post:
            post.return_value.json.return_value = {"access_token": "token"}
            post.return_value.iter_content.return_value = [SHIP + b"\n\n"]
            stream = self.client.get(reverse("vehicles:boat_ships"), box)
            self.assertEqual(b"".join(stream.streaming_content), SHIP + b"\n\n")
        self.assertEqual(post.call_args.kwargs["json"]["geometry"]["coordinates"][0][2], [6, 61])

    def test_without_a_barentswatch_client_the_map_asks_for_no_ships(self):
        box = {"bbox": "5,60,6,61"}
        with mock.patch("ephios_vehicles.models.requests.post") as post:
            self.assertEqual(self.client.get(reverse("vehicles:boat_ships"), box).status_code, 204)
        post.assert_not_called()

    def test_vehicle_settings_omit_map_fields_and_planner_reads_shared_map_preferences(self):
        url = reverse("vehicles:settings")
        self.assertEqual(self.client.get(url).status_code, 403)
        self.user.is_staff = True
        self.user.save()
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "map_tiles_url")
        self.assertNotContains(page, "map_default_latitude")
        self.assertContains(page, "custom_services__inspection_api_key")
        response = self.client.post(
            url,
            {
                "custom_services__inspection_api_key": "",
                "custom_services__barentswatch_client_id": "",
                "custom_services__barentswatch_client_secret": "",
            },
        )
        self.assertRedirects(response, url)

        custom_tiles = "https://sea.example.test/{z}/{x}/{y}.png"
        sea = MapProvider.objects.create(
            name="Sea Chart",
            tile_url=custom_tiles,
            attribution="© Sea",
            layer_type=MapProvider.LayerType.BASE,
            is_default_boat=True,
            is_active=True,
        )
        MapProvider.objects.create(
            name="Land",
            tile_url="https://land.example.test/{z}/{x}/{y}.png",
            layer_type=MapProvider.LayerType.BASE,
            is_default_map=True,
            is_active=True,
        )
        map_url = reverse("vehicles:map_settings")
        map_response = self.client.post(
            map_url,
            {
                "map__default_latitude": "60.39",
                "map__default_longitude": "5.32",
                "map__default_zoom": "12",
            },
        )
        self.assertRedirects(map_response, map_url)
        planner = self.client.get(self.url("boat_planner"))
        self.assertNotContains(planner, "No map provider is configured yet.")
        config = extract_json_script(planner, "boat-map-config")
        self.assertEqual(config["default_lat"], 60.39)
        self.assertEqual(config["default_lng"], 5.32)
        self.assertEqual(config["default_provider_id"], sea.pk)
        self.assertIn("https://sea.example.test", planner["Content-Security-Policy"])
        self.assertIn("https://land.example.test", planner["Content-Security-Policy"])

    def test_vehicle_settings_saves_booking_drive_and_crew_bindings(self):
        from dynamic_preferences.registries import global_preferences_registry
        from ephios.core.models import Qualification, QualificationCategory
        from ephios_vehicles.models import BookingType, DriveType

        self.user.is_staff = True
        self.user.save()
        url = reverse("vehicles:settings")
        booking_type = BookingType.objects.create(name="Shift res")
        inspection_type = BookingType.objects.create(name="EU-kontroll")
        sar_type = DriveType.objects.create(name="SAR Alert")
        qual_cat = QualificationCategory.objects.create(title="Maritime")
        captain_qual = Qualification.objects.create(title="Captain", category=qual_cat)
        bind_response = self.client.post(
            url,
            {
                "custom_services__inspection_api_key": "",
                "custom_services__barentswatch_client_id": "",
                "custom_services__barentswatch_client_secret": "",
                "shift_booking_type": str(booking_type.pk),
                "inspection_booking_type": str(inspection_type.pk),
                "sar_drive_type": str(sar_type.pk),
                "crew_fartoysjef_qualification": str(captain_qual.pk),
                "crew_nestkommanderende_qualification": "",
                "crew_matros_qualification": "",
            },
        )
        self.assertRedirects(bind_response, url)
        self.assertEqual(BookingType.objects.default_booking_type(), booking_type)
        self.assertEqual(BookingType.objects.inspection_booking_type(), inspection_type)
        self.assertEqual(DriveType.objects.sar_drive_type(), sar_type)
        preferences = global_preferences_registry.manager()
        self.assertEqual(
            preferences.get("internal__vehicles_crew_fartoysjef_qualification", no_cache=True),
            str(captain_qual.pk),
        )
