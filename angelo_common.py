"""Shared paths, settings, colors, logging and LedFx API helpers for angelo.

Only uses the Python standard library so it can be imported both by the system
python (angelo.py, fx_director.py, philips_ambilight_ddp.py) and by the
~/govee-env venv (govee_ledfx.py).
"""

import configparser
import json
import math
import logging
import logging.handlers
import os
import urllib.error
import urllib.request
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
REPO_DIR = Path(__file__).resolve().parent
CONFIG_DIR = REPO_DIR / "config" / "angelo"
SETTINGS_FILE = CONFIG_DIR / "settings.conf"
DEVICES_FILE = CONFIG_DIR / "devices.conf"
LEDFX_STOCK_EFFECTS_FILE = REPO_DIR / "config" / "ledfx_stock.json"

STATE_DIR = Path.home() / ".cache" / "angelo"
LOG_DIR = STATE_DIR / "logs"
TV_STATE_FILE = STATE_DIR / "tv_state.json"

LEDFX_API = "http://127.0.0.1:8888/api"

# ---------------------------------------------------------------------------
# Colors: (dark, mid, light) palette per color name. Dutch + English names.
# ---------------------------------------------------------------------------
BASE_PALETTES = {
    "geel":   ((102, 58, 0),   (255, 178, 0),  (255, 255, 255)),
    "oranje": ((110, 26, 0),   (255, 95, 0),   (255, 255, 255)),
    "rood":   ((90, 0, 0),     (255, 0, 0),    (255, 255, 255)),
    "roze":   ((100, 0, 58),   (255, 10, 150), (255, 255, 255)),
    "paars":  ((72, 12, 130),  (168, 45, 255), (255, 255, 255)),
    "blauw":  ((0, 14, 125),   (0, 80, 255),   (255, 255, 255)),
    "cyaan":  ((0, 75, 105),   (0, 225, 255),  (255, 255, 255)),
    "groen":  ((0, 88, 8),     (0, 255, 40),   (255, 255, 255)),
}
ENGLISH_COLOR_NAMES = {
    "yellow": "geel", "orange": "oranje", "red": "rood", "pink": "roze",
    "purple": "paars", "blue": "blauw", "cyan": "cyaan", "green": "groen",
}
PALETTES = {**BASE_PALETTES, **{en: BASE_PALETTES[nl] for en, nl in ENGLISH_COLOR_NAMES.items()}}


def palette_for(color_name):
    return PALETTES.get((color_name or "").lower(), PALETTES["purple"])


def rgb_to_hex(rgb):
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


# ---------------------------------------------------------------------------
# Settings (config/angelo/settings.conf)
# ---------------------------------------------------------------------------
DEFAULT_SETTINGS = {
    "defaults": {"color": "purple", "preset": "default"},
    "background": {
        "color": "#808080",
        "brightness": "0.40",
        "off_color": "#544950",
        "off_brightness": "0.40",
        "devices": "keyboard, mouse, g502",
    },
    "fx": {"speed": "1.0", "detect": "100%", "opacity": "100%"},
    "tv": {
        "enabled": "yes",
        "virtual": "philips-ambilight-tv",
        "ips": "192.168.2.30, 192.168.2.20",
        "macs": "70:AF:24:08:02:94, E8:2A:44:20:BF:F7",
        "broadcast": "192.168.2.255",
        "screen_off_if_tv_was_off": "yes",
    },
    "govee": {
        "enabled": "yes",
        "virtual": "govee-h6125",
        "mac": "D4:AD:FC:6C:F4:D2",
        "python": "~/govee-env/bin/python",
    },
}


class SettingsError(Exception):
    """A config file contains a value we cannot use."""


def _new_parser():
    return configparser.ConfigParser(inline_comment_prefixes=(";",), interpolation=None)


def load_settings(path=SETTINGS_FILE):
    parser = _new_parser()
    parser.read_dict(DEFAULT_SETTINGS)
    if Path(path).exists():
        try:
            parser.read(path, encoding="utf-8")
        except configparser.Error as exc:
            raise SettingsError(f"{path} could not be read: {exc}") from exc
    return parser


def split_list(value):
    return [item.strip() for item in (value or "").replace(";", ",").split(",") if item.strip()]


def read_float(settings, section, key, lo, hi):
    raw = settings.get(section, key, fallback="")
    try:
        value = float(raw)
    except ValueError:
        raise SettingsError(
            f"[{section}] {key} = '{raw}' in {SETTINGS_FILE} is not a number (expected {lo} - {hi})"
        ) from None
    if not lo <= value <= hi:
        raise SettingsError(f"[{section}] {key} = {value} in {SETTINGS_FILE} must be between {lo} and {hi}")
    return value


def read_hex_color(settings, section, key):
    raw = settings.get(section, key, fallback="").strip()
    if len(raw) == 7 and raw.startswith("#"):
        try:
            int(raw[1:], 16)
            return raw.lower()
        except ValueError:
            pass
    raise SettingsError(f"[{section}] {key} = '{raw}' in {SETTINGS_FILE} must be a hex color like #808080")


def read_background(settings, with_bg):
    """Background glow used by the desk devices. with_bg = the --bg flag."""
    if with_bg:
        return (read_hex_color(settings, "background", "color"),
                read_float(settings, "background", "brightness", 0.0, 1.0))
    return (read_hex_color(settings, "background", "off_color"),
            read_float(settings, "background", "off_brightness", 0.0, 1.0))


# ---------------------------------------------------------------------------
# Logging: one rotating file per component in ~/.cache/angelo/logs/
# ---------------------------------------------------------------------------
LOG_FORMAT = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")


def log_file(component):
    return LOG_DIR / f"{component}.log"


def setup_logging(component, also_stderr=False):
    """Background processes started by angelo.py get ANGELO_LOG_TO_STDERR=1 and
    their stderr redirected into the log file (so crashes land there too).
    Started by hand they write the rotating log file themselves."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(component)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    if os.environ.get("ANGELO_LOG_TO_STDERR") == "1":
        handler = logging.StreamHandler()
        also_stderr = False
    else:
        handler = logging.handlers.RotatingFileHandler(
            log_file(component), maxBytes=1_000_000, backupCount=2, encoding="utf-8"
        )
    handler.setFormatter(LOG_FORMAT)
    logger.addHandler(handler)
    if also_stderr:
        stream = logging.StreamHandler()
        stream.setLevel(logging.WARNING)
        stream.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
        logger.addHandler(stream)
    logger.propagate = False
    return logger


# ---------------------------------------------------------------------------
# LedFx REST API
# ---------------------------------------------------------------------------
class LedFxError(Exception):
    pass


def ledfx_request(method, path, payload=None, timeout=1.5):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        f"{LEDFX_API}{path}",
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:300]
        raise LedFxError(f"{method} {path} -> HTTP {exc.code}: {body}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        raise LedFxError(f"{method} {path} -> LedFx not reachable ({exc})") from None


def ledfx_is_up(timeout=0.4):
    try:
        ledfx_request("GET", "/info", timeout=timeout)
        return True
    except LedFxError:
        return False


def set_virtual_effect(virtual_id, effect_type, config, timeout=1.5):
    """Set an effect on a virtual. PUT updates the running effect; POST is the
    fallback for a virtual that has no effect yet."""
    payload = {"type": effect_type, "config": config}
    try:
        return ledfx_request("PUT", f"/virtuals/{virtual_id}/effects", payload, timeout)
    except LedFxError as exc:
        if "has no active effect" not in str(exc):
            raise
        return ledfx_request("POST", f"/virtuals/{virtual_id}/effects", payload, timeout)


def set_virtual_active(virtual_id, active, timeout=1.5):
    return ledfx_request("PUT", f"/virtuals/{virtual_id}", {"active": bool(active)}, timeout)


def load_stock_effects():
    """config/ledfx_stock.json: the base effect per LedFx virtual."""
    with open(LEDFX_STOCK_EFFECTS_FILE, "r", encoding="utf-8") as fh:
        return json.load(fh)


def calm_zone(dark, mid, light, warm, cool, z, t, loud, bass, mel, mph):
    """The calm look of the room lights, ONE formula for the Govee strip (zones 0..4) and the TV
    (zone -1 or 5, it continues the strip): low opacity, but always moving. A dim layer of your
    color drifts over the strip (slow wave + neighbor tints), and small glows in lighter tints of
    your color wander up and down strip + TV on the melody (`mph`), brighter while notes play
    (`mel` 0..1, measured against the melody's own average: works at any volume). The loudness
    only sets how far it opens up, never makes it vanish. -> (r, g, b) floats 0..255."""
    def lerp(a, b, k):
        k = max(0.0, min(1.0, k))
        return tuple(x + (y - x) * k for x, y in zip(a, b))

    vol = min(1.0, max(0.0, loud) * 1.6) ** 0.5
    wave = 0.5 + 0.5 * math.sin(t * 2 * math.pi / 7.0 - z * 0.8)           # opacity wave scrolling ->
    drift = math.sin(t * 2 * math.pi / 9.0 - z * 0.9)                       # hue scroll: amber <-> lime
    base_c = lerp(dark, lerp(mid, warm if drift < 0 else cool, abs(drift) * 0.75), 0.55 + 0.45 * wave)
    base_l = 0.025 + (0.04 + 0.07 * wave) * (0.5 + 0.5 * vol)
    # two melody glows over positions -1..5 (strip + TV), easing back and forth, never jumping
    p1 = 2.0 - 3.0 * math.cos(math.pi * mph / 6.0)
    p2 = 2.0 - 3.0 * math.cos(math.pi * (mph * 0.6 + 5.0) / 6.0)
    g1 = math.exp(-((z - p1) ** 2) / 0.9)
    g2 = math.exp(-((z - p2) ** 2) / 1.2) * 0.6
    glow = min(1.0, g1 + g2) * (0.3 + 0.7 * mel)
    glow_c = lerp(light, warm if g1 >= g2 else cool, 0.35)                   # little lighter tints
    glow_l = (0.09 + 0.15 * vol) * glow
    level = base_l + glow_l + 0.04 * bass
    c = lerp(base_c, glow_c, glow_l / max(1e-6, base_l + glow_l))
    f = max(0.0, min(1.0, level))
    return tuple(x * f for x in c)
