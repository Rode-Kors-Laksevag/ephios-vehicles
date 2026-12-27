import base64
import importlib.util
import pickle
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from datetime import UTC, timedelta
from pathlib import Path

from django.utils.translation import gettext_lazy as _

# Where Drifty's (rest.drifty.met.no) Leeway settings differ from OpenDrift's.
DRIFTY = {
    "seed:number": {"default": 1000, "max": 100000},
    "general:time_step_minutes": {"default": 15, "min": 5},
    "general:time_step_output_minutes": {"min": 30},
}

OPENDRIFT_UNAVAILABLE = _(
    "OpenDrift simulation requires optional SAR dependencies "
    "(install with: pip install 'ephios-vehicles[sar]')."
)

_RUN_LOCK = threading.Lock()


def is_available():
    return (
        importlib.util.find_spec("opendrift") is not None
        and importlib.util.find_spec("matplotlib") is not None
    )


@contextmanager
def _process_lock():
    try:
        import fcntl
    except ImportError:
        with _RUN_LOCK:
            yield
        return
    with open(Path(tempfile.gettempdir(), "opendrift.lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def run(function, *args):
    if not is_available():
        raise RuntimeError(str(OPENDRIFT_UNAVAILABLE))
    # OpenDrift's land mask holds gigabytes until its process exits: one such process at a time.
    with _process_lock():
        with tempfile.TemporaryDirectory() as folder:
            result_path = Path(folder, "result.pkl")
            subprocess.run(
                [sys.executable, "-m", __name__, str(result_path)],
                input=pickle.dumps((function, args)),
                check=True,
                # A stalled forcing server must not keep every other run waiting for hours.
                timeout=30 * 60,
            )
            return pickle.loads(result_path.read_bytes())  # nosec B301


def drifty_leeway():
    try:
        from opendrift.models.leeway import Leeway
    except ImportError as error:
        raise RuntimeError(str(OPENDRIFT_UNAVAILABLE)) from error

    o = Leeway(loglevel=50)
    for key, override in DRIFTY.items():
        o._config[key].update(override)
        o._config[key]["value"] = o._config[key]["default"]
    return o


def configuration():
    o = drifty_leeway()
    return o.get_configspec(), o.default_readers()


def simulate(data):
    try:
        import matplotlib.pyplot as plt
    except ImportError:
        return {"error": str(OPENDRIFT_UNAVAILABLE)}

    try:
        o = drifty_leeway()
        o.add_readers_from_list(data["forcing"].split())
        o.set_config("seed:object_type", data["object_type"])
        for name, value in data.items():
            if ":" in name and value not in (None, ""):
                o.set_config(name, value)
        seed = {}
        for name in ("lat", "lon", "radius", "time"):
            end = data[f"end_{name}"]
            seed[name] = [data[name], data[name] if end is None else end]
        seed["time"] = [time.astimezone(UTC).replace(tzinfo=None) for time in seed["time"]]
        o.seed_cone(**seed)
        sign = -1 if data["direction"] == "backwards" else 1
        o.run(
            duration=timedelta(hours=data["hours"]),
            time_step=timedelta(minutes=sign * o.get_config("general:time_step_minutes")),
            time_step_output=timedelta(minutes=o.get_config("general:time_step_output_minutes")),
        )
        # OpenDrift's own map, as its GUI shows it: the full-resolution GSHHG coastline.
        images = {}
        with tempfile.TemporaryDirectory() as folder:
            for name, kind, draw in (
                ("plot", "png", o.plot),
                ("animation", "gif", o.animation),
            ):
                draw(filename=f"{folder}/{name}.{kind}", lscale="f")
                plt.close("all")
                encoded = base64.b64encode(Path(folder, f"{name}.{kind}").read_bytes()).decode()
                images[name] = f"data:image/{kind};base64,{encoded}"
        return images
    except Exception as error:  # noqa: BLE001 - any failure is shown to the person who ran it
        return {"error": str(error)}


if __name__ == "__main__":
    function, args = pickle.load(sys.stdin.buffer)  # nosec B301
    Path(sys.argv[1]).write_bytes(pickle.dumps(function(*args)))
