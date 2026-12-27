from django.core.management import BaseCommand

from ephios_vehicles.telemetry import Handler, Server


class Command(BaseCommand):
    help = "Receive the vehicle trackers' Teltonika packets on TCP port 5027 until stopped"

    def handle(self, *args, **options):
        with Server(("0.0.0.0", 5027), Handler) as server:  # nosec B104
            server.serve_forever()
