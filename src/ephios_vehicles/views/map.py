from datetime import UTC, datetime, timedelta
from math import cos, isfinite, radians
from urllib.parse import urlsplit

from csp.decorators import csp_update
from django.contrib.messages.views import SuccessMessageMixin
from django.db.models import Q
from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from django.views.generic import FormView, TemplateView
from dynamic_preferences.forms import global_preference_form_builder
from dynamic_preferences.registries import global_preferences_registry

from ephios.extra.mixins import CustomPermissionRequiredMixin, StaffRequiredMixin
from ephios_vehicles.dynamic_preferences_registry import (
    DEFAULT_GEOZONE_RADIUS_METERS,
    DEFAULT_SEA_TILE_URL,
)
from ephios_vehicles.models import Vehicle, VehicleTracker

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def moment(value, default):
    try:
        return EPOCH + timedelta(milliseconds=int(value))
    except (TypeError, ValueError, OverflowError):
        return default


def point(reading):
    if reading is None:
        return None
    return [reading.latitude, reading.longitude, round(reading.recorded_at.timestamp() * 1000)]


def map_tile_url():
    return global_preferences_registry.manager()["map__tile_url"]


def map_tile_attribution():
    return global_preferences_registry.manager()["map__tile_attribution"]


def map_sea_tile_url():
    return (
        global_preferences_registry.manager().get("map__sea_tile_url", no_cache=True)
        or DEFAULT_SEA_TILE_URL
    )


def map_default_center():
    preferences = global_preferences_registry.manager()
    return float(preferences["map__default_latitude"]), float(preferences["map__default_longitude"])


def map_default_zoom():
    return int(global_preferences_registry.manager()["map__default_zoom"])


def map_tile_origin(url=None):
    tile_url = map_tile_url() if url is None else url
    parsed = urlsplit(tile_url)
    if not (parsed.scheme and parsed.netloc):
        return ""
    netloc = parsed.netloc.replace("{s}", "*")
    return f"{parsed.scheme}://{netloc}"


def geozone():
    """The configured home base geozone Q filter, or None when unconfigured."""
    preferences = global_preferences_registry.manager()
    raw_lat = (preferences.get("map__geozone_latitude", no_cache=True) or "").strip()
    raw_lon = (preferences.get("map__geozone_longitude", no_cache=True) or "").strip()
    if not raw_lat or not raw_lon:
        return None
    try:
        latitude, longitude = float(raw_lat), float(raw_lon)
    except ValueError:
        return None
    if not (isfinite(latitude) and isfinite(longitude)):
        return None
    radius_meters = (
        preferences.get("map__geozone_radius_meters", no_cache=True)
        or DEFAULT_GEOZONE_RADIUS_METERS
    )
    north = radius_meters / 111_111.0
    east = north / max(cos(radians(latitude)), 1e-6)
    return Q(
        latitude__range=(latitude - north, latitude + north),
        longitude__range=(longitude - east, longitude + east),
    )


class MapSettingsView(StaffRequiredMixin, SuccessMessageMixin, FormView):
    template_name = "vehicles/map_settings.html"
    success_message = _("Settings saved successfully.")

    def get_form_class(self):
        return global_preference_form_builder(section="map")

    def form_valid(self, form):
        form.update_preferences()
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("vehicles:map_settings")


class MapView(CustomPermissionRequiredMixin, TemplateView):
    permission_required = "vehicles.view_position_vehicle"
    template_name = "vehicles/map.html"

    def dispatch(self, request, *args, **kwargs):
        origin = map_tile_origin()
        handler = super().dispatch
        if origin:
            handler = csp_update({"img-src": [origin]})(handler)
        return handler(request, *args, **kwargs)

    @cached_property
    def located(self):
        return Vehicle.objects.permitted(self.request.user, "vehicles.view_vehicle")

    def get_context_data(self, **kwargs):
        lat, lng = map_default_center()
        return super().get_context_data(
            tiles_url=map_tile_url(),
            tiles_attribution=map_tile_attribution(),
            default_lat=str(lat),
            default_lng=str(lng),
            default_zoom=str(map_default_zoom()),
            **kwargs,
        )


class MapPositionsView(MapView):
    def get(self, request, *args, **kwargs):
        now = timezone.now()
        start = max(moment(request.GET.get("from"), now), now - timedelta(days=8))
        tracks = {vehicle.sender: [] for vehicle in self.located if vehicle.sender}
        if tracks:
            readings = VehicleTracker.objects.filter(
                imei__in=tracks, recorded_at__gte=start, latitude__isnull=False
            )
            for reading in readings.order_by("recorded_at"):
                tracks[reading.imei].append(point(reading))
        return JsonResponse({
            "positions": {vehicle.pk: point(vehicle.position) for vehicle in self.located},
            "tracks": {vehicle.pk: tracks.get(vehicle.sender, []) for vehicle in self.located},
        })
