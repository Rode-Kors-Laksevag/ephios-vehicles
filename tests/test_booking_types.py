from datetime import timedelta

from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse
from guardian.shortcuts import assign_perm, remove_perm

from ephios.core.models import UserProfile
from ephios.core.signals import register_group_permission_fields
from ephios.core.views.settings import get_available_settings_sections
from ephios_vehicles.models import Booking, BookingType
from ephios_vehicles.templatetags.vehicles_extras import booking_type_colors
from tests.conftest import DrivingTestCase, enable_vehicles_plugin, only


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class BookingTypeSettingsTests(TestCase):
    def setUp(self):
        enable_vehicles_plugin()

    def test_every_field_is_saved(self):
        user = UserProfile.objects.create(email="type-fields@example.test", is_staff=True)
        self.client.force_login(user)
        crew = Group.objects.create(name="Crew")
        url = reverse("vehicles:bookingtype_create")
        page = self.client.get(url)
        self.assertNotContains(page, "not saved or applied")
        self.assertNotContains(page, "participant data")
        self.assertNotContains(page, "qualifications")
        self.assertRedirects(
            self.client.post(
                url,
                {
                    "name": "Exercise",
                    "color": "#00ff00",
                    "visible_for": [crew.pk],
                    "responsible_users": [user.pk],
                    "responsible_groups": [crew.pk],
                },
            ),
            reverse("vehicles:bookingtype_list"),
        )
        kind = BookingType.objects.get(name="Exercise")
        self.assertEqual(kind.color, "#00ff00")
        self.assertEqual(list(kind.visible_for), [crew])
        self.assertEqual(list(kind.responsible_users), [user])
        self.assertEqual(list(kind.responsible_groups), [crew])
        self.assertContains(
            self.client.post(url, {"name": "Other", "color": "green"}), "valid color"
        )

    def test_no_group_can_be_given_the_types(self):
        offered = {
            permission
            for __, fields in register_group_permission_fields.send(None)
            for __, field in fields
            for permission in field.permission_set
        }
        self.assertFalse({name for name in offered if name.endswith("_bookingtype")})

    def test_crud_requires_an_administrator_and_hides_removed_toggles(self):
        user = UserProfile.objects.create(email="types@example.test")
        self.client.force_login(user)
        kind = BookingType.objects.create(name="Training")
        urls = [
            reverse("vehicles:bookingtype_list"),
            reverse("vehicles:bookingtype_create"),
            reverse("vehicles:bookingtype_edit", args=[kind.pk]),
            reverse("vehicles:bookingtype_delete", args=[kind.pk]),
        ]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url, {"name": "Denied"}).status_code, 403)
        user.is_staff = True
        user.save()
        page = self.client.get(urls[0])
        self.assertContains(page, "Add booking type")
        self.assertNotContains(page, "<form")
        self.assertNotContains(page, "vehicles_shift_booking_type")
        self.assertNotContains(page, "vehicles_inspection_booking_type")
        create_page = self.client.get(urls[1])
        self.assertNotContains(create_page, 'name="in_maintenance"')
        self.assertNotContains(create_page, 'name="makes_unavailable"')
        self.assertContains(
            create_page,
            "Vehicles with a booking cannot be driven during the booking period.",
        )
        self.assertRedirects(
            self.client.post(urls[1], {"name": "Exercise", "color": BookingType.DEFAULT_COLOR}),
            urls[0],
        )
        self.assertTrue(BookingType.objects.filter(name="Exercise").exists())
        self.assertRedirects(
            self.client.post(
                urls[2],
                {
                    "name": "Workshop",
                    "color": BookingType.DEFAULT_COLOR,
                },
            ),
            urls[0],
        )
        kind.refresh_from_db()
        self.assertEqual(kind.name, "Workshop")
        self.assertTrue(kind.is_unavailable)
        self.assertEqual(self.client.get(urls[3]).status_code, 200)
        self.assertTrue(BookingType.objects.filter(pk=kind.pk).exists())
        self.assertRedirects(self.client.post(urls[3]), urls[0])
        self.assertFalse(BookingType.objects.filter(pk=kind.pk).exists())

    def test_default_description_is_saved_and_starts_new_bookings(self):
        user = UserProfile.objects.create(email="type-description@example.test", is_staff=True)
        assign_perm("vehicles.add_booking", user)
        self.client.force_login(user)
        self.assertRedirects(
            self.client.post(
                reverse("vehicles:bookingtype_create"),
                {
                    "name": "Exercise",
                    "color": BookingType.DEFAULT_COLOR,
                    "default_description": "Collect equipment at base.",
                },
            ),
            reverse("vehicles:bookingtype_list"),
        )
        kind = BookingType.objects.get(name="Exercise")
        self.assertEqual(kind.default_description, "Collect equipment at base.")
        form = self.client.get(reverse("vehicles:booking_create"), {"type": kind.pk}).context[
            "form"
        ]
        self.assertEqual(form["description"].value(), "Collect equipment at base.")
        self.assertIn("Collect equipment", form.fields["type"].widget.attrs["data-descriptions"])


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class BookingTypeRowTests(DrivingTestCase):
    def test_a_booking_type_is_one_row_the_whole_portal_reads(self):
        with only(
            "ephios_vehicles",
            "ephios.plugins.qualification_management",
            "ephios.plugins.pages",
        ):
            custom = BookingType.objects.create(name="Duty standby")
            offered = set(BookingType.objects.values_list("name", flat=True))
            self.assertIn("Duty standby", offered)
            self.assertEqual({"Booking", "Unavailable", "Maintenance"} - offered, set())
            self.assertIn(custom, BookingType.objects.unavailable())

            booking = self.booking_for(self.vehicle, self.user)
            Booking.objects.filter(pk=booking.pk).update(
                type=custom,
                starts_at=self.now + timedelta(days=1),
                ends_at=self.now + timedelta(days=2),
            )
            page = self.client.get(reverse("vehicles:vehicle_list"))
            vehicle = next(
                item for item in page.context["vehicles"] if item.pk == self.vehicle.pk
            )
            self.assertEqual(vehicle.next_booking.event.pk, booking.pk)
            self.assertIsNone(vehicle.next_maintenance)
            self.assertContains(page, "Upcoming bookings")
            self.assertContains(page, "Upcoming maintenance")
            self.assertEqual(Booking.objects.get(pk=booking.pk).get_type_display(), "Duty standby")
            self.assertNotContains(page, reverse("vehicles:bookingtype_list"))
            self.user.is_staff = True
            self.user.is_superuser = True
            self.user.save()
            page = self.client.get(reverse("vehicles:bookingtype_list"))
            self.assertContains(page, "Booking types")
            sections = get_available_settings_sections(page.wsgi_request)
            management = next(
                items for group, items in sections.items() if str(group) == "Management"
            )
            labels = [str(item["label"]) for item in management]
            self.assertLessEqual(
                {"Vehicles", "Booking types", "Map", "Event types"},
                set(labels),
            )
            self.assertNotIn("Driving types", labels)


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class BookingTypeRuleTests(DrivingTestCase):
    def setUp(self):
        super().setUp()
        self.kind = BookingType.objects.create(name="Exercise", color="#00ff00")
        self.other = self.driver("other@example.test")
        self.booking = self.booking_for(self.vehicle, self.other)
        Booking.objects.filter(pk=self.booking.pk).update(type=self.kind)
        self.booking.refresh_from_db()

    def visible(self, user):
        return Booking.objects.viewable_by(user).filter(pk=self.booking.pk).exists()

    def test_the_type_colors_its_bookings(self):
        self.assertEqual(
            self.booking.color_class, f"booking-type {BookingType.css_class(self.kind.pk)}"
        )
        page = self.client.get(reverse("vehicles:booking_detail", args=[self.booking.pk]))
        self.assertContains(
            page, f".{BookingType.css_class(self.kind.pk)}{{--booking-type-color:#00ff00;"
        )
        self.assertContains(
            page, f"badge badge-eventtype {self.booking.color_class} booking-type-badge"
        )
        page = self.client.get(reverse("vehicles:vehicle_list"))
        self.assertContains(page, "--booking-type-color:#00ff00;")
        self.assertEqual(BookingType.objects.get(name__iexact="booking").color, "#014065")

    def test_a_very_dark_type_is_lighter_in_the_dark_theme_but_its_badge_stays(self):
        css = booking_type_colors()
        dark = "[data-bs-theme=dark] ."
        booking = BookingType.css_class(BookingType.objects.get(name__iexact="booking").pk)
        self.assertIn(
            f"{dark}{booking}{{--booking-type-color:color-mix(in srgb, #014065 60%, #fff)}}", css
        )
        self.assertIn(f"{dark}{booking}.booking-type-badge{{background-color:#1c5576;}}", css)
        self.assertNotIn(dark + BookingType.css_class(self.kind.pk), css)

    def test_visible_for_hides_the_type_from_everyone_else(self):
        self.assertTrue(self.visible(self.user))
        crew = Group.objects.create(name="Crew")
        assign_perm(BookingType.VISIBLE, crew, self.kind)
        self.assertFalse(self.visible(self.user))
        self.assertTrue(self.visible(self.other))
        self.assertEqual(
            self.client.get(reverse("vehicles:booking_detail", args=[self.booking.pk])).status_code,
            404,
        )
        self.user.groups.add(crew)
        self.assertTrue(self.visible(self.user))
        self.user.groups.remove(crew)
        assign_perm(BookingType.RESPONSIBLE, self.user, self.kind)
        self.assertTrue(self.visible(self.user))

    def test_responsible_users_and_groups_manage_every_booking_of_the_type(self):
        self.assertFalse(self.booking.may_change(self.user))
        self.assertFalse(self.booking.may_delete(self.user))
        assign_perm(BookingType.RESPONSIBLE, self.user, self.kind)
        self.assertTrue(self.booking.may_change(self.user))
        self.assertTrue(self.booking.may_delete(self.user))
        remove_perm(BookingType.RESPONSIBLE, self.user, self.kind)
        crew = Group.objects.create(name="Crew")
        self.user.groups.add(crew)
        assign_perm(BookingType.RESPONSIBLE, crew, self.kind)
        self.assertTrue(self.booking.may_change(self.user))
        self.assertEqual(
            self.client.get(reverse("vehicles:booking_edit", args=[self.booking.pk])).status_code,
            200,
        )

    def test_renaming_booking_types_preserves_colors_access_and_unavailability(self):
        assign_perm(BookingType.RESPONSIBLE, self.user, self.kind)
        BookingType.objects.filter(pk=self.kind.pk).update(name="Training")
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.get_type_display(), "Training")
        self.assertTrue(self.booking.may_change(self.user))

        unavailable = BookingType.objects.get(name="Unavailable")
        BookingType.objects.filter(pk=unavailable.pk).update(name="Out of service")
        unavailable.refresh_from_db()
        out = Booking.objects.create(
            type=unavailable,
            starts_at=self.now - timedelta(hours=1),
            ends_at=self.now + timedelta(hours=2),
            vehicle=self.vehicle,
            booked_by=self.user,
        )
        self.assertTrue(out.makes_unavailable)
        self.assertIn(self.vehicle.pk, Booking.objects.unavailable_vehicles())
