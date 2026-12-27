"""A vehicle put on a shift is booked on the vehicles' calendar and is the event's to change."""

from datetime import timedelta

from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from ephios.core.models import Event, EventType, Shift, UserProfile
from ephios_vehicles.forms import ShiftVehicleForm
from ephios_vehicles.models import Booking, BookingType, Vehicle
from tests.conftest import enable_vehicles_plugin, seed_default_types


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class ShiftVehicleTests(TestCase):
    def setUp(self):
        enable_vehicles_plugin()
        seed_default_types()
        self.user = UserProfile.objects.create(email="planner@example.test", is_superuser=True)
        self.event = Event.objects.create(
            title="First aid duty", active=True, type=EventType.objects.create(title="Duty")
        )
        self.start = (timezone.localtime() + timedelta(days=2)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        self.shift = Shift.objects.create(
            event=self.event,
            meeting_time=self.start,
            start_time=self.start,
            end_time=self.start + timedelta(hours=4),
            signup_flow_slug="instant_confirmation",
            structure_slug="uniform",
        )
        self.car = Vehicle.objects.create(name="Shift car")
        self.other = Vehicle.objects.create(name="Shift boat")

    def form(self, *vehicles):
        request = RequestFactory().post("/")
        request.user = self.user
        return ShiftVehicleForm(
            {"shift_vehicles-vehicles": [vehicle.pk for vehicle in vehicles]},
            shift=self.shift,
            request=request,
        )

    def test_a_vehicle_on_a_shift_is_booked_for_the_shift_and_links_to_the_event(self):
        form = self.form(self.car)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        booking = Booking.objects.get(shift=self.shift)
        self.assertEqual(
            (booking.vehicle, booking.starts_at, booking.ends_at, booking.type),
            (
                self.car,
                self.shift.start_time,
                self.shift.end_time,
                BookingType.objects.get(name="Booking"),
            ),
        )
        self.assertEqual(booking.get_absolute_url(), self.event.get_absolute_url())
        self.client.force_login(self.user)
        calendar = self.client.get(
            reverse("vehicles:vehicle_list"),
            {"mode": "calendar", "date": self.start.date().isoformat()},
        )
        self.assertContains(calendar, "First aid duty")
        self.assertContains(calendar, self.event.get_absolute_url())
        self.assertEqual(
            self.client.get(reverse("vehicles:booking_edit", args=[booking.pk])).status_code, 404
        )

    def test_a_vehicle_booked_elsewhere_cannot_be_put_on_the_shift(self):
        Booking.objects.create(
            title="Course",
            starts_at=self.start + timedelta(hours=1),
            ends_at=self.start + timedelta(hours=2),
            vehicle=self.car,
        )
        self.assertFalse(self.form(self.car).is_valid())
        self.assertTrue(self.form(self.other).is_valid())

    def test_moving_and_removing_follow_the_shift(self):
        Booking.objects.reserve_shift_vehicles(self.user, self.shift, {self.car.pk, self.other.pk})
        self.shift.end_time += timedelta(hours=2)
        self.shift.save()
        Booking.objects.reserve_shift_vehicles(self.user, self.shift, {self.car.pk})
        booking = Booking.objects.get(shift=self.shift)
        self.assertEqual((booking.vehicle, booking.ends_at), (self.car, self.shift.end_time))

    def test_copying_a_shift_books_its_vehicles_for_the_copy(self):
        Booking.objects.reserve_shift_vehicles(self.user, self.shift, {self.car.pk})
        self.client.force_login(self.user)
        day = (self.start + timedelta(days=1)).strftime("%Y%m%dT%H%M%S")
        response = self.client.post(
            reverse("core:shift_copy", args=[self.shift.pk]), {"recurrence": f"RDATE:{day}"}
        )
        self.assertEqual(response.status_code, 302)
        copy = Shift.objects.exclude(pk=self.shift.pk).get()
        self.assertEqual(Booking.objects.get(shift=copy).vehicle, self.car)
