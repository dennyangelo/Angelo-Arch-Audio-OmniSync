#!/usr/bin/env python3
"""Govee H6125 BLE bridge: LedFx DDP (udp 4048) -> Govee segment colors over Bluetooth LE.

Started by angelo.py with ~/govee-env/bin/python (needs bleak).
  --color=<name>   palette (see angelo colors)
  --fast           60 FPS instead of 35 (set per device: govee_fast in devices.conf)
  --speed=<x>      FX movement speed, 1.0 = normal (settings.conf [fx] speed)
  --rainbow-peaks  white kick/peak flashes cycle fast through the RGB rainbow (dynamic preset)
  --off            only switch the strip off
Log: ~/.cache/angelo/logs/govee.log
"""

import asyncio
import colorsys
import json
import math
import socket
import sys
import time
from collections import defaultdict, deque
from pathlib import Path

from bleak import BleakClient

from angelo_common import PALETTES, calm_zone, load_settings, setup_logging
from audio_monitor import AudioLevelMonitor

log = setup_logging("govee")

MAC_ADDRESS = load_settings().get("govee", "mac").strip()
WRITE_UUID = "00010203-0405-0607-0809-0a0b0c0d2b11"
UDP_PORT = 4048

FAST_MODE = "--fast" in sys.argv
RAINBOW_PEAKS = "--rainbow-peaks" in sys.argv
# Same rainbow as the dynamic preset on keyboard/mouse/TV (Trippy Visualizer).
RAINBOW = ((255, 0, 0), (255, 120, 0), (255, 200, 0), (0, 255, 0), (0, 199, 140), (0, 0, 255), (128, 0, 128), (255, 0, 178))
MAX_FPS = 60 if FAST_MODE else 35
MAX_PACKETS_PER_FRAME = 4 if FAST_MODE else 3
PACKETS_PER_SECOND = 105        # what the H6125 takes over BLE (35 FPS x 3 packets)
COLOR_THRESHOLD = 8
SWITCH_FADE_SEC = 0.55

ACTIVE_PALETTE = PALETTES["purple"]
ACTIVE_COLOR_NAME = "geen"
FX_SPEED = 1.0
OPACITY = 1.0   # angelo opacity:60% -> everything dimmer, nothing else changes
for idx, arg in enumerate(sys.argv[1:], start=1):
    val = None
    if arg.startswith("--color="):
        val = arg.split("=", 1)[1].strip().lower()
    elif arg == "--color" and idx + 1 < len(sys.argv):
        val = sys.argv[idx + 1].strip().lower()
    elif arg.lower() in PALETTES:
        val = arg.lower()
    if val and val in PALETTES:
        ACTIVE_PALETTE = PALETTES[val]
        ACTIVE_COLOR_NAME = val
    if arg.startswith("--speed="):
        try:
            FX_SPEED = max(0.25, min(3.0, float(arg.split("=", 1)[1])))
        except ValueError:
            log.warning("Ignoring invalid %s (expected a number like 1.0)", arg)
    if arg.startswith("--opacity="):
        try:
            OPACITY = max(0.05, min(1.0, float(arg.split("=", 1)[1])))
        except ValueError:
            log.warning("Ignoring invalid %s (expected a number like 0.6)", arg)

def smoothstep(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)

# Live audio band levels from LedFx_Bus (rms, sub_808, kick_punch, mid_high, active)
AUDIO_MONITOR = AudioLevelMonitor(logger=log)
AUDIO_STATE = AUDIO_MONITOR.levels


def lerp_color(c1, c2, t):
    t = max(0.0, min(1.0, t))
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )

def lerp_float(c1, c2, t):
    return (
        c1[0] + (c2[0] - c1[0]) * t,
        c1[1] + (c2[1] - c1[1]) * t,
        c1[2] + (c2[2] - c1[2]) * t,
    )

def shift_hue_within_palette(rgb, zone_group, frame_counter, tempo_mult, energy_boost):
    r, g, b = rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    max_swing = 0.016 if (0.11 <= h <= 0.22) else 0.030
    swing = (max_swing * 0.65) + (max_swing * 0.55 * energy_boost)
    # Groepeer per 3 LEDs zodat BLE-pakketten samengevoegd worden (veel hogere echte FPS!)
    wave = math.sin(frame_counter * 1.15 * tempo_mult * FX_SPEED + zone_group * 1.4)
    h_shifted = (h + wave * swing) % 1.0
    nr, ng, nb = colorsys.hsv_to_rgb(h_shifted, s, v)
    return (int(nr * 255), int(ng * 255), int(nb * 255))

def map_pixel_to_strip_color(r, g, b, kick_env, sub_glow, climax_level, dim_scale, pixel_idx, frame_counter, strobe_on, tempo_mult):
    if ACTIVE_PALETTE is None or (r == 0 and g == 0 and b == 0):
        return r, g, b, 0.0

    lum = min(1.0, ((max(r, g, b) / 255.0) * dim_scale) + (sub_glow * 0.24))
    c_dark, c_mid, c_light = ACTIVE_PALETTE

    zone_group = pixel_idx // 3
    if lum < 0.24:
        base_col = lerp_color((0, 0, 0), c_dark, smoothstep(lum / 0.24))
    else:
        raw_mid = lerp_color(c_dark, c_mid, smoothstep((lum - 0.24) / 0.76))
        base_col = shift_hue_within_palette(raw_mid, zone_group, frame_counter, tempo_mult, climax_level)

    # Snelle kleur-knippering bij hoge punch/climax
    if (kick_env > 0.28 or climax_level > 0.32) and not strobe_on:
        dip_amount = min(0.82, 0.48 + climax_level * 0.34)
        base_col = lerp_color(base_col, c_dark, dip_amount)
        base_col = (int(base_col[0] * 0.50), int(base_col[1] * 0.50), int(base_col[2] * 0.50))

    # Directe, felle witte kick- & piek-doorbraak (niet meer geblokkeerd door strobe_on op kicks!)
    pixel_peak = smoothstep(max(0.0, (lum - 0.34) / 0.50))
    kick_white = kick_env * (0.65 + 0.35 * climax_level) * (0.45 + 0.55 * pixel_peak)
    climax_white = (smoothstep(max(0.0, (climax_level - 0.42) / 0.58)) * pixel_peak) if strobe_on else 0.0
    white_amount = min(1.0, max(kick_white, climax_white))

    if white_amount > 0.01:
        # dynamic preset: the flash color hops through the rainbow every 2 frames (same color on
        # the whole strip per frame, so the BLE packets still group into one write).
        peak_col = RAINBOW[(frame_counter // 2) % len(RAINBOW)] if RAINBOW_PEAKS else c_light
        base_col = lerp_color(base_col, peak_col, white_amount)

    return base_col[0], base_col[1], base_col[2], white_amount

# ---------------------------------------------------------------------------
# dynamic preset: the same stages as keyboard/mouse/TV (fx_director writes fx_state.json).
# The H6125 has 15 segments, but one BLE packet sets ONE color on a mask of segments and only
# ~3 packets fit in a frame: every look below uses at most 3 colors at a time (center, middle,
# edges), so a full strip change still goes out in one frame.
# ---------------------------------------------------------------------------
FX_STATE_FILE = Path.home() / ".cache" / "angelo" / "fx_state.json"
SYNC_PORT = 4049          # kick events from fx_director (the TV's flash moments + colors)
SYNC_LATENCY = 0.05       # s from BLE write to visible light on the strip
ZONE_OF = [2, 2, 2, 1, 1, 1, 0, 0, 0, 1, 1, 1, 2, 2, 2]     # 0 = center, 1 = middle, 2 = edges
WHITE = (255, 255, 255)


class StageFx:
    """Renders the dynamic preset's current stage on the strip. Kicks come from the shared kick
    detector (AudioLevelMonitor kick_seq), the bass glow from the sub band."""

    def __init__(self):
        self.stage, self.white, self.bpm, self.fresh = None, 0.0, 128.0, False
        self.read_at = 0.0
        self.kick_seen = 0
        self.kick_env = 0.0          # 1 on a kick, eases out
        self.lag_env = 0.0           # the same, a moment later (for 'blooming' outward)
        self.kicks = 0
        self.bass = 0.0
        self.roll = 0.0
        # Kick events from the director (the TV's flashes): when + color -> strip and TV together
        self.sync = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sync.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.sync.bind(("127.0.0.1", SYNC_PORT))
        except OSError as exc:
            log.warning("Sync port %d busy (%s): the strip follows its own kick detection", SYNC_PORT, exc)
        self.sync.setblocking(False)
        self.pending = []            # [(show_at, rgb, level)]
        self.synced_at = 0.0         # last kick event from the director
        self.flash_rgb = None
        self.flash_level = 1.0
        self.strobe_at = -10.0
        self.strobe_rgb = None
        self.live_at = -10.0         # last live state from the director (UDP, every frame change)
        self.bri = 1.0               # the desk's transition brightness (fade dips between stages)
        self.loud = 1.0              # real loudness 0 (silence) .. 1 (as loud as the song gets)
        self.colorful = 0.0          # 0 your color (+ tints) .. 1 trippy rainbow (from the director)
        self.grid = None             # [anchor, period] of the beat grid: the off-beat swell
        self.mel = 0.0               # melody 0..1 + its phase (the calm glows wander on it)
        self.mel_at = (0.0, 0.0, 0.25)   # (director time, phase, zones/s)
        self.last_fire = -10.0
        self.grid_at = -10.0         # last kick event that sat on the predicted beat grid
        self.desk_strobes = []       # [(t, level)] white strobes together with keyboard + mouse
        self.rise = None             # (at, on, depth, riser): build-up on/off with the keyboard

    def fire(self, now, rgb=None, level=1.0):
        """A kick on the strip: ON now (dedup: the own detector and the director's event for the
        same kick only count once)."""
        if now - self.last_fire < 0.12:
            if rgb is not None:
                self.flash_rgb, self.flash_level = rgb, level     # same kick: just take its color
            return False
        self.last_fire = now
        self.kick_env, self.kicks = 1.0, self.kicks + 1

        if rgb is not None:
            self.flash_rgb, self.flash_level = rgb, level
        return True

    def poll_sync(self, now):
        while True:
            try:
                data, _ = self.sync.recvfrom(512)
            except (BlockingIOError, OSError):
                break
            try:
                msg = json.loads(data)
            except ValueError:
                continue
            ev = msg.get("ev")
            if ev == "state":
                self.live_at, self.fresh = now, True
                self.stage = msg.get("stage")
                self.white = float(msg.get("white", 0.0))
                self.bpm = max(60.0, min(200.0, float(msg.get("bpm", 128.0))))
                self.bri = max(0.0, min(1.0, float(msg.get("bri", 1.0))))
                self.loud += (max(0.0, min(1.0, float(msg.get("loud", 1.0)))) - self.loud) * 0.3
                self.colorful = max(0.0, min(1.0, float(msg.get("colorful", 0.0))))
                self.grid = msg.get("grid")
                self.mel = max(0.0, min(1.0, float(msg.get("mel", 0.0))))
                self.mel_at = (float(msg.get("t", now)), float(msg.get("mph", 0.0)), float(msg.get("mps", 0.25)))
                continue
            if ev == "strobe":
                continue        # the keyboard's own strobes: the strip strobes with the TV's kicks only
            if ev == "rise":
                self.rise = (now, bool(msg.get("on")), float(msg.get("depth", 0.5)), float(msg.get("riser", 0.5)))
                continue
            if ev == "kick":
                self.pending.append((float(msg["t"]), tuple(msg.get("rgb", (255, 255, 255))),
                                     float(msg.get("level", 1.0)), bool(msg.get("strobe")),
                                     bool(msg.get("grid"))))
                self.synced_at = now
        fired = False
        for ev in list(self.pending):
            if now >= ev[0] - SYNC_LATENCY:         # BLE is quicker than the TV: wait for its moment
                self.pending.remove(ev)
                if now - ev[0] < 0.25:              # not stale
                    if ev[4]:
                        # on the predicted beat grid: strip + TV + keyboard strobe on the SAME moment
                        self.grid_at = now
                        fired = self.fire(now, ev[1], ev[2]) or fired
                    else:
                        # the director's kick (the TV flashes at this same moment): strip + TV together
                        fired = self.fire(now, ev[1], ev[2]) or fired
                    if ev[3] and now - self.strobe_at > 0.15:
                        self.strobe_at, self.strobe_rgb = now, ev[1]   # heaviest part: strobe with the TV
        for t, level in list(self.desk_strobes):
            if now >= t - 0.02:                     # BLE shows it within ~20 ms
                self.desk_strobes.remove((t, level))
                if now - t < 0.2:
                    self.strobe_at, self.strobe_rgb = now, scale(WHITE, level)
        return fired

    def poll_state(self, now):
        if now - self.live_at < 1.0:
            return                                  # live UDP state is fresher than the file
        if now - self.read_at < 0.25:
            return
        self.read_at = now
        try:
            data = json.loads(FX_STATE_FILE.read_text(encoding="utf-8"))
            self.fresh = now - float(data.get("t", 0)) < 2.0
            self.stage = data.get("stage")
            self.white = float(data.get("white", 0.0))
            self.bpm = max(60.0, min(200.0, float(data.get("bpm", 128.0))))
        except (OSError, ValueError):
            self.fresh = False

    INSTANT = ("strobe", "strobe_dark", "rise")     # hits: no crossfade INTO these

    def frame(self, now, dt, levels, ema_sub):
        """Stage FX + clean transitions: a stage change (calm <-> groove <-> rainbow) crossfades
        over ~0.8 s, coming out of a strobe / build-up eases back over ~0.4 s; hits stay instant."""
        self._kind = "normal"
        out = self._render(now, dt, levels, ema_sub)
        if out is None:
            return None
        key = (self.stage, self._kind)
        prev = getattr(self, "_key", None)
        if prev is not None and key != prev and getattr(self, "_last_out", None) is not None:
            if self._kind in self.INSTANT and not (prev[1] == "strobe_dark" and self._kind == "rise"):
                self._xfade = None
            elif prev[1] == "strobe":
                self._xfade = None                  # after a strobe flash: straight back (no white haze)
            elif prev[1] == "strobe" and self._kind == "strobe_dark":
                self._xfade = None
            else:
                calmer = prev[0] == "drop" and self.stage != "drop"
                self._xfade = (now, [o[:3] for o in self._last_out],
                               0.6 if prev[1] in self.INSTANT else (2.5 if calmer else 1.5))
        self._key = key
        xf = getattr(self, "_xfade", None)
        if xf is not None:
            p = (now - xf[0]) / xf[2]
            if p >= 1.0:
                self._xfade = None
            else:
                k = smoothstep(max(0.0, p))
                out = [(*lerp_color(a, o[:3], k), o[3] if k > 0.5 else 0.0) for a, o in zip(xf[1], out)]
        self._last_out = out
        return out

    def _render(self, now, dt, levels, ema_sub):
        """-> 15 (r, g, b, white_amount) targets, or None when there's no fresh stage."""
        self.poll_sync(now)
        self.poll_state(now)
        if not (RAINBOW_PEAKS and self.fresh and self.stage):
            return None
        beat = 60.0 / self.bpm
        # flash fades to ~10% within ~0.3 beat (EXTREME) / ~0.55 beat (calmer stages): ease-out
        # short enough that the strip is clearly OFF again before the next kick (aan/uit op de kick)
        fade = 0.55 if self.stage == "drop" else (0.7 if self.stage in ("groove", "build") else 0.8)
        self.kick_env *= 0.1 ** (dt / (fade * beat))
        self.poll_sync(now)
        seq = levels.get("kick_seq", 0)
        if seq != self.kick_seen:
            # our own kick detector fires RIGHT AWAY (same moment the keyboard flashes); the
            # director's event for the same kick then only brings its color
            self.kick_seen = seq
            if now - self.live_at > 1.0:            # no director: our own kick, right away
                self.fire(now)                      # (with the director, only ITS kicks: = the TV's)
            if now - self.synced_at > 3.0:
                self.flash_rgb, self.flash_level = None, 1.0
        self.lag_env += (self.kick_env - self.lag_env) * min(1.0, dt * 9.0)
        sub = levels.get("sub_808", 0.0) if levels.get("active") else 0.0
        target_bass = min(1.0, max(0.0, (sub - ema_sub * 0.6) / max(0.06, ema_sub * 1.2)))
        self.bass += (target_bass - self.bass) * min(1.0, dt * 8.0)
        self.roll = (self.roll + dt / beat * 0.25 * FX_SPEED) % 1.0       # 1 roll per 4 beats

        dark, mid, light = ACTIVE_PALETTE
        warm, cool = hue_turn(mid, -28), hue_turn(mid, 28)      # same tints as the TV (presets.room_zone)
        k, lag, bass = self.kick_env, self.lag_env, self.bass
        swell = 0.0                                  # opacity back and forth: swell on the half beat
        if self.grid:
            phase = ((now - self.grid[0]) / max(0.2, self.grid[1])) % 1.0
            swell = max(0.0, math.cos(2 * math.pi * (phase - 0.5))) ** 6
        beats_now = now / beat                       # time in beats: everything moves ON the tempo
        st = self.stage
        zones = [None] * 5                           # 5 zones of 3 segments (left -> right)

        # the gradients move WITH the music: on the beat grid (when there is one) each beat the
        # colors glide one step on in the first ~60% of the beat (eased) and rest until the next
        # kick -- same formula as the TV (presets.room_zone), so both step together
        if self.grid:
            b = (now - self.grid[0]) / max(0.2, self.grid[1])
        else:
            b = beats_now
        frac = b - math.floor(b)
        beat_steps = math.floor(b) + smoothstep(min(1.0, frac / 0.6))

        def roll(cycle, per_beat, spread):
            """Colors flowing over the 5 zones, `per_beat` color steps per beat, stepping on the beat."""
            out = []
            for z in range(5):
                pos = (beat_steps * per_beat * FX_SPEED + z * spread) % len(cycle)
                a, b = cycle[int(pos) % len(cycle)], cycle[(int(pos) + 1) % len(cycle)]
                out.append(lerp_color(a, b, smoothstep(pos % 1.0)))
            return out

        if st == "cal":
            # 'angelo tv sync': only the white test flashes, dark in between
            return [(*scale(WHITE, k), 1.0)] * 15
        if st == "calm":
            # calm: low opacity, always moving: a dim drifting layer of your color + small lighter
            # tints wandering over strip + TV on the melody (angelo_common.calm_zone, same as the TV)
            mph = self.mel_at[1] + self.mel_at[2] * (now - self.mel_at[0])   # same phase as the TV
            for z in range(5):
                c = calm_zone(dark, mid, light, warm, cool, z, now, self.loud, bass, self.mel, mph)
                zones[z] = scale(c, 1.0)
        elif st == "pulse":
            # every kick blooms softly from the center out (lag = the outer zones follow)
            drift = [0.5 + 0.5 * math.sin(now * 2 * math.pi / 6.0 - z * 0.9) for z in range(5)]
            base = [scale(lerp_color(mid, warm if d < 0.5 else cool, abs(d - 0.5) * 1.2), 0.07 + 0.12 * d + 0.08 * bass)
                    for d in drift]                                         # dim, slowly moving tints
            bloom = [lag * 0.6, max(k * 0.6, lag * 0.85), k, max(k * 0.6, lag * 0.85), lag * 0.6]
            top = scale(lerp_color(mid, light, 0.3), 0.45 + 0.55 * min(1.0, self.loud * 1.2))
            zones = [lerp_color(base[z], top, bloom[z]) for z in range(5)]
        elif st in ("groove", "build"):
            # your color + white flowing over the strip, gently brighter on every kick
            level = 0.16 + 0.08 * bass + 0.22 * swell + 0.78 * k              # soft glow -> 100% on the kick
            peak = WHITE if self.loud >= 0.85 else lerp_color(light, mid, 0.3)   # white = max power only
            rainbow = []
            for c in RAINBOW:
                rainbow += [c, mid]
            groove = roll([mid, warm, light, peak, cool, mid, scale(warm, 0.45)], 1.0, 0.4)
            colored = roll(rainbow, 2.0, 0.5)
            zones = [scale(lerp_color(a, b, self.colorful), level) for a, b in zip(groove, colored)]
        elif st == "synth":
            zones = [scale(c, 0.12 + 0.45 * max(0.0, math.sin(beats_now * math.pi * 0.5 - z * 0.8)) ** 2
                           + 0.2 * bass + 0.3 * k)
                     for z, c in enumerate(roll([mid, warm, light, cool, mid, scale(warm, 0.6)], 0.5, 0.4))]
        else:  # drop: the TRIPPY rainbow (your color between every color) rolling on the tempo,
            # pulsing with the kicks; at the absolute max it melts into white
            cycle = []
            for c in RAINBOW:
                cycle += [c, mid]
            w = min(1.0, self.white / 0.85)
            level = 0.12 + 0.06 * bass + 0.25 * swell + 0.88 * k                # glow -> 100% on the kick
            # white scene: the rainbow melts into your color's warm tints (gold, not washed-out
            # pastel) and every kick flashes WHITE over it
            gold = roll([mid, warm, light, mid, cool], 1.0, 0.4)
            zones = [scale(lerp_color(lerp_color(c, g, w), WHITE, w * k), level)
                     for c, g in zip(roll(cycle, 2.0, 0.5), gold)]
        bri = self.bri
        if now - self.strobe_at < 0.07 and self.strobe_rgb is not None:
            self._kind = "strobe"
            return [(*scale(self.strobe_rgb, bri), 1.0)] * 15   # STROBE with keyboard/mouse/TV, no smoothing
        if self.rise is not None and now - self.rise[0] < 0.6 and st != "drop":
            # build-up: on/off together with the keyboard, whiter + brighter as it climbs
            self._kind = "rise"
            _at, on, depth, riser = self.rise
            if on:
                c = lerp_color(lerp_color(mid, light, 0.4), WHITE, 0.7 * max(0.0, riser - 0.5) * 2)
                zones = [lerp_color(z, c, 0.5 + 0.4 * riser) for z in zones]
                full = [tuple(min(255, int(c * 255 / max(1, max(z)))) for c in z) for z in zones]
                zones = [scale(z, (0.55 + 0.45 * riser) * bri) for z in full]
            else:
                zones = [scale(z, (1.0 - depth) * 0.5 * bri) for z in zones]
            return [(*zones[i // 3], 1.0) for i in range(15)]
        # (no tint toward a single flash color: the kick bumps the strip's own gradient, and the TV
        # computes the same look for its zone, so strip + TV stay one continuous gradient)
        if bri < 0.99:
            zones = [scale(z, bri) for z in zones]       # the desk's fade between stages, together
        return [(*zones[i // 3], 0.0) for i in range(15)]


STAGE_FX = None
TRACE = Path.home() / ".cache" / "angelo" / "trace_on"     # touch it: strip colors -> trace_govee.log
TRACE = TRACE.exists()
_trace_at = [0.0]


def trace_frame(now, pixels):
    if now - _trace_at[0] < 0.05:
        return
    _trace_at[0] = now
    with open(Path.home() / ".cache" / "angelo" / "trace_govee.log", "a") as fh:
        fh.write("%.3f %s\n" % (now, " ".join("%d,%d,%d" % p if p else "-" for p in pixels[::3])))


def hue_turn(c, degrees):
    """The same color with its hue turned (your color's neighbor tints)."""
    h, l_, s_ = colorsys.rgb_to_hls(*(x / 255 for x in c))
    return tuple(int(round(x * 255)) for x in colorsys.hls_to_rgb((h + degrees / 360.0) % 1.0, l_, s_))


def scale(c, f):
    f = max(0.0, min(1.0, f))
    return (int(round(c[0] * f)), int(round(c[1] * f)), int(round(c[2] * f)))   # round: dim colors keep their hue


def build_govee_packet(bytes_list):
    cmd = bytearray(bytes_list + [0x00] * (19 - len(bytes_list)))
    checksum = 0
    for byte in cmd:
        checksum ^= byte
    cmd.append(checksum)
    return cmd

def build_segment_color_packet(r, g, b, mask):
    mask_low = mask & 0xFF
    mask_high = (mask >> 8) & 0xFF
    return build_govee_packet([0x33, 0x05, 0x15, 0x01, r, g, b, 0x00, 0x00, 0x00, 0x00, 0x00, mask_low, mask_high])

def color_diff(c1, c2):
    if c1 is None or c2 is None:
        return 999
    return abs(c1[0] - c2[0]) + abs(c1[1] - c2[1]) + abs(c1[2] - c2[2])

async def release_stale_ble_connection():
    try:
        proc = await asyncio.create_subprocess_exec(
            "bluetoothctl", "disconnect", MAC_ADDRESS,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=1.0)
        await asyncio.sleep(0.15)
    except Exception:
        pass

async def write_ble_packet(client, packet):
    await asyncio.wait_for(client.write_gatt_char(WRITE_UUID, packet, response=False), timeout=0.20)

async def turn_strip_off():
    await release_stale_ble_connection()
    try:
        async with BleakClient(MAC_ADDRESS, timeout=4.0) as client:
            await write_ble_packet(client, build_govee_packet([0x33, 0x01, 0x00]))
            await asyncio.sleep(0.15)
            log.info("Govee H6125 switched off.")
    except Exception as e:
        log.error("Could not switch the Govee strip off (%s: %s). Is it powered and in Bluetooth range? MAC %s",
                  type(e).__name__, e, MAC_ADDRESS)

async def run_strip_bridge():
    if "--off" in sys.argv:
        await turn_strip_off()
        return

    AUDIO_MONITOR.start()

    sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    try:
        sock.bind(("::", UDP_PORT))
    except OSError as e:
        log.error("Cannot listen on udp %d (%s). Another Govee bridge still running? Try: angelo off", UDP_PORT, e)
        return
    sock.setblocking(False)
    log.info("Govee bridge: color=%s fps=%d speed=%.2f rainbow_peaks=%s mac=%s",
             ACTIVE_COLOR_NAME, MAX_FPS, FX_SPEED, RAINBOW_PEAKS, MAC_ADDRESS)
    failed_connects = 0

    while True:
        try:
            await release_stale_ble_connection()
            log.info("Connecting to H6125 (%s)...", MAC_ADDRESS)
            async with BleakClient(MAC_ADDRESS, timeout=4.5) as client:
                await asyncio.sleep(0.15)
                await write_ble_packet(client, build_govee_packet([0x33, 0x01, 0x01]))
                await asyncio.sleep(0.1)
                log.info("Connected. Color: %s | BLE white punch at %d FPS", ACTIVE_COLOR_NAME, MAX_FPS)
                failed_connects = 0

                connect_time = time.time()
                last_sent = 0
                min_interval = 1.0 / MAX_FPS
                prev_pixels = [None] * 15
                smooth_state = [None] * 15
                frame_counter = 0
                stage_fx = STAGE_FX or StageFx()        # one instance: keeps the sync socket
                globals()["STAGE_FX"] = stage_fx

                strobe_phase = 0.0
                last_frame_time = time.time()
                last_data = None

                short_energy = deque(maxlen=20)
                long_energy = deque(maxlen=90)
                kick_timestamps = deque(maxlen=16)

                ema_punch = 0.05
                ema_rms = 0.06
                ema_sub = 0.06
                prev_punch = 0.0

                smoothed_tempo = 1.0
                tempo_smooth_2 = 1.0
                kick_env = 0.0
                sub_glow = 0.0
                climax_level = 0.0
                dim_scale = 0.55

                while client.is_connected:
                    now = time.time()
                    latest_data = None

                    while True:
                        try:
                            data, _ = sock.recvfrom(1024)
                            if len(data) >= 13:
                                latest_data = data
                        except BlockingIOError:
                            break

                    if latest_data is None and RAINBOW_PEAKS and stage_fx.fresh:
                        latest_data = last_data              # stage FX: run at full FPS on our own
                    if latest_data is not None:
                        last_data = latest_data
                    if latest_data is not None and (now - last_sent) >= min_interval:
                        dt = min(0.1, max(0.001, now - last_frame_time))
                        last_frame_time = now
                        frame_counter += 1

                        num_pixels = min(15, (len(latest_data) - 10) // 3)
                        changes = []

                        frame_lums = []
                        for i in range(num_pixels):
                            idx = 10 + (i * 3)
                            frame_lums.append(max(latest_data[idx], latest_data[idx+1], latest_data[idx+2]) / 255.0)

                        peak_energy = max(frame_lums) if frame_lums else 0.0
                        mean_energy = (sum(frame_lums) / len(frame_lums)) if frame_lums else 0.0
                        full_pixels = sum(1 for l in frame_lums if l >= 0.78) / max(1, num_pixels)

                        avg_short = (sum(short_energy) / len(short_energy)) if short_energy else mean_energy
                        short_energy.append(mean_energy)
                        long_energy.append(mean_energy)

                        if len(long_energy) >= 10:
                            dynamic_spread = max(long_energy) - min(long_energy)
                        else:
                            dynamic_spread = 0.25

                        transient = max(0.0, mean_energy - avg_short)

                        real_rms = AUDIO_STATE["rms"]
                        real_sub = AUDIO_STATE["sub_808"]
                        real_punch = AUDIO_STATE["kick_punch"]
                        real_mid_high = AUDIO_STATE["mid_high"]

                        if AUDIO_STATE["active"]:
                            ema_rms = ema_rms + (real_rms - ema_rms) * (0.04 if real_rms > ema_rms else 0.012)
                            ema_punch = ema_punch + (real_punch - ema_punch) * (0.06 if real_punch > ema_punch else 0.018)
                            ema_sub = ema_sub + (real_sub - ema_sub) * (0.05 if real_sub > ema_sub else 0.015)

                        target_sub = min(1.0, max(0.0, (real_sub - ema_sub * 0.65) / max(0.06, ema_sub * 1.1))) if AUDIO_STATE["active"] else 0.0
                        sub_glow = sub_glow + (target_sub - sub_glow) * 0.24

                        punch_rising = (real_punch - prev_punch) > max(0.012, ema_punch * 0.14)
                        punch_above_avg = real_punch >= max(0.035, ema_punch * 1.24)
                        not_pure_vocal = (real_punch / max(0.015, real_punch + real_mid_high * 0.75)) >= 0.36

                        is_punch_hit = AUDIO_STATE["active"] and punch_rising and punch_above_avg and not_pure_vocal
                        udp_kick_rising = (not AUDIO_STATE["active"]) and transient >= 0.13 and peak_energy >= 0.86 and full_pixels >= 0.32
                        prev_punch = real_punch

                        is_kick_onset = False
                        kick_power = 0.0
                        if is_punch_hit or udp_kick_rising:
                            if not kick_timestamps or (now - kick_timestamps[-1]) >= 0.16:
                                kick_timestamps.append(now)
                                is_kick_onset = True
                                if AUDIO_STATE["active"]:
                                    rel_strength = real_punch / max(0.03, ema_punch * 1.55)
                                    kick_power = min(1.0, max(0.45, rel_strength * 0.85))
                                else:
                                    kick_power = min(1.0, max(0.45, transient * 4.2))

                        valid_kicks = [t for t in kick_timestamps if (now - t) <= 2.2]
                        if len(valid_kicks) >= 2:
                            intervals = [valid_kicks[k] - valid_kicks[k - 1] for k in range(1, len(valid_kicks))]
                            intervals.sort()
                            mid_int = intervals[len(intervals) // 2]
                            raw_tempo = max(0.75, min(1.60, 0.468 / max(0.24, mid_int)))
                        else:
                            raw_tempo = 0.78

                        smoothed_tempo = smoothed_tempo + (raw_tempo - smoothed_tempo) * 0.06
                        tempo_smooth_2 = tempo_smooth_2 + (smoothed_tempo - tempo_smooth_2) * 0.10
                        tempo_mult = tempo_smooth_2

                        recent_kicks = sum(1 for t in valid_kicks if (now - t) <= 1.6)

                        if AUDIO_STATE["active"]:
                            rel_vol = min(1.0, max(0.0, (real_rms - ema_rms * 0.55) / max(0.04, ema_rms * 0.85)))
                            rel_punch_lvl = min(1.0, max(0.0, (real_punch - ema_punch * 0.60) / max(0.04, ema_punch * 0.95)))
                            intensity = min(1.0, (rel_vol * 0.45) + (rel_punch_lvl * 0.35) + (recent_kicks * 0.06))
                        else:
                            intensity = min(1.0, (recent_kicks * 0.16) + (dynamic_spread * 1.1))

                        target_dim = 0.38 + (0.62 * max(intensity, sub_glow * 0.75))
                        dim_scale = dim_scale + (target_dim - dim_scale) * 0.08

                        # Snellere kick-attack & snellere decay zodat opeenvolgende witte flitsen scherp loskomen
                        if is_kick_onset:
                            kick_env = max(kick_env, kick_power)
                        else:
                            kick_env *= 0.46

                        if AUDIO_STATE["active"]:
                            energy_surge = max(0.0, (real_rms / max(0.02, ema_rms) - 1.08) / 0.35)
                            tempo_gate = max(0.0, (tempo_mult - 0.98) / 0.38)
                            kick_density_gate = max(0.0, (recent_kicks - 2.5) / 2.2)
                            raw_climax = min(1.0, energy_surge * tempo_gate * kick_density_gate)
                        else:
                            raw_climax = max(0.0, (intensity - 0.58) / 0.42)
                        raw_climax = min(1.0, raw_climax)

                        if raw_climax > climax_level:
                            climax_level = climax_level + (raw_climax - climax_level) * 0.25
                        else:
                            climax_level = climax_level + (raw_climax - climax_level) * 0.09

                        strobe_hz = (24.0 + climax_level * 22.0) * tempo_mult * FX_SPEED
                        strobe_phase = (strobe_phase + dt * strobe_hz) % 1.0
                        strobe_on = strobe_phase < 0.50

                        in_fast_fx = (kick_env > 0.20 or climax_level > 0.28 or peak_energy > 0.80)
                        attack_alpha = 0.96 if in_fast_fx else min(0.65, 0.45 * tempo_mult)
                        decay_alpha = 0.78 if in_fast_fx else min(0.35, 0.22 * tempo_mult)
                        neighbor_blend = 0.04 if in_fast_fx else 0.12
                        fade_progress = smoothstep(min(1.0, (now - connect_time) / SWITCH_FADE_SEC))

                        raw_targets = stage_fx.frame(now, dt, AUDIO_STATE, ema_sub)
                        if raw_targets is not None:
                            raw_targets = raw_targets[:num_pixels]
                            if len(raw_targets) < num_pixels:
                                raw_targets += [raw_targets[-1]] * (num_pixels - len(raw_targets))
                            # smooth like the keyboard: quick (not instant) rise, soft fall
                            drop = stage_fx.stage == "drop"
                            kicky = drop or stage_fx.stage in ("groove", "build")
                            # the stage look already fades its kicks smoothly (same envelope as the TV):
                            # light smoothing only, so strip and TV fade out together
                            attack_alpha = 0.75 if kicky else 0.4
                            decay_alpha = 0.5 if kicky else 0.25
                            # stage FX: 5 zones of 3 equal segments -> 5 colors = 5 packets, ALL sent every
                            # frame (blending neighbors made 15 different colors of which only 3 got
                            # through per frame: zones updated out of step = stutter)
                            neighbor_blend = 0.0
                        else:
                            raw_targets = []
                        for i in range(num_pixels if not raw_targets else 0):
                            idx = 10 + (i * 3)
                            raw_targets.append(
                                map_pixel_to_strip_color(
                                    latest_data[idx], latest_data[idx+1], latest_data[idx+2],
                                    kick_env, sub_glow, climax_level, dim_scale, i, frame_counter, strobe_on, tempo_mult
                                )
                            )

                        for i in range(num_pixels):
                            rt = raw_targets[i]
                            target_rgb = (rt[0], rt[1], rt[2])
                            white_amt = rt[3]

                            if neighbor_blend > 0.0 and white_amt < 0.25:
                                left = raw_targets[i - 1][:3] if i > 0 else target_rgb
                                right = raw_targets[i + 1][:3] if i < num_pixels - 1 else target_rgb
                                c_weight = 1.0 - (2.0 * neighbor_blend)
                                target_rgb = (
                                    left[0] * neighbor_blend + target_rgb[0] * c_weight + right[0] * neighbor_blend,
                                    left[1] * neighbor_blend + target_rgb[1] * c_weight + right[1] * neighbor_blend,
                                    left[2] * neighbor_blend + target_rgb[2] * c_weight + right[2] * neighbor_blend,
                                )

                            # Bypass trage smoothing op witte pieken zodat ze zonder vertraging flitsen
                            if smooth_state[i] is None or white_amt >= 0.35:
                                smooth_state[i] = (
                                    target_rgb[0] * fade_progress,
                                    target_rgb[1] * fade_progress,
                                    target_rgb[2] * fade_progress,
                                )
                            else:
                                cur_lum = max(smooth_state[i])
                                tgt_lum = max(target_rgb)
                                alpha = attack_alpha if tgt_lum > cur_lum else decay_alpha
                                effective_alpha = alpha * (0.40 + 0.60 * fade_progress)
                                smooth_state[i] = lerp_float(smooth_state[i], target_rgb, effective_alpha)

                            rgb = (
                                int(round(smooth_state[i][0] * OPACITY)),
                                int(round(smooth_state[i][1] * OPACITY)),
                                int(round(smooth_state[i][2] * OPACITY)),
                            )

                            diff = color_diff(rgb, prev_pixels[i])
                            # dim light: small steps matter (a step of 8 at brightness 20 is a jump),
                            # so the threshold scales with the brightness
                            ref = max(max(rgb), max(prev_pixels[i]) if prev_pixels[i] else 0)
                            if diff >= max(2, round(COLOR_THRESHOLD * ref / 255)):
                                changes.append((diff, i, rgb))

                        changes.sort(reverse=True)

                        # Groepeer kleuren op 8-bit stappen (0xF8) zodat BLE-pakketten samenvallen
                        # en alle 15 zones in 2-3 pakketten i.p.v. 7+ pakketten worden bijgewerkt!
                        # (dim colors are grouped finer: exact below 64, steps of 4 below 128, else 8,
                        # rounded to the nearest step instead of cut down: no jumps / hue shifts when dark)
                        color_groups = defaultdict(list)
                        for diff, i, rgb in changes:
                            step = 1 if max(rgb) < 64 else (4 if max(rgb) < 128 else 8)
                            q_rgb = tuple(min(255, int(round(c / step)) * step) for c in rgb)
                            color_groups[q_rgb].append((i, rgb))

                        sent_count = 0
                        budget = MAX_PACKETS_PER_FRAME      # BLE takes ~17 ms a packet: 3 keeps ~20 FPS
                        for q_rgb, items in color_groups.items():
                            if sent_count >= budget:
                                break
                            mask = 0
                            for i, actual_rgb in items:
                                if num_pixels == 1:
                                    mask = 0x7FFF
                                else:
                                    mask |= (1 << i)
                                prev_pixels[i] = q_rgb               # what the strip really shows

                            await write_ble_packet(client, build_segment_color_packet(q_rgb[0], q_rgb[1], q_rgb[2], mask))
                            sent_count += 1

                        last_sent = now
                        # pace by packets, not frames: a frame with 5 packets waits a bit longer
                        min_interval = max(1.0 / MAX_FPS, sent_count / PACKETS_PER_SECOND)
                        if TRACE:
                            trace_frame(now, prev_pixels)

                    await asyncio.sleep(0.002)

            log.warning("Bluetooth connection lost, reconnecting...")
            await asyncio.sleep(0.5)
        except Exception as e:
            failed_connects += 1
            level = log.error if failed_connects in (1, 10) or failed_connects % 50 == 0 else log.info
            level("Connect/send failed (%s: %s), attempt %d. Strip on and in range? MAC %s",
                  type(e).__name__, e, failed_connects, MAC_ADDRESS)
            await asyncio.sleep(0.6)

if __name__ == "__main__":
    try:
        asyncio.run(run_strip_bridge())
    except KeyboardInterrupt:
        pass
    except Exception:
        log.exception("Govee bridge crashed")
        sys.exit(1)
