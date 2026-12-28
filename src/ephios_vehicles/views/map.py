from datetime import UTC, datetime, timedelta
from math import cos, isfinite, radians
from urllib.parse import urlsplit

from csp.decorators import csp_update
from django import forms
from django.contrib import messages
from django.contrib.messages.views import SuccessMessageMixin
from django.db.models import Q
from django.http import JsonResponse
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from django.views.generic import CreateView, DeleteView, FormView, TemplateView, UpdateView
from dynamic_preferences.forms import global_preference_form_builder
from dynamic_preferences.registries import global_preferences_registry

from ephios.extra.mixins import CustomPermissionRequiredMixin, StaffRequiredMixin
from ephios_vehicles.models import Geozone, MapProvider, Vehicle, VehicleTracker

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


def map_default_center():
    preferences = global_preferences_registry.manager()
    raw_lat = (preferences.get("map__default_latitude", no_cache=True) or "").strip()
    raw_lon = (preferences.get("map__default_longitude", no_cache=True) or "").strip()
    if not raw_lat or not raw_lon:
        return None, None
    try:
        lat, lon = float(raw_lat), float(raw_lon)
    except ValueError:
        return None, None
    if not (isfinite(lat) and isfinite(lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None, None
    return lat, lon


def map_default_zoom():
    raw = (
        global_preferences_registry.manager().get("map__default_zoom", no_cache=True) or ""
    ).strip()
    if not raw:
        return None
    try:
        zoom = int(raw)
    except ValueError:
        return None
    return zoom if 0 <= zoom <= 22 else None


def map_tile_origin(url):
    text = (url or "").strip()
    if not text or any(ch.isspace() or ch in ";,'\"<>" for ch in text):
        return ""
    parsed = urlsplit(text)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return ""
    host = parsed.hostname or ""
    if not host:
        return ""
    if "{s}" in host:
        if not host.startswith("{s}.") or "{s}" in host[4:] or not host[4:].strip("."):
            return ""
        csp_host = f"*.{host[4:]}"
    else:
        csp_host = host
    if "{" in csp_host or "}" in csp_host:
        return ""
    try:
        port = parsed.port
    except ValueError:
        return ""
    netloc = f"{csp_host}:{port}" if port is not None else csp_host
    return f"{parsed.scheme}://{netloc}"


def map_tile_origins(providers=None):
    if providers is None:
        providers = MapProvider.objects.filter(is_active=True)
    origins = []
    seen = set()
    for provider in providers:
        url = provider.tile_url if hasattr(provider, "tile_url") else provider
        origin = map_tile_origin(url)
        if origin and origin not in seen:
            seen.add(origin)
            origins.append(origin)
    return origins


def _serialize_provider(provider):
    return {
        "id": provider.pk,
        "name": provider.name,
        "tile_url": provider.tile_url,
        "attribution": provider.attribution,
        "subdomains": provider.subdomains,
        "min_zoom": provider.min_zoom,
        "max_zoom": provider.max_zoom,
    }


def map_config_for(mode="map", *, include_geozones=False):
    active = list(MapProvider.objects.filter(is_active=True))
    base_layers = [p for p in active if p.layer_type == MapProvider.LayerType.BASE]
    overlays = [p for p in active if p.layer_type == MapProvider.LayerType.OVERLAY]
    default_attr = "is_default_boat" if mode == "boat" else "is_default_map"
    default_provider = next((p for p in base_layers if getattr(p, default_attr)), None)
    if default_provider is None and base_layers:
        default_provider = base_layers[0]
    default_lat, default_lng = map_default_center()
    geozones = []
    if include_geozones:
        geozones = [
            {
                "id": zone.pk,
                "name": zone.name,
                "latitude": zone.latitude,
                "longitude": zone.longitude,
                "radius_meters": zone.radius_meters,
            }
            for zone in Geozone.objects.filter(show_on_map=True)
        ]
    return {
        "base_layers": [_serialize_provider(p) for p in base_layers],
        "overlays": [_serialize_provider(p) for p in overlays],
        "default_provider_id": default_provider.pk if default_provider else None,
        "default_lat": default_lat,
        "default_lng": default_lng,
        "default_zoom": map_default_zoom(),
        "geozones": geozones,
    }


def geozone():
    """Combined Q filter for all active geozones, or None when none are active."""
    zones = list(Geozone.objects.filter(is_active=True))
    if not zones:
        return None
    combined = Q()
    for zone in zones:
        if not (isfinite(zone.latitude) and isfinite(zone.longitude)):
            continue
        north = zone.radius_meters / 111_111.0
        east = north / max(cos(radians(zone.latitude)), 1e-6)
        combined |= Q(
            latitude__range=(zone.latitude - north, zone.latitude + north),
            longitude__range=(zone.longitude - east, zone.longitude + east),
        )
    return combined or None


class MapProviderForm(forms.ModelForm):
    class Meta:
        model = MapProvider
        fields = [
            "name",
            "tile_url",
            "attribution",
            "layer_type",
            "subdomains",
            "min_zoom",
            "max_zoom",
            "is_default_map",
            "is_default_boat",
            "is_active",
        ]


class GeozoneForm(forms.ModelForm):
    class Meta:
        model = Geozone
        fields = ["name", "latitude", "longitude", "radius_meters", "is_active", "show_on_map"]


class MapSettingsView(StaffRequiredMixin, SuccessMessageMixin, FormView):
    template_name = "vehicles/map_settings.html"
    success_message = _("Settings saved successfully.")

    def get_form_class(self):
        return global_preference_form_builder(section="map")

    def get_context_data(self, **kwargs):
        kwargs.setdefault("mapprovider_list", MapProvider.objects.all())
        kwargs.setdefault("geozone_list", Geozone.objects.all())
        return super().get_context_data(**kwargs)

    def form_valid(self, form):
        form.update_preferences()
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("vehicles:map_settings")


class MapProviderCreateView(StaffRequiredMixin, SuccessMessageMixin, CreateView):
    model = MapProvider
    form_class = MapProviderForm
    template_name = "vehicles/mapprovider_form.html"
    success_url = reverse_lazy("vehicles:map_settings")
    success_message = _("Map provider saved successfully.")


class MapProviderUpdateView(StaffRequiredMixin, SuccessMessageMixin, UpdateView):
    model = MapProvider
    form_class = MapProviderForm
    template_name = "vehicles/mapprovider_form.html"
    success_url = reverse_lazy("vehicles:map_settings")
    success_message = _("Map provider saved successfully.")


class MapProviderDeleteView(StaffRequiredMixin, DeleteView):
    model = MapProvider
    template_name = "vehicles/mapprovider_confirm_delete.html"

    def get_success_url(self):
        messages.info(
            self.request,
            _("Map provider {provider} successfully deleted.").format(provider=self.object),
        )
        return reverse("vehicles:map_settings")


class GeozoneCreateView(StaffRequiredMixin, SuccessMessageMixin, CreateView):
    model = Geozone
    form_class = GeozoneForm
    template_name = "vehicles/geozone_form.html"
    success_url = reverse_lazy("vehicles:map_settings")
    success_message = _("Geozone saved successfully.")


class GeozoneUpdateView(StaffRequiredMixin, SuccessMessageMixin, UpdateView):
    model = Geozone
    form_class = GeozoneForm
    template_name = "vehicles/geozone_form.html"
    success_url = reverse_lazy("vehicles:map_settings")
    success_message = _("Geozone saved successfully.")


class GeozoneDeleteView(StaffRequiredMixin, DeleteView):
    model = Geozone
    template_name = "vehicles/geozone_confirm_delete.html"

    def get_success_url(self):
        messages.info(
            self.request,
            _("Geozone {geozone} successfully deleted.").format(geozone=self.object),
        )
        return reverse("vehicles:map_settings")


class MapView(CustomPermissionRequiredMixin, TemplateView):
    permission_required = "vehicles.view_position_vehicle"
    template_name = "vehicles/map.html"

    @cached_property
    def map_config(self):
        return map_config_for("map", include_geozones=True)

    def dispatch(self, request, *args, **kwargs):
        handler = super().dispatch
        origins = map_tile_origins(
            [p["tile_url"] for p in self.map_config["base_layers"] + self.map_config["overlays"]]
        )
        if origins:
            handler = csp_update({"img-src": origins})(handler)
        return handler(request, *args, **kwargs)

    @cached_property
    def located(self):
        return Vehicle.objects.permitted(self.request.user, "vehicles.view_vehicle")

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            map_config=self.map_config,
            has_map_providers=bool(self.map_config["base_layers"]),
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
