"""Keep the OpenRGB desk devices working when one is unplugged and plugged back in.

After a replug OpenRGB (1.1) keeps a dead handle and may list the device twice or in another
order, so LedFx keeps sending to nothing and the device stays dark. repair() restarts OpenRGB
(clean list, live handles), reconnects every LedFx OpenRGB device to it, restores the virtuals'
segments (LedFx resets them when a device is updated) and their active state.

watch() runs in fx_director: it checks /sys/class/hidraw every 2 s and repairs a few seconds
after a desk device shows up again. 'angelo fix' runs repair() by hand.
"""

import json
import subprocess
import sys
import time
from pathlib import Path

from angelo_common import ledfx_request

OPENRGB_PORT = 6742
HIDRAW = Path("/sys/class/hidraw")
# LedFx OpenRGB device id -> words in the OpenRGB / USB device name
DEVICE_WORDS = {
    "pro-gaming-keyboard": ("keyboard",),
    "g502-x-plus": ("g502",),
    "asrock-b650m-pro-rs": ("asrock",),
}
USB_WORDS = ("keyboard", "g502")      # what can be unplugged (the mainboard can't)


def openrgb_devices():
    """[(index, name)] as OpenRGB lists them right now."""
    try:
        out = subprocess.run(["openrgb", "--client", f"127.0.0.1:{OPENRGB_PORT}", "--list-devices"],
                             capture_output=True, text=True, timeout=8).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    found = []
    for line in out.splitlines():
        head, _, name = line.partition(": ")
        if name and head.strip().isdigit():
            found.append((int(head.strip()), name.strip()))
    return found


def live_ids(devices=None):
    """LedFx device id -> OpenRGB index (first match by name: right after a fresh OpenRGB start
    every device is listed exactly once)."""
    ids = {}
    for idx, name in devices if devices is not None else openrgb_devices():
        low = name.lower()
        for dev_id, words in DEVICE_WORDS.items():
            if any(w in low for w in words):
                ids.setdefault(dev_id, idx)
    return ids


def port_open():
    try:
        out = subprocess.run(["ss", "-tln"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return f":{OPENRGB_PORT} " in out


def openrgb_service_active():
    """The user's own systemd service (openrgb.service, Restart=on-failure) owns OpenRGB when it
    runs: killing it just makes systemd start it again, so restart it THROUGH systemd."""
    try:
        return subprocess.run(["systemctl", "--user", "is-active", "--quiet", "openrgb.service"],
                              timeout=4).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def wait_for_devices(seconds, stable=1.0):
    """The device list of a just started OpenRGB, once keyboard + mouse are in it and it stopped
    changing. Its port opens seconds before its devices are detected: asking too early gives an
    empty or half list (and so the wrong numbers). After `seconds`: whatever is listed."""
    deadline = time.time() + seconds
    listed, stable_since = [], time.time()
    while time.time() < deadline:
        time.sleep(0.5)
        if not port_open():
            continue
        now_listed = openrgb_devices()
        if now_listed != listed:
            listed, stable_since = now_listed, time.time()
            continue
        names = " ".join(n.lower() for _i, n in listed)
        if all(w in names for w in USB_WORDS) and time.time() - stable_since >= stable:
            break
    return listed


def wrong_ids():
    """{LedFx device: (its number in LedFx, the live OpenRGB number)} for every device LedFx sends
    to the wrong place (e.g. keyboard and mouse swapped after a reboot). Never PUT a new openrgb_id
    to a running LedFx: its config then looks right here while the colors still go wrong."""
    ids = live_ids()
    devices = ledfx_request("GET", "/devices", timeout=2).get("devices", {})
    return {dev_id: (devices[dev_id]["config"].get("openrgb_id"), idx) for dev_id, idx in ids.items()
            if devices.get(dev_id, {}).get("type") == "openrgb"
            and devices[dev_id]["config"].get("openrgb_id") != idx}


def restart_openrgb(log):
    """Fresh OpenRGB server = live handles for a replugged device. Waits until the device list is
    complete and stable (this OpenRGB lists every device twice; the first entry is the one used)."""
    if openrgb_service_active():
        subprocess.run(["systemctl", "--user", "restart", "openrgb.service"], timeout=20)
    else:
        subprocess.run(["pkill", "-9", "-x", "openrgb"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.4)
        log_path = Path.home() / ".cache" / "angelo" / "logs" / "openrgb.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as out:
            out.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} start (rgb repair): openrgb --server\n")
            out.flush()
            subprocess.Popen(["openrgb", "--server", "--server-port", str(OPENRGB_PORT)],
                             stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                             start_new_session=True)
    ids = live_ids(wait_for_devices(25, 2.0))
    log.info("rgb repair: OpenRGB restarted, devices %s", ids)
    return ids


def repair(log, restart=True):
    """Fresh OpenRGB, then reconnect every LedFx OpenRGB device to it (with the right index),
    restore the virtuals' segments (LedFx resets them on a device update) and active state.
    Returns the list of reconnected devices."""
    ids = restart_openrgb(log) if restart else live_ids()
    if not ids:
        log.warning("rgb repair: OpenRGB lists no devices (is the OpenRGB server running?)")
        return []
    try:
        devices = ledfx_request("GET", "/devices", timeout=2).get("devices", {})
        virtuals = ledfx_request("GET", "/virtuals", timeout=2).get("virtuals", {})
    except Exception as exc:  # noqa: BLE001 - LedFx down: nothing to repair now
        log.warning("rgb repair: LedFx not reachable (%s)", exc)
        return []
    moved = {d: i for d, i in ids.items() if devices.get(d, {}).get("type") == "openrgb"
             and devices[d]["config"].get("openrgb_id") != i}
    if moved:
        # LedFx reads openrgb_id only when it starts: a PUT changes its config but NOT where the
        # colors go (keyboard keeps getting the mouse's 8 LEDs). So restart LedFx via a normal start.
        log.warning("rgb repair: OpenRGB numbers changed %s: restarting LedFx", moved)
        return list(moved) if _restart_angelo(log) else []
    golden = _golden_segments()
    fixed = []
    for dev_id, new_idx in ids.items():
        dev = devices.get(dev_id)
        if not dev or dev.get("type") != "openrgb":
            continue
        cfg = dict(dev.get("config", {}))
        mine = {vid: v for vid, v in virtuals.items()
                if any(seg[0] == dev_id for seg in v.get("segments", []))}
        old_idx = cfg.get("openrgb_id")
        cfg["openrgb_id"] = new_idx
        try:
            # always re-PUT: the old connection to the killed OpenRGB server is gone
            ledfx_request("PUT", f"/devices/{dev_id}", {"type": "openrgb", "config": cfg}, timeout=4)
            time.sleep(0.5)
            for vid, v in mine.items():
                segments = golden.get(vid) or v["segments"]
                ledfx_request("POST", f"/virtuals/{vid}", {"segments": segments}, timeout=2)
            for vid, v in mine.items():
                if v.get("active"):
                    ledfx_request("PUT", f"/virtuals/{vid}", {"active": True}, timeout=2)
        except Exception as exc:  # noqa: BLE001
            log.error("rgb repair: could not reconnect %s (OpenRGB #%s): %s", dev_id, new_idx, exc)
            continue
        subprocess.run(["openrgb", "--client", f"127.0.0.1:{OPENRGB_PORT}", "--device", str(new_idx),
                        "--mode", "direct"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=6)
        log.info("rgb repair: %s reconnected (OpenRGB #%s -> #%s, virtuals %s)",
                 dev_id, old_idx, new_idx, ", ".join(mine) or "-")
        fixed.append(dev_id)
    _save_ids(ids, log)
    return fixed


def _restart_angelo(log):
    """Your last 'angelo ...' again, on its own (it also stops the director this may run in). The
    start sees the changed numbers and gives LedFx a fresh start with the right ones."""
    try:
        words = json.loads((Path.home() / ".cache" / "angelo" / "last_start.json").read_text())["words"]
        subprocess.Popen([sys.executable, str(Path(__file__).resolve().parent / "angelo.py"), *words],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        return True
    except (OSError, ValueError, KeyError) as exc:
        log.error("rgb repair: could not restart the lights, run your angelo command again (%s)", exc)
        return False


def _golden_segments():
    """The intended segments (e.g. logo = LEDs 0-4, keys = 5-92) from LedFx's golden config."""
    try:
        cfg = json.loads((Path.home() / ".ledfx" / "config.json.golden").read_text(encoding="utf-8"))
        return {v["id"]: v["segments"] for v in cfg.get("virtuals", []) if v.get("segments")}
    except (OSError, ValueError, KeyError):
        return {}


def _save_ids(ids, log):
    """Also write the live ids into LedFx's config file, so a later 'angelo' start agrees."""
    path = Path.home() / ".ledfx" / "config.json"
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
        changed = False
        for dev in cfg.get("devices", []):
            if dev.get("id") in ids and dev.get("config", {}).get("openrgb_id") != ids[dev["id"]]:
                dev["config"]["openrgb_id"] = ids[dev["id"]]
                changed = True
        if changed:
            path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except (OSError, ValueError) as exc:
        log.debug("rgb repair: config file not updated: %s", exc)


def usb_signature():
    """Which hidraw nodes the keyboard/mouse have right now (changes on unplug/replug)."""
    sig = []
    try:
        for node in sorted(HIDRAW.iterdir()):
            try:
                text = (node / "device" / "uevent").read_text(encoding="utf-8", errors="ignore").lower()
            except OSError:
                continue
            name = next((l.split("=", 1)[1] for l in text.splitlines() if l.startswith("hid_name=")), "")
            if any(w in name for w in USB_WORDS):
                sig.append((node.name, name))
    except OSError:
        pass
    return tuple(sig)


def watch(log, interval=2.0, settle=3.0):
    """Runs forever (daemon thread): repair a few seconds after a desk device comes back."""
    last = usb_signature()
    due = []
    while True:
        time.sleep(interval)
        sig = usb_signature()
        if sig != last:
            gone = {n for _, n in last} - {n for _, n in sig}
            came = {n for _, n in sig} - {n for _, n in last}
            if gone:
                log.info("rgb watch: unplugged: %s", ", ".join(sorted(gone)))
            if came or (sig and len(sig) >= len(last)):
                # give OpenRGB time to detect it; check again a bit later in case it was slow
                due = [time.time() + settle, time.time() + settle + 6.0]
            last = sig
        if due and time.time() >= due[0]:
            due.pop(0)
            try:
                fixed = repair(log)
                if not fixed:
                    log.info("rgb watch: device back, LedFx already on the right OpenRGB ids")
            except Exception as exc:  # noqa: BLE001 - never kill the director
                log.error("rgb watch: repair failed: %s", exc)
