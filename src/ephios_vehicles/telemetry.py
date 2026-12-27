import io
import socketserver
import struct
import threading
from datetime import UTC, datetime, timedelta

from django.db import close_old_connections, transaction

from ephios.core.plugins import is_receiver_path_enabled
from ephios_vehicles.models import Vehicle, VehicleTracker


def crc16(data):
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def decode(imei, data):
    stream = io.BytesIO(data)

    def read(layout):
        return struct.unpack(layout, stream.read(struct.calcsize(layout)))

    codec, count = read(">BB")
    if codec != 0x8E:
        raise ValueError("Not Codec 8 Extended")
    readings = []
    for _ in range(count):
        timestamp, _, longitude, latitude, _, _, satellites, _, _, _ = read(">QBiihHBHHH")
        values = {}
        for size in "BHIq":  # signed, so an eight-byte value always fits the bigint column
            values.update(read(">H" + size) for _ in range(read(">H")[0]))
        for _ in range(read(">H")[0]):
            key, length = read(">HH")
            values[key] = min(int.from_bytes(stream.read(length), "big"), 2**63 - 1)
        if timestamp < 253402300800000:  # datetime ends at year 9999; a later reading is skipped
            reading = VehicleTracker(
                imei=imei,
                recorded_at=datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=timestamp),
                fuel=values.get(48),
                mileage=values.get(389),
            )
            valid = satellites and values.get(69, 1) == 1
            if valid and abs(latitude) <= 90e7 and abs(longitude) <= 180e7:
                reading.latitude, reading.longitude = latitude / 1e7, longitude / 1e7
            readings.append(reading)
    if read(">B")[0] != count or stream.read():
        raise ValueError("The record counts disagree")
    return readings


def save(imei, readings):
    if not is_receiver_path_enabled("ephios_vehicles"):
        return
    with transaction.atomic():
        vehicle = Vehicle.objects.select_for_update().get(sender=imei)
        VehicleTracker.objects.bulk_create(readings, ignore_conflicts=True)
        newest = VehicleTracker.objects.filter(imei=imei).order_by("-recorded_at")
        for field, limit in (("fuel", 100), ("mileage", 2**31 - 1)):
            value = newest.exclude(**{field: None}).values_list(field, flat=True).first()
            if value is not None and 0 <= value <= limit:
                setattr(vehicle, field, int(value))
        Vehicle.objects.filter(pk=vehicle.pk).update(fuel=vehicle.fuel, mileage=vehicle.mileage)


class Handler(socketserver.StreamRequestHandler):
    timeout = 15

    def handle(self):
        if self.rfile.read(2) != b"\x00\x0f":
            return
        imei = self.rfile.read(15).decode("ascii", "replace")
        vehicle = Vehicle.objects.filter(sender=imei).first()
        accepted = vehicle is not None and vehicle.sends_telemetry
        self.wfile.write(bytes([accepted]))
        self.connection.settimeout(360)
        while accepted and (first := self.rfile.read(1)):
            if first == b"\xff":
                continue
            preamble, length = struct.unpack(">II", first + self.rfile.read(7))
            if preamble or not 3 <= length <= 1280:
                raise ValueError("Invalid frame")
            data, crc = struct.unpack(f">{length}sI", self.rfile.read(length + 4))
            if crc != crc16(data):
                raise ValueError("CRC mismatch")
            readings = decode(imei, data)
            close_old_connections()
            save(imei, readings)
            self.wfile.write(struct.pack(">I", data[1]))  # skipped readings count too


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def verify_request(self, *args):
        return threading.active_count() <= 16
