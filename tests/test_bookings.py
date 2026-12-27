from datetime import date, datetime, timedelta

from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from guardian.shortcuts import assign_perm

from ephios_vehicles import repeats as schedule
from ephios_vehicles.forms import BookingForm
from ephios_vehicles.models import Booking, BookingType
from tests.conftest import VehicleTestCase


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class BookingFormTests(VehicleTestCase):
    def test_booking_pages_render_and_keep_recurrence_controls(self):
        self.client.force_login(self.booker)
        response = self.client.get(reverse("vehicles:booking_create"))
        self.assertContains(response, 'name="repeats"')
        self.assertContains(response, "recurrence-widget")
        self.assertContains(response, "recurrence-widget.js")
        booking = Booking.objects.create(
            booked_by=self.booker,
            title="Booking form check",
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(hours=1),
            vehicle=self.car,
        )
        response = self.client.get(reverse("vehicles:booking_edit", args=[booking.pk]))
        self.assertContains(response, 'name="repeats"')
        self.assertContains(response, "recurrence-widget")
        self.assertContains(response, booking.title)

    def test_a_booking_opens_on_its_own_page_and_is_edited_from_its_menu(self):
        booking = Booking.objects.create(
            booked_by=self.booker,
            title="Detail check",
            description="Bring the trailer",
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(hours=1),
            vehicle=self.car,
        )
        detail = reverse("vehicles:booking_detail", args=[booking.pk])
        edit = reverse("vehicles:booking_edit", args=[booking.pk])
        self.assertEqual(booking.get_absolute_url(), detail)
        self.client.force_login(self.booker)
        response = self.client.get(detail)
        self.assertContains(response, "Bring the trailer")
        self.assertContains(response, f'href="{edit}"')
        self.assertContains(self.client.get(edit), f'href="{detail}"')
        assign_perm("vehicles.view_booking", self.viewer)
        assign_perm("modellogging.view_logentry", self.viewer)
        self.client.force_login(self.viewer)
        response = self.client.get(detail)
        self.assertContains(response, "Detail check")
        self.assertNotContains(response, f'href="{edit}"')
        self.assertNotContains(response, 'id="actionDropdownButton"')

    def test_booking_shows_the_vehicle_as_booked(self):
        self.client.force_login(self.booker)
        start = timezone.localtime().replace(second=0, microsecond=0) - timedelta(hours=1)
        response = self.client.post(reverse("vehicles:booking_create"), self.data(start))
        self.assertRedirects(response, reverse("vehicles:vehicle_list"))
        entry = Booking.objects.get()
        self.assertEqual(entry.vehicle, self.car)
        self.assertEqual(entry.booked_by, self.booker)

        page = self.client.get(reverse("vehicles:vehicle_list"))
        self.assertContains(page, "In use now")
        self.assertContains(page, "Next maintenance")

        overlapping = BookingForm(self.data(start + timedelta(minutes=30)), user=self.booker)
        self.assertTrue(overlapping.is_valid(), overlapping.errors)
        with self.assertRaises(ValidationError):
            overlapping.save(commit=False).book(
                self.booker, vehicle=overlapping.cleaned_data["vehicle"]
            )
        self.assertTrue(
            BookingForm(
                self.data(start + timedelta(minutes=30), vehicle=self.boat.pk), user=self.booker
            ).is_valid()
        )

    def test_a_booking_needs_a_title(self):
        form = BookingForm(self.data(timezone.localtime(), title=""), user=self.booker)
        self.assertFalse(form.is_valid())
        self.assertIn("title", form.errors)
        self.assertIn('name="title"', str(form["title"]))
        self.assertIn("required", str(form["title"]))

    def test_maintenance_repeats_and_is_listed(self):
        start = timezone.localtime().replace(second=0, microsecond=0) + timedelta(days=3)
        maintenance = BookingType.objects.get(name="Maintenance")
        form = BookingForm(
            self.data(
                start,
                type=maintenance.pk,
                title="EU-kontroll",
                repeats="RRULE:FREQ=YEARLY;INTERVAL=2",
            ),
            user=self.booker,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save(commit=False).book(self.booker, vehicle=form.cleaned_data["vehicle"])
        self.client.force_login(self.booker)
        self.assertContains(self.client.get(reverse("vehicles:vehicle_list")), "EU-kontroll")
        self.assertContains(
            self.client.get(reverse("vehicles:vehicle_detail", args=[self.car.pk])), "EU-kontroll"
        )

    def test_a_repeat_end_includes_its_day_and_a_left_out_date_its_occurrence(self):
        zone = timezone.get_current_timezone()
        start = datetime(2026, 10, 25, 10, tzinfo=zone)
        repeats = "RRULE:FREQ=WEEKLY;UNTIL=20261107T230000Z\nEXDATE:20261031T230000Z"
        data = self.data(start, repeats=repeats)
        form = BookingForm(data, user=self.booker)
        self.assertTrue(form.is_valid(), form.errors)
        booking = form.save(commit=False).book(self.booker, vehicle=self.car)
        booking.refresh_from_db()
        self.assertEqual(
            [o.start for o in booking.get_occurrences(start, start + timedelta(days=60))],
            [start, datetime(2026, 11, 8, 10, tzinfo=zone)],
        )
        self.assertEqual(
            booking.repeats_text,
            "Every week, until {}; except {}".format(
                *(
                    date_format(day, "SHORT_DATE_FORMAT")
                    for day in (date(2026, 11, 8), date(2026, 11, 1))
                )
            ),
        )
        self.assertIn(
            "UNTIL=20261108T225959Z",
            str(BookingForm(instance=booking, user=self.booker)["repeats"]),
        )
        form = BookingForm(data | {"repeats": ""}, instance=booking, user=self.booker)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.save(commit=False).repeats)
        form = BookingForm(
            data | {"repeats": "RRULE:FREQ=WEEKLY;UNTIL=20261023T220000Z"}, user=self.booker
        )
        self.assertFalse(form.is_valid())
        self.assertIn("repeats", form.errors)

    def test_maintenance_history_shows_past_inspection_entries(self):
        past = timezone.localtime().replace(second=0, microsecond=0) - timedelta(days=3)
        maintenance = BookingType.objects.get(name="Maintenance")
        Booking.objects.create(
            vehicle=self.car,
            type=maintenance,
            title="Replaced brake pads",
            starts_at=past,
            ends_at=past + timedelta(hours=1),
            booked_by=self.booker,
            is_vehicle_inspection=True,
            blocks_capacity=False,
        )
        self.client.force_login(self.booker)
        response = self.client.get(reverse("vehicles:vehicle_edit", args=[self.car.pk]))
        self.assertContains(response, "Maintenance history")
        self.assertContains(response, "Replaced brake pads")
        self.assertContains(response, "Upcoming bookings")
        self.assertNotContains(response, "badge text-bg-")

    def test_entry_create_prefills_the_title_from_the_query_string(self):
        self.client.force_login(self.booker)
        maintenance = BookingType.objects.get(name="Maintenance")
        response = self.client.get(
            reverse("vehicles:booking_create")
            + f"?vehicle={self.car.pk}&type={maintenance.pk}&title=Rutinekontroll"
        )
        self.assertContains(response, "Rutinekontroll")

    def test_settles_handles_count_bounded_rule(self):
        import recurrence

        zone = timezone.get_current_timezone()
        start = datetime(2026, 10, 1, 10, 0, tzinfo=zone)
        parsed = recurrence.deserialize("RRULE:FREQ=DAILY;COUNT=4\nRRULE:FREQ=WEEKLY")
        self.assertEqual(schedule.settles(parsed, start), datetime(2026, 10, 4, 10, 0, tzinfo=zone))
