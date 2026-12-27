from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from ephios.core.models import Event, EventType, Shift, UserProfile
from ephios.core.signals import shift_copy
from ephios.modellogging.models import LogEntry
from ephios_vehicles.models import Booking, Vehicle
from tests.conftest import enable_vehicles_plugin, seed_default_types


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class BookingTransactionTests(TestCase):
    def setUp(self):
        enable_vehicles_plugin()
        seed_default_types()
        self.actor = UserProfile.objects.create(email="actor@example.test", is_superuser=True)
        previous = UserProfile.objects.create(email="previous@example.test", is_superuser=True)
        self.client.force_login(self.actor)
        self.event = Event.objects.create(
            title="Exercise", active=True, type=EventType.objects.create(title="Training")
        )
        self.start = (timezone.localtime() + timedelta(days=3)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        self.shift = Shift.objects.create(
            event=self.event,
            meeting_time=self.start,
            start_time=self.start,
            end_time=self.start + timedelta(hours=2),
            signup_flow_slug="instant_confirmation",
            structure_slug="uniform",
        )
        self.vehicle = Vehicle.objects.create(name="Rescue 1")
        Booking.objects.reserve_shift_vehicles(previous, self.shift, [self.vehicle.pk])
        previous.is_active = False
        previous.save()

    def recurrence(self, *offsets):
        return {
            "recurrence": "RDATE:"
            + ",".join(
                (self.start + timedelta(days=days)).strftime("%Y%m%dT%H%M%S") for days in offsets
            )
        }

    def test_stock_shift_copy_signal_uses_the_current_actor(self):
        url = reverse("core:shift_copy", args=[self.shift.pk])
        self.assertEqual(self.client.post(url, self.recurrence(1)).status_code, 302)
        copied = Shift.objects.exclude(pk=self.shift.pk).get()
        self.assertEqual(copied.bookings.get().booked_by, self.actor)

    def test_shift_create_and_edit_render_capacity_errors_without_saving(self):
        second = Shift.objects.get(pk=self.shift.pk)
        second.pk = None
        second.start_time += timedelta(days=1)
        second.end_time += timedelta(days=1)
        second.meeting_time = second.start_time
        second.save()
        original_start = second.start_time
        data = {
            "date": self.start.strftime("%Y-%m-%d"),
            "meeting_time": "10:00",
            "start_time": "10:00",
            "end_time": "12:00",
            "signup_flow_slug": "instant_confirmation",
            "structure_slug": "uniform",
            "shift_vehicles-vehicles": [self.vehicle.pk],
        }
        for name, pk in (("core:event_createshift", self.event.pk), ("core:shift_edit", second.pk)):
            count = LogEntry.objects.count()
            response = self.client.post(reverse(name, args=[pk]), data)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, f"{self.vehicle}: Unavailable in the selected period.")
            self.assertContains(response, "Maximum number of participants")
            self.assertEqual(Shift.objects.count(), 2)
            self.assertEqual(LogEntry.objects.count(), count)
            second.refresh_from_db()
            self.assertEqual(second.start_time, original_start)

    def test_copying_booked_vehicles_without_a_request_fails_closed(self):
        with self.assertRaises(PermissionDenied):
            shift_copy.send(sender=None, shift=self.shift, copies=[self.shift])
