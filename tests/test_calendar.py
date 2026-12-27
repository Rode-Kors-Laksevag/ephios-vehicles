from datetime import datetime

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import time_format
from guardian.shortcuts import assign_perm

from ephios.core.models import UserProfile
from ephios_vehicles.models import Booking, Vehicle
from tests.conftest import enable_vehicles_plugin


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class VehicleCalendarTests(TestCase):
    def setUp(self):
        enable_vehicles_plugin()

    def test_booking_appears_on_every_occupied_day_across_month_boundary(self):
        user = UserProfile.objects.create(email="calendar@example.test")
        for permission in (
            "vehicles.view_vehicle",
            "vehicles.view_booking",
            "vehicles.add_vehicle",
        ):
            assign_perm(permission, user)
        vehicle = Vehicle.objects.create(name="Calendar car")
        tz = timezone.get_current_timezone()
        Booking.objects.create(
            title="Overnight duty",
            starts_at=datetime(2026, 9, 30, 18, tzinfo=tz),
            ends_at=datetime(2026, 10, 3, tzinfo=tz),
            vehicle=vehicle,
        )
        self.client.force_login(user)
        page = self.client.get(
            reverse("vehicles:vehicle_list"), {"mode": "calendar", "date": "2026-10-01"}
        )
        # October 1 and 2 are occupied; ending at midnight does not occupy October 3.
        self.assertContains(page, "Overnight duty</span>", count=2)
        self.assertNotContains(page, reverse("vehicles:vehicle_create"))
        september = self.client.get(
            reverse("vehicles:vehicle_list"), {"mode": "calendar", "date": "2026-09-01"}
        )
        self.assertContains(september, "Overnight duty</span>", count=1)
        self.assertContains(page, "?mode=day&amp;date=2026-10-02")
        day = self.client.get(
            reverse("vehicles:vehicle_list"), {"mode": "day", "date": "2026-10-02"}
        )
        self.assertContains(day, "day-calendar-container")
        self.assertContains(day, "?mode=day&amp;date=2026-10-03")
        self.assertNotContains(day, "Overnight duty")
        started = self.client.get(
            reverse("vehicles:vehicle_list"), {"mode": "day", "date": "2026-09-30"}
        )
        self.assertContains(started, "Calendar car")
        self.assertContains(started, "Overnight duty")
        self.assertContains(self.client.get(reverse("vehicles:vehicle_list")), "Overnight duty")
        self.assertNotContains(
            self.client.get(reverse("vehicles:vehicle_list"), {"mode": "list"}),
            reverse("vehicles:vehicle_create"),
        )

    def test_a_booking_of_seconds_does_not_stretch_the_day_view(self):
        user = UserProfile.objects.create(email="day@example.test")
        for permission in ("vehicles.view_vehicle", "vehicles.view_booking"):
            assign_perm(permission, user)
        tz = timezone.get_current_timezone()
        start = datetime(2026, 10, 4, 3, 28, tzinfo=tz)
        for name, ends_at in (
            ("Short trip car", start.replace(second=30)),
            ("Long car", start.replace(hour=23)),
        ):
            Booking.objects.create(
                title=name,
                starts_at=start,
                ends_at=ends_at,
                vehicle=Vehicle.objects.create(name=name),
            )
        self.client.force_login(user)
        day = self.client.get(
            reverse("vehicles:vehicle_list"), {"mode": "day", "date": "2026-10-04"}
        )
        self.assertContains(day, f"{time_format(start)} - {time_format(start.replace(second=30))}")
        # The short booking is laid out an hour tall, so an hour is 12em and the day is not stretched.
        self.assertEqual(float(day.context["total_height"]), (23 - 3) * 12 + 2)
