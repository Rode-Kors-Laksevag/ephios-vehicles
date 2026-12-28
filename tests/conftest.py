from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from threading import Barrier

import pytest
from django.contrib.auth.models import Group
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connections
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone, translation
from dynamic_preferences.registries import global_preferences_registry
from guardian.shortcuts import assign_perm, remove_perm

from ephios.core.models import Event, EventType, Shift, UserProfile
from ephios.core.signals import provide_dynamic_settings
from ephios_vehicles.models import Booking, BookingType, DriveType, Vehicle, VehicleBooking
from ephios_vehicles.views.drive import DriveEndView


@contextmanager
def provide_credentials(**values):
    """Temporarily provide external service credentials via stock provide_dynamic_settings."""

    def receiver(sender, name, **kwargs):
        return values.get(name)

    receiver.__module__ = "ephios_vehicles.receivers"
    provide_dynamic_settings.connect(receiver, weak=False)
    try:
        yield values
    finally:
        provide_dynamic_settings.disconnect(receiver)


def grant(group, *permissions):
    for permission in permissions:
        assign_perm(permission, group)


@contextmanager
def only(*modules):
    preferences = global_preferences_registry.manager()
    before = preferences["general__enabled_plugins"]
    preferences["general__enabled_plugins"] = list(modules)
    cache.clear()
    try:
        yield
    finally:
        preferences["general__enabled_plugins"] = before
        cache.clear()


def enable_vehicles_plugin():
    preferences = global_preferences_registry.manager()
    enabled = list(preferences["general__enabled_plugins"])
    if "ephios_vehicles" not in enabled:
        enabled.append("ephios_vehicles")
        preferences["general__enabled_plugins"] = enabled
    cache.clear()


@pytest.fixture(autouse=True)
def _test_settings(settings):
    """Disable django-compressor, use fast password hashing, and force English in tests."""
    settings.COMPRESS_ENABLED = False
    settings.COMPRESS_PRECOMPILERS = ()
    settings.LANGUAGE_CODE = "en"
    settings.LANGUAGES = [("en", "English")]
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    settings.SECURE_SSL_REDIRECT = False
    if "testserver" not in settings.ALLOWED_HOSTS:
        settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "testserver"]
    with translation.override("en"):
        yield


@pytest.fixture(autouse=True)
def _enable_vehicles(request):
    """Ensure ephios_vehicles is enabled whenever a test uses the database."""
    if "django_db_setup" in request.fixturenames or (
        getattr(request.node, "cls", None) is not None
        and issubclass(request.node.cls, (TestCase, TransactionTestCase))
    ):
        enable_vehicles_plugin()
    yield
    cache.clear()


def seed_default_types():
    """Seed standard booking and driving types and link internal preferences."""
    booking_type, _ = BookingType.objects.get_or_create(
        name="Booking",
        driving=False,
        defaults={"color": "#014065"},
    )
    BookingType.objects.get_or_create(
        name="Unavailable",
        driving=False,
        defaults={"color": "#990226"},
    )
    maintenance_type, _ = BookingType.objects.get_or_create(
        name="Maintenance",
        driving=False,
        defaults={"color": "#dbb006"},
    )
    DriveType.objects.get_or_create(
        name="Course",
        driving=True,
        defaults={"icon": "graduation-cap"},
    )
    DriveType.objects.get_or_create(
        name="First aid duty",
        driving=True,
        defaults={"icon": "shield-alt"},
    )
    sar_type, _ = DriveType.objects.get_or_create(
        name="SAR MISSION",
        driving=True,
        defaults={"icon": "satellite-dish"},
    )
    preferences = global_preferences_registry.manager()
    preferences["internal__vehicles_shift_booking_type"] = str(booking_type.pk)
    preferences["internal__vehicles_inspection_booking_type"] = str(maintenance_type.pk)
    preferences["internal__vehicles_sar_drive_type"] = str(sar_type.pk)
    cache.clear()
    return booking_type, maintenance_type, sar_type


def derived(entry):
    """The label -> [old, new] changes a derived-fields recorder put on a log entry."""
    return next(
        record["data"]["changes"]
        for record in entry.data.values()
        if isinstance(record, dict) and record.get("slug") == "derived-fields"
    )


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class VehicleTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        enable_vehicles_plugin()
        seed_default_types()
        cls.booker = UserProfile.objects.create(email="booker@example.test", display_name="Booker")
        group = Group.objects.create(name="Bookers")
        grant(
            group,
            "vehicles.view_vehicle",
            "vehicles.view_position_vehicle",
            "vehicles.change_vehicle",
            "vehicles.view_booking",
            "vehicles.add_booking",
            "vehicles.add_vehicle_log",
            "vehicles.change_vehicle_booking",
        )
        cls.booker.groups.add(group)
        cls.viewer = UserProfile.objects.create(email="viewer@example.test", display_name="Viewer")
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

    def data(self, start, hours=2, **kwargs):
        end = start + timedelta(hours=hours)
        default_type = BookingType.objects.default_booking_type()
        return {
            "vehicle": self.car.pk,
            "type": default_type.pk if default_type else "",
            "title": "First aid duty",
            "start_date": start.date().isoformat(),
            "start_time": start.strftime("%H:%M"),
            "end_date": end.date().isoformat(),
            "end_time": end.strftime("%H:%M"),
            "repeats": "",
            "description": "",
            **kwargs,
        }


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class CapabilityTestCase(TestCase):
    def setUp(self):
        enable_vehicles_plugin()
        seed_default_types()
        self.user = UserProfile.objects.create(
            email="member@example.test", display_name="Member", is_active=True
        )
        self.group = Group.objects.create(name="Crew")
        self.user.groups.add(self.group)
        self.other = UserProfile.objects.create(
            email="other@example.test", display_name="Other", is_active=True
        )
        self.client.force_login(self.user)
        self.vehicle = Vehicle.objects.create(name="Testbil 1", type=Vehicle.CAR, mileage=1000)
        self.sar = DriveType.objects.sar_drive_type()
        self.now = timezone.now()

    def grant(self, *permissions, obj=None):
        for permission in permissions:
            assign_perm(permission, self.group, obj)

    def revoke(self, *permissions, obj=None):
        for permission in permissions:
            remove_perm(permission, self.group, obj)

    def booking_of(self, owner, **kwargs):
        return Booking.objects.create(
            title="Trip",
            booked_by=owner,
            vehicle=self.vehicle,
            starts_at=self.now + timedelta(days=1),
            ends_at=self.now + timedelta(days=1, hours=2),
            **kwargs,
        )

    def sar_drive(self):
        return VehicleBooking.objects.get(drive_type=self.sar)

    def assertAllowed(self, response):
        self.assertIn(response.status_code, (200, 302), response.status_code)

    def assertRefused(self, response):
        self.assertEqual(response.status_code, 403, response.status_code)

    def assertHidden(self, response):
        self.assertEqual(response.status_code, 404, response.status_code)

    def enter_sar_mode(self):
        self.client.get(f"{reverse('vehicles:vehicle_list')}?sar=1")


DRIVING_GRANTS = (
    "vehicles.view_vehicle",
    "vehicles.add_vehicle_log",
    "vehicles.add_booking",
    "vehicles.view_booking",
)


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class DrivingTestCase(TestCase):
    def setUp(self):
        enable_vehicles_plugin()
        seed_default_types()
        self.now = timezone.now()
        self.user = self.driver("driver@example.test")
        self.vehicle = Vehicle.objects.create(name="Rescue 1", mileage=1000)
        self.tracked_car = Vehicle.objects.create(
            name="Tracked 51", type=Vehicle.CAR, sender="350000000000001", mileage=740, fuel=80
        )
        self.client.force_login(self.user)

    def driver(self, email):
        user = UserProfile.objects.create(email=email, display_name=email)
        for permission in DRIVING_GRANTS:
            assign_perm(permission, user)
        return user

    def booking_for(self, vehicle, user):
        return Booking.objects.create(
            title="Transport to the exercise",
            starts_at=self.now - timedelta(hours=1),
            ends_at=self.now + timedelta(hours=3),
            booked_by=user,
            vehicle=vehicle,
        )

    def sar_mode(self):
        self.client.get(f"{reverse('vehicles:vehicle_list')}?sar=1")

    def start(self, **payload):
        sar = DriveType.objects.sar_drive_type()
        if payload.get("vehicle"):
            payload.setdefault("purpose", str(DriveType.objects.get(name="Course").pk))
        if sar and str(payload.get("purpose", "")) == str(sar.pk):
            self.sar_mode()
        return self.client.post(reverse("vehicles:drive_start"), payload)

    def end(self, **payload):
        return self.client.post(reverse("vehicles:drive_end"), payload)


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class SharedResourceTestCase(TestCase):
    def setUp(self):
        enable_vehicles_plugin()
        seed_default_types()
        self.user = UserProfile.objects.create(
            email="planner@example.test", display_name="Planner", is_superuser=True
        )
        self.now = timezone.now().replace(second=0, microsecond=0)
        self.event = Event.objects.create(
            title="Shared event", active=True, type=EventType.objects.create(title="Training")
        )

    def shift(self, start_hours, end_hours):
        start = self.now + timedelta(hours=start_hours)
        end = self.now + timedelta(hours=end_hours)
        return Shift.objects.create(
            event=self.event,
            meeting_time=start,
            start_time=start,
            end_time=end,
            signup_flow_slug="instant_confirmation",
            structure_slug="uniform",
        )


class ConcurrencyTestCase(TransactionTestCase):
    def setUp(self):
        enable_vehicles_plugin()
        seed_default_types()
        self.user = UserProfile.objects.create(
            email="concurrency@example.test", display_name="Planner", is_superuser=True
        )
        self.start = timezone.now()

    def race(self, *actions):
        barrier = Barrier(len(actions))

        def run(action):
            try:
                barrier.wait(timeout=10)
                action()
                return "saved"
            except (PermissionDenied, ValidationError):
                return "rejected"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(actions)) as executor:
            outcomes = list(executor.map(run, actions))
        self.assertCountEqual(outcomes, ["saved", "rejected"])

    def driver(self, name):
        return UserProfile.objects.create(
            email=f"{name}@example.test", display_name=name, is_superuser=True
        )

    def request(self, user, name, *args, **data):
        request = RequestFactory().post(reverse(name, args=args), data)
        request.user = user
        request.session = {}
        request._messages = FallbackStorage(request)
        return request

    def end_drive(self, user):
        return DriveEndView.as_view()(
            self.request(user, "vehicles:drive_end", mileage="100", fuel="50")
        ).status_code
