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

    def post(self, path, payload, timeout=1.0, quiet=False):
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
            if not quiet:
                self.log.warning("POST %s failed: %s", path, exc)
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
# Music on the Ambilight: any color via the expert 'MANUAL_HUE' configuration
# ---------------------------------------------------------------------------
# This TV (55PUS6262) refuses ambilight/mode manual and ignores ambilight/cached, but it accepts
# currentconfiguration {isExpert: true, algorithm: MANUAL_HUE, colorSettings: {...}}: one color
# (hue/saturation/brightness 0-255) over the whole Ambilight, with an optional slow built-in
# animation (colorDelta + speed). A change shows up within ~10-100 ms.
FALLBACK_STYLE = {"styleName": "FOLLOW_VIDEO", "isExpert": False, "menuSetting": "STANDARD"}


def hue_config(hue, saturation, brightness, delta=(0, 0, 0), speed=255):
    return {
        "styleName": "FOLLOW_COLOR", "isExpert": True, "algorithm": "MANUAL_HUE",
        "colorSettings": {
            "color": {"hue": int(hue) % 256, "saturation": max(0, min(255, int(saturation))),
                      "brightness": max(0, min(255, int(brightness)))},
            "colorDelta": {"hue": int(delta[0]), "saturation": int(delta[1]), "brightness": int(delta[2])},
            "speed": max(0, min(255, int(speed))),
        },
    }


class AmbilightColor:
    """Non-blocking Ambilight color: set() records the wanted config, a worker thread sends the
    latest one (one fresh connection per request: the TV drops keep-alive), max ~25 changes/s."""

    MIN_INTERVAL = 0.19     # from the START of a request: max ~5/s. ~8/s for an hour or two crashed
                            # the TV's API server twice (port 1925 dead until a power cycle)
    LATENCY = 0.15          # s from 'send' to visible light (WiFi + the TV); flashes go out this early

    def __init__(self, tv, log, latency=None):
        self.tv = tv
        self.log = log
        self.base_latency = self.LATENCY if latency is None else latency
        self._recent = []       # recent request times: a slow WiFi moment sends flashes earlier
        self.wanted = None
        self.sent = None
        self.ready = False
        self.failures = 0
        self._stats = []
        self._wake = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def start(self, screen_off_if_tv_was_off):
        """Power rule + remember the TV's own style (restored by 'philips_tv.py restore')."""
        def prepare():
            for _attempt in range(15):          # TV busy / just waking up: keep trying ~30 s
                if prepare_tv_for_ambilight(self.tv, screen_off_if_tv_was_off, self.log):
                    break
                time.sleep(2.0)
            else:
                self.log.error("TV never became reachable; Ambilight stays as it is")
                return
            state = load_tv_state() or {}
            if "style" not in state:
                style = self.tv.get("ambilight/currentconfiguration")
                if style.get("styleName") and not style.get("isExpert") and style.get("menuSetting") != "PTA_LOUNGE":
                    state["style"] = {k: style[k] for k in ("styleName", "isExpert", "menuSetting") if k in style}
                    save_tv_state(state)
            self.tv.set_ambilight_mode("internal")
            self.ready = True
            self._wake.set()
            self.log.info("Ambilight follows the music in your colors (TV's own style saved: %s)", state.get("style"))
            threading.Thread(target=self._keep_alive, daemon=True).start()
        threading.Thread(target=prepare, daemon=True).start()
        return self

    KEEP_ALIVE_SECONDS = 5.0

    SCREEN_SWITCH_SECONDS = 90
    standby_sent = -1e9

    def _keep_alive(self):
        """The TV goes to sleep (sleep timer, auto-off, remote) -> its Ambilight goes off too.
        While the lights run: switch Ambilight back on, screen as wanted (tv_state 'screen':
        'off' = Lounge Light, set by 'angelo tv screen off' or when the TV was off at start)."""
        unreachable_since = None
        last_wol = -1e9
        woke_at = None              # when our wake-up brought the TV back
        given_up = False            # it went off again right after a wake: someone/something wants it off
        while True:
            time.sleep(self.KEEP_ALIVE_SECONDS)
            state = load_tv_state() or {}
            screen_off = state.get("screen") == "off" or state.get("was_on") is False
            power = self.tv.power_state() if self.tv.find_ip(timeout=0.8) else None
            # Going into Lounge Light (screen off, Ambilight on) the TV drops off the network for a
            # while; waking it then would switch the screen back ON -> on/off loop. Wait it out.
            switching = (time.time() - float(state.get("screen_at", 0) or 0) < self.SCREEN_SWITCH_SECONDS
                         or time.monotonic() - self.standby_sent < self.SCREEN_SWITCH_SECONDS)
            if power is None and switching:
                continue
            if power is None:
                if unreachable_since is None:
                    unreachable_since = time.monotonic()
                    if woke_at is not None and unreachable_since - woke_at < 180 and not given_up:
                        # went off again soon after we woke it: no on/off loop, leave it off
                        given_up = True
                        self.log.info("TV went off again right after waking it: leaving it off "
                                      "(no more wake-ups until it is turned on again)")
                if given_up:
                    continue
                if not getattr(self, "wake", True):
                    continue                             # angelo settings tv.wake no
                if time.monotonic() - unreachable_since >= 8 and time.monotonic() - last_wol >= 600:
                    last_wol = time.monotonic()          # at most one wake-up per 10 min
                    self.log.info("TV went to sleep (not answering): waking it for the Ambilight")
                    self.tv.send_wake_on_lan()
                continue
            if unreachable_since is not None:
                woke_at = time.monotonic() if not given_up and last_wol > unreachable_since else None
                if given_up:
                    given_up = False                    # turned on again by someone: back to normal
                unreachable_since = None
                self.log.info("TV is back (power=%s)", power)
                if woke_at is not None and power == "On" and state.get("screen") != "on":
                    # it fell asleep by itself = nobody watching: Ambilight only, screen off
                    # ('angelo tv screen on' keeps the screen on instead)
                    self.tv.set_screen_standby()
                    self.standby_sent = time.monotonic()
                    time.sleep(1.5)
            if screen_off and power == "On" and state.get("screen") == "off" and not switching:
                self.tv.set_screen_standby()           # 'angelo tv screen off' while it was on
                self.standby_sent = time.monotonic()
                time.sleep(1.5)
            amb = self.tv.get("ambilight/power", timeout=1.0).get("power")
            if amb and amb != "On":
                self.log.info("Ambilight was off (power=%s): switching it back on", power)
                self.tv.set_ambilight_power(True)
                time.sleep(0.3)
                current = self.tv.get("ambilight/currentconfiguration", timeout=1.0)
                if current.get("algorithm") != "MANUAL_HUE":
                    self.sent = None                    # the TV forgot our color: send it again
                    self._wake.set()

    def set(self, hue, saturation, brightness, delta=(0, 0, 0), speed=255):
        key = (int(hue) % 256, int(saturation), int(brightness), tuple(int(d) for d in delta), int(speed))
        if key != self.wanted:
            self.wanted = key
            self._wake.set()

    def _run(self):
        while True:
            self._wake.wait()
            self._wake.clear()
            want = self.wanted
            if not self.ready or want is None or want == self.sent:
                continue
            hue, sat, bri, delta, speed = want
            started = time.monotonic()
            ok = self.tv.post("ambilight/currentconfiguration", hue_config(hue, sat, bri, delta, speed),
                              timeout=0.6, quiet=True)
            took_s = time.monotonic() - started
            self._stats.append((took_s, ok))
            if ok:
                self._recent = (self._recent + [took_s])[-20:]
                med = sorted(self._recent)[len(self._recent) // 2]
                # the TV shows the color ~when the request returns: extra network time on top of
                # the usual ~30 ms means flashes must leave earlier
                self.LATENCY = min(self.base_latency + 0.2, self.base_latency + max(0.0, med - 0.03))
            if len(self._stats) >= 100:
                took = sorted(t for t, _ in self._stats)
                self.log.info("TV: last 100 color changes: median %.0f ms, slowest %.0f ms, %d failed",
                              took[50] * 1000, took[-1] * 1000, sum(1 for _, k in self._stats if not k))
                self._stats = []
            if ok:
                self.sent, self.failures = want, 0
            else:
                self.failures += 1
                if self.failures in (1, 50):
                    self.log.warning("TV did not take an Ambilight color (%d in a row)", self.failures)
            # keep the TV's request rate, but count the request itself: a flash right after a
            # fall-back waits ~80 ms instead of ~130
            time.sleep(max(0.0, self.MIN_INTERVAL - (time.monotonic() - started)))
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
    reachable = False
    for _ in range(3):              # a busy TV can miss one ping: don't mistake that for 'off'
        reachable = tv.find_ip() is not None
        if reachable:
            break
        time.sleep(0.4)
    power = tv.power_state() if reachable else None
    if not reachable and previous is not None and previous.get("was_on"):
        log.info("TV not answering right now, but angelo already knows it was on: keeping that")
        return False

    if previous is not None and previous.get("was_on") is False:
        # angelo re-run without 'off' while it manages a TV that was off: keep that memory,
        # even if the screen came on in between (Wake-on-LAN fallback).
        was_on = False
    else:
        # First run, or the TV was on before: look at what it is doing right now
        # (if you switched it off with the remote since, it now counts as off).
        was_on = power == "On"
    keep = {k: previous[k] for k in ("style", "screen") if previous and previous.get(k)}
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
    current = tv.get("ambilight/currentconfiguration")
    style = (state or {}).get("style")
    if not style and (current.get("isExpert") or current.get("menuSetting") == "PTA_LOUNGE"):
        style = FALLBACK_STYLE      # angelo's music color is still on, but the original wasn't saved
    if style:
        tv.post("ambilight/currentconfiguration", style)
        log.info("Restore: Ambilight style back to %s", style)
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
    elif command == "screen" and len(sys.argv) > 2 and sys.argv[2] in ("on", "off"):
        want = sys.argv[2]
        state = load_tv_state() or {}
        state["screen"] = want
        state["screen_at"] = time.time()      # the director's keep-alive waits while the TV switches
        save_tv_state(state)
        if not tv.find_ip():
            tv.send_wake_on_lan()
            tv.wait_until_reachable(25)
        if want == "off":
            tv.set_screen_standby()
            time.sleep(1.5)
            tv.set_ambilight_power(True)
            print("Screen off, Ambilight stays on (kept that way while the lights run).")
        else:
            tv.set_screen_on()
            print("Screen on.")
    elif command == "status":
        ip = tv.find_ip()
        if not ip:
            print(f"TV not reachable on {', '.join(tv.ips)} (off / deep standby, or wrong IP in config/angelo/settings.conf)")
            return 1
        print(f"TV at {ip}: power={tv.power_state()} ambilight_power={tv.get('ambilight/power').get('power')} "
              f"mode={tv.get('ambilight/mode').get('current')} remembered={load_tv_state()}")
    else:
        print("Usage: philips_tv.py [status|restore|screen on|screen off]")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
