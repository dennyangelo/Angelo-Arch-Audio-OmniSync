#!/usr/bin/env python3
"""Philips TV control over the JointSpace API (port 1925, API v6).

Power rule used by angelo:
  * TV already on  -> leave the screen on, only switch Ambilight to music mode.
  * TV off/standby -> keep the screen off and run Ambilight only (Lounge Light).
    'angelo off' / 'noleds' puts the TV back the way it was.

CLI (handy for testing):
  python3 philips_tv.py status      show what the TV reports
  python3 philips_tv.py restore     put Ambilight/TV back the way angelo found it
"""

import json
import socket
import sys
import threading
import time
import urllib.error
import urllib.request

from angelo_common import STATE_DIR, TV_STATE_FILE, load_settings, setup_logging, split_list

API_PORT = 1925


class PhilipsTV:
    def __init__(self, ips, macs, broadcast, logger):
        self.ips = ips
        self.macs = macs
        self.broadcast = broadcast
        self.log = logger
        self.ip = None

    @classmethod
    def from_settings(cls, logger, settings=None):
        settings = settings or load_settings()
        return cls(
            ips=split_list(settings.get("tv", "ips")),
            macs=split_list(settings.get("tv", "macs")),
            broadcast=settings.get("tv", "broadcast", fallback="255.255.255.255"),
            logger=logger,
        )

    # --- HTTP ----------------------------------------------------------
    def _url(self, path, ip=None):
        return f"http://{ip or self.ip}:{API_PORT}/6/{path}"

    def find_ip(self, timeout=0.6):
        for ip in self.ips:
            try:
                with urllib.request.urlopen(self._url("system", ip), timeout=timeout):
                    self.ip = ip
                    return ip
            except (urllib.error.URLError, OSError):
                continue
        self.ip = None
        return None

    def get(self, path, timeout=1.0):
        if not self.ip:
            return {}
        try:
            with urllib.request.urlopen(self._url(path), timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8") or "{}")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            self.log.debug("GET %s failed: %s", path, exc)
            return {}

    def post(self, path, payload, timeout=1.0):
        if not self.ip:
            return False
        req = urllib.request.Request(
            self._url(path), data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                resp.read()
                return 200 <= resp.status < 300
        except (urllib.error.URLError, OSError) as exc:
            self.log.warning("POST %s %s failed: %s", path, payload, exc)
            return False

    # --- state ---------------------------------------------------------
    def power_state(self):
        """'On', 'Standby', 'StandbyKeep', ... or None when unreachable."""
        return self.get("powerstate").get("powerstate")

    def screen_is_on(self):
        return self.power_state() == "On"

    def send_wake_on_lan(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            for mac in self.macs:
                mac_bytes = bytes.fromhex(mac.replace(":", "").replace("-", ""))
                packet = b"\xff" * 6 + mac_bytes * 16
                for port in (9, 7):
                    sock.sendto(packet, (self.broadcast, port))
        finally:
            sock.close()

    def wait_until_reachable(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.find_ip(timeout=0.8):
                return True
            time.sleep(0.5)
        return False

    def set_ambilight_power(self, on):
        return self.post("ambilight/power", {"power": "On" if on else "Off"})

    def set_ambilight_mode(self, mode):
        return self.post("ambilight/mode", {"current": mode})

    def set_screen_standby(self):
        return self.post("powerstate", {"powerstate": "Standby"})

    def set_screen_on(self):
        return self.post("powerstate", {"powerstate": "On"})


# ---------------------------------------------------------------------------
# Music on the Ambilight via its own color styles
# ---------------------------------------------------------------------------
# This TV (55PUS6262) refuses manual/expert Ambilight over the API and ignores custom Lounge colors,
# but it switches between its built-in 'Follow color' styles in ~0.1 s. So the music drives those:
# a home style that fits your color (the TV animates it slowly by itself), a white flash on kicks,
# and fast red/green/blue/white flashing on the hard parts.
STYLE_RED, STYLE_GREEN, STYLE_BLUE, STYLE_WHITE = "HOT_LAVA", "FRESH_NATURE", "DEEP_WATER", "ISF"
FLASH_CYCLE = [STYLE_RED, STYLE_GREEN, STYLE_BLUE, STYLE_WHITE]
HOME_STYLE = {
    "rood": STYLE_RED, "red": STYLE_RED, "oranje": STYLE_RED, "orange": STYLE_RED, "roze": STYLE_RED, "pink": STYLE_RED,
    "geel": STYLE_RED, "yellow": STYLE_RED,           # warm: closest to yellow; the kick flash is the white
    "groen": STYLE_GREEN, "green": STYLE_GREEN, "cyaan": STYLE_GREEN, "cyan": STYLE_GREEN,
    "blauw": STYLE_BLUE, "blue": STYLE_BLUE, "paars": STYLE_BLUE, "purple": STYLE_BLUE,
}


class AmbilightStyles:
    """Non-blocking: set() just records the wanted style; a worker thread sends it to the TV
    (latest wins, at most ~11 changes/s), so the light loop never waits for the network."""

    MIN_INTERVAL = 0.09

    def __init__(self, tv, log):
        self.tv = tv
        self.log = log
        self.wanted = None
        self.sent = None
        self.ready = False
        self._wake = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def start(self, screen_off_if_tv_was_off):
        """Power rule + remember the TV's own style (restored by 'philips_tv.py restore')."""
        def prepare():
            if not prepare_tv_for_ambilight(self.tv, screen_off_if_tv_was_off, self.log):
                return
            state = load_tv_state() or {}
            if "style" not in state:
                style = self.tv.get("ambilight/currentconfiguration")
                if style.get("styleName"):
                    state["style"] = {k: style[k] for k in ("styleName", "isExpert", "menuSetting") if k in style}
                    save_tv_state(state)
            self.tv.set_ambilight_mode("internal")
            self.ready = True
            self._wake.set()
            self.log.info("Ambilight follows the music via its color styles (TV's own style saved: %s)",
                          state.get("style"))
        threading.Thread(target=prepare, daemon=True).start()
        return self

    def set(self, menu_setting):
        if menu_setting != self.wanted:
            self.wanted = menu_setting
            self._wake.set()

    def _run(self):
        while True:
            self._wake.wait()
            self._wake.clear()
            if not self.ready or self.wanted == self.sent or self.wanted is None:
                continue
            want = self.wanted
            if self.tv.post("ambilight/currentconfiguration",
                            {"styleName": "FOLLOW_COLOR", "isExpert": False, "menuSetting": want}, timeout=0.5):
                self.sent = want
            time.sleep(self.MIN_INTERVAL)
            if self.wanted != self.sent:
                self._wake.set()


# ---------------------------------------------------------------------------
# Remember whether the TV was on before angelo touched it
# ---------------------------------------------------------------------------
def load_tv_state():
    try:
        return json.loads(TV_STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_tv_state(state):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    TV_STATE_FILE.write_text(json.dumps(state), encoding="utf-8")


def prepare_tv_for_ambilight(tv, screen_off_if_tv_was_off, log):
    """Make sure Ambilight can receive colors, respecting the power rule.
    Returns True when the TV is reachable afterwards."""
    previous = load_tv_state()
    reachable = tv.find_ip() is not None
    power = tv.power_state() if reachable else None

    if previous is not None and previous.get("was_on") is False:
        # angelo re-run without 'off' while it manages a TV that was off: keep that memory,
        # even if the screen came on in between (Wake-on-LAN fallback).
        was_on = False
    else:
        # First run, or the TV was on before: look at what it is doing right now
        # (if you switched it off with the remote since, it now counts as off).
        was_on = power == "On"
    keep = {"style": previous["style"]} if previous and previous.get("style") else {}
    save_tv_state({"was_on": was_on, "time": time.time(), **keep})
    log.info("TV check: reachable=%s power=%s -> was_on_before_angelo=%s", reachable, power, was_on)

    if was_on or not screen_off_if_tv_was_off:
        if not reachable or power != "On":
            log.info("Waking TV with screen on (Wake-on-LAN + power On)")
            tv.send_wake_on_lan()
            if not tv.wait_until_reachable(25):
                log.error("TV did not answer within 25 s after Wake-on-LAN (deep standby? check ethernet / 'Switch on with Wi-Fi')")
                return False
            tv.set_screen_on()
        return True

    # TV was off: Ambilight only (Lounge Light), screen stays off.
    if not reachable:
        log.info("TV unreachable (deep standby): sending Wake-on-LAN")
        tv.send_wake_on_lan()
        if not tv.wait_until_reachable(25):
            log.error("TV did not answer within 25 s after Wake-on-LAN; Ambilight stays off")
            return False
        power = tv.power_state()
        log.info("TV answered after Wake-on-LAN, power=%s", power)
        if power == "On":
            log.info("Wake-on-LAN turned the screen on; switching screen back to standby (Lounge Light)")
            tv.set_screen_standby()
            time.sleep(1.5)
            if not tv.wait_until_reachable(6):
                log.warning("TV drops off the network in standby, so Lounge Light is impossible on this TV; "
                            "turning the screen back on instead. Set screen_off_if_tv_was_off = no to skip this.")
                tv.send_wake_on_lan()
                tv.wait_until_reachable(25)
                tv.set_screen_on()
                return tv.ip is not None
    tv.set_ambilight_power(True)
    time.sleep(0.3)
    log.info("Lounge Light requested: power=%s ambilight=%s", tv.power_state(), tv.get("ambilight/power"))
    return True


def restore_tv(tv, log):
    """Undo prepare_tv_for_ambilight: back to the TV's own Ambilight, and back
    to standby if angelo turned the screen/Ambilight on."""
    state = load_tv_state()
    try:
        TV_STATE_FILE.unlink()
    except FileNotFoundError:
        pass
    if not tv.find_ip():
        log.info("Restore: TV not reachable, nothing to do")
        return
    tv.set_ambilight_mode("internal")
    if state is not None and state.get("style"):
        tv.post("ambilight/currentconfiguration", state["style"])
        log.info("Restore: Ambilight style back to %s", state["style"])
    if state is not None and not state.get("was_on", True):
        tv.set_ambilight_power(False)
        if tv.screen_is_on():
            tv.set_screen_standby()
        log.info("Restore: TV was off before angelo -> Ambilight off, TV standby")
    else:
        log.info("Restore: TV was on before angelo -> Ambilight back to the TV's own mode")


def main():
    log = setup_logging("philips_tv", also_stderr=True)
    tv = PhilipsTV.from_settings(log)
    command = sys.argv[1] if len(sys.argv) > 1 else "status"
    if command == "restore":
        restore_tv(tv, log)
    elif command == "status":
        ip = tv.find_ip()
        if not ip:
            print(f"TV not reachable on {', '.join(tv.ips)} (off / deep standby, or wrong IP in config/angelo/settings.conf)")
            return 1
        print(f"TV at {ip}: power={tv.power_state()} ambilight_power={tv.get('ambilight/power').get('power')} "
              f"mode={tv.get('ambilight/mode').get('current')} remembered={load_tv_state()}")
    else:
        print("Usage: philips_tv.py [status|restore]")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
