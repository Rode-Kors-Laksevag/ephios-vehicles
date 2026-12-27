from datetime import UTC, datetime
from functools import cached_property
from urllib.parse import urlsplit

from csp.decorators import csp_update
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views.generic import TemplateView, View
from dynamic_preferences.exceptions import NotFoundInRegistry
from dynamic_preferences.registries import global_preferences_registry

from ephios.core.plugins import is_receiver_path_enabled
from ephios.extra.mixins import CustomPermissionRequiredMixin
from ephios_vehicles.dynamic_preferences_registry import (
    DEFAULT_MAP_LATITUDE,
    DEFAULT_MAP_LONGITUDE,
    DEFAULT_MAP_TILES_URL,
)
from ephios_vehicles.forms import CrewSlotForm, VehicleLogForm
from ephios_vehicles.models import (
    SEATS,
    SESSION_KEY,
    BoatLogEntry,
    CrewMember,
    CrewRole,
    DriveType,
    Vehicle,
    VehicleBooking,
    active_drive,
    drive_on,
    qualified_for,
    usable_boats,
)

OTHER = VehicleLogForm.OTHER


def boat_of(request, pk, *, lock=False):
    """A boat this person may start, or the boat of their own running drive."""
    if lock:
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        get_object_or_404(Vehicle.objects.select_for_update(), pk=pk)
    return get_object_or_404(usable_boats(request.user), pk=pk)


class BoatPermissionMixin(CustomPermissionRequiredMixin):
    """Resolve the boat named by the URL for someone allowed to use it, and expose it in context."""

    permission_required = "vehicles.add_vehicle_log"
    accept_object_perms = False

    @cached_property
    def boat(self):
        return boat_of(self.request, self.kwargs["pk"])

    def get_context_data(self, **kwargs):
        return super().get_context_data(boat=self.boat, **kwargs)


class BoatActionView(BoatPermissionMixin, View):
    http_method_names = ["post"]


def _map_preference(name, default):
    """Read a shared preference from optional ephios-map when enabled, else fall back."""
    if not is_receiver_path_enabled("ephios_map"):
        return default
    try:
        value = global_preferences_registry.manager().get(f"map__{name}", no_cache=True)
    except (KeyError, NotFoundInRegistry):
        return default
    return default if value in (None, "") else value


class BoatMapMixin(BoatPermissionMixin):
    def _map_tiles_url(self):
        return _map_preference("sea_tile_url", DEFAULT_MAP_TILES_URL)

    def dispatch(self, request, *args, **kwargs):
        parsed = urlsplit(self._map_tiles_url())
        netloc = parsed.netloc.replace("{s}", "*")
        origin = f"{parsed.scheme}://{netloc}" if parsed.scheme and netloc else ""
        handler = super().dispatch
        if origin:
            handler = csp_update({"img-src": [origin]})(handler)
        return handler(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            default_lat=float(_map_preference("default_latitude", DEFAULT_MAP_LATITUDE)),
            default_lon=float(_map_preference("default_longitude", DEFAULT_MAP_LONGITUDE)),
            tiles_url=self._map_tiles_url(),
            **kwargs,
        )


def running_on(request, pk):
    boat = boat_of(request, pk, lock=True)
    if (running := drive_on(request.user, boat)) is None:
        raise PermissionDenied
    return boat, running


def sar_mode(request):
    return bool(request.session.get(SESSION_KEY))


def load_draft(request, boat):
    """What is picked before the drive starts: the drive type and the crew."""
    return request.session.get(f"boat:{boat.pk}", {})


def save_draft(request, boat, draft):
    if draft:
        request.session[f"boat:{boat.pk}"] = draft
    else:
        request.session.pop(f"boat:{boat.pk}", None)


def chosen_type(request, draft):
    """The drive type picked, or the SAR type when SAR mode brought the person here."""
    if chosen := draft.get("drive_type"):
        return chosen
    if sar_mode(request) and (sar := DriveType.objects.sar_drive_type()):
        return str(sar.pk)
    return ""


def seat_of(prefix):
    """The seat number a crew card's prefix names."""
    number = prefix.rpartition("-")[2]
    return int(number) if number.isascii() and number.isdecimal() and len(number) <= 2 else None


def crew_cards(request, draft, running):
    """One card per seat of each role, each person on the seat they were picked for."""
    if running is not None:
        aboard = list(running.crew.aboard().select_related("driver"))
    else:
        users = get_user_model().objects.in_bulk([entry["user"] for entry in draft.get("crew", [])])
        aboard = [
            CrewMember(role=entry["role"], driver=users.get(entry["user"]), seat=entry.get("seat"))
            for entry in draft.get("crew", [])
        ]
    taken = [member.driver_id for member in aboard if member.driver_id]
    cards = []
    for role in CrewRole:
        filled = [member for member in aboard if member.role == role][:100]
        count = max(
            SEATS[role] + (request.GET.get("open") == role.value),
            len(filled),
            *(member.seat + 1 for member in filled if member.seat is not None),
        )
        count = min(count, 100)
        seats = [None] * count
        for member in filled:
            if member.seat is not None and 0 <= member.seat < count and seats[member.seat] is None:
                seats[member.seat] = member
        for member in filled:
            if member not in seats:
                seats[seats.index(None)] = member
        for number, member in enumerate(seats):
            prefix = f"seat-{role.value}-{number}"
            cards.append({
                "role": role,
                "member": member,
                "form": CrewSlotForm(role=role, prefix=prefix, aboard=taken),
            })
    return cards


def time_aboard(drive, until):
    """Seconds aboard per person on this drive, a stint still aboard counted up to until."""
    people = {}
    for member in drive.crew.select_related("driver"):
        person = people.setdefault(member.driver_id, {"user": member.driver, "seconds": 0})
        person["role"] = member.get_role_display()
        person["seconds"] += int(((member.ended_at or until) - member.recorded_at).total_seconds())
    return list(people.values())


class BoatView(BoatPermissionMixin, TemplateView):
    template_name = "vehicles/boat/boat.html"

    def get_context_data(self, **kwargs):
        boat, request = self.boat, self.request
        running = active_drive(boat)
        controls = running is not None and running.current_driver_id == request.user.pk
        draft = load_draft(request, boat)
        if running is not None:
            chosen = str(running.drive_type_id) if running.drive_type_id else OTHER
        else:
            chosen = chosen_type(request, draft)
        busy = running is not None or VehicleBooking.objects.drive_of(request.user) is not None
        engine_runs = (
            BoatLogEntry.objects.engine_runs(running) if running else BoatLogEntry.objects.none()
        )
        drive_types = DriveType.objects.selectable(sar_mode(request))
        if running and running.drive_type_id:
            drive_types |= DriveType.objects.filter(pk=running.drive_type_id)
        types = [
            {
                "value": str(drive_type.pk),
                "label": drive_type.name,
                "icon": drive_type.icon or "road",
                "chosen": str(drive_type.pk) == chosen,
            }
            for drive_type in drive_types
        ]
        types.append({
            "value": OTHER,
            "label": _("Annet"),
            "icon": "ellipsis-h",
            "chosen": chosen == OTHER,
        })
        return super().get_context_data(
            running=running,
            controls=controls,
            can_start=not busy and bool(chosen),
            types=types,
            other_chosen=chosen == OTHER,
            other_purpose=(
                running.purpose if running is not None and running.drive_type_id is None else ""
            ),
            cards=crew_cards(request, draft, running),
            add_role=CrewRole.MATROS,
            engine=engine_runs.running().first(),
            engine_finished=int(engine_runs.filter(ended_at__isnull=False).total().total_seconds()),
            **kwargs,
        )


class TypeView(BoatActionView):
    def post(self, request, *args, **kwargs):
        boat = self.boat
        if active_drive(boat) is None:
            draft = load_draft(request, boat)
            chosen = request.POST.get("drive_type", "")
            if (
                chosen == OTHER
                or DriveType.objects
                .selectable(sar_mode(request))
                .filter(pk=chosen if chosen.isdecimal() else None)
                .exists()
            ):
                draft["drive_type"] = chosen
                save_draft(request, boat, draft)
        return redirect("vehicles:boat", boat.pk)


class CrewView(BoatActionView):
    @transaction.atomic
    def post(self, request, *args, **kwargs):
        boat = boat_of(request, kwargs["pk"], lock=True)
        running = active_drive(boat)
        if running is not None and running.current_driver_id != request.user.pk:
            raise PermissionDenied
        draft = load_draft(request, boat)
        if "add" in request.POST:
            role = request.POST["add"]
            if role not in CrewRole.values:
                raise Http404
            return redirect(f"{reverse('vehicles:boat', args=[boat.pk])}?open={role}")
        if "leave" in request.POST:
            self.leave(draft, running, request.POST["leave"])
        else:
            seat = request.POST.get("seat", "")
            form = CrewSlotForm(request.POST, prefix=seat)
            if not form.is_valid():
                for errors in form.errors.values():
                    messages.error(request, errors[0])
            elif user := form.cleaned_data["user"]:
                number = seat_of(seat)
                if number is None:
                    raise Http404
                if request.POST.get("replace"):
                    self.leave(draft, running, request.POST["replace"])
                self.board(draft, running, form.cleaned_data["role"], user, number)
        save_draft(request, boat, draft)
        return redirect("vehicles:boat", boat.pk)

    def board(self, draft, running, role, user, seat):
        """Puts a person on a seat unless they are aboard already."""
        if running is None:
            crew = draft.setdefault("crew", [])
            if all(entry["user"] != user.pk for entry in crew):
                crew.append({"role": role.value, "user": user.pk, "seat": seat})
        elif not running.crew.aboard().filter(driver=user).exists():
            CrewMember.objects.create(
                booking=running, driver=user, role=role, seat=seat, recorded_by=self.request.user
            )

    def leave(self, draft, running, who):
        """Takes a person off their seat: a crew member by pk, or a drafted user by pk."""
        if running is not None:
            running.crew.aboard().filter(pk=who if who.isdecimal() else None).update(
                ended_at=timezone.now(), ended_by=self.request.user
            )
        else:
            draft["crew"] = [entry for entry in draft.get("crew", []) if str(entry["user"]) != who]


class StartView(BoatActionView):
    @transaction.atomic
    def post(self, request, *args, **kwargs):
        boat = self.boat
        if drive_on(request.user, boat) is not None:
            return redirect("vehicles:boat", boat.pk)
        draft = load_draft(request, boat)
        chosen = chosen_type(request, draft)
        drive_type = None
        if chosen == OTHER:
            purpose = request.POST.get("other_purpose", "")
        else:
            drive_type = (
                DriveType.objects.selectable(sar_mode(request)).filter(pk=chosen or None).first()
            )
            if drive_type is None:
                return redirect("vehicles:boat", boat.pk)
            purpose = drive_type.name
        try:
            for entry in draft.get("crew", []):
                role = CrewRole(entry["role"])
                if not qualified_for(role).filter(pk=entry["user"]).exists():
                    raise ValidationError(_("Unable to complete this action."))
            drive = VehicleBooking.objects.start(
                request.user, boat, purpose=purpose, drive_type=drive_type
            )
        except ValidationError as error:
            messages.error(request, error.messages[0])
            return redirect("vehicles:boat", boat.pk)
        CrewMember.objects.bulk_create(
            CrewMember(
                vehicle=boat,
                booking=drive,
                driver_id=entry["user"],
                role=entry["role"],
                seat=entry.get("seat"),
                recorded_by=request.user,
            )
            for entry in draft.get("crew", [])
        )
        save_draft(request, boat, {})
        return redirect("vehicles:boat", boat.pk)


class EndView(BoatPermissionMixin, TemplateView):
    template_name = "vehicles/boat/end.html"
    http_method_names = ["get", "post"]

    def get(self, request, *args, **kwargs):
        self.running = drive_on(request.user, self.boat)
        if self.running is None:
            return redirect("vehicles:boat", self.boat.pk)
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        running, stopped = self.running, timezone.now()
        engine_runs = BoatLogEntry.objects.engine_runs(running)
        engine = engine_runs.running().first()
        finished = int(engine_runs.filter(ended_at__isnull=False).total().total_seconds())
        return super().get_context_data(
            running=running,
            stopped_at=stopped,
            duration=int((stopped - running.opened_at).total_seconds()),
            engine_time=finished
            + (int((stopped - engine.recorded_at).total_seconds()) if engine else 0),
            time_aboard=time_aboard(running, until=stopped),
            **kwargs,
        )

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        boat = self.boat
        drive = VehicleBooking.objects.drive_of(request.user, lock=True)
        if drive is None or drive.vehicle_id != boat.pk:
            raise PermissionDenied
        form = VehicleLogForm(data=request.POST, drive=drive, user=request.user)
        if not form.is_valid():
            for errors in form.errors.values():
                messages.error(request, errors[0])
            return redirect("vehicles:boat_end", boat.pk)
        now = timezone.now()
        stopped = request.POST.get("stopped_at", "")
        if not (stopped.isascii() and stopped.isdecimal() and len(stopped) <= 10):
            stopped = str(int(now.timestamp()))
        stopped = datetime.fromtimestamp(int(stopped), tz=UTC)
        stopped = min(max(stopped, drive.opened_at), now)
        try:
            with transaction.atomic():
                form.save()
                drive.end(closed_at=stopped, ended_by=request.user, record_reading=False)
        except ValidationError as error:
            messages.error(request, error.messages[0])
            return redirect("vehicles:boat", boat.pk)
        request.session.pop(SESSION_KEY, None)
        return redirect("vehicles:boat", boat.pk)


class EngineView(BoatActionView):
    @transaction.atomic
    def post(self, request, *args, **kwargs):
        boat, running = running_on(request, kwargs["pk"])
        BoatLogEntry.toggle_engine(running, request.user)
        return redirect("vehicles:boat", boat.pk)


class FindView(BoatActionView):
    """One tap marks a find in the running drive's log."""

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        boat, running = running_on(request, kwargs["pk"])
        BoatLogEntry.objects.create(
            booking=running,
            drive_type_id=running.drive_type_id,
            driver=request.user,
            kind=BoatLogEntry.Kind.FIND,
            text=_("Funn registrert"),
        )
        return redirect("vehicles:boat", boat.pk)
