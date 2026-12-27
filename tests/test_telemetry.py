import socket
import struct
import threading
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest import mock

from django.test import TransactionTestCase

from ephios_vehicles.models import Vehicle, VehicleTracker
from ephios_vehicles.telemetry import Handler, Server, crc16, decode, save
from tests.conftest import enable_vehicles_plugin, only

IMEI = "000000000000000"
HANDSHAKE = b"\x00\x0f" + IMEI.encode()
NOON = datetime(2026, 9, 22, 12, tzinfo=UTC)
# Synthetic Codec 8E: GPS, ignition, fuel, negative temperature, RPM, volts, VIN.
PACKET = bytes.fromhex(
    "00000000000000638e01000001a0c4506c00000328b74023f10cc0000c005a08002a"
    "00ef0009000300ef010030640020fb00030024039c0042350c0043102c000101850000"
    "5c160001270f000000000000007b0001010000115445535456494e30303030303030303031010000a708"
)
# The Teltonika wiki's Codec 8 Extended example: one record without satellites.
REFERENCE = bytes.fromhex(
    "000000000000004a8e010000016b412cee000100000000000000000000000000000000010005000100010100"
    "010011001d00010010015e2c880002000b000000003544c87a000e000000001dd7e06a00000100002994"
)


def record(moment, latitude=60.3, longitude=5.3, satellites=8, wide=(), variable=(), **io):
    """A Codec 8 Extended record; its IO values, given as ``io_48=...``, are four bytes long."""
    values = {int(key.removeprefix("io_")): value for key, value in io.items()}
    milliseconds = moment if isinstance(moment, int) else round(moment.timestamp() * 1000)
    total = len(values) + len(wide) + len(variable)
    position = (round(longitude * 1e7), round(latitude * 1e7), 0, 90, satellites, 42)
    head = struct.pack(">QBiihHBHHH", milliseconds, 0, *position, 0, total)
    fours = b"".join(struct.pack(">HI", key, value) for key, value in values.items())
    eights = b"".join(struct.pack(">HQ", key, value) for key, value in wide)
    unbounded = b"".join(struct.pack(">HH", key, len(raw)) + raw for key, raw in variable)
    return (
        head
        + struct.pack(">HHH", 0, 0, len(values))
        + fours
        + struct.pack(">H", len(wide))
        + eights
        + struct.pack(">H", len(variable))
        + unbounded
    )


def packet(*records):
    data = bytes([0x8E, len(records)]) + b"".join(records) + bytes([len(records)])
    return struct.pack(">II", 0, len(data)) + data + struct.pack(">I", crc16(data))


def readings(*records):
    return decode(IMEI, packet(*records)[8:-4])


class TelemetryTests(TransactionTestCase):
    def setUp(self):
        enable_vehicles_plugin()
        self.vehicle = Vehicle.objects.create(name="Tracker car", fuel=90, mileage=1, sender=IMEI)

    @contextmanager
    def receiver(self):
        with (
            Server(("127.0.0.1", 0), Handler) as server,
            mock.patch.object(Server, "handle_error") as self.dropped,
        ):
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                yield server.server_address
            finally:
                server.shutdown()
                worker.join(3)

    def connect(self, address, greeting=HANDSHAKE):
        client = socket.create_connection(address, timeout=3)
        self.addCleanup(client.close)
        client.sendall(greeting)
        return client

    def test_the_go_decoders_test_frames_decode_to_the_same_values(self):
        [reading] = decode(IMEI, PACKET[8:-4])
        self.assertEqual(reading.recorded_at, datetime(2026, 9, 21, 14, 13, 20, tzinfo=UTC))
        self.assertEqual((reading.latitude, reading.longitude), (60.3, 5.3))
        self.assertEqual((reading.fuel, reading.mileage), (100, 23574))
        [reading] = decode(IMEI, REFERENCE[8:-4])
        self.assertEqual(reading.recorded_at, datetime(2019, 6, 10, 11, 36, 32, tzinfo=UTC))
        self.assertEqual((reading.latitude, reading.longitude, reading.fuel), (None, None, None))
        self.assertEqual((crc16(PACKET[8:-4]), crc16(REFERENCE[8:-4])), (0xA708, 0x2994))
        for broken in (PACKET[8:-6] + b"\x01", PACKET[8:-4] + b"\x00", b"\x08" + PACKET[9:-4]):
            with self.assertRaises((ValueError, struct.error)):
                decode(IMEI, broken)

    def test_a_reading_without_a_gnss_fix_has_no_position(self):
        [no_fix, no_satellites, fix] = readings(
            record(NOON, io_69=0),
            record(NOON + timedelta(seconds=1), satellites=0),
            record(NOON + timedelta(seconds=2), io_69=1),
        )
        self.assertEqual((no_fix.latitude, no_fix.longitude), (None, None))
        self.assertEqual((no_satellites.latitude, no_satellites.longitude), (None, None))
        self.assertEqual((fix.latitude, fix.longitude), (60.3, 5.3))

    def test_coordinates_beyond_the_globe_are_no_position(self):
        [north, east, corner] = readings(
            record(NOON, latitude=90.5),
            record(NOON + timedelta(seconds=1), longitude=180.5),
            record(NOON + timedelta(seconds=2), latitude=-90, longitude=-180),
        )
        self.assertEqual((north.latitude, north.longitude), (None, None))
        self.assertEqual((east.latitude, east.longitude), (None, None))
        self.assertEqual((corner.latitude, corner.longitude), (-90, -180))

    def acked(self, frame):
        with self.receiver() as address:
            client = self.connect(address, HANDSHAKE + frame)
            self.assertEqual(client.recv(1), b"\x01")
            return client.recv(4)

    def test_fuel_and_mileage_sent_with_their_own_length_are_read(self):
        [short, long] = readings(
            record(NOON, variable=[(48, b"*"), (389, (40000).to_bytes(2, "big"))]),
            record(NOON + timedelta(seconds=1), variable=[(389, (9000000).to_bytes(3, "big"))]),
        )
        self.assertEqual((short.fuel, short.mileage, long.mileage), (42, 40000, 9000000))

    def test_a_value_too_large_for_the_column_is_stored_and_the_frame_acked(self):
        too_wide = [(389, b"\x01" + bytes(8)), (48, b"\xff" * 200)]
        frame = packet(
            record(NOON, wide=[(389, 2**64 - 1)]),
            record(NOON + timedelta(seconds=1), variable=too_wide),
        )
        self.assertEqual(self.acked(frame), b"\0\0\0\2")
        self.assertEqual(VehicleTracker.objects.count(), 2)
        self.vehicle.refresh_from_db()
        self.assertEqual((self.vehicle.fuel, self.vehicle.mileage), (90, 1))
        self.dropped.assert_not_called()

    def test_a_reading_dated_beyond_year_9999_is_skipped_but_acked_with_its_frame(self):
        last = 253402300799999
        frame = packet(record(NOON), record(last + 1), record(last))
        self.assertEqual(self.acked(frame), b"\0\0\0\3")
        self.assertEqual(VehicleTracker.objects.count(), 2)
        self.dropped.assert_not_called()

    def test_an_entirely_skipped_frame_is_acked_and_the_session_keeps_receiving(self):
        skipped = packet(
            record(253402300800000, io_48=10, io_389=40000),
            record(2**64 - 1, io_48=5, io_389=50000),
        )
        valid = packet(record(NOON, io_48=50, io_389=25000))
        with self.receiver() as address:
            client = self.connect(address, HANDSHAKE + skipped)
            self.assertEqual(client.recv(1), b"\x01")
            self.assertEqual(client.recv(4), b"\0\0\0\2")
            self.assertFalse(VehicleTracker.objects.exists())
            self.vehicle.refresh_from_db()
            self.assertEqual((self.vehicle.fuel, self.vehicle.mileage), (90, 1))
            client.sendall(valid)
            self.assertEqual(client.recv(4), b"\0\0\0\1")
        self.assertEqual(VehicleTracker.objects.count(), 1)
        self.vehicle.refresh_from_db()
        self.assertEqual((self.vehicle.fuel, self.vehicle.mileage), (50, 25000))
        self.assertEqual(self.vehicle.position.recorded_at, NOON)
        self.dropped.assert_not_called()

    def test_the_newest_readings_give_the_vehicle_its_fuel_and_mileage(self):
        save(IMEI, readings(record(NOON, 61, io_48=15, io_389=25000)))
        self.vehicle.refresh_from_db()
        self.assertEqual((self.vehicle.fuel, self.vehicle.mileage), (15, 25000))
        save(IMEI, readings(record(NOON - timedelta(hours=1), io_48=80, io_389=3000)))
        save(IMEI, readings(record(NOON + timedelta(minutes=1), 59)))
        save(IMEI, readings(record(NOON + timedelta(minutes=2), satellites=0, io_48=255)))
        self.vehicle.refresh_from_db()
        self.assertEqual((self.vehicle.fuel, self.vehicle.mileage), (15, 25000))
        self.assertEqual(self.vehicle.position.latitude, 59)
        self.assertEqual(VehicleTracker.objects.count(), 4)

    def test_nothing_is_stored_while_the_vehicles_plugin_is_off(self):
        with only():
            save(IMEI, readings(record(NOON, 61, io_48=15, io_389=25000)))
        self.assertFalse(VehicleTracker.objects.exists())
        self.vehicle.refresh_from_db()
        self.assertEqual((self.vehicle.fuel, self.vehicle.mileage), (90, 1))

    def test_a_session_acks_each_frame_once_it_is_stored_and_a_resent_frame_is_stored_once(self):
        frame = packet(record(NOON), record(NOON + timedelta(seconds=5), 60.31, io_48=50))
        with self.receiver() as address:
            client = self.connect(address, HANDSHAKE[:1])
            client.sendall(HANDSHAKE[1:] + b"\xff" + frame[:7])
            self.assertEqual(client.recv(1), b"\x01")
            client.sendall(frame[7:30])
            client.sendall(frame[30:])
            self.assertEqual(client.recv(4), b"\0\0\0\2")
            client.sendall(frame)
            self.assertEqual(client.recv(4), b"\0\0\0\2")
            client = self.connect(address, HANDSHAKE + frame)
            self.assertEqual(client.recv(1), b"\x01")
            self.assertEqual(client.recv(4), b"\0\0\0\2")
        self.assertEqual(VehicleTracker.objects.filter(imei=IMEI).count(), 2)
        self.vehicle.refresh_from_db()
        self.assertEqual(self.vehicle.fuel, 50)
        self.assertEqual(self.vehicle.position.latitude, 60.31)
        self.dropped.assert_not_called()

    def test_only_a_registered_tracker_may_report(self):
        Vehicle.objects.create(name="Boat with an MMSI", type=Vehicle.BOAT, sender="257001234")
        with self.receiver() as address:
            for greeting in (b"\x00\x0f111111111111111", b"\x00\x0f257001234"):
                client = self.connect(address, greeting)
                client.shutdown(socket.SHUT_WR)
                self.assertEqual(client.recv(2), b"\x00")
                self.assertEqual(client.recv(1), b"")
        self.dropped.assert_not_called()

    def test_a_bad_frame_ends_the_session_without_an_ack(self):
        frame = packet(record(NOON))
        corrupt = frame[:20] + bytes([frame[20] ^ 1]) + frame[21:]
        lengths = (struct.pack(">II", 0, 2), struct.pack(">II", 0, 1281))
        with self.receiver() as address:
            for bad in (corrupt, *lengths):
                client = self.connect(address, HANDSHAKE + bad)
                self.assertEqual(client.recv(1), b"\x01")
                self.assertEqual(client.recv(4), b"")
        self.assertEqual(self.dropped.call_count, 3)
        self.assertFalse(VehicleTracker.objects.exists())

    def test_the_ack_waits_for_the_commit(self):
        saved, allow_commit = threading.Event(), threading.Event()
        self.addCleanup(allow_commit.set)

        def store(*args):
            saved.set()
            allow_commit.wait(3)

        frame = packet(record(NOON))
        with (
            self.receiver() as address,
            mock.patch("ephios_vehicles.telemetry.save", side_effect=store),
        ):
            client = self.connect(address, HANDSHAKE + frame)
            self.assertEqual(client.recv(1), b"\x01")
            self.assertTrue(saved.wait(3))
            client.settimeout(0.05)
            with self.assertRaises(TimeoutError):
                client.recv(4)
            allow_commit.set()
            client.settimeout(3)
            self.assertEqual(client.recv(4), b"\0\0\0\1")
            with mock.patch(
                "ephios_vehicles.telemetry.save", side_effect=RuntimeError("database down")
            ):
                client = self.connect(address, HANDSHAKE + frame)
                self.assertEqual(client.recv(1), b"\x01")
                self.assertEqual(client.recv(4), b"")

    def test_sessions_beyond_the_cap_are_turned_away(self):
        with (
            self.receiver() as address,
            mock.patch("ephios_vehicles.telemetry.threading.active_count", return_value=17),
        ):
            client = socket.create_connection(address, timeout=3)
            self.addCleanup(client.close)
            self.assertEqual(client.recv(1), b"")
