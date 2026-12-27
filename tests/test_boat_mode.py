from datetime import timedelta

from django.contrib.messages.test import MessagesTestMixin
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from dynamic_preferences.registries import global_preferences_registry
from guardian.shortcuts import assign_perm, remove_perm

from ephios.core.models import (
    Qualification,
    QualificationCategory,
    QualificationGrant,
    UserProfile,
)
from ephios_vehicles.models import (
    BoatLogEntry,
    Booking,
    BookingType,
    CrewMember,
    CrewRole,
    DriveType,
    Vehicle,
    VehicleBooking,
    VehicleLog,
)
from ephios_vehicles.receivers import qualification_warning
from tests.conftest import enable_vehicles_plugin, seed_default_types

PERMISSIONS = ("vehicles.view_vehicle", "vehicles.add_vehicle_log")


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class BoatModeTestCase(MessagesTestMixin, TestCase):
    def setUp(self):
        enable_vehicles_plugin()
        seed_default_types()
        self.addCleanup(cache.clear)
        self.boat = Vehicle.objects.create(
            name="Redningsskøyta", type=Vehicle.BOAT, model="Skaarsvaag 670B", mileage=120, fuel=60
        )
        self.car = Vehicle.objects.create(name="Bil", mileage=1000)
        category = QualificationCategory.objects.create(title="Båt")
        self.qualifications = {
            role: Qualification.objects.create(
                title=str(role.label), abbreviation=str(role.label)[:3], category=category
            )
            for role in CrewRole
        }
        preferences = global_preferences_registry.manager()
        for role, qualification in self.qualifications.items():
            preferences[f"internal__vehicles_crew_{role}_qualification"] = str(qualification.pk)
        self.qualifications[CrewRole.FARTOYSJEF].includes.add(self.qualifications[CrewRole.MATROS])
        self.sar = DriveType.objects.sar_drive_type()
        self.kurs = DriveType.objects.get(name="Course")
        self.master, self.deckhand = CrewRole.FARTOYSJEF, CrewRole.MATROS
        self.user = self.member("kari@example.test", "Kari Nordmann", *PERMISSIONS)
        self.qualify(self.user, CrewRole.MATROS)
        self.ingrid = self.member("ingrid@example.test", "Ingrid Berg")
        self.qualify(self.ingrid, CrewRole.FARTOYSJEF)
        self.lars = self.member("lars@example.test", "Lars Johansen")
        self.qualify(self.lars, CrewRole.MATROS)
        self.client.force_login(self.user)

    @staticmethod
    def member(email, name, *permissions):
        user = UserProfile.objects.create(email=email, display_name=name)
        for permission in permissions:
            assign_perm(permission, user)
        return user

    def qualify(self, user, role, expires=None):
        return QualificationGrant.objects.create(
            user=user, qualification=self.qualifications[role], expires=expires
        )

    def url(self, name):
        return reverse(f"vehicles:{name}", args=[self.boat.pk])

    def seat(self, role, user, number=0, **extra):
        prefix = f"seat-{role.value}-{number}"
        return self.client.post(
            self.url("boat_crew"),
            {"seat": prefix, f"{prefix}-role": role.value, f"{prefix}-user": user.pk, **extra},
        )

    def start(self, drive_type=None, **data):
        if drive_type is not None:
            self.client.post(self.url("boat_type"), {"drive_type": drive_type})
        self.client.post(self.url("boat_start"), data)
        return VehicleBooking.objects.drive_of(self.user)

    def engine_runs(self, drive):
        return BoatLogEntry.objects.engine_runs(drive)


class BoatCardTests(BoatModeTestCase):
    def test_the_boat_card_starts_its_drive_like_a_car_and_opens_boat_mode(self):
        page = self.client.get(reverse("vehicles:vehicle_list"))
        self.assertNotContains(page, self.url("boat"))
        self.assertContains(page, f'name="vehicle" value="{self.car.pk}"')
        self.assertContains(page, f'name="vehicle" value="{self.boat.pk}"')
        response = self.client.post(
            reverse("vehicles:drive_start"), {"vehicle": self.boat.pk, "purpose": self.kurs.pk}
        )
        self.assertRedirects(response, self.url("boat"), fetch_redirect_response=False)
        drive = VehicleBooking.objects.drive_of(self.user)
        self.assertEqual((drive.vehicle, drive.drive_type), (self.boat, self.kurs))
        boat_page = self.client.get(self.url("boat"))
        self.assertContains(boat_page, "Start motor")
        self.assertContains(boat_page, f'value="{self.kurs.pk}" aria-pressed="true"')

    def test_without_a_crew_qualification_the_boat_shows_but_cannot_be_started(self):
        ola = self.member("ola@example.test", "Ola", *PERMISSIONS)
        self.client.force_login(ola)
        page = self.client.get(reverse("vehicles:vehicle_list"))
        self.assertContains(page, self.boat.name)
        self.assertNotContains(page, self.url("boat"))
        self.assertNotContains(page, f'name="vehicle" value="{self.boat.pk}"')
        self.assertContains(page, f'name="vehicle" value="{self.car.pk}"')
        self.assertEqual(self.client.get(self.url("boat")).status_code, 404)
        self.assertEqual(
            self.client.post(
                reverse("vehicles:drive_start"), {"vehicle": self.boat.pk, "purpose": self.kurs.pk}
            ).status_code,
            403,
        )
        self.assertIsNone(VehicleBooking.objects.drive_of(ola))

    def test_without_a_crew_qualification_nobody_takes_over_a_boat_drive(self):
        drive = self.start(self.kurs.pk)
        ola = self.member(
            "ola@example.test", "Ola", *PERMISSIONS, "vehicles.change_vehicle_booking"
        )
        self.client.force_login(ola)
        self.assertNotContains(
            self.client.get(reverse("vehicles:vehicle_list")), "Take over as driver"
        )
        switch = reverse("vehicles:booking_switch_driver", args=[drive.pk])
        self.assertEqual(self.client.post(switch).status_code, 403)
        drive.refresh_from_db()
        self.assertEqual(drive.current_driver, self.user)

    def test_a_boat_drive_is_ended_in_boat_mode_never_on_the_card(self):
        self.start(self.kurs.pk)
        page = self.client.get(reverse("vehicles:vehicle_list"))
        self.assertContains(page, f'href="{self.url("boat")}">Open boat mode')
        self.assertContains(page, "Driving now: Course")
        self.assertNotContains(page, "After driving")

    def test_boat_mode_needs_the_right_to_register_driving(self):
        self.client.force_login(self.ingrid)
        self.assertEqual(self.client.get(self.url("boat")).status_code, 403)

    def test_every_boat_shows_for_the_qualified_and_an_expired_grant_ends_it(self):
        other = Vehicle.objects.create(name="Gummibåt", type=Vehicle.BOAT)
        self.assertEqual(
            self.client.get(reverse("vehicles:boat", args=[other.pk])).status_code, 200
        )
        self.assertEqual(
            self.client.get(reverse("vehicles:boat", args=[self.car.pk])).status_code, 404
        )
        QualificationGrant.objects.filter(user=self.user).update(
            expires=timezone.now() - timedelta(days=1)
        )
        self.assertEqual(self.client.get(self.url("boat")).status_code, 404)
        page = self.client.get(reverse("vehicles:vehicle_list"))
        self.assertNotContains(page, self.url("boat"))
        self.assertNotContains(page, f'name="vehicle" value="{self.boat.pk}"')

    def test_a_qualification_that_includes_a_crew_role_is_enough(self):
        skipper = Qualification.objects.create(
            title="Skipper",
            abbreviation="Sk",
            category=self.qualifications[CrewRole.MATROS].category,
        )
        skipper.includes.add(self.qualifications[CrewRole.FARTOYSJEF])
        QualificationGrant.objects.filter(user=self.user).delete()
        self.assertEqual(self.client.get(self.url("boat")).status_code, 404)
        QualificationGrant.objects.create(user=self.user, qualification=skipper)
        self.assertEqual(self.client.get(self.url("boat")).status_code, 200)

    def test_renaming_crew_qualifications_keeps_boat_access_and_seating_working(self):
        self.qualifications[CrewRole.FARTOYSJEF].title = "Skipsfører (båt)"
        self.qualifications[CrewRole.FARTOYSJEF].save()
        self.qualifications[CrewRole.MATROS].title = "Båtmannskap"
        self.qualifications[CrewRole.MATROS].save()

        self.assertEqual(self.client.get(self.url("boat")).status_code, 200)
        self.seat(self.master, self.ingrid)
        self.seat(self.deckhand, self.lars)
        drive = self.start(self.kurs.pk)
        self.assertEqual(
            [(member.role, member.driver) for member in drive.crew.aboard()],
            [(CrewRole.FARTOYSJEF, self.ingrid), (CrewRole.MATROS, self.lars)],
        )

    def test_boat_mode_is_locked_to_boat_nav_and_the_way_out(self):
        page = self.client.get(self.url("boat"))
        self.assertNotContains(page, "bm-night-toggle")
        self.assertContains(page, "Avslutt båtmodus")
        self.assertContains(page, f'href="{reverse("vehicles:vehicle_list")}"')
        self.assertNotContains(page, 'id="navbarSupportedContent"')

    def test_the_radio_check_window_closes_by_its_cross_only(self):
        page = self.client.get(reverse("vehicles:boat", args=[self.boat.pk])).content.decode()
        window = page[page.index('id="radio-modal"') :]
        self.assertIn('data-bs-backdrop="static" data-bs-keyboard="false"', window)
        self.assertEqual(window.count('data-bs-dismiss="modal"'), 1)


class DriveTests(BoatModeTestCase):
    def test_picking_a_type_and_crew_then_starting_puts_the_crew_aboard(self):
        self.client.post(self.url("boat_type"), {"drive_type": self.kurs.pk})
        self.seat(self.master, self.ingrid)
        self.seat(self.deckhand, self.lars)
        page = self.client.get(self.url("boat"))
        self.assertContains(page, "Ingrid Berg")
        self.assertContains(page, 'aria-pressed="true"', count=1)
        self.assertFalse(VehicleBooking.objects.exists())
        drive = self.start()
        self.assertEqual(
            (drive.vehicle, drive.drive_type, drive.purpose), (self.boat, self.kurs, "Course")
        )
        self.assertEqual(
            [(member.role, member.driver) for member in drive.crew.aboard()],
            [(CrewRole.FARTOYSJEF, self.ingrid), (CrewRole.MATROS, self.lars)],
        )
        page = self.client.get(self.url("boat"))
        self.assertContains(page, "Start motor")
        self.assertContains(page, "Lars Johansen")

    def test_sar_mode_picks_the_sar_type_from_the_start(self):
        self.client.get(f"{reverse('vehicles:vehicle_list')}?sar=1")
        page = self.client.get(self.url("boat"))
        self.assertContains(page, f'value="{self.sar.pk}" aria-pressed="true"')
        drive = self.start()
        self.assertEqual(drive.drive_type, self.sar)

    def test_other_needs_a_reason_and_keeps_it_as_the_purpose(self):
        self.assertIsNone(self.start("other"))
        self.assertContains(self.client.get(self.url("boat")), 'form="start-form"')
        drive = self.start(other_purpose="Transport av utstyr")
        self.assertEqual((drive.drive_type, drive.purpose), (None, "Transport av utstyr"))
        self.assertContains(
            self.client.get(self.url("boat")), 'value="Transport av utstyr" disabled'
        )

    def test_start_waits_for_a_type(self):
        page = self.client.get(self.url("boat"))
        self.assertFalse(page.context["can_start"])
        self.assertContains(page, 'id="start-form" method="post"')
        self.assertContains(page, "data-plain")
        self.assertIsNone(self.start())
        self.client.post(self.url("boat_type"), {"drive_type": self.kurs.pk})
        self.assertTrue(self.client.get(self.url("boat")).context["can_start"])

    def test_running_sar_drive_stays_highlighted_without_sar_session(self):
        self.client.get(f"{reverse('vehicles:vehicle_list')}?sar=1")
        drive = self.start()
        ola = self.member(
            "ola@example.test", "Ola", *PERMISSIONS, "vehicles.change_vehicle_booking"
        )
        self.qualify(ola, CrewRole.MATROS)
        self.client.force_login(ola)
        self.client.post(reverse("vehicles:booking_switch_driver", args=[drive.pk]))
        self.assertContains(
            self.client.get(self.url("boat")), f'value="{self.sar.pk}" aria-pressed="true"'
        )
        drive.end()
        self.start(self.kurs.pk)
        self.assertNotContains(self.client.get(self.url("boat")), f'value="{self.sar.pk}"')

    def test_a_start_during_maintenance_keeps_the_button_and_says_it_cannot_be_done(self):
        now = timezone.now()
        Booking.objects.create(
            type=BookingType.objects.get(name="Maintenance"),
            title="Verksted",
            starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(hours=1),
            vehicle=self.boat,
        )
        self.assertIsNone(self.start(self.kurs.pk))
        page = self.client.get(self.url("boat"))
        self.assertContains(page, "Unable to complete this action.")
        self.assertTrue(page.context["can_start"])

    def test_the_engine_runs_while_the_drive_does(self):
        self.assertEqual(self.client.post(self.url("boat_engine")).status_code, 403)
        drive = self.start(self.kurs.pk)
        self.client.post(self.url("boat_engine"))
        self.assertTrue(self.engine_runs(drive).running().exists())
        self.assertContains(self.client.get(self.url("boat")), "Stopp motor")
        self.client.post(self.url("boat_engine"))
        self.assertFalse(self.engine_runs(drive).running().exists())
        run = self.engine_runs(drive).get()
        self.assertEqual((run.vehicle, run.kind), (self.boat, BoatLogEntry.Kind.ENGINE))
        self.assertIsNotNone(run.ended_at)
        self.assertContains(self.client.get(self.url("boat")), "Start motor")

    def test_only_one_engine_runs_at_a_time(self):
        drive = self.start(self.kurs.pk)
        BoatLogEntry.toggle_engine(drive)
        with self.assertRaises(IntegrityError), transaction.atomic():
            BoatLogEntry.objects.create(
                vehicle=self.boat,
                booking=drive,
                kind=BoatLogEntry.Kind.ENGINE,
                recorded_at=timezone.now(),
            )

    def test_the_finished_engine_time_counts_on(self):
        drive = self.start(self.kurs.pk)
        start = timezone.now() - timedelta(hours=1)
        BoatLogEntry.objects.create(
            vehicle=self.boat,
            booking=drive,
            kind=BoatLogEntry.Kind.ENGINE,
            recorded_at=start,
            ended_at=start + timedelta(minutes=30),
        )
        self.client.post(self.url("boat_engine"))
        context = self.client.get(self.url("boat")).context
        self.assertEqual(context["engine_finished"], 30 * 60)
        self.assertIsNotNone(context["engine"])

    def test_funn_marks_a_find_in_the_running_drive(self):
        self.assertEqual(self.client.post(self.url("boat_find")).status_code, 403)
        self.assertEqual(self.client.get(self.url("boat_find")).status_code, 405)
        drive = self.start(self.kurs.pk)
        self.assertContains(self.client.get(self.url("boat")), self.url("boat_find"))
        response = self.client.post(self.url("boat_find"))
        self.assertRedirects(response, self.url("boat"), fetch_redirect_response=False)
        find = BoatLogEntry.objects.get(kind=BoatLogEntry.Kind.FIND)
        self.assertEqual(
            (find.booking, find.driver, find.text), (drive, self.user, "Funn registrert")
        )
        self.assertEqual(find.kind_label, "Funn")

    def test_the_end_page_freezes_the_summary_when_stop_was_pressed(self):
        self.assertRedirects(
            self.client.get(self.url("boat_end")), self.url("boat"), fetch_redirect_response=False
        )
        self.seat(self.master, self.ingrid)
        drive = self.start(self.kurs.pk)
        VehicleBooking.objects.filter(pk=drive.pk).update(
            opened_at=timezone.now() - timedelta(hours=1)
        )
        self.client.post(self.url("boat_engine"))
        page = self.client.get(self.url("boat_end"))
        self.assertContains(page, "Avslutt oppdrag")
        self.assertContains(page, "Ingrid Berg")
        self.assertContains(page, "Fartøysjef")
        stopped = page.context["stopped_at"].replace(microsecond=0)
        self.client.post(
            self.url("boat_end"),
            {"mileage": "130", "fuel": "50", "stopped_at": int(stopped.timestamp())},
        )
        drive.refresh_from_db()
        self.assertEqual(drive.closed_at, stopped)
        self.assertEqual(drive.crew.get().ended_at, stopped)
        self.assertEqual(self.engine_runs(drive).get().ended_at, stopped)

    def test_ending_asks_for_hours_and_fuel_and_takes_the_crew_ashore(self):
        self.seat(self.master, self.ingrid)
        drive = self.start(self.kurs.pk)
        self.client.post(self.url("boat_engine"))
        response = self.client.post(self.url("boat_end"), {"mileage": "", "fuel": ""}, follow=True)
        self.assertRedirects(response, self.url("boat_end"))
        self.assertContains(response, 'class="alert alert-danger alert-dismissible"')
        drive.refresh_from_db()
        self.assertIsNone(drive.closed_at)
        response = self.client.post(self.url("boat_end"), {"mileage": "130", "fuel": "50"})
        self.assertRedirects(response, self.url("boat"), fetch_redirect_response=False)
        self.assertMessages(response, [])
        drive.refresh_from_db()
        self.assertIsNotNone(drive.closed_at)
        self.assertEqual(VehicleLog.objects.get(booking=drive).stage, VehicleLog.AFTER)
        self.boat.refresh_from_db()
        self.assertEqual((self.boat.mileage, self.boat.fuel), (130, 50))
        self.assertFalse(drive.crew.aboard().exists())
        self.assertFalse(self.engine_runs(drive).running().exists())
        self.assertContains(self.client.get(self.url("boat")), "Start oppdrag")

    def test_ending_is_for_the_driver_of_this_boat(self):
        self.start(self.kurs.pk)
        ola = self.member("ola@example.test", "Ola", *PERMISSIONS)
        self.qualify(ola, CrewRole.MATROS)
        self.client.force_login(ola)
        self.assertEqual(
            self.client.post(self.url("boat_end"), {"mileage": 1, "fuel": 1}).status_code, 403
        )

    def test_other_qualified_crew_open_boat_mode_without_mutating_the_active_drive(self):
        self.seat(self.master, self.ingrid)
        drive = self.start(self.kurs.pk)
        for role in CrewRole:
            with self.subTest(role=role):
                crew = self.member(f"crew-{role.value}@example.test", str(role.label), *PERMISSIONS)
                self.qualify(crew, role)
                self.client.force_login(crew)
                vehicles_page = self.client.get(reverse("vehicles:vehicle_list"))
                self.assertContains(vehicles_page, f'href="{self.url("boat")}">Open boat mode')
                boat_page = self.client.get(self.url("boat"))
                self.assertEqual(boat_page.status_code, 200)
                self.assertEqual(boat_page.context["running"], drive)
                self.assertFalse(boat_page.context["controls"])
                self.assertContains(boat_page, "Ingrid Berg")
                self.assertContains(boat_page, self.url("boat_planner"))
                self.assertEqual(self.client.post(self.url("boat_find")).status_code, 403)
                self.assertEqual(self.client.post(self.url("boat_engine")).status_code, 403)
                self.assertEqual(
                    self.client.post(self.url("boat_crew"), {"add": "matros"}).status_code, 403
                )
                self.client.post(
                    self.url("boat_radio_log"), {"text": f"Check {role.value}", "routine": "daily"}
                )
                self.assertEqual(
                    BoatLogEntry.objects.get(text=f"Check {role.value}").booking, drive
                )
        ola = self.member("unqualified@example.test", "Ola", *PERMISSIONS)
        self.client.force_login(ola)
        self.assertNotContains(self.client.get(reverse("vehicles:vehicle_list")), self.url("boat"))

    def test_boat_qualification_and_system_types_show_warning_banners(self):
        fs = self.qualifications[CrewRole.FARTOYSJEF]
        sar = DriveType.objects.sar_drive_type()
        default_booking = BookingType.objects.default_booking_type()
        admin = UserProfile.objects.create(
            email="qual-admin@example.test", display_name="Admin", is_staff=True, is_superuser=True
        )
        self.client.force_login(admin)
        # On pure stock ephios, qualification_warning is guarded; verify the receiver logic directly.
        req = RequestFactory().get("/")
        self.assertIn("boat mode", qualification_warning(None, req, fs))
        sar_page = self.client.get(reverse("vehicles:drivetype_edit", args=[sar.pk]))
        self.assertContains(sar_page, "alert-warning")
        self.assertContains(sar_page, "SAR mode")
        booking_page = self.client.get(
            reverse("vehicles:bookingtype_edit", args=[default_booking.pk])
        )
        self.assertContains(booking_page, "alert-warning")
        self.assertContains(booking_page, "used automatically")
        kurs_page = self.client.get(reverse("vehicles:drivetype_edit", args=[self.kurs.pk]))
        self.assertNotContains(kurs_page, "alert-warning")

    def test_an_oversized_stop_timestamp_is_ignored(self):
        drive = self.start(self.kurs.pk)
        response = self.client.post(
            self.url("boat_end"),
            {"mileage": "130", "fuel": "50", "stopped_at": "9" * 5000},
        )
        self.assertEqual(response.status_code, 302)
        drive.refresh_from_db()
        self.assertIsNotNone(drive.closed_at)

    def test_generic_end_closes_crew_and_engine_after_log_permission_is_revoked(self):
        drive = self.start(self.kurs.pk)
        member = CrewMember.objects.create(booking=drive, driver=self.ingrid, role=self.master)
        engine = BoatLogEntry.objects.create(
            vehicle=self.boat, booking=drive, kind=BoatLogEntry.Kind.ENGINE
        )
        remove_perm("vehicles.add_vehicle_log", self.user)

        card = self.client.get(reverse("vehicles:vehicle_list"))
        self.assertContains(card, "End driving")
        self.assertNotContains(card, "Open boat mode")
        self.assertNotContains(card, "After driving")

        response = self.client.post(reverse("vehicles:drive_end"))

        self.assertRedirects(
            response, reverse("vehicles:vehicle_list"), fetch_redirect_response=False
        )
        drive.refresh_from_db()
        member.refresh_from_db()
        engine.refresh_from_db()
        self.assertIsNotNone(drive.closed_at)
        self.assertEqual(member.ended_at, drive.closed_at)
        self.assertEqual(member.ended_by_id, self.user.pk)
        self.assertEqual(engine.ended_at, drive.closed_at)


class CrewTests(BoatModeTestCase):
    def deckhands(self):
        cards = self.client.get(self.url("boat")).context["cards"]
        return [
            card["member"].driver if card["member"] else None
            for card in cards
            if card["role"] == self.deckhand
        ]

    def test_a_person_stays_on_the_seat_they_were_picked_for(self):
        self.seat(self.deckhand, self.lars, number=1)
        self.assertEqual(self.deckhands(), [None, self.lars])
        drive = self.start(self.kurs.pk)
        self.assertEqual(self.deckhands(), [None, self.lars])
        self.seat(self.deckhand, self.user, number=0)
        self.assertEqual(self.deckhands(), [self.user, self.lars])
        self.assertEqual(drive.crew.get(driver=self.lars).seat, 1)

    def test_crew_changes_while_running_keep_the_times_aboard(self):
        drive = self.start(self.kurs.pk)
        self.seat(self.master, self.ingrid)
        member = drive.crew.get()
        self.assertIsNone(member.ended_at)
        self.seat(self.master, self.lars, replace=member.pk)
        self.assertEqual(drive.crew.aboard().get().driver, self.ingrid)
        self.seat(self.deckhand, self.lars)
        self.client.post(self.url("boat_crew"), {"leave": member.pk})
        member.refresh_from_db()
        self.assertIsNotNone(member.ended_at)
        self.assertEqual(drive.crew.aboard().get().driver, self.lars)
        self.client.post(self.url("boat_crew"), {"leave": drive.crew.aboard().get().pk})
        self.assertFalse(drive.crew.aboard().exists())
        self.assertEqual(drive.crew.count(), 2)

    def test_time_aboard_stops_ashore_and_resumes_aboard(self):
        drive = self.start(self.kurs.pk)
        now = timezone.now()
        CrewMember.objects.create(
            booking=drive,
            driver=self.ingrid,
            role=CrewRole.FARTOYSJEF,
            recorded_at=now - timedelta(hours=2),
            ended_at=now - timedelta(hours=1),
        )
        CrewMember.objects.create(
            booking=drive,
            driver=self.ingrid,
            role=CrewRole.MATROS,
            recorded_at=now - timedelta(minutes=10),
        )
        (person,) = self.client.get(self.url("boat_end")).context["time_aboard"]
        self.assertEqual(person["user"], self.ingrid)
        self.assertAlmostEqual(person["seconds"], 3600 + 600, delta=60)
        self.assertEqual(person["role"], "Matros")

    def test_seats_are_for_the_qualified_and_a_master_may_be_a_deckhand(self):
        self.seat(self.master, self.lars)
        self.assertNotContains(self.client.get(self.url("boat")), "Lars Johansen")
        cards = self.client.get(self.url("boat")).context["cards"]
        master_seat = next(card for card in cards if card["role"] == CrewRole.FARTOYSJEF)
        self.assertFalse(master_seat["form"].fields["user"].queryset.filter(pk=self.lars.pk))
        self.seat(self.deckhand, self.ingrid)
        drive = self.start(self.kurs.pk)
        self.assertEqual(
            [(member.role, member.driver) for member in drive.crew.all()],
            [(CrewRole.MATROS, self.ingrid)],
        )

    def test_four_seats_by_default(self):
        cards = self.client.get(self.url("boat")).context["cards"]
        self.assertEqual(
            [card["role"] for card in cards],
            [CrewRole.FARTOYSJEF, CrewRole.NESTKOMMANDERENDE, CrewRole.MATROS, CrewRole.MATROS],
        )

    def test_nobody_is_aboard_twice(self):
        self.seat(self.master, self.ingrid)
        cards = self.client.get(self.url("boat")).context["cards"]
        self.assertFalse(
            any(card["form"].fields["user"].queryset.filter(pk=self.ingrid.pk) for card in cards)
        )
        self.assertMessages(self.seat(self.deckhand, self.ingrid), [])
        drive = self.start(self.kurs.pk)
        self.assertEqual(drive.crew.count(), 1)

    def test_an_unqualified_crew_choice_reports_its_error(self):
        prefix = f"seat-{self.master.value}-0"
        response = self.client.post(
            self.url("boat_crew"),
            {"seat": prefix, f"{prefix}-role": self.master.value, f"{prefix}-user": self.lars.pk},
            follow=True,
        )
        self.assertContains(response, "Unable to complete this action.")

    def test_adding_a_deckhand_adds_a_seat_and_opens_it(self):
        response = self.client.post(self.url("boat_crew"), {"add": "matros"})
        self.assertRedirects(response, f"{self.url('boat')}?open=matros")
        page = self.client.get(f"{self.url('boat')}?open=matros")
        self.assertContains(page, 'data-role="matros"', count=3)
        self.assertContains(self.client.get(self.url("boat")), 'data-role="matros"', count=2)
        self.seat(self.deckhand, self.lars, number=2)
        self.assertContains(self.client.get(self.url("boat")), 'data-role="matros"', count=3)
        self.assertEqual(self.deckhands(), [None, None, self.lars])
        self.assertEqual(self.client.post(self.url("boat_crew"), {"add": "kokk"}).status_code, 404)

    def test_leaving_before_the_start_takes_the_person_off_the_draft(self):
        self.seat(self.master, self.ingrid)
        self.client.post(self.url("boat_crew"), {"leave": self.ingrid.pk})
        self.assertNotContains(self.client.get(self.url("boat")), "Ingrid Berg")

    def test_expired_drafted_qualification_cannot_start_a_drive(self):
        self.seat(self.deckhand, self.lars)
        QualificationGrant.objects.filter(user=self.lars).update(
            expires=timezone.now() - timedelta(minutes=1)
        )
        self.assertIsNone(self.start(self.kurs.pk))
        self.assertFalse(VehicleBooking.objects.exists())
        self.assertContains(self.client.get(self.url("boat")), "Unable to complete this action.")

    def test_an_oversized_posted_seat_is_rejected_without_saving_a_draft(self):
        number = "9" * 200
        prefix = f"seat-{self.deckhand.value}-{number}"
        response = self.client.post(
            self.url("boat_crew"),
            {"seat": prefix, f"{prefix}-role": self.deckhand.value, f"{prefix}-user": self.lars.pk},
        )
        self.assertEqual(response.status_code, 404)
        self.assertNotContains(self.client.get(self.url("boat")), "Lars Johansen")

    def test_legacy_oversized_draft_and_crew_seats_render_in_a_bounded_slot(self):
        session = self.client.session
        session[f"boat:{self.boat.pk}"] = {
            "crew": [{"role": self.deckhand.value, "user": self.lars.pk, "seat": 32767}]
        }
        session.save()
        page = self.client.get(self.url("boat"))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(self.deckhands()[0], self.lars)
        self.assertLessEqual(len(self.deckhands()), 100)

        session = self.client.session
        session.pop(f"boat:{self.boat.pk}")
        session.save()
        drive = self.start(self.kurs.pk)
        CrewMember.objects.create(
            booking=drive,
            driver=self.lars,
            role=self.deckhand,
            seat=32767,
        )
        page = self.client.get(self.url("boat"))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(self.deckhands()[0], self.lars)
        self.assertLessEqual(len(self.deckhands()), 100)


class LogTests(BoatModeTestCase):
    def log(self, text, recorded_at, **fields):
        return BoatLogEntry.objects.create(
            vehicle=self.boat,
            kind=BoatLogEntry.Kind.LOG,
            recorded_at=recorded_at,
            text=text,
            driver=self.user,
            **fields,
        )

    def test_a_new_entry_records_who_wrote_it_and_the_running_drive(self):
        drive = self.start(self.kurs.pk)
        response = self.client.post(
            self.url("boat_logentry_create"),
            {"recorded_at": "2026-10-09T16:56", "text": "Lensepumpe byttet og testet."},
        )
        self.assertRedirects(response, self.url("boat_logentry_list"))
        entry = BoatLogEntry.objects.get(kind=BoatLogEntry.Kind.LOG)
        self.assertEqual(
            (entry.vehicle, entry.booking, entry.drive_type), (self.boat, drive, self.kurs)
        )
        self.assertEqual(entry.driver, self.user)
        listed = self.client.get(self.url("boat_logentry_list"))
        self.assertNotContains(listed, "Lensepumpe byttet og testet.")
        page = self.client.get(reverse("vehicles:boat_drive", args=[self.boat.pk, drive.pk]))
        self.assertContains(page, "Lensepumpe byttet og testet.")
        self.assertContains(page, "Kari Nordmann")

    def test_an_entry_needs_an_event(self):
        self.client.post(
            self.url("boat_logentry_create"), {"recorded_at": "2026-10-09T16:56", "text": ""}
        )
        self.assertFalse(BoatLogEntry.objects.exists())
        self.client.post(
            self.url("boat_logentry_create"), {"recorded_at": "2026-10-09T16:56", "text": "Olje"}
        )
        entry = BoatLogEntry.objects.get()
        self.assertEqual((entry.booking, entry.drive_type), (None, None))

    def test_the_list_shows_only_log_lines_newest_first(self):
        now = timezone.now()
        self.log("Eldst", now - timedelta(hours=2))
        self.log("Nyest", now)
        BoatLogEntry.objects.create(
            vehicle=self.boat,
            kind=BoatLogEntry.Kind.RADIO,
            recorded_at=now,
            text="Radiolinje",
        )
        page = self.client.get(self.url("boat_logentry_list"))
        self.assertNotContains(page, "Radiolinje")
        self.assertEqual([row.text for row in page.context["rows"]], ["Nyest", "Eldst"])

    def test_the_list_filters_by_type_person_text_and_date(self):
        now = timezone.now()
        self.log("Olje byttet", now, drive_type=self.kurs)
        self.log("Fylt 110 liter diesel", now - timedelta(days=40))
        url = self.url("boat_logentry_list")
        self.assertContains(self.client.get(url), "<td>Loggføring</td>", html=True)
        self.assertNotContains(self.client.get(f"{url}?drive_type={self.kurs.pk}"), "diesel")
        self.assertNotContains(self.client.get(f"{url}?drive_type=none"), "Olje")
        self.assertNotContains(self.client.get(f"{url}?query=diesel"), "Olje")
        self.assertContains(self.client.get(f"{url}?fartoysjef={self.ingrid.pk}"), "Ingen treff")
        day = (now - timedelta(days=1)).date().isoformat()
        self.assertNotContains(self.client.get(f"{url}?date_from={day}"), "diesel")
        self.assertNotContains(self.client.get(f"{url}?date_to={day}"), "Olje")
        self.assertContains(self.client.get(f"{url}?query=ingenting"), "Ingen treff")


class RadioLogTests(BoatModeTestCase):
    def test_the_radio_log_prefills_the_chosen_check_and_keeps_the_line(self):
        page = self.client.get(f"{self.url('boat_radio_log')}?routine=weekly")
        self.assertContains(page, 'value="Kystradio Sør"')
        self.assertContains(page, 'value="VHF k. 70"')
        self.assertContains(page, 'value="Redningsskøyta"')
        response = self.client.post(
            self.url("boat_radio_log"),
            {
                "station_calling": "Redningsskøyta",
                "station_called": "Kystradio Sør",
                "frequency": "VHF k. 70",
                "text": "Ukentlig test OK",
                "routine": "weekly",
            },
        )
        self.assertRedirects(response, f"{self.url('boat_radio_log')}#new-line")
        line = BoatLogEntry.objects.get()
        self.assertEqual(
            (line.vehicle, line.kind, line.routine, line.driver),
            (self.boat, BoatLogEntry.Kind.RADIO, "weekly", self.user),
        )
        page = self.client.get(self.url("boat_radio_log"))
        self.assertContains(page, "Ukentlig test OK")
        self.assertContains(page, "Forevist skipsføreren")

    def test_the_radio_log_shows_only_radio_lines_oldest_first(self):
        now = timezone.now()
        for text, recorded_at, kind in [
            ("Senere", now, BoatLogEntry.Kind.RADIO),
            ("Tidligere", now - timedelta(minutes=5), BoatLogEntry.Kind.RADIO),
            ("Loggføring", now, BoatLogEntry.Kind.LOG),
        ]:
            BoatLogEntry.objects.create(
                vehicle=self.boat, kind=kind, recorded_at=recorded_at, text=text
            )
        pages = self.client.get(self.url("boat_radio_log")).context["pages"]
        self.assertEqual(
            [line.text for page in pages for line in page["lines"]], ["Tidligere", "Senere"]
        )

    def test_a_line_during_a_drive_belongs_to_it(self):
        drive = self.start(self.kurs.pk)
        self.client.post(self.url("boat_radio_log"), {"text": "Daglig test OK", "routine": "daily"})
        self.assertEqual(BoatLogEntry.objects.get(kind=BoatLogEntry.Kind.RADIO).booking, drive)

    def test_an_empty_line_is_not_saved(self):
        response = self.client.post(self.url("boat_radio_log"), {"routine": ""})
        self.assertContains(
            response,
            '<div id="messages"><div class="alert alert-danger" role="alert">'
            "Check the form and try again.</div></div>",
            html=True,
        )
        self.assertFalse(BoatLogEntry.objects.exists())

    def test_a_field_error_in_the_radio_log_shows_in_messages(self):
        response = self.client.post(
            self.url("boat_radio_log"), {"station_calling": "x" * 101, "routine": ""}
        )
        self.assertContains(response, '<div class="alert alert-danger" role="alert">')
        self.assertContains(response, "100")
        self.assertFalse(BoatLogEntry.objects.exists())


class BoatDriveLogTests(BoatModeTestCase):
    def note(self, text):
        now = timezone.localtime().strftime("%Y-%m-%dT%H:%M")
        self.client.post(
            self.url("boat_logentry_create"),
            {"recorded_at": now, "text": text},
        )

    def test_an_ended_drive_keeps_its_notes_in_the_log(self):
        drive = self.start(self.kurs.pk)
        self.note("Mann over bord-øvelse")
        self.client.post(self.url("boat_end"), {"mileage": "130", "fuel": "50"})
        url = reverse("vehicles:boat_drive", args=[self.boat.pk, drive.pk])
        self.assertContains(self.client.get(self.url("boat_logentry_list")), url)
        page = self.client.get(url)
        self.assertContains(page, "Mann over bord-øvelse")
        self.assertContains(page, "Kari Nordmann")
        self.assertEqual(page.context["reading"].mileage, 130)

    def test_notes_and_finds_share_the_drive_log(self):
        drive = self.start(self.kurs.pk)
        self.client.post(self.url("boat_find"))
        self.note("Notat")
        page = self.client.get(reverse("vehicles:boat_drive", args=[self.boat.pk, drive.pk]))
        texts = {text for _time, _kind, text, _by, _line in page.context["events"]}
        self.assertTrue({"Funn registrert", "Notat"} <= texts)
        self.assertNotContains(self.client.get(self.url("boat_logentry_list")), "Notat")

    def test_another_boats_drive_is_not_found(self):
        drive = self.start(self.kurs.pk)
        other = Vehicle.objects.create(name="Jolle", type=Vehicle.BOAT)
        url = reverse("vehicles:boat_drive", args=[other.pk, drive.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
