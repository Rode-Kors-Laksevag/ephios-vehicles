from datetime import datetime, time, timedelta

from django.urls import reverse
from django.utils import timezone
from guardian.shortcuts import assign_perm

from ephios.core.consequences import editable_consequences
from ephios.core.models import Consequence, Notification, UserProfile
from ephios_vehicles.models import Booking, BookingType
from tests.conftest import CapabilityTestCase

TAKEN = "Unavailable in the selected period."


class BookingRequestTests(CapabilityTestCase):
    def setUp(self):
        super().setUp()
        self.grant("vehicles.view_vehicle", "vehicles.view_booking")
        self.approver = UserProfile.objects.create(
            email="approver@example.test", display_name="Approver", is_active=True
        )
        for permission in ("vehicles.view_vehicle", "vehicles.change_booking"):
            assign_perm(permission, self.approver)
        day = timezone.localdate() + timedelta(days=2)
        self.start = timezone.make_aware(datetime.combine(day, time(8)))
        self.end = self.start + timedelta(hours=2)

    def ask(self, **overrides):
        booking_type = BookingType.objects.get(name="Booking")
        payload = {
            "vehicle": self.vehicle.pk,
            "type": booking_type.pk,
            "title": "Exercise",
            "repeats": "",
            "description": "Bring the stretcher",
            "start_date": self.start.date().isoformat(),
            "start_time": "08:00",
            "end_date": self.start.date().isoformat(),
            "end_time": "10:00",
            **overrides,
        }
        return self.client.post(reverse("vehicles:booking_create"), payload, follow=True)

    def take_the_period(self):
        Booking.objects.create(
            title="Taken",
            booked_by=self.other,
            vehicle=self.vehicle,
            starts_at=self.start,
            ends_at=self.end,
        )

    def request(self):
        return Consequence.objects.get(slug="vehicles.book_vehicle", user=self.user)

    def decide(self, request, action):
        self.client.force_login(self.approver)
        url = reverse("core:consequence_edit", kwargs={"pk": request.pk})
        return self.client.post(url, {"action": action}).json()

    def told(self, slug):
        return Notification.objects.filter(user=self.user, slug=slug).exists()

    def test_approving_a_members_request_books_the_vehicle_in_their_name(self):
        self.assertContains(
            self.client.get(reverse("vehicles:vehicle_list")), reverse("vehicles:booking_create")
        )
        self.assertContains(self.ask(), "Your request has been submitted.")
        self.assertFalse(Booking.objects.exists())
        request = self.request()
        self.assertContains(self.client.get(reverse("core:home")), "Your requests")
        self.assertNotIn(request, editable_consequences(self.user))
        self.assertIn(request, editable_consequences(self.approver))
        self.client.force_login(self.approver)
        page = self.client.get(reverse("core:home"))
        self.assertContains(page, "Confirm results")
        self.assertContains(page, "Member submitted")
        self.assertContains(page, "Testbil 1 (Exercise)")
        self.assertEqual(self.decide(request, "confirm")["state"], Consequence.States.EXECUTED)
        booking = Booking.objects.get()
        booking_type = BookingType.objects.get(name="Booking")
        self.assertEqual(
            (booking.booked_by, booking.vehicle, booking.type, booking.title, booking.description),
            (self.user, self.vehicle, booking_type, "Exercise", "Bring the stretcher"),
        )
        self.assertEqual((booking.starts_at, booking.ends_at), (self.start, self.end))
        self.assertTrue(self.told("ephios_consequence_approved"))

    def test_denying_books_nothing_and_tells_the_member(self):
        self.ask()
        self.assertEqual(self.decide(self.request(), "deny")["state"], Consequence.States.DENIED)
        self.assertFalse(Booking.objects.exists())
        self.assertTrue(self.told("ephios_consequence_denied"))

    def test_a_period_taken_before_approval_fails_with_its_reason(self):
        self.ask()
        self.take_the_period()
        answer = self.decide(self.request(), "confirm")
        self.assertEqual(
            (answer["state"], answer["fail_reason"]), (Consequence.States.FAILED, TAKEN)
        )
        self.assertEqual(Booking.objects.count(), 1)

    def test_a_taken_period_cannot_be_asked_for(self):
        self.take_the_period()
        self.assertContains(self.ask(), f'text-bg-danger text-wrap">{TAKEN}</span>')
        self.assertFalse(Consequence.objects.exists())

    def test_a_repeating_request_books_its_series(self):
        self.ask(repeats="RRULE:FREQ=WEEKLY;INTERVAL=2")
        request = self.request()
        self.decide(request, "confirm")
        booking = Booking.objects.get()
        self.assertIn(booking.repeats_text, request.render())
        starts = [o.start for o in booking.get_occurrences(self.start, self.end + timedelta(28))]
        self.assertEqual(starts, [self.start + timedelta(days) for days in (0, 14, 28)])

    def test_who_may_book_books_at_once(self):
        self.grant("vehicles.add_booking")
        self.ask()
        self.assertFalse(Consequence.objects.exists())
        self.assertEqual(Booking.objects.get().booked_by, self.user)

    def test_renaming_booking_type_before_approval_still_approves_under_that_type(self):
        booking_type = BookingType.objects.get(name="Booking")
        self.ask(type=booking_type.pk)
        request = self.request()
        booking_type.name = "Reservation"
        booking_type.save()
        self.assertIn("reservation", request.render())
        self.assertEqual(self.decide(request, "confirm")["state"], Consequence.States.EXECUTED)
        self.assertEqual(Booking.objects.get().type, booking_type)
