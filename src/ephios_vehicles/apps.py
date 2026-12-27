import importlib.util
import sys
import threading

from django.utils.translation import gettext_lazy as _

from ephios.core.plugins import PluginConfig


class PluginApp(PluginConfig):
    name = "ephios_vehicles"
    label = "vehicles"

    class EphiosPluginMeta:
        name = _("Vehicle Management")
        author = "Laksevåg Røde Kors"
        description = _(
            "This plugin lets you manage vehicles, bookings, driving logs, maintenance and inspections."
        )

    def ready(self):
        from . import receivers  # noqa: F401

        if "gunicorn" in sys.argv[0] and importlib.util.find_spec("opendrift") is not None:
            # OpenDrift takes seconds to import; load it before the boat page asks for it.
            from .views.opendrift import leeway

            threading.Thread(target=leeway, daemon=True).start()
