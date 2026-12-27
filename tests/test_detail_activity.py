from datetime import datetime, timedelta

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from ephios_vehicles.models import Booking, Occurrence
from ephios_vehicles.templatetags.vehicles_extras import booking_presentation
from tests.conftest import VehicleTestCase


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class VehicleDetailTests(VehicleTestCase):
    def test_vehicle_detail_renders_cleanly_standalone(self):
        self.client.force_login(self.booker)
        page = self.client.get(reverse("vehicles:vehicle_detail", args=[self.car.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, self.car.name)
        self.assertContains(page, "Upcoming bookings")
        self.assertContains(page, "Upcoming maintenance")
        self.assertContains(page, "Maintenance history")


class BookingPresentationTests(SimpleTestCase):
    def test_all_day_dates_use_local_time_and_exclusive_end(self):
        start = timezone.make_aware(datetime(2027, 6, 17))
        booking = Booking(
            is_vehicle_inspection=True, starts_at=start, ends_at=start + timedelta(days=1)
        )
        display = booking_presentation(Occurrence(booking, start, start + timedelta(days=1)))
        self.assertTrue(display["all_day"])
        self.assertEqual(display["start"].date(), display["end"].date())
        self.assertEqual(booking_presentation(booking), display)

    def test_past_booking_does_not_claim_work_was_completed(self):
        start = timezone.now() - timedelta(days=3)
        display = booking_presentation(Occurrence(Booking(), start, start + timedelta(hours=2)))
        self.assertEqual(display["status"], "Ended")
