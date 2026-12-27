import requests
from django.http import HttpResponse, StreamingHttpResponse
from django.views.generic import TemplateView, View

from ephios.extra.mixins import CustomCheckPermissionMixin
from ephios_vehicles.models import STREAM_URL, ais, usable_boats
from ephios_vehicles.views.boat import BoatMapMixin


class PlannerView(BoatMapMixin, TemplateView):
    template_name = "vehicles/boat/planner.html"
    speeds, rings = [10, 15, 20, 25, 30, 35, 40], [0, 10, 15, 30]

    def get_context_data(self, **kwargs):
        return super().get_context_data(position=self.boat.position, **kwargs)


class ShipsView(CustomCheckPermissionMixin, View):
    """BarentsWatch's AIS stream for the ships in the box, relayed as server-sent events."""

    def has_permission(self):
        user = self.request.user
        return user.has_perm("vehicles.add_vehicle_log") and usable_boats(user).exists()

    def get(self, request):
        try:
            w, s, e, n = map(float, request.GET["bbox"].split(","))
            box = {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}
            # Every position report as it comes, not thinned out by BarentsWatch.
            area = {
                "modelType": "Simple",
                "modelFormat": "Geojson",
                "downsample": False,
                "geometry": box,
            }
            stream = ais(STREAM_URL, area, timeout=(8, 600), stream=True)
        except (requests.RequestException, ValueError, KeyError):
            stream = None
        if not stream:
            return HttpResponse(status=204)
        return StreamingHttpResponse(stream.iter_content(None), content_type="text/event-stream")
