"""Keep the OpenRGB desk devices working when one is unplugged and plugged back in.

OpenRGB (1.1) notices the replugged keyboard/mouse, but lists it as a NEW device (a higher
number); the old number is a dead handle, so LedFx keeps sending to nothing and the device stays
dark. repair() points every LedFx OpenRGB device at its live number again, restores the virtuals'
segments (LedFx resets them when a device is updated) and their active state.

watch() runs in fx_director: it checks /sys/class/hidraw every 2 s and repairs a few seconds
after a desk device shows up again. 'angelo fix' runs repair() by hand.
"""

import json
import subprocess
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
    """LedFx device id -> the NEWEST OpenRGB index with a matching name (a replugged device is
    appended at the end; the older entry with the same name is the dead one)."""
    ids = {}
    for idx, name in devices if devices is not None else openrgb_devices():
        low = name.lower()
        for dev_id, words in DEVICE_WORDS.items():
            if any(w in low for w in words):
                ids[dev_id] = max(idx, ids.get(dev_id, -1))
    return ids


def repair(log):
    """Point LedFx at the live OpenRGB devices. Returns the list of devices that were fixed."""
    ids = live_ids()
    if not ids:
        log.warning("rgb repair: OpenRGB lists no devices (is the OpenRGB server running?)")
        return []
    try:
        devices = ledfx_request("GET", "/devices", timeout=2).get("devices", {})
        virtuals = ledfx_request("GET", "/virtuals", timeout=2).get("virtuals", {})
    except Exception as exc:  # noqa: BLE001 - LedFx down: nothing to repair now
        log.warning("rgb repair: LedFx not reachable (%s)", exc)
        return []
    fixed = []
    for dev_id, new_idx in ids.items():
        dev = devices.get(dev_id)
        if not dev or dev.get("type") != "openrgb":
            continue
        cfg = dict(dev.get("config", {}))
        if cfg.get("openrgb_id") == new_idx:
            continue
        # remember the virtuals on this device: LedFx resets their segments on a device update
        mine = {vid: v for vid, v in virtuals.items()
                if any(seg[0] == dev_id for seg in v.get("segments", []))}
        old_idx = cfg.get("openrgb_id")
        cfg["openrgb_id"] = new_idx
        try:
            ledfx_request("PUT", f"/devices/{dev_id}", {"type": "openrgb", "config": cfg}, timeout=4)
            time.sleep(0.5)
            for vid, v in mine.items():
                ledfx_request("POST", f"/virtuals/{vid}", {"segments": v["segments"]}, timeout=2)
            for vid, v in mine.items():
                if v.get("active"):
                    ledfx_request("PUT", f"/virtuals/{vid}", {"active": True}, timeout=2)
        except Exception as exc:  # noqa: BLE001
            log.error("rgb repair: could not switch %s to OpenRGB #%s: %s", dev_id, new_idx, exc)
            continue
        subprocess.run(["openrgb", "--client", f"127.0.0.1:{OPENRGB_PORT}", "--device", str(new_idx),
                        "--mode", "direct"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=6)
        log.info("rgb repair: %s was replugged, OpenRGB #%s -> #%s (virtuals %s restored)",
                 dev_id, old_idx, new_idx, ", ".join(mine) or "-")
        fixed.append(dev_id)
    _save_ids(ids, log)
    return fixed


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
