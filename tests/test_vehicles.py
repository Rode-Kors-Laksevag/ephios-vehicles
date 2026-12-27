from io import BytesIO
from tempfile import TemporaryDirectory

from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from ephios.core.models import UserProfile
from ephios_vehicles.models import Vehicle
from tests.conftest import VehicleTestCase, enable_vehicles_plugin, grant


def photo_upload(size=(2400, 1800)):
    content = BytesIO()
    Image.new("RGB", size, "red").save(content, "JPEG")
    return SimpleUploadedFile("Vehicle 51.jpg", content.getvalue(), content_type="image/jpeg")


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class VehicleTests(VehicleTestCase):
    def test_changing_a_vehicle_is_one_capability_and_adding_one_is_another(self):
        readings = (self.car.mileage, self.car.fuel)
        self.client.force_login(self.booker)
        response = self.client.post(
            reverse("vehicles:vehicle_edit", args=[self.car.pk]),
            {
                "name": "Vehicle 51",
                "type": "car",
                "model": "",
                "registration": "",
                "sender": self.car.sender,
                "mileage": 78412,
                "fuel": 62,
            },
        )
        self.assertRedirects(response, reverse("vehicles:vehicle_list"))
        self.car.refresh_from_db()
        # The readings come from the tracker while IMEI is set, so a typed one is ignored.
        self.assertEqual(
            (self.car.name, self.car.mileage, self.car.fuel), ("Vehicle 51", *readings)
        )
        # Changing a vehicle does not add one.
        self.assertEqual(self.client.get(reverse("vehicles:vehicle_create")).status_code, 403)

    def test_managers_add_a_photo_that_everyone_allowed_can_see(self):
        manager = UserProfile.objects.create(
            email="photographer@example.test", display_name="Photographer"
        )
        group = Group.objects.create(name="Photographers")
        grant(group, "vehicles.view_vehicle", "vehicles.add_vehicle", "vehicles.change_vehicle")
        manager.groups.add(group)
        self.client.force_login(manager)
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            response = self.client.post(
                reverse("vehicles:vehicle_edit", args=[self.car.pk]),
                {
                    "name": self.car.name,
                    "type": self.car.type,
                    "model": "",
                    "registration": "",
                    "mileage": 1,
                    "fuel": 50,
                    "photo": photo_upload(),
                },
            )
            self.assertRedirects(response, reverse("vehicles:vehicle_list"))
            self.car.refresh_from_db()
            # The stored photo is the upload scaled down, not the camera-sized original.
            with Image.open(self.car.photo.path) as img:
                self.assertEqual(img.size, (1000, 750))
            self.assertContains(self.client.get(reverse("vehicles:vehicle_list")), self.car.photo_url)
            self.client.force_login(self.booker)
            photo = self.client.get(reverse("vehicles:vehicle_photo", args=[self.car.pk]))
            self.assertEqual(photo.status_code, 200)
            photo.close()
            # Changing a vehicle is one capability, so a booker who holds it sees the whole form.
            self.assertIn(
                "photo",
                self.client
                .get(reverse("vehicles:vehicle_edit", args=[self.car.pk]))
                .context["form"]
                .fields,
            )
            self.client.force_login(self.viewer)
            self.assertEqual(
                self.client.get(reverse("vehicles:vehicle_photo", args=[self.car.pk])).status_code,
                403,
            )

    def test_a_sideways_phone_photo_is_stored_upright(self):
        # A phone held upright saves a landscape picture that says to turn it a quarter clockwise.
        exif = Image.Exif()
        exif[0x0112] = 6
        content = BytesIO()
        Image.new("RGB", (2400, 1800), "red").save(content, "JPEG", exif=exif)
        self.client.force_login(self.booker)
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            response = self.client.post(
                reverse("vehicles:vehicle_edit", args=[self.car.pk]),
                {
                    "name": self.car.name,
                    "type": self.car.type,
                    "model": "",
                    "registration": "",
                    "mileage": 1,
                    "fuel": 50,
                    "photo": SimpleUploadedFile(
                        "Vehicle 51.jpg", content.getvalue(), content_type="image/jpeg"
                    ),
                },
            )
            self.assertRedirects(response, reverse("vehicles:vehicle_list"))
            self.car.refresh_from_db()
            with Image.open(self.car.photo.path) as stored:
                self.assertEqual((stored.format, stored.size), ("JPEG", (750, 1000)))

    def test_a_replaced_or_deleted_photo_leaves_no_file_behind(self):
        manager = UserProfile.objects.create(email="garage@example.test", display_name="Garage")
        group = Group.objects.create(name="Garage")
        grant(group, "vehicles.view_vehicle", "vehicles.change_vehicle", "vehicles.delete_vehicle")
        manager.groups.add(group)
        self.client.force_login(manager)
        vehicle = Vehicle.objects.create(name="Vehicle 99", sender="")
        edit = reverse("vehicles:vehicle_edit", args=[vehicle.pk])
        data = {"name": vehicle.name, "type": vehicle.type, "model": "", "registration": ""}
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(edit, {**data, "photo": photo_upload()})
            vehicle.refresh_from_db()
            first = vehicle.photo.name
            self.assertTrue(vehicle.photo.storage.exists(first))
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(edit, {**data, "photo": photo_upload((800, 600))})
            vehicle.refresh_from_db()
            self.assertNotEqual(vehicle.photo.name, first)
            self.assertFalse(vehicle.photo.storage.exists(first))
            second = vehicle.photo.name
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(reverse("vehicles:vehicle_delete", args=[vehicle.pk]))
            self.assertFalse(Vehicle.objects.filter(pk=vehicle.pk).exists())
            self.assertFalse(vehicle.photo.storage.exists(second))

    def test_a_vehicle_without_a_photo_has_none_to_serve(self):
        self.client.force_login(self.booker)
        self.assertEqual(
            self.client.get(reverse("vehicles:vehicle_photo", args=[self.boat.pk])).status_code, 404
        )

    def test_access_requires_the_group_permission(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("vehicles:vehicle_list")).status_code, 403)
        self.assertNotContains(
            self.client.get(reverse("core:event_list")), reverse("vehicles:vehicle_list")
        )

    def test_empty_vehicle_list_omits_placeholder_and_puts_private_car_first(self):
        Vehicle.objects.all().delete()
        self.client.force_login(self.booker)
        response = self.client.get(reverse("vehicles:vehicle_list"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "No vehicles yet.")
        self.assertContains(response, "Private car")


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class VehicleEditPageTests(TestCase):
    def setUp(self):
        enable_vehicles_plugin()
        self.user = UserProfile.objects.create(
            email="stock@example.test", display_name="Stock", is_superuser=True
        )

    def test_vehicle_edit_page_has_no_documents_and_history_button(self):
        vehicle = Vehicle.objects.create(name="Response vehicle")
        self.client.force_login(self.user)
        page = self.client.get(reverse("vehicles:vehicle_edit", args=[vehicle.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Documents and history")
