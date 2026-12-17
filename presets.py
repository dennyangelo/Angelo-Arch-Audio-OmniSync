"""Light presets for the LedFx desk devices (keyboard, mouse) and the TV.

A preset decides which LedFx effect every driven virtual gets and how it
changes with the music. fx_director.py calls:

    preset.start(ctx)                                   once, right after LedFx is up
    preset.on_frame(ctx, tempo_mult, climax, kick, now) ~35-60x per second

The Govee strip is not driven from here: govee_ledfx.py renders that one itself.

ADDING A PRESET
    1. Write a class below that subclasses Preset (copy DynamicPreset as a start).
    2. Give it a unique `name` and a one-line `description`.
    3. Add it to PRESETS at the bottom of this file.
    It is then usable as:  angelo <name> <device> [color] [--bg]
"""

import json
import math
import time
from pathlib import Path

from angelo_common import LedFxError, calm_zone, ledfx_request, rgb_to_hex, set_virtual_effect
import colorsys
import heapq
import threading
import re

MAX_GRADIENT_ROLL = 10.0  # LedFx schema maximum


class PresetContext:
    """Everything a preset needs to know about the current angelo run."""

    def __init__(self, palette, color_name, background_enabled, background_hex, background_brightness,
                 background_targets, speed, desk_virtuals, tv_virtual, stock_effects, logger, detect=1.0,
                 opacity=1.0):
        self.background_enabled = background_enabled  # the --bg flag
        self.palette = palette                      # (dark, mid, light) RGB tuples
        self.color_name = color_name
        self.background_hex = background_hex        # settings.conf: [background] color or off_color
        self.background_brightness = background_brightness
        self.background_targets = background_targets  # virtual id substrings that get the bg glow
        self.speed = speed                          # [fx] speed / --speed, 1.0 = normal
        self.detect = detect                        # [fx] detect / detect:150%, 1.0 = normal, 2.0 = kicks in sooner
        self.opacity = opacity                      # [fx] opacity / opacity:60%: LedFx global brightness
        self.desk_virtuals = desk_virtuals          # keyboard, mouse, ...
        self.tv_virtual = tv_virtual                # None when noleds / TV disabled
        self.stock_effects = stock_effects          # config/ledfx_stock.json
        self.logger = logger

    @property
    def hex_dark(self):
        return rgb_to_hex(self.palette[0])

    @property
    def hex_mid(self):
        return rgb_to_hex(self.palette[1])

    @property
    def hex_light(self):
        return rgb_to_hex(self.palette[2])

    def gets_background(self, virtual_id):
        """True when --bg is on and this virtual is listed in [background] devices."""
        if not self.background_enabled:
            return False
        vid = virtual_id.lower()
        return any(target in vid for target in self.background_targets)

    def stock_config(self, virtual_id):
        cfg = dict((self.stock_effects.get(virtual_id) or {}).get("config", {}))
        if "gradient_name" in cfg:
            cfg["gradient_name"] = ""
        return cfg

    def set_brightness(self, level):
        """Animate everything's brightness (LedFx global brightness) for transitions; always
        scaled by opacity:%, so a dimmed setup stays dimmed. Only sent when it changes."""
        value = round(max(0.02, min(1.0, level)) * max(0.05, min(1.0, self.opacity)), 2)
        if getattr(self, "_brightness", None) == value:
            return
        try:
            ledfx_request("PUT", "/config", {"global_brightness": value}, timeout=0.5)
            self._brightness = value
        except LedFxError as exc:
            self.logger.warning("brightness %.2f not set: %s", value, exc)

    def set_transition(self, seconds, mode="Add"):
        """Transition (style + length) for the next effect switch. LedFx global_transitions
        applies it to every virtual, so one call is enough; only sent when it changes."""
        seconds = round(max(0.0, min(5.0, seconds)), 2)
        if getattr(self, "_transition", None) == (seconds, mode) or not self.desk_virtuals:
            return
        try:
            ledfx_request("POST", "/virtuals", {"id": self.desk_virtuals[0],
                                                "config": {"transition_time": seconds, "transition_mode": mode}},
                          timeout=0.8)
            self._transition = (seconds, mode)
        except LedFxError as exc:
            self.logger.warning("transition %.2fs not set: %s", seconds, exc)

    def push(self, virtual_id, effect_type, config):
        try:
            set_virtual_effect(virtual_id, effect_type, config, timeout=0.8)
            return True
        except LedFxError as exc:
            self.logger.warning("Could not set %s on %s: %s", effect_type, virtual_id, exc)
            return False


def is_keyboard(virtual_id):
    vid = virtual_id.lower()
    return "keyboard" in vid and "logo" not in vid


def clamp_roll(value):
    return round(max(0.0, min(MAX_GRADIENT_ROLL, value)), 2)


# Physical x-position (key units from the left edge) of every LED in the
# 'pro-gaming-keyboard-keys' virtual (Logitech G Pro TKL ISO, OpenRGB LEDs 5..92, in order).
# Lets the build-up fill the keyboard left -> right across ALL rows at once.
KEYBOARD_KEY_X = [
    0.5, 2.5, 3.5, 4.5, 5.5, 7.0, 8.0, 9.0, 10.0, 11.5, 12.5, 13.5, 14.5, 15.75, 16.75, 17.75,  # Esc F1-F12 PrtSc ScrLk Pause
    0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5, 8.5, 9.5, 10.5, 11.5, 12.5, 14.0, 15.75, 16.75, 17.75,  # ` 1-0 - = Bksp Ins Home PgUp
    0.75, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 15.75, 16.75, 17.75,  # Tab Q-P [ ] Del End PgDn
    0.9, 2.25, 3.25, 4.25, 5.25, 6.25, 7.25, 8.25, 9.25, 10.25, 11.25, 12.25, 13.25, 14.3,  # Caps A-L ; ' # Enter
    0.6, 1.75, 2.75, 3.75, 4.75, 5.75, 6.75, 7.75, 8.75, 9.75, 10.75, 11.75, 13.6, 16.75,  # LShift \ Z-/ RShift Up
    0.6, 1.9, 3.1, 6.9, 10.6, 11.9, 13.1, 14.4, 15.75, 16.75, 17.75,  # LCtrl Win Alt Space AltGr Fn Menu RCtrl Left Down Right
]


def hex_to_rgb(hex_color):
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def pixel_colors_to_gradient(colors):
    """Exact per-pixel colors -> a CSS gradient with hard edges (equal neighbours merged)."""
    n = len(colors)
    if n == 1:
        return f"linear-gradient(90deg, {colors[0]} 0%, {colors[0]} 100%)"
    stops = [f"{colors[0]} 0%"]
    for i in range(1, n):
        if colors[i] != colors[i - 1]:
            edge = round((i - 0.5) / (n - 1) * 100, 2)
            stops.append(f"{colors[i - 1]} {edge}%")
            stops.append(f"{colors[i]} {edge}%")
    stops.append(f"{colors[-1]} 100%")
    return "linear-gradient(90deg, " + ", ".join(stops) + ")"


class Preset:
    name = ""
    description = ""
    govee_args = []   # extra flags for govee_ledfx.py (the strip renders itself over BLE)

    def start(self, ctx):
        raise NotImplementedError

    def on_frame(self, ctx, tempo_mult, climax_level, kick_onset, now):
        raise NotImplementedError

    # --- TV Ambilight (any color, see philips_tv.AmbilightColor) --------------------------------
    TV_FLASH_SECONDS = 0.11
    TV_EASE = 2.5             # s: glide back into a calmer look (e.g. from the rainbow to your yellow)
    # Same rainbow (and order) as the Govee strip, so the room lights match.
    TV_RAINBOW = ((255, 0, 0), (255, 120, 0), (255, 200, 0), (0, 255, 0), (0, 199, 140), (0, 0, 255),
                  (128, 0, 128), (255, 0, 178))

    def room_roll_color(self, ctx, now):
        """Color of the rolling trippy rainbow at the Govee's center zone right now (same formula
        as govee_ledfx.StageFx: rainbow with your color between, 2 steps per beat)."""
        cycle = []
        for c in self.TV_RAINBOW:
            cycle += [c, tuple(ctx.palette[1])]
        beat = 60.0 / max(60.0, min(200.0, getattr(self, "tempo_now", 1.0) * 128))
        pos = (now / beat * 2.0 * min(3.0, max(0.25, getattr(ctx, "speed", 1.0))) + 2 * 1.3) % len(cycle)
        a, b = cycle[int(pos) % len(cycle)], cycle[(int(pos) + 1) % len(cycle)]
        t = pos % 1.0
        t = t * t * (3 - 2 * t)
        return tuple(round(x + (y - x) * t) for x, y in zip(a, b))

    SYNC_ADDR = ("127.0.0.1", 4049)    # Govee bridge listens here (govee_ledfx.py)

    def share_event(self, msg):
        """One small UDP datagram to the Govee bridge (no wait)."""
        sock = self.__dict__.get("_sync_sock")
        if sock is None:
            import socket
            sock = self._sync_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setblocking(False)
        try:
            sock.sendto(json.dumps(msg).encode(), self.SYNC_ADDR)
        except OSError:
            pass

    def share_kick(self, show_at, hue01, sat01, level01, mode, strobe=False, grid=False):
        """Tell the Govee bridge about a TV flash: WHEN it shows (wall clock) and in what color, so
        the strip pulses at the same moment in the same color. One small UDP datagram, no wait."""
        sock = self.__dict__.get("_sync_sock")
        if sock is None:
            import socket
            sock = self._sync_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setblocking(False)
        r, g, b = colorsys.hsv_to_rgb(hue01 % 1.0, max(0.0, min(1.0, sat01)), 1.0)
        msg = {"ev": "kick", "t": round(show_at, 4), "rgb": [round(r * 255), round(g * 255), round(b * 255)],
               "level": round(max(0.0, min(1.0, level01)), 2), "mode": mode, "strobe": strobe,
               "grid": grid}
        try:
            sock.sendto(json.dumps(msg).encode(), self.SYNC_ADDR)
        except OSError:
            pass

    def calibrate_frame(self, ctx, now):
        """'angelo tv sync': every second, on the whole second, a white flash on the Govee strip
        AND the TV, the TV sent its delay early. Line them up with the arrow keys = tv.latency."""
        tv = getattr(ctx, "tv_styles", None)
        st = self.__dict__.setdefault("_cal", {"next": 0.0, "off": None})
        if now - st.get("state_at", 0.0) >= 0.1:
            st["state_at"] = now
            self.share_event({"ev": "state", "t": now, "stage": "cal", "white": 0.0, "bpm": 120.0,
                              "bri": 0.15, "loud": 0.0, "riser": 0.0, "colorful": 0.0})
        when = math.ceil(now)
        lead = tv.LATENCY if tv is not None else 0.15
        if when != st["next"] and when - now <= max(lead, 0.06) + 0.02:
            st["next"] = when
            self.share_kick(when, 0.0, 0.0, 1.0, "flash", grid=True)          # Govee: white at 'when'
            if tv is not None:
                tv.set(0, 0, 255, delta=(0, 0, 0), speed=255)                   # TV: white, sent early
                st["off"] = when + 0.25 - lead
        if tv is not None and st["off"] is not None and now >= st["off"]:
            st["off"] = None
            tv.set(0, 0, 8, delta=(0, 0, 0), speed=255)                          # and dark again

    def tv_frame(self, ctx, mode, now, beat_seconds=0.47):
        """mode 'idle'  = your color, softly breathing with the music + the TV's own slow drift;
        'kicks' = a bright, whiter flash of your color on every kick;
        'flash' = hard parts: a new color (your color / rainbow / white) on every kick AND every
        half beat, dark in between. Flashes are fired on the PREDICTED kick (BPM grid) minus the
        TV's delay, so they land on the beat; without a grid they follow the live kick detector."""
        tv = getattr(ctx, "tv_styles", None)
        beats = getattr(ctx, "beats", None)
        if tv is None or beats is None:
            return
        st = self.__dict__.setdefault("_tv", {"fired_for": 0.0, "flash_until": 0.0, "index": 0, "level": 0.5})
        r, g, b = (c / 255.0 for c in ctx.palette[1])
        hue_f, sat_f, _v = colorsys.rgb_to_hsv(r, g, b)
        hue, sat = hue_f * 255, max(150, sat_f * 255)
        st["level"] += (min(1.0, beats.activity * 1.4) - st["level"]) * 0.05
        dim = max(0.05, min(1.0, getattr(ctx, "opacity", 1.0)))    # opacity:% dims the TV too
        dim *= getattr(ctx, "tv_brightness", 1.0)                   # angelo settings tv.brightness

        def send(h, s_, b, delta=(0, 0, 0), speed=255):
            st["shown"] = (h % 256, s_, b)
            st["last_sent"] = now
            tv.set(h, s_, b, delta=delta, speed=speed)
            if TRACE_ON:
                rgb = colorsys.hsv_to_rgb((h % 256) / 255, min(1.0, s_ / 255), min(1.0, b / 255))
                with open(Path.home() / ".cache" / "angelo" / "trace_tv.log", "a") as fh:
                    fh.write("%.3f shows_at=%.3f %d,%d,%d %s\n" % (now, now + tv.LATENCY,
                             *(round(c * 255) for c in rgb), st.get("mode")))

        def eased(h, s_, b):
            """Right after switching to a calmer mode: glide from what the TV showed to the new
            look over TV_EASE seconds (smoothstep) instead of jumping."""
            ease = st.get("ease")
            if not ease:
                return h, s_, b
            p_ = min(1.0, (now - ease[0]) / self.TV_EASE)
            if p_ >= 1.0:
                st["ease"] = None
                return h, s_, b
            k = p_ * p_ * (3 - 2 * p_)
            h0, s0, b0 = ease[1]
            dh = ((h - h0 + 128) % 256) - 128                # shortest way around the color wheel
            return (h0 + dh * k) % 256, s0 + (s_ - s0) * k, b0 + (b - b0) * k

        # Slow sway of the hue around your color in the calmer modes (a little back and forth).
        sway = 6 * math.sin(now * 2 * math.pi / 14.0)
        loud = self.real_loudness(ctx) if hasattr(self, "real_loudness") else 1.0

        rank = {"idle": 0, "synth": 0, "pulse": 1, "kicks": 2, "rise": 2.5, "flash": 3}
        if mode != st.get("mode"):
            calmer = rank.get(mode, 0) < rank.get(st.get("mode"), 0)
            st["mode"] = mode
            st["strobe"] = []
            if calmer and st.get("shown"):
                st["ease"] = (now, st["shown"])              # glide back, e.g. to your yellow
            if mode == "flash":                             # the drop: straight in, no white punch
                st["ease"] = None

        if mode == "rise":
            # Build-up: on/off on the SAME accelerating grid as the keyboard (fired the TV's delay
            # early), your color getting whiter and brighter, darker between; the Govee joins in.
            riser = getattr(self, "riser", 0.0)
            epoch, idx = self.riser_index(now + tv.LATENCY)
            length = self.riser_toggle_len()[0]
            if (epoch, idx) != st.get("rise_idx") and now - st.get("last_sent", 0.0) >= 0.19:
                st["rise_idx"] = (epoch, idx)
                on = idx % 2 == 0 or length < 0.19           # too fast for on/off: flashes only
                if on:
                    st["rise_n"] = st.get("rise_n", 0) + 1
                    whiter = sat * (1.0 - 0.75 * max(0.0, riser - 0.5) * 2) * (0.75 if st["rise_n"] % 2 else 1.0)
                    bri = 140 + 115 * riser
                    send(hue, whiter, bri * dim, delta=(8, 30, 0), speed=255)
                    self.share_kick(now + tv.LATENCY, (hue % 256) / 255, whiter / 255, bri / 255, "flash")
                else:
                    send(hue + sway * 0.5, sat, (80 - 70 * riser) * dim, delta=(8, 30, 10), speed=255)
            return

        zone_fn = getattr(self, "room_zone", None)
        if zone_fn is not None and mode in ("idle", "synth", "pulse") and now - st.get("kick_t", -10.0) > 0.6:
            # the TV = the strip's next zone: same color + brightness the strip has there, computed
            # for the moment it shows up on the TV (its delay ahead), up to ~6 changes/s
            r_, g_, b_ = zone_fn(ctx, now + tv.LATENCY, st.get("bass", 0.0))
            z_hue, z_sat, z_val = colorsys.rgb_to_hsv(r_ / 255, g_ / 255, b_ / 255)
            want = (z_hue * 255, z_sat * 255, max(12.0, z_val * 255) * dim)
            last = st.get("zone_sent")
            moved = last is None or abs(want[2] - last[2]) >= 6 or abs(((want[0] - last[0] + 128) % 256) - 128) >= 3 \
                or abs(want[1] - last[1]) >= 10
            if mode != "pulse" and moved and now - st.get("last_sent", 0.0) >= 0.3:
                st["zone_sent"] = want
                h_, s_, b_ = eased(*want)
                send(h_, s_, b_, delta=(0, 0, 0), speed=60)
                return
            if mode != "pulse":
                return

        if mode in ("idle", "synth"):
            gap = 0.2 if st.get("ease") else 0.5             # gliding: 5 small steps/s, else 2/s
            if now - st.get("idle_sent", 0.0) >= gap:
                st["idle_sent"] = now
                # opacity follows the real loudness: silence = a low glow, never bright/white
                level = round((25 + (45 + 110 * st["level"]) * min(1.0, loud * 1.3)) / 10) * 10
                if mode == "synth":                          # melody: the TV's own drift, wider + colorful
                    h_, s_, b_ = eased(hue + sway * 2, sat, level * dim)
                    send(h_, s_, b_, delta=(30, 40, round(40 * dim)), speed=70)
                else:
                    h_, s_, b_ = eased(hue + sway, sat, level * dim)
                    send(h_, s_, b_, delta=(8, 20, round(25 * dim)), speed=20)   # calm: barely moving
            return

        # Bass-driven: every kick a flash as bright as the bass is strong, then the light eases
        # down in steps (~7 changes/s max, within what the TV takes) to a glow that FOLLOWS the
        # bass. Without bass it stays calm: no flashes on hi-hats/vocals, a low steady glow.
        lv = getattr(beats, "levels", {}) or {}
        sub = lv.get("sub_808", 0.0) if lv.get("active") else 0.0
        # relative to this song's strongest bass (forgets in ~1 min), never below an absolute floor:
        # a song without real bass stays low instead of being scaled up
        st["sub_peak"] = max(sub, st.get("sub_peak", 0.0) * 0.9995)
        bass_now = min(1.0, sub / max(0.35, st["sub_peak"] * 0.85))
        st["bass"] = st.get("bass", 0.0) + (bass_now - st.get("bass", 0.0)) * 0.25   # smooth, no jitter
        # how hard the recent kicks hit (the flash is sent BEFORE its kick sounds, so it can't
        # measure that kick itself)
        st["kick_bass"] = max(bass_now, st.get("kick_bass", 0.0) * 0.985)

        fire = False
        on_grid = False
        target = beats.next_on_grid(now, 1)
        if target is not None:
            when, step = target
            if now >= when - tv.LATENCY and abs(when - st["fired_for"]) > step * 0.5:
                fire, st["fired_for"] = True, when
                fire_at = when                               # the TV shows it ON the kick
                on_grid = True
        elif beats.kick_candidate:
            fire = True
            fire_at = now + tv.LATENCY                       # the TV shows it after its delay
        if fire and st["kick_bass"] < 0.3 and mode != "flash":
            fire = False                                     # a 'kick' without bass: stay calm
        white = min(1.0, getattr(self, "white", 0.0) / 0.85)
        # heavy part (loudest scene / white-out): STROBE: color flash -> black -> white flash
        heavy_fn = getattr(self, "strobe_heavy", None)
        heavy = mode == "flash" and (heavy_fn(ctx) if heavy_fn is not None
                                     else (getattr(beats, "scene", "") == "max" or white > 0.2))
        strobe = heavy and getattr(ctx, "tv_strobe", True)   # only the heaviest parts (tv.strobe = no: never)
        grid = beats.beat_grid(now) if hasattr(beats, "beat_grid") else None
        beat_len = grid[1] if grid else beat_seconds

        if fire and strobe:
            st["index"] += 1
            r_, g_, b_ = self.TV_RAINBOW[st["index"] % len(self.TV_RAINBOW)]
            if st["index"] % 2:
                r_, g_, b_ = (round(c * 0.65 + m * 0.35) for c, m in zip((r_, g_, b_), ctx.palette[1]))
            f_hue, f_sat, _ = colorsys.rgb_to_hsv(r_ / 255, g_ / 255, b_ / 255)
            send(f_hue * 255, f_sat * 255 * (1.0 - 0.5 * white), 255 * dim, delta=(0, 0, 0), speed=255)
            self.share_kick(fire_at, f_hue, f_sat * (1.0 - 0.5 * white), 1.0, mode, strobe=True, grid=on_grid)
            # black after ~0.11 s, then a flash on the off-beat if the beat leaves room
            # (3 changes per beat: <= ~8/s up to ~155 BPM): white on the heaviest parts, else your
            # color (light) -> on/off strobing on AND between the kicks
            st["strobe"] = []                                        # the decay below fades it smoothly
            if beat_len >= 0.4:
                st["strobe"].append((now + beat_len / 2, (hue, 0, 230 * dim)))   # off-beat white
            st["kick_t"], st["kick_level"] = now, 255
            st["flash_color"] = (f_hue * 255, f_sat * 255 * (1.0 - 0.5 * white))
            return
        if strobe and st.get("strobe"):
            if now >= st["strobe"][0][0]:
                _t, (h_, s_, b_) = st["strobe"].pop(0)
                send(h_, s_, b_, speed=255)
                st["kick_t"], st["kick_level"], st["flash_color"] = now, b_ / max(0.05, dim), (h_, s_)
                if b_ > 150:                                 # the off-beat white flash: Govee too
                    self.share_kick(now + tv.LATENCY, (h_ % 256) / 255, s_ / 255, 0.8, mode, strobe=True,
                                    grid=True)
                return
            if st["strobe"][0][0] - now < 0.22:
                return                                       # keep the TV free for the off-beat flash

        if fire:
            st["index"] += 1
            st["kick_t"] = now
            # fast parts at 100%: every drop kick full, groove kicks nearly full (bass adds the rest)
            st["kick_level"] = {"flash": 255, "kicks": 215 + 40 * st["kick_bass"]}.get(
                mode, 140 + 115 * st["kick_bass"])
            if mode == "flash":
                r_, g_, b_ = self.TV_RAINBOW[st["index"] % len(self.TV_RAINBOW)]
                if st["index"] % 2:
                    r_, g_, b_ = (round(c * 0.65 + m * 0.35) for c, m in zip((r_, g_, b_), ctx.palette[1]))
                f_hue, f_sat, _ = colorsys.rgb_to_hsv(r_ / 255, g_ / 255, b_ / 255)
                f_sat = 0.0 if st["index"] % 4 == 3 and loud >= 0.85 else f_sat * 0.85   # white punch only at full power
                st["flash_color"] = (f_hue * 255, f_sat * 255 * (1.0 - white))    # white scene: white kicks
            elif mode == "kicks":
                # your color, a whiter one every other kick only when it's really loud
                shift = (0, -20, 0, 20)[st["index"] % 4]           # your color / amber / your color / lime
                st["flash_color"] = (hue + shift, sat * (0.55 if st["index"] % 2 and loud >= 0.8 else 0.9))
            else:
                st["flash_color"] = (hue, sat)
            c_hue, c_sat = st["flash_color"]
            st["last_bri"] = st["kick_level"]
            st["ease"] = None                                # a kick cuts through any glide
            send(c_hue, c_sat, st["kick_level"] * dim, delta=(0, 0, 0), speed=255)
            self.share_kick(fire_at, (c_hue % 256) / 255, c_sat / 255, st["kick_level"] / 255, mode, grid=on_grid)
            return

        # between kicks: decay from the flash towards the bass glow (exponential, ~0.15 s)
        # between the kicks: low, like the Govee strip (off -> ON on the kick), a bit more with bass
        glow_lo, glow_hi = {"flash": (15, 70), "kicks": (20, 90), "pulse": (35, 120)}[mode]
        glow = glow_lo + (glow_hi - glow_lo) * st["bass"]
        zone_rgb = None
        if zone_fn is not None:
            zone_rgb = zone_fn(ctx, now + tv.LATENCY, st["bass"])
            glow = max(12.0, max(zone_rgb))
        since = now - st.get("kick_t", -10.0)
        level = max(glow, st.get("kick_level", 0) * math.exp(-since / getattr(self, "tv_fade_tau", 0.3)))    # 3 soft steps down
        if target is not None and target[0] - tv.LATENCY - now < 0.22:
            return                    # a kick flash goes out soon: keep the TV free for it
        last = st.get("last_bri", 0)
        gliding = bool(st.get("ease"))
        hue_moved = False
        if zone_rgb is not None and st.get("shown"):
            z_h = colorsys.rgb_to_hsv(*(c / 255 for c in zone_rgb))[0] * 255
            hue_moved = abs(((z_h - st["shown"][0] + 128) % 256) - 128) >= 6   # the strip's colors roll on
        min_gap = 0.25 if gliding else (0.3 if hue_moved and abs(level - last) < 12 else 0.2)
        if now - st.get("last_sent", 0.0) < min_gap or \
                (not gliding and not hue_moved and abs(level - last) < (20 if since < 1.0 else 12)):
            return                                           # small change / keep the TV's rate
        st["last_bri"] = level
        if level > glow + 15 and st.get("flash_color"):
            c_hue, c_sat = st["flash_color"]                 # still the flash, fading
        elif zone_rgb is not None:
            # back to the strip's flow: the same color the strip's next zone has right now
            z_hue, z_sat, _v = colorsys.rgb_to_hsv(*(c / 255 for c in zone_rgb))
            c_hue, c_sat = z_hue * 255, z_sat * 255
        elif mode == "flash" and white > 0.2:
            c_hue, c_sat = hue, sat * (1.0 - 0.9 * white)    # absolute max: falls back to white
            level = max(level, 120 + 100 * white)
        elif mode == "flash":
            # the same trippy rainbow that rolls over the Govee strip (its center zone), on the
            # tempo: between the kicks the TV glides through the colors too
            r_, g_, b_ = self.room_roll_color(ctx, now)
            f_hue, f_sat, _ = colorsys.rgb_to_hsv(r_ / 255, g_ / 255, b_ / 255)
            c_hue, c_sat = f_hue * 255, f_sat * 255
        else:
            c_hue, c_sat = hue + sway * 0.6, sat             # your color glow, breathing with the bass
        h_, s_, b_ = eased(c_hue, c_sat, round(level / 10) * 10 * dim)
        send(h_, s_, b_, delta=(0, 0, 0), speed=255)          # exactly the strip's next zone


# ---------------------------------------------------------------------------
# default: the original angelo look (moved here from govee_ledfx.py)
# ---------------------------------------------------------------------------
FX_STATE_FILE = Path.home() / ".cache" / "angelo" / "fx_state.json"
TRACE_ON = (Path.home() / ".cache" / "angelo" / "trace_on").exists()


class DefaultPreset(Preset):
    name = "default"
    description = "Smooth wavelength in your color, white peaks; heats up on drops (the classic angelo look)"

    MIN_SECONDS_BETWEEN_PUSHES = 1.1

    def __init__(self):
        self.last_push = 0.0
        self.last_bucket = -1

    @staticmethod
    def climax_bucket(climax_level):
        return 2 if climax_level >= 0.55 else (1 if climax_level >= 0.35 else 0)

    def keyboard_gradient(self, ctx, climax_level):
        bg, dark, mid = ctx.background_hex, ctx.hex_dark, ctx.hex_mid
        if climax_level >= 0.55:
            return (f"linear-gradient(90deg, {bg} 0%, {dark} 12%, {mid} 24%, #ffffff 32%, "
                    f"{bg} 37%, {mid} 48%, #ffffff 58%, {dark} 66%, #ffffff 76%, {bg} 81%, {mid} 90%, #ffffff 100%)")
        if climax_level >= 0.28:
            return (f"linear-gradient(90deg, {bg} 0%, {dark} 18%, {mid} 42%, #ffffff 52%, "
                    f"{bg} 57%, {mid} 72%, #ffffff 84%, {dark} 92%, #ffffff 100%)")
        return f"linear-gradient(90deg, {bg} 0%, {dark} 20%, {mid} 74%, #ffffff 100%)"

    def apply_colors(self, ctx, tempo_mult, climax_level, virtual_ids):
        dark, mid = ctx.hex_dark, ctx.hex_mid
        for vid in virtual_ids:
            cfg = ctx.stock_config(vid)
            if is_keyboard(vid):
                cfg["gradient"] = self.keyboard_gradient(ctx, climax_level)
                cfg["gradient_roll"] = clamp_roll((4.5 + climax_level * 14.5) * tempo_mult * ctx.speed)
                cfg["blur"] = round(max(0.10, 0.78 - climax_level * 0.65), 2)
                cfg["brightness"] = 1.0
                cfg["background_color"] = ctx.background_hex
                cfg["background_brightness"] = round(min(1.0, ctx.background_brightness + climax_level * 0.15), 2)
            else:
                is_logo = "logo" in vid.lower()
                cfg["gradient"] = (
                    f"linear-gradient(90deg, {dark} 0%, {mid} 38%, #ffffff 74%, #ffffff 100%)"
                    if climax_level >= 0.35 else
                    f"linear-gradient(90deg, {dark} 0%, {mid} 55%, #ffffff 92%, {dark} 100%)"
                )
                cfg["gradient_roll"] = clamp_roll((2.4 + climax_level * 6.5) * tempo_mult * ctx.speed)
                cfg["blur"] = 0.0 if is_logo else 1.45
                cfg["brightness"] = 1.0
                cfg["mirror"] = False
                cfg["flip"] = False
                cfg["diag"] = True
                cfg["rgb_mix"] = 0
                if ctx.gets_background(vid):
                    cfg["background_color"] = ctx.background_hex
                    cfg["background_brightness"] = round(min(1.0, ctx.background_brightness + climax_level * 0.15), 2)
                else:
                    cfg["background_color"] = dark
                    cfg["background_brightness"] = round(min(0.60, 0.32 + climax_level * 0.25), 2)
            ctx.push(vid, "wavelength", cfg)

    def all_virtuals(self, ctx):
        return ctx.desk_virtuals + ([ctx.tv_virtual] if ctx.tv_virtual else [])

    def start(self, ctx):
        self.apply_colors(ctx, 1.0, 0.0, self.all_virtuals(ctx))
        self.last_push = time.time()
        self.last_bucket = 0
        ctx.logger.info("default preset: color %s applied to %s", ctx.color_name, self.all_virtuals(ctx))

    def on_frame(self, ctx, tempo_mult, climax_level, kick_onset, now):
        bucket = self.climax_bucket(climax_level)
        if bucket != self.last_bucket and (now - self.last_push) >= self.MIN_SECONDS_BETWEEN_PUSHES:
            self.apply_colors(ctx, round(tempo_mult, 2), round(climax_level, 2), self.all_virtuals(ctx))
            self.last_bucket = bucket
            self.last_push = now
        beats = getattr(ctx, "beats", None)
        if beats is not None and beats.kicks_regular:
            self.last_pattern = now
        drums = now - getattr(self, "last_pattern", -10.0) < 1.5
        self.tv_frame(ctx, "flash" if drums and bucket == 2 else ("kicks" if drums else "idle"), now,
                      0.468 / max(0.5, tempo_mult))


# ---------------------------------------------------------------------------
# dynamic: Trippy Visualizer blinking, locked to the tempo, in your color
# ---------------------------------------------------------------------------
class DynamicPreset(Preset):
    name = "dynamic"
    description = ("Slow flowing FX in your color when it's calm; super fast RGB rainbow blinking "
                   "(Trippy Visualizer) once a steady beat is there; EXTREME full-keyboard rainbow blinking "
                   "on every kick for techno/hardstyle and kick sequences; trippy charge-up on real tempo build-ups. "
                   "detect:200% = kicks in sooner")

    govee_args = ["--rainbow-peaks"]   # Govee: white kick flashes become fast rainbow flashes

    MIN_SECONDS_BETWEEN_PUSHES = 0.9
    MIN_SECONDS_BETWEEN_RETUNES = 2.0
    TEMPO_CHANGE_TO_RETUNE = 0.12        # tempo_mult units (~15 BPM)
    KICKS_PER_MOVEMENT_CHANGE = 16      # ~4 bars of four-on-the-floor
    LEDFX_FPS = 60.0

    STAGE_CALM, STAGE_GROOVE, STAGE_BUILD, STAGE_DROP, STAGE_SYNTH = "calm", "groove", "build", "drop", "synth"
    STAGE_PULSE = "pulse"          # kicks inside calm music: flashes in YOUR color gradient, no rainbow
    PULSE_HOLD_SECONDS = 2.5
    CALM_BASE = 0.22               # calm: your color always softly on, the melody moves on top

    # Calm parts (no kicks): your color softly on + the melody moving over it (calm_effect).
    SECONDS_WITHOUT_KICKS_FOR_CALM = 2.5
    LEAVE_CALM_ACTIVITY = 0.3     # a regular kick pattern + this much activity = out of calm (softer music with a kick pattern = pulse)
    # EXTREME stage (the Trippy blinking at full power, whole keyboard on every kick):
    # fast music measured by real BPM (techno / hardstyle), a kick sequence with loud bass, or a big drop.
    EXTREME_ENTER_BPM, EXTREME_EXIT_BPM = 138.0, 132.0
    KICK_RUN_ENTER_KICKS, KICK_RUN_ENTER_ACTIVITY = 4, 0.5
    KICK_RUN_EXIT_KICKS, KICK_RUN_EXIT_ACTIVITY = 2, 0.4
    EXTREME_HOLD_SECONDS = 3.0
    MIN_BPM_CONFIDENCE = 0.5

    # Build-up: only when the measured tempo climbs step by step (see BeatTracker.bpm_ramp).
    BUILD_RAMP_BPM = 5.0           # BPM gained over ~12 s, rising in every 3 s slice
    BUILD_CONFIDENCE = 0.6
    CHARGE_BEATS = 32              # charge over ~8 bars
    CHARGE_UPDATE_SECONDS = 0.5

    # Crossfade (s) when switching INTO a stage: soft into/out of calm, instant punch into EXTREME.
    # Transition INTO a stage: (seconds, LedFx style). Calm melts in, trippy opens from the center,
    # EXTREME punches in through white.
    TRANSITIONS = {"calm": (2.2, "Dissolve"), "groove": (0.9, "Iris"), "build": (0.8, "Push"),
                   "drop": (0.25, "Through White"), "synth": (1.4, "Dissolve"), "pulse": (1.0, "Add")}
    # Brightness animation when a stage starts: (start level, seconds to fade up to full).
    # Into calm: dim and slowly glow up; into EXTREME: no fade, full power on the kick.
    FADE_IN = {"calm": (0.6, 2.2), "groove": (0.8, 0.9), "build": (0.9, 0.6), "drop": (1.0, 0.0),
               "synth": (0.7, 1.4), "pulse": (0.85, 1.0)}
    WHITE_BACKGROUND = 0.0         # never a static white: the white only comes WITH the kicks
    WHITE_AFTER_TRIPPY = 6.0       # absolute max: first this long trippy rainbow, then white
    WHITE_HOLD = 8.0               # once white, stay white at least this long
    WHITE_COOLDOWN = 15.0          # after a white phase: back to the trippy colors for at least this long
    WHITE_STEP = 0.1               # white builds up / goes away per kick (~8 kicks)
    FLIP_ON_KICK = 0.45            # beat fraction after a kick: the next kick comes from the other side

    def __init__(self):
        self.last_push = 0.0
        self.pushed_tempo = 1.0
        self.pushed_layout = None
        self.movement_variant = 0
        self.kicks_since_movement_change = 0
        self.stage = self.STAGE_GROOVE
        self.calm = False
        self.last_kick_time = time.time()   # no 'calm' in the first seconds before any kick was heard
        self.tempo_now = 1.0
        self.extreme = False
        self.extreme_last_hot = 0.0
        self.building = False
        self.build_started = 0.0
        self.build_last_seen = 0.0
        self.last_charge_update = 0.0
        self.fade = None               # (start time, start level, seconds)
        self.flip_state = {}           # vid -> current flip, toggled on kicks
        self.flip_due = None           # time the next kick-flip is applied
        self.pulse_until = 0.0
        self.last_pattern = 0.0
        self.low_energy_time = -100.0
        self.drop_hit = False
        self.drums = False
        self.riser = 0.0               # 0..1: build-up towards a drop (energy climbing for seconds)
        self.riser_since = None
        self.riser_seen = -100.0       # last moment a riser was running
        self.riser_peak = 0.0
        self.energy_hist = []          # (t, energy) ~10/s, last 8 s
        self.drop_started = -100.0
        self.drop_from_riser = False
        self.gate_pushed = None        # logo/mouse multiplier state pushed to LedFx
        self.stage_started = 0.0
        self.white = 0.0               # 0..1: how far EXTREME has gone into white (absolute max)
        self.white_target = 0.0
        self.extreme_since = None
        self.white_reached = 0.0
        self.white_cooldown_until = 0.0
        self.white_pushed = 0.0

    # --- helpers --------------------------------------------------------
    def thresholds(self, ctx):
        """detect:% scales when things kick in. 200% = half the kicks / loudness needed, a lower
        BPM for EXTREME; 50% = only on really hard parts."""
        d = max(0.25, min(4.0, getattr(ctx, "detect", 1.0)))
        enter_bpm = max(110.0, min(175.0, self.EXTREME_ENTER_BPM - 15.0 * (d - 1.0)))
        extreme_energy = max(0.45, min(0.9, 0.75 - 0.12 * (d - 1.0)))
        return {
            "extreme_energy": extreme_energy,          # how loud (vs this song's loud parts) for rainbow
            "extreme_exit_energy": extreme_energy - 0.08,   # a bit softer -> back to your color + white
            "leave_calm_activity": min(0.95, self.LEAVE_CALM_ACTIVITY / d),
            "drums_hold": 2.0 * d,     # one missed / irregular kick doesn't drop the beat
            "calm_seconds": self.SECONDS_WITHOUT_KICKS_FOR_CALM * d,
            "enter_bpm": enter_bpm,
            "exit_bpm": enter_bpm - (self.EXTREME_ENTER_BPM - self.EXTREME_EXIT_BPM),
            "run_kicks": max(2, round(self.KICK_RUN_ENTER_KICKS / d)),
            "run_activity": min(0.95, self.KICK_RUN_ENTER_ACTIVITY / d),
            "run_exit_kicks": max(1, round(self.KICK_RUN_EXIT_KICKS / d)),
            "run_exit_activity": min(0.95, self.KICK_RUN_EXIT_ACTIVITY / d),
            "ramp_bpm": self.BUILD_RAMP_BPM / d,
        }

    def stage_for(self, ctx, climax_level, kick_onset, now):
        if kick_onset:
            self.last_kick_time = now
        beats = getattr(ctx, "beats", None)
        if beats is not None:
            t = self.thresholds(ctx)
            # Only a REGULAR kick pattern counts as drums (see BeatTracker.kicks_regular): piano chords
            # or sung syllables that sound like a kick now and then don't start the trippy FX.
            if beats.kicks_regular:
                self.last_pattern = now
            self.drums = (now - self.last_pattern) < t["drums_hold"]
            # Breakdown / slow part: loudness dropped AND the kick pattern is gone. A short dip
            # inside a drop (reverse bass gap, fill) keeps its pattern and doesn't count.
            quiet = beats.scene == "quiet" and (now - self.last_pattern) >= 0.8
            # Drop hit: loud again right after a soft part/breakdown, with kicks -> no waiting for
            # a full regular pattern or the stage hold.
            # FAST loudness (~0.15 s) for the drop: the scene loudness averages ~1 s, which made
            # every drop late. Relative to the song's loud part, only while music really plays.
            lv = getattr(beats, "levels", None) or {}
            rms_now = lv.get("rms", 0.0) if lv.get("active", True) else 0.0
            self.fast_rms = getattr(self, "fast_rms", 0.0) + (rms_now - getattr(self, "fast_rms", 0.0)) * 0.2
            fast_e = min(1.0, self.fast_rms / max(0.005, getattr(beats, "loud_ref", 0.005)))
            self.fast_energy = fast_e
            if beats.energy < 0.5:
                self.low_energy_time = now
            # ... or loud with kicks right after a build-up (riser) toward it
            after_riser = now - self.riser_seen <= 3.0
            loud_now = max(beats.energy, fast_e)
            playing = self.fast_rms >= 0.004
            self.drop_hit = (playing
                             and (loud_now >= 0.78 and now - self.low_energy_time <= 4.0
                                  or loud_now >= 0.7 and after_riser)
                             # after a build-up ONE kick is enough: the drop's first kick = the drop
                             and beats.recent_kicks >= (1 if after_riser or fast_e >= 0.9 else 2)
                             and not (beats.scene == "quiet" and fast_e < 0.7))
            if self.drop_hit:
                self.last_pattern, self.drums, self.calm = now, True, False
            if self.calm:
                if beats.kicks_regular and beats.activity >= t["leave_calm_activity"] and beats.scene != "quiet":
                    self.calm = False          # a real, full beat is back -> blinking
            elif quiet or ((now - self.last_pattern) >= t["calm_seconds"] * (1 if beats.energy < 0.62 else 3)
                           and climax_level < 0.2):
                # Still loud (energy >= 0.62): the drop is going on, a few missed kicks are no
                # reason to calm down -> wait 3x longer before calling it a slow part.
                self.calm = True
                self.extreme = False            # scene change: no waiting out the EXTREME hold
            kicking = self.drums
            sure = beats.bpm > 0 and beats.bpm_confidence >= self.MIN_BPM_CONFIDENCE
            fast = sure and kicking and self.tempo_now * 128 >= t["enter_bpm"]
            kick_run = self.drums and beats.recent_kicks >= t["run_kicks"] and beats.activity >= t["run_activity"]
            # Absolute max: trippy rainbow first (WHITE_AFTER_TRIPPY), then it melts into white kick by
            # kick, holds there a while (WHITE_HOLD), and goes back through the trippy colors.
            if not self.extreme:
                self.extreme_since = None
            elif self.extreme_since is None:
                self.extreme_since = now
            max_now = (self.extreme and beats.scene == "max"
                       and now - self.extreme_since >= self.WHITE_AFTER_TRIPPY
                       and now >= self.white_cooldown_until)
            holding = self.extreme and self.white >= 0.75 and now - self.white_reached < self.WHITE_HOLD
            self.white_target = 0.85 if (max_now or holding) else 0.0   # a hint of color keeps shimmering
            if beats.scene == "quiet":
                self.extreme = False            # soft part with kicks = pulse in your color, never EXTREME
            elif self.drop_hit and (not beats.bpm or self.tempo_now * 128 >= t["enter_bpm"]
                                    or after_riser or fast_e >= 0.85):
                self.extreme, self.extreme_last_hot = True, now   # the drop: straight into EXTREME
            elif not self.calm and ((fast or kick_run or climax_level >= 0.55) and beats.energy >= t["extreme_energy"]
                                    or (beats.scene == "max" and self.drums)):
                # Rainbow trippy = kicks AND the loud part of the song. Same kicks at half loudness
                # (intro, build-up, second verse) stay on your color + white gradient (groove).
                self.extreme, self.extreme_last_hot = True, now
            elif self.extreme:
                still_fast = sure and kicking and self.tempo_now * 128 >= t["exit_bpm"]
                still_running = (beats.recent_kicks >= t["run_exit_kicks"]
                                 and beats.activity >= t["run_exit_activity"])
                if (still_fast or still_running) and beats.energy >= t["extreme_exit_energy"]:
                    self.extreme_last_hot = now
                elif now - self.extreme_last_hot >= self.EXTREME_HOLD_SECONDS:
                    self.extreme = False
            ramping = (kicking and beats.bpm_confidence >= self.BUILD_CONFIDENCE
                       and beats.bpm_ramp(now) >= t["ramp_bpm"])
        else:
            ramping = False

        if self.extreme:
            self.building = False
            return self.STAGE_DROP
        if ramping:
            if not self.building:
                self.building, self.build_started = True, now
            self.build_last_seen = now
        elif self.building and now - self.build_last_seen >= 2.0:
            self.building = False
        if self.building and not self.calm:
            return self.STAGE_BUILD
        if beats is not None and beats.synth:
            return self.STAGE_SYNTH     # held synth notes (lead, pads, supersaw chords)
        if self.calm:
            if self.drums:
                self.pulse_until = now + self.PULSE_HOLD_SECONDS
            if now < self.pulse_until:
                return self.STAGE_PULSE
            return self.STAGE_CALM
        if beats is not None and beats.scene == "quiet":
            return self.STAGE_PULSE     # soft part with kicks: pulse in your color, not the trippy groove
        return self.STAGE_GROOVE

    def charge_level(self, ctx, now):
        """0 -> 1 over CHARGE_BEATS beats of a real tempo build-up."""
        beats = getattr(ctx, "beats", None)
        bpm = beats.bpm if beats is not None and beats.bpm else 128.0
        return round(max(0.0, min(1.0, (now - self.build_started) * bpm / 60.0 / self.CHARGE_BEATS)), 2)

    def charge_settings(self, ctx, vid, charge):
        """Charge-up = the Trippy blinking on the kick band, bars growing and flashes getting
        snappier as the build-up goes on. In place (no color keys) -> no flicker."""
        role = self.role(ctx, vid)
        if role in ("logo", "mouse"):
            return {"decay": self.flash_decay(self.tempo_now, ctx.speed, 0.2 - 0.08 * charge)}
        start = {"keyboard": 0.7, "tv": 0.65}[role]
        return {
            "multiplier": round(min(1.0, start + 0.3 * charge), 2),
            "decay": self.flash_decay(self.tempo_now, ctx.speed, 0.25 - 0.1 * charge),
        }

    def flash_decay(self, tempo_mult, speed, beat_fraction):
        """blade_power_plus fades each frame by (decay/2 + 0.45). Pick decay so a
        flash is down to 10% after `beat_fraction` of one beat: short, sharp
        blinks that line up with the tempo instead of smearing into each other."""
        beat_seconds = 0.468 / max(0.5, tempo_mult)
        frames = max(2.0, beat_seconds * beat_fraction / max(0.25, speed) * self.LEDFX_FPS)
        per_frame = 0.1 ** (1.0 / frames)
        return round(max(0.0, min(1.0, (per_frame - 0.45) * 2.0)), 2)

    # Trippy Visualizer rainbow: the peaks blink through these instead of plain white.
    RAINBOW = ["#ff0000", "#ff7800", "#ffc800", "#00ff00", "#00c78c", "#0000ff", "#800080", "#ff00b2"]

    # --- shading helpers: fades in darkness (opacity) and hue blends toward YOUR color ---------
    @staticmethod
    def mix_hex(a, b, t):
        """Blend two #rrggbb colors (t=0 -> a, 1 -> b)."""
        ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
        cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
        return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))

    @staticmethod
    def shade_hex(h, level):
        """Same hue, darker (level 1 = as is, 0 = black): an opacity step in the gradient."""
        return DynamicPreset.mix_hex("#000000", h, level)

    @staticmethod
    def hue_hex(h, degrees):
        """Your color with the hue turned a bit: the neighbor shades of the verloop."""
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
        hh, ll, ss = colorsys.rgb_to_hls(r, g, b)
        r, g, b = colorsys.hls_to_rgb((hh + degrees / 360.0) % 1.0, ll, ss)
        return "#" + "".join(f"{round(c * 255):02x}" for c in (r, g, b))

    @staticmethod
    def stops_to_gradient(stops, start=0.0):
        step = (100 - start) / (len(stops) - 1)
        return "linear-gradient(90deg, " + ", ".join(
            f"{c} {round(start + i * step, 1)}%" for i, c in enumerate(stops)) + ")"

    def color_rainbow(self, ctx, start):
        """The rainbow with YOUR color between every rainbow color, from start% to 100%:
        with gradient_roll at max it cycles every frame -> fast RGB blinking, your color every other blink."""
        rainbow = self.RAINBOW if self.movement_variant % 2 == 0 else self.RAINBOW[::-1]
        stops = []
        for c in rainbow:
            stops += [ctx.hex_mid, c]
        step = (100 - start) / (len(stops) - 1)
        return ", ".join(f"{c} {round(start + i * step)}%" for i, c in enumerate(stops))

    # R, G, B side by side (blurred + rolling at max speed they add up to white), real white,
    # then your color: the 'white from all colors' base of the trippy look.
    WHITE_MIX = ["#ff0000", "#00ff00", "#0000ff", "#ffffff"]

    def white_mix(self, ctx, start, cycles):
        stops = []
        for _ in range(cycles):
            stops += self.WHITE_MIX + [ctx.hex_mid]
        if self.movement_variant % 2:
            stops.reverse()
        step = (100 - start) / (len(stops) - 1)
        return ", ".join(f"{c} {round(start + i * step, 1)}%" for i, c in enumerate(stops))

    def gradient(self, ctx):
        """Your color in the quiet part; the peaks: R+G+B blending to white, white and your color."""
        mid, light = ctx.hex_mid, ctx.hex_light
        warm, cool = self.hue_hex(mid, -13), self.hue_hex(mid, 13)
        stops = [self.shade_hex(mid, 0.08), self.shade_hex(mid, 0.35), warm, mid]
        for i in range(2):
            peak = self.WHITE_MIX if self.movement_variant % 2 == 0 else self.WHITE_MIX[::-1]
            stops += [self.mix_hex(mid, peak[0], 0.5), *peak, light, mid,
                      cool if i % 2 else warm, self.shade_hex(mid, 0.4), self.shade_hex(mid, 0.12),
                      self.shade_hex(mid, 0.45), mid]
        return self.stops_to_gradient(stops)

    def synth_gradient(self, ctx):
        mid = ctx.hex_mid
        stops = [self.shade_hex(mid, 0.3), mid]
        for c in self.WHITE_MIX:
            stops += [self.mix_hex(mid, c, 0.5), c, self.mix_hex(c, mid, 0.5), mid, self.shade_hex(mid, 0.35)]
        stops += [self.hue_hex(mid, 14), mid]
        return self.stops_to_gradient(stops)

    def calm_gradient(self, ctx):
        mid = ctx.hex_mid
        return self.stops_to_gradient([self.shade_hex(mid, 0.15), self.hue_hex(mid, -12), mid,
                                       ctx.hex_light, mid, self.hue_hex(mid, 12), self.shade_hex(mid, 0.15)])

    def color_gradient(self, ctx):
        """Only YOUR color: dark -> color -> light -> a touch of white at the very top."""
        mid, light = ctx.hex_mid, ctx.hex_light
        return self.stops_to_gradient([self.shade_hex(mid, 0.05), self.shade_hex(mid, 0.3),
                                       self.hue_hex(mid, -12), mid, self.mix_hex(mid, light, 0.5), light,
                                       self.hue_hex(light, 10), "#ffffff"])

    def calm_effect(self, ctx, vid, role, common):
        """Calm music: never dark. Your color softly on as a base, and the MELODY (mids) gently
        moves over it in your color (from the center out), slow and soft."""
        cfg = {k: v for k, v in common.items() if k != "fix_hues"}
        cfg.update({
            "gradient": self.color_gradient(ctx),
            "gradient_roll": clamp_roll(1.0 * ctx.speed),
            "background_color": ctx.hex_mid,
            "background_brightness": self.CALM_BASE,
            "frequency_range": "Mids",
            "mirror": True,
            "multiplier": {"keyboard": 0.45, "tv": 0.5}.get(role, 0.0),   # logo/mouse: just the soft base
            "blur": {"keyboard": 3.0, "tv": 2.0}.get(role, 0.5),
            "decay": self.flash_decay(1.0, ctx.speed, 1.4),
            "fix_hues": True,
        })
        return "blade_power_plus", cfg

    def pulse_effect(self, ctx, vid, role, common, tempo_mult):
        """Kicks inside calm music: every kick blooms from the center in your color gradient
        (no rainbow), on the soft base, and fades smoothly."""
        cfg = {k: v for k, v in common.items() if k != "fix_hues"}
        cfg.update({
            "gradient": self.color_gradient(ctx),
            "background_color": ctx.hex_mid,
            "background_brightness": self.CALM_BASE,
            "frequency_range": "Beat",
            "mirror": role != "mouse",
            "multiplier": {"keyboard": 0.8}.get(role, self.gate_for(role)),
            "gradient_roll": 1.0 if role == "mouse" else 0.0,       # mouse: your gradient slowly passes by
            "blur": {"keyboard": 1.5, "tv": 1.0, "mouse": 1.5}.get(role, 0.0),
            "decay": self.flash_decay(tempo_mult, ctx.speed, 0.4),
            "fix_hues": True,
        })
        return "blade_power_plus", cfg

    def rainbow_roll(self, ctx):
        """Max roll (10) = the Trippy Visualizer speed; --speed below 1 slows it down."""
        return clamp_roll(10.0 * min(1.0, ctx.speed))

    @staticmethod
    def role(ctx, vid):
        if vid == ctx.tv_virtual:
            return "tv"
        if "logo" in vid.lower():
            return "logo"         # Logitech G + the 4 LEDs above the F-keys
        if is_keyboard(vid):
            return "keyboard"
        return "mouse"

    def background(self, ctx, vid, role):
        # Keyboard + logo: always the [background] glow (off_color without --bg), like the default preset.
        if role in ("keyboard", "logo") or ctx.gets_background(vid):
            return ctx.background_hex, ctx.background_brightness
        return "#000000", 0.0

    @staticmethod
    def whiten(gradient, amount, tint=(255, 255, 255)):
        """Blend the color stops of a gradient towards white, key by key: the stops at the center of
        the bar (where the mirrored kick starts) go white first, the edges follow as `amount` (0..1)
        grows. Every other stop keeps most of its color, so the rolling trippy colors keep moving
        THROUGH the white (never a flat, static white keyboard)."""
        if amount <= 0.01:
            return gradient
        index = [0]
        def mix(match):
            h, pos = match.group(1), float(match.group(2))
            edge = abs(pos - 50.0) / 50.0                       # 0 = center key, 1 = outer key
            local = max(0.0, min(0.95, amount * 1.6 - edge * 0.6))
            if index[0] % 2:
                local *= 0.3                                    # color stripe rolling through the white
            index[0] += 1
            r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
            r, g, b = (round(c + (t - c) * local) for c, t in zip((r, g, b), tint))
            return f"#{r:02x}{g:02x}{b:02x} {match.group(2)}%"
        return re.sub(r"#([0-9a-fA-F]{6}) ([0-9.]+)%", mix, gradient)

    def extreme_gradient(self, ctx):
        """Rainbow with your color between every color, and an R+G+B->white burst every few
        colors: every lit key blinks, and the whole keyboard flashes white-ish on the rolls."""
        rainbow = self.RAINBOW if self.movement_variant % 2 == 0 else self.RAINBOW[::-1]
        stops = []
        mid = ctx.hex_mid
        for i, c in enumerate(rainbow):
            stops += [mid, self.mix_hex(mid, c, 0.5), c, self.shade_hex(c, 0.35)]
            if i % 3 == 2:
                stops += self.WHITE_MIX
        return self.stops_to_gradient(stops)

    # Kick animation per movement (mirror, flip): always mirrored, so a loud kick only needs half
    # the bar to light the WHOLE keyboard: burst from the center out / slam in from the edges.
    EXTREME_MOVES = [(True, False), (True, True), (True, False), (True, True)]

    def extreme_blinking(self, ctx, role, common, tempo_mult):
        """The Trippy Visualizer blinking at full power: every kick slams a rainbow bar across the
        WHOLE keyboard (multiplier max, black in between) and it is gone again before the next kick."""
        mirror, flip = self.EXTREME_MOVES[self.movement_variant % 4]
        cfg = dict(common)
        cfg.update({
            "gradient": self.whiten(self.extreme_gradient(ctx), self.white, self.white_tint(ctx)),
            "gradient_roll": self.rainbow_roll(ctx),
            "background_color": "#ffffff",       # brightness 0 = black; rises to a white glow at max
            "background_brightness": round(self.WHITE_BACKGROUND * self.white, 2),
            "frequency_range": "Beat",       # the kick band (< 100 Hz): vocals/bass lines don't light it
            "multiplier": self.extreme_multiplier(),
            "mirror": mirror,
            "flip": flip,
            "blur": {"keyboard": 1.3, "tv": 1.2}[role],   # soft edges: the bar glides, not a hard block
            "decay": self.extreme_decay(ctx, tempo_mult),
        })
        return "blade_power_plus", cfg

    def extreme_decay(self, ctx, tempo_mult=None):
        """Flash length in EXTREME: each kick fades out over ~40% of a beat (smooth tail instead of a
        hard on/off blink); in the white-out a bit shorter, so the kicks stay apart."""
        tempo = self.tempo_now if tempo_mult is None else tempo_mult
        return self.flash_decay(tempo, ctx.speed, 0.42 - 0.1 * min(1.0, self.white / 0.85))

    def extreme_multiplier(self):
        """In the white-out the bar needs a real kick to fill the keyboard: a long, distorted
        hardstyle bass below 100 Hz doesn't keep it full (= a static white keyboard)."""
        return round(1.0 - 0.3 * min(1.0, self.white / 0.85), 2)

    def white_tint(self, ctx):
        """Into the white-out: pure white. Coming back out: through a warm white of YOUR color,
        so your color returns first before the rainbow."""
        if self.white_target > 0:
            return (255, 255, 255)
        return tuple(round(255 * 0.4 + c * 0.6) for c in ctx.palette[1])

    def kick_white_gradient(self, ctx):
        """Logo/top LEDs + mouse in EXTREME: white where the kick bar starts, through your color into
        the trippy rainbow where it reaches. A kick lights all LEDs in rainbow colors and, as the
        flash fades back to its start, the colors ease into white."""
        rainbow = self.RAINBOW if self.movement_variant % 2 == 0 else self.RAINBOW[::-1]
        stops = ["#ffffff", "#ffffff", self.whiten_hex(ctx.hex_mid, 0.6), ctx.hex_mid]
        for c in rainbow[:5]:
            stops += [c, ctx.hex_mid]
        step = 100 / (len(stops) - 1)
        return "linear-gradient(90deg, " + ", ".join(f"{c} {round(i * step, 1)}%" for i, c in enumerate(stops)) + ")"

    @staticmethod
    def whiten_hex(h, amount):
        r, g, b = (int(h[i:i + 2], 16) for i in (1, 3, 5))
        r, g, b = (round(c + (255 - c) * amount) for c in (r, g, b))
        return f"#{r:02x}{g:02x}{b:02x}"

    def kick_flash(self, ctx, role, common, tempo_mult, drop):
        """G logo + top LEDs and the mouse: the same flash at the same moment, on the KICK band
        (< 100 Hz) only, mirrored so a kick fills all LEDs, short so every kick stands apart."""
        cfg = dict(common)
        cfg.update({
            "gradient": self.whiten(self.kick_white_gradient(ctx), self.white, self.white_tint(ctx)) if drop else self.gradient(ctx),
            "frequency_range": "Beat",
            "multiplier": self.gate_level(),
            "mirror": True,
            "blur": 0.0,
            # EXTREME: a longer, eased tail (exponential fade) so you SEE the colors melt into white
            "decay": self.flash_decay(tempo_mult, ctx.speed, 0.32 if drop else 0.2),
            "gradient_roll": 0 if drop else self.rainbow_roll(ctx),   # keep white at the start of the bar
        })
        if role == "mouse":
            cfg.update({
                "multiplier": self.gate_for("mouse"),
                # Not mirrored: all 8 LEDs show their own part of the gradient (mirrored, 4 LEDs only
                # ever showed its first colors), and it keeps rolling slowly, so over time every
                # color of the gradient passes over the mouse.
                "mirror": False,
                "gradient_roll": clamp_roll(self.rainbow_roll(ctx) * 0.4),
                "flip": False,
                "blur": 1.5,
                "decay": self.flash_decay(tempo_mult, ctx.speed, 0.4 if drop else 0.45),
                "background_color": ctx.hex_mid,
                "background_brightness": self.MOUSE_BASE if drop else max(self.MOUSE_BASE, common["background_brightness"] * 0.5),
            })
        return "blade_power_plus", cfg

    def gate_level(self):
        """Logo/top LEDs + mouse only flash while a real kick pattern is going; otherwise they
        just show the soft base (no blinking on piano / vocals / bass notes). Eased in/out over
        ~0.7 s (see animate) instead of switching hard."""
        return round(getattr(self, "gate_now", 1.0 if self.drums or self.extreme else 0.0), 2)

    # Mouse (8 LEDs): only a real kick PEAK fills it (a held bass note doesn't keep it lit), a soft
    # spatial blur and a longer eased fade, on a dim base of your color: smooth instead of on/off.
    MOUSE_GAIN = 0.85
    MOUSE_BASE = 0.1

    # Mouse look per stage: (scroll width/s at 128 BPM, decay/s, color lows, mids, highs)
    def mouse_colors(self, ctx, stage):
        if stage == self.STAGE_DROP:
            return ctx.hex_mid, "#ff00b2", "#ffffff"         # your color + a trippy pink, white tops
        if stage == self.STAGE_SYNTH:
            return ctx.hex_mid, "#0000ff", "#ffffff"
        if stage == self.STAGE_PULSE:
            return ctx.hex_mid, ctx.hex_dark, ctx.hex_light
        return ctx.hex_mid, ctx.hex_light, "#ffffff"         # groove/build: your color + white

    MOUSE_SCROLL = {"pulse": (0.6, 0.55, 0.3), "groove": (1.0, 0.8, 0.22), "build": (1.3, 0.9, 0.2),
                    "synth": (0.8, 0.6, 0.2), "drop": (1.6, 1.3, 0.25)}

    def mouse_threshold(self, stage):
        """The mouse's detection: LedFx scroll ignores everything below this. Not in a kick
        pattern (gate eased to 0) -> 1.0 = nothing, just the soft base."""
        base = self.MOUSE_SCROLL.get(stage, (1.0, 0.8, 0.25))[2]
        return round(base + (1.0 - base) * (1.0 - self.gate_level()), 2)

    def mouse_scroll(self, ctx, stage, tempo_mult):
        """Mouse (8 LEDs): every kick/bass hit enters on the LEFT and travels to the RIGHT, its
        brightness fading as it goes: real left-to-right movement and opacity animation, faster
        with the tempo. Lows = your color, mids/highs = the stage's second color / white."""
        speed, decay, _thr = self.MOUSE_SCROLL.get(stage, (1.0, 0.8, 0.25))
        lows, mids, highs = self.mouse_colors(ctx, stage)
        if stage == self.STAGE_CALM:
            return "scroll_plus", {"color_lows": lows, "color_mids": mids, "color_high": highs,
                                   "threshold": 1.0, "scroll_per_sec": 0.3, "decay_per_sec": 0.3,
                                   "blur": 1.0, "mirror": False, "flip": False, "brightness": 1.0,
                                   "background_color": ctx.hex_mid, "background_brightness": self.CALM_BASE}
        return "scroll_plus", {
            "color_lows": lows, "color_mids": mids, "color_high": highs,
            "scroll_per_sec": round(max(0.05, min(2.0, speed * tempo_mult * min(1.5, ctx.speed))), 2),
            "decay_per_sec": round(max(0.1, min(2.0, decay * tempo_mult)), 2),
            "threshold": self.mouse_threshold(stage),
            "blur": 0.6, "mirror": False, "flip": False, "brightness": 1.0,
            "background_color": ctx.hex_mid, "background_brightness": self.MOUSE_BASE,
        }

    def gate_for(self, role):
        return round(self.gate_level() * (self.MOUSE_GAIN if role == "mouse" else 1.0), 2)

    def desk_effect(self, ctx, vid, stage, tempo_mult, role=None):
        role = role or self.role(ctx, vid)
        bg_hex, bg_bright = self.background(ctx, vid, role)
        common = {
            "gradient": self.gradient(ctx),
            "brightness": 1.0,
            "background_color": bg_hex,
            "background_brightness": bg_bright,
            "flip": self.movement_variant in (1, 2),
            "fix_hues": True,
        }
        drop = stage == self.STAGE_DROP
        build = stage == self.STAGE_BUILD   # trippy build look; charge_settings() ramps it in place

        if stage == self.STAGE_CALM:
            return self.calm_effect(ctx, vid, role, common)
        if role == "mouse" and stage != self.STAGE_CALM:
            # The mouse does EXACTLY the keyboard's kick effect (same band, gradient, decay, so the
            # same kicks at the same moment), but not mirrored: the flash runs left -> right over
            # its 8 LEDs and fades out (opacity) the same way.
            effect_type, cfg = self.desk_effect(ctx, vid, stage, tempo_mult, role="keyboard")
            cfg.update({"mirror": False, "flip": False, "blur": 1.0,
                        "multiplier": min(1.0, round(cfg.get("multiplier", 0.8) * 1.15, 2))})
            return effect_type, cfg
        if stage == self.STAGE_PULSE:
            return self.pulse_effect(ctx, vid, role, common, tempo_mult)

        if role in ("logo", "mouse"):
            return self.kick_flash(ctx, role, common, tempo_mult, drop)

        if drop:
            return self.extreme_blinking(ctx, role, common, tempo_mult)

        if stage == self.STAGE_SYNTH:
            # Held synth notes: the keyboard plays the MELODY (mids) instead of the kick, flowing
            # R+G+B->white + your color, mirrored from the center.
            cfg = dict(common)
            cfg.update({
                "gradient": self.synth_gradient(ctx),
                "gradient_roll": self.rainbow_roll(ctx),
                "frequency_range": "Mids",
                "mirror": True,
                "multiplier": 0.85 if role == "keyboard" else 0.75,
                "blur": 1.8 if role == "keyboard" else 1.0,
                "decay": self.flash_decay(tempo_mult, ctx.speed, 0.6),
            })
            return "blade_power_plus", cfg

        cfg = dict(common)
        cfg["gradient_roll"] = self.rainbow_roll(ctx)
        if role == "keyboard" and build:
            cfg.update({
                "frequency_range": "Beat",
                "mirror": self.movement_variant != 3,
                "multiplier": 0.75,
                "blur": 2.3,
                "decay": self.flash_decay(tempo_mult, ctx.speed, 0.22),
            })
        elif role == "keyboard":
            # Groove (your color + white): flowing over the WHOLE keyboard. Kick + bass together,
            # mirrored so half a bar already reaches both edges, a long soft tail, and the gradient
            # keeps rolling, so even between the kicks the colors move across all keys.
            cfg.update({
                "frequency_range": "Lows (beat+bass)",
                "mirror": True,
                "multiplier": 0.85,
                "blur": 2.6,
                # slower roll than the trippy max: the dark <-> color fades are visible waves
                "gradient_roll": clamp_roll(3.0 * tempo_mult * min(1.0, ctx.speed)),
                "decay": self.flash_decay(tempo_mult, ctx.speed, 0.55),
            })
        else:  # tv: 3 LEDs left + 3 right, mirrored so both sides blink together
            cfg.update({
                "frequency_range": "Beat" if build else "Lows (beat+bass)",
                "mirror": True,
                "multiplier": 0.65,
                "blur": 1.0,
                "decay": self.flash_decay(tempo_mult, ctx.speed, 0.35),
            })
        return "blade_power_plus", cfg

    def driven_virtuals(self, ctx):
        return ctx.desk_virtuals + ([ctx.tv_virtual] if ctx.tv_virtual else [])

    # Out of the trippy EXTREME into a slower part: a long, soft landing instead of a cut.
    LANDING = {"calm": (3.5, "Dissolve", 0.5), "pulse": (2.8, "Dissolve", 0.6),
               "groove": (2.0, "Dissolve", 0.75), "synth": (2.8, "Dissolve", 0.6)}

    def apply(self, ctx, stage, tempo_mult, climax_level, new_stage=True, came_from=None):
        landing = self.LANDING.get(stage) if new_stage and came_from == self.STAGE_DROP else None
        if hasattr(ctx, "set_transition"):
            ctx.set_transition(*(landing[:2] if landing else self.TRANSITIONS.get(stage, (0.4, "Add"))))
        if new_stage and hasattr(ctx, "set_brightness"):
            level, seconds = self.FADE_IN.get(stage, (1.0, 0.0))
            if landing:
                seconds, level = landing[0], landing[2]
            # A smooth dip: brightness eases down to `level` and back up while the effects
            # crossfade (no sudden jump to the dim level).
            self.fade = (time.time(), level, seconds) if seconds > 0 else None
        for vid in self.driven_virtuals(ctx):
            effect_type, cfg = self.desk_effect(ctx, vid, stage, tempo_mult)
            ctx.push(vid, effect_type, cfg)
            if "flip" in cfg:
                self.flip_state[vid] = cfg["flip"]
        self.gate_pushed = self.gate_level()
        self.white_pushed = self.white

    # Minimum time a stage stays before the next switch (no flapping on borderline music).
    MIN_STAGE_SECONDS = {"calm": 4.0, "pulse": 3.0, "groove": 3.0, "synth": 3.0, "build": 2.0, "drop": 3.5}

    # --- the Govee strip's look, computed here too: the TV continues the strip ----------------
    # Same formulas as govee_ledfx.StageFx (between the kicks), evaluated at the zone just past
    # the strip's adapter end (zone -1: the colors flow toward the adapter, so they flow ON into
    # the TV) or past the far end (zone 5) with [govee] tv_side = far.
    def tv_zone(self, ctx):
        side = getattr(ctx, "tv_side", "adapter")
        return 5 if side == "far" else -1

    @staticmethod
    def offbeat_swell(t, grid):
        """Opacity back and forth between the kicks: a soft swell peaking on the half beat."""
        if not grid:
            return 0.0
        phase = ((t - grid[0]) / max(0.2, grid[1])) % 1.0
        return max(0.0, math.cos(2 * math.pi * (phase - 0.5))) ** 6

    def _room_zone(self, ctx, t, bass=0.0, k=0.0):
        stage = self.room_stage()
        swell = self.offbeat_swell(t, self.shared_grid(time.time()))
        colorful = getattr(self, "colorful", 0.0)
        dark, mid, light = (tuple(c) for c in ctx.palette[:3])
        z = self.tv_zone(ctx)
        speed = max(0.25, min(3.0, getattr(ctx, "speed", 1.0)))
        bpm = max(60.0, min(200.0, round(self.tempo_now * 128, 1)))
        beats_now = t / (60.0 / bpm)
        grid_now = self.shared_grid(time.time())
        b_ = (t - grid_now[0]) / max(0.2, grid_now[1]) if grid_now else beats_now
        frac_ = b_ - math.floor(b_)
        k_ = min(1.0, frac_ / 0.6)
        beat_steps = math.floor(b_) + k_ * k_ * (3 - 2 * k_)    # same beat-stepping as the Govee
        loud = getattr(self, "loud_now", 1.0)

        def lerp(a, b, k):
            k = max(0.0, min(1.0, k))
            return tuple(x + (y - x) * k for x, y in zip(a, b))

        def scale(c, f):
            f = max(0.0, min(1.0, f))
            return tuple(x * f for x in c)

        def roll(cycle, per_beat, spread):
            pos = (beat_steps * per_beat * speed + z * spread) % len(cycle)
            a, b = cycle[int(pos) % len(cycle)], cycle[(int(pos) + 1) % len(cycle)]
            k = pos % 1.0
            return lerp(a, b, k * k * (3 - 2 * k))

        def hue_turn(c, degrees):
            h, l_, s_ = colorsys.rgb_to_hls(*(x / 255 for x in c))
            return tuple(x * 255 for x in colorsys.hls_to_rgb((h + degrees / 360.0) % 1.0, l_, s_))

        warm, cool = hue_turn(mid, -28), hue_turn(mid, 28)      # e.g. yellow -> amber/orange, lime
        white = (255, 255, 255)
        if stage == "calm":
            mel = getattr(self, "mel", 0.0)
            mph = getattr(self, "mel_phase", 0.0) + getattr(self, "mel_speed", 0.25) * (t - getattr(self, "mel_phase_t", t))
            return calm_zone(dark, mid, light, warm, cool, z, t, loud, bass, mel, mph)
        if stage == "pulse":
            d = 0.5 + 0.5 * math.sin(t * 2 * math.pi / 6.0 - z * 0.9)
            base = scale(lerp(mid, warm if d < 0.5 else cool, abs(d - 0.5) * 1.2), 0.07 + 0.12 * d + 0.08 * bass)
            top = scale(lerp(mid, light, 0.3), 0.45 + 0.55 * min(1.0, loud * 1.2))
            return lerp(base, top, k * 0.5)                  # the bloom reaches the outer zones softer
        if stage in ("groove", "build"):
            peak = white if loud >= 0.85 else lerp(light, mid, 0.3)
            groove = roll([mid, warm, light, peak, cool, mid, scale(warm, 0.45)], 1.0, 0.4)
            rainbow = []
            for c in self.TV_RAINBOW:
                rainbow += [c, mid]
            c = lerp(groove, roll(rainbow, 2.0, 0.5), colorful)   # yellow -> colored, gradually
            return scale(c, 0.16 + 0.08 * bass + 0.22 * swell + 0.78 * k)
        if stage == "synth":
            lvl = 0.12 + 0.45 * max(0.0, math.sin(beats_now * math.pi * 0.5 - z * 0.8)) ** 2 + 0.2 * bass
            return scale(roll([mid, warm, light, cool, mid, scale(warm, 0.6)], 0.5, 0.4), lvl + 0.3 * k)
        cycle = []
        for c in self.TV_RAINBOW:
            cycle += [c, mid]
        w = min(1.0, self.white / 0.85)
        gold = roll([mid, warm, light, mid, cool], 1.0, 0.4)         # white scene: gold between white kicks
        c = lerp(lerp(roll(cycle, 2.0, 0.5), gold, w), white, w * k)
        return scale(c, 0.12 + 0.06 * bass + 0.25 * swell + 0.88 * k)

    def shared_grid(self, now):
        """[anchor, period] of the beat grid (seen in the last 3 s) for the off-beat swell."""
        grid = getattr(self, "last_grid", None)
        if grid is None or now - grid[2] > 3.0:
            return None
        return [round(grid[0], 4), round(grid[1], 4)]

    def update_colorful(self, now):
        """0 = your color (+ tints) ... 1 = the full trippy rainbow. Rises with the real loudness in
        groove (no hard switch from yellow to colored), 1 in the drop, eased (~1.5 s)."""
        mode = getattr(self, "room_mode", None)
        loud = getattr(self, "loud_now", 0.0)
        # only after the kicks have run a while (a few loud kicks aren't a colored part yet)
        if mode != "kicks":
            self._kicks_since = None
        elif getattr(self, "_kicks_since", None) is None:
            self._kicks_since = now
        ran = now - self._kicks_since if getattr(self, "_kicks_since", None) is not None else 0.0
        if mode == "flash":
            target = 1.0
        elif mode == "kicks" and ran >= 8.0:
            target = max(0.0, min(1.0, (loud - 0.82) / 0.15)) * 0.6
        else:
            target = 0.0
        dt = min(0.1, max(0.0, now - getattr(self, "_colorful_t", now)))
        self._colorful_t = now
        cur = getattr(self, "colorful", 0.0)
        tau = 1.5 if target >= 1.0 or target < cur else 4.0   # into color slowly, back + into the drop quick
        self.colorful = cur + (target - cur) * min(1.0, dt / tau)

    def room_zone(self, ctx, t, bass=0.0, k=0.0):
        return self._room_zone(ctx, t, bass, k)

    def room_kick_env(self, t, kicks):
        """The strip's kick envelope (govee_ledfx.StageFx: 1 on the kick, fading to 10% within
        `fade` beats), at moment t, from the shared kick moments."""
        past = [x for x in kicks if x <= t + 1e-3]
        if not past:
            return 0.0
        stage = self.room_stage()
        fade = 0.55 if stage == "drop" else (0.7 if stage in ("groove", "build") else 0.8)
        beat = 60.0 / max(60.0, min(200.0, round(self.tempo_now * 128, 1)))
        return 0.1 ** ((t - max(past)) / (fade * beat))

    def tv_frame(self, ctx, mode, now, beat_seconds=0.47):
        """The TV = the strip's next zone, ALWAYS: the same formula as govee_ledfx.StageFx (colors,
        gradient roll, opacity, kick bump + fade, white scene), computed for the moment the TV
        shows it (its delay ahead), at the same kick moments the strip gets. Build-up: base."""
        tv = getattr(ctx, "tv_styles", None)
        beats = getattr(ctx, "beats", None)
        if mode == "rise" or tv is None or beats is None or not hasattr(beats, "next_on_grid"):
            return Preset.tv_frame(self, ctx, mode, now, beat_seconds)
        st = self.__dict__.setdefault("_tvx", {"fired_for": 0.0, "kicks": [], "last_sent": 0.0,
                                                "sent": None, "strobe": [], "bass": 0.0, "kick_bass": 0.0})
        lat = tv.LATENCY
        dim = max(0.05, min(1.0, getattr(ctx, "opacity", 1.0))) * getattr(ctx, "tv_brightness", 1.0)

        def send(rgb, why):
            h, s_, v = colorsys.rgb_to_hsv(*(max(0.0, min(255.0, c)) / 255 for c in rgb))
            b = max(8.0, v * 255) * dim
            st["sent"], st["last_sent"] = tuple(rgb), now
            tv.set(h * 255, s_ * 255, b, delta=(0, 0, 0), speed=255)
            if TRACE_ON:
                with open(Path.home() / ".cache" / "angelo" / "trace_tv.log", "a") as fh:
                    fh.write("%.3f shows_at=%.3f %d,%d,%d %s %s\n" % (now, now + lat, *(round(c) for c in rgb), mode, why))

        # bass, as the strip measures it (for the glow between the kicks)
        lv = getattr(beats, "levels", {}) or {}
        sub = lv.get("sub_808", 0.0) if lv.get("active") else 0.0
        st["sub_peak"] = max(sub, st.get("sub_peak", 0.0) * 0.9995)
        bass_now = min(1.0, sub / max(0.35, st["sub_peak"] * 0.85))
        st["bass"] += (bass_now - st["bass"]) * 0.25
        st["kick_bass"] = max(bass_now, st["kick_bass"] * 0.985)
        bass = st["bass"] * 0.6

        # stage change: crossfade like the strip (1.5 s, out of the drop 2.5 s)
        stage = self.room_stage()
        if stage != st.get("stage"):
            if st.get("stage") is not None and st["sent"] is not None:
                st["xf"] = (now, st["sent"], 2.5 if st["stage"] == "drop" else 1.5)
            st["stage"] = stage

        def look(t, k):
            rgb = self.room_zone(ctx, t, bass, k)
            xf = st.get("xf")
            if xf is not None:
                p_ = (now - xf[0]) / xf[2]
                if p_ >= 1.0:
                    st["xf"] = None
                else:
                    e = p_ * p_ * (3 - 2 * p_)
                    rgb = tuple(a + (b_ - a) * e for a, b_ in zip(xf[1], rgb))
            return rgb

        # kicks: on the predicted beat grid (else the live detector), the same moments the strip uses
        fire, on_grid = False, False
        target = beats.next_on_grid(now, 1) if mode in ("pulse", "kicks", "flash") else None
        if target is not None:
            when, step = target
            if now >= when - lat and abs(when - st["fired_for"]) > step * 0.5:
                fire, st["fired_for"], fire_at, on_grid = True, when, when, True
        elif mode in ("pulse", "kicks", "flash") and beats.kick_candidate:
            fire, fire_at = True, now + lat
        if fire and st["kick_bass"] < 0.3 and mode != "flash":
            fire = False                                     # a 'kick' without bass: stay calm
        heavy_fn = getattr(self, "strobe_heavy", None)
        # strobe only at the real top (the white-out), only on the kicks: a white flash, then
        # straight back to the gradient
        strobe = mode == "flash" and self.white > 0.5 and heavy_fn is not None and heavy_fn(ctx) \
            and getattr(ctx, "tv_strobe", True)
        grid = beats.beat_grid(now) if hasattr(beats, "beat_grid") else None
        beat_len = grid[1] if grid else beat_seconds

        if fire:
            st["kicks"] = [x for x in st["kicks"] if x > now - 3.0] + [fire_at]
            if strobe:
                # the heaviest parts: white strobe on the kick (+ the off-beat), strip together
                self.share_kick(fire_at, 0.0, 0.0, 1.0, mode, strobe=True, grid=on_grid)
                send((255, 255, 255), "strobe")
            else:
                rgb = look(fire_at, 1.0)
                h, s_, _v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
                self.share_kick(fire_at, h, s_, 1.0, mode, grid=on_grid)
                send(rgb, "kick")
            return
        if st["strobe"] and now >= st["strobe"][0] - lat:
            at = st["strobe"].pop(0)
            if strobe:
                self.share_kick(at, 0.0, 0.0, 0.8, mode, strobe=True, grid=True)
                send((230, 230, 230), "offbeat")
                return
        if target is not None and target[0] - lat - now < 0.22:
            return                                           # keep the TV free for the next kick
        if st["strobe"] and st["strobe"][0] - lat - now < 0.22:
            return
        t = now + lat
        k = self.room_kick_env(t, st["kicks"])
        rgb = look(t, k)
        gap = 0.19 if k > 0.03 or st.get("xf") else 0.25
        if now - st["last_sent"] < gap:
            return
        last = st["sent"]
        if last is not None and max(abs(a - b_) for a, b_ in zip(rgb, last)) < max(3.0, 0.06 * max(last)):
            return                                           # no visible change
        send(rgb, "flow")

    def update_melody(self, ctx, now):
        """Melody (mids/highs) for the calm look: `mel` 0..1 = how much the melody plays right now
        (against its own recent average, so it works at ANY volume), and a phase that walks the
        melody glow around strip + TV, faster while notes play. Sent to the Govee with the state."""
        beats = getattr(ctx, "beats", None)
        lv = getattr(beats, "levels", {}) if beats is not None else {}
        mh = float(lv.get("mid_high", 0.0)) if lv.get("active", False) else 0.0
        dt = min(0.1, max(0.0, now - getattr(self, "_mel_t", now)))
        self._mel_t = now
        avg = getattr(self, "_mel_avg", mh)
        avg += (mh - avg) * min(1.0, dt / 4.0)                 # ~4 s average of the melody band
        self._mel_avg = avg
        env = getattr(self, "_mel_env", 0.0)
        env += (mh - env) * min(1.0, dt / (0.06 if mh > env else 0.5))   # quick note attack, soft tail
        self._mel_env = env
        target = max(0.0, min(1.0, (env - avg * 0.7) / max(1e-4, avg * 0.9))) if avg > 1e-4 else 0.0
        mel = getattr(self, "mel", 0.0)
        self.mel = mel + (target - mel) * min(1.0, dt / 0.25)
        self.mel_speed = 0.25 + 0.9 * self.mel                    # zones per second
        self.mel_phase = (getattr(self, "mel_phase", 0.0) + self.mel_speed * dt) % 70.0
        self.mel_phase_t = now

    def room_stage(self):
        """The Govee strip renders exactly what the TV shows (same mode, same moment)."""
        mode = getattr(self, "room_mode", None)
        return self.ROOM_STAGE.get(mode, self.stage) if mode else self.stage

    def real_loudness(self, ctx):
        """0 = silence ... 1 = as loud as this song gets (real loudness, so silence stays 0 even
        when the song-relative level drifts). The room lights' opacity follows it."""
        beats = getattr(ctx, "beats", None)
        rms = getattr(beats, "_rms_scene", 0.0) if beats is not None else 0.0
        peak = max(0.01, getattr(self, "music_peak", 0.0))
        return max(0.0, min(1.0, (rms - 0.002) / peak))

    def share_state(self, now):
        """~/.cache/angelo/fx_state.json for the Govee bridge (its own process): stage, white-out
        level and tempo, 5x per second. The bridge renders the same stage on the strip."""
        live = (self.room_stage(), round(self.white, 2), getattr(self, "fade_level", 1.0),
                round(getattr(self, "colorful", 0.0), 2))
        if live != getattr(self, "_live_sent", None) or now - getattr(self, "_live_at", 0.0) >= 0.1:
            self._live_sent, self._live_at = live, now
            self.share_event({"ev": "state", "t": now, "stage": self.room_stage(), "white": round(self.white, 3),
                              "bpm": round(self.tempo_now * 128, 1), "bri": round(live[2], 2),
                              "riser": round(getattr(self, "riser", 0.0), 2),
                              "loud": round(getattr(self, "loud_now", 1.0), 2),
                              "colorful": round(getattr(self, "colorful", 0.0), 3),
                              "mel": round(getattr(self, "mel", 0.0), 3),
                              "mph": round(getattr(self, "mel_phase", 0.0), 4),
                              "mps": round(getattr(self, "mel_speed", 0.25), 4),
                              "grid": self.shared_grid(now)})
        if now - getattr(self, "_state_written", 0.0) < 0.2:
            return
        self._state_written = now
        try:
            FX_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = FX_STATE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps({"t": now, "stage": self.room_stage(), "white": round(self.white, 3),
                                       "bpm": round(self.tempo_now * 128, 1)}), encoding="utf-8")
            tmp.replace(FX_STATE_FILE)
        except OSError:
            pass

    def sticky_tempo(self, bpm, now):
        """The tempo the FX run at. Small changes follow right away; a big jump (an octave slip or
        a wrong estimate for a moment) only counts once it held for 4 s, so the FX don't suddenly
        get twice as slow/fast in the middle of a drop."""
        cur = getattr(self, "_tempo_bpm", None)
        if cur is None or abs(bpm - cur) <= 0.08 * cur:
            self._tempo_bpm, self._tempo_jump = bpm, None
        elif self._tempo_jump is None or abs(bpm - self._tempo_jump[0]) > 0.08 * bpm:
            self._tempo_jump = (bpm, now)
        elif now - self._tempo_jump[1] >= 4.0:
            self._tempo_bpm, self._tempo_jump = bpm, None
        return self._tempo_bpm

    def may_switch(self, ctx, current, wanted, now):
        beats = getattr(ctx, "beats", None)
        if wanted == self.STAGE_DROP and beats is not None and (beats.scene == "max" or self.drop_hit):
            return True
        if self.drop_hit and wanted in (self.STAGE_GROOVE, self.STAGE_DROP):
            return True                               # the music explodes: go right away
        if wanted in (self.STAGE_CALM, self.STAGE_PULSE) and beats is not None and beats.scene == "quiet":
            return True                               # clearly dropped into a breakdown
        return now - self.stage_started >= self.MIN_STAGE_SECONDS.get(current, 2.5)

    def kick_flip_targets(self, ctx, stage):
        """Who flips side on every kick: G logo + top LEDs and the mouse always (not in calm),
        the keyboard too in EXTREME -> burst from the center, then slam in from the edges, ..."""
        if stage == self.STAGE_CALM:
            return []
        targets = [v for v in ctx.desk_virtuals if self.role(ctx, v) == "logo"]   # mouse: no flips (smoother)
        if stage == self.STAGE_DROP:
            targets += [v for v in self.driven_virtuals(ctx) if self.role(ctx, v) in ("keyboard", "tv")]
        return targets

    def animate(self, ctx, kick_onset, now):
        """Per-frame animation: brightness fade-in after a stage switch, and the kick flips."""
        if self.fade is not None and hasattr(ctx, "set_brightness"):
            start, level, seconds = self.fade
            progress = min(1.0, (now - start) / seconds)
            # 1 -> level -> 1, eased (sine): down fast enough to hide the cut, up slowly
            dip = math.sin(math.pi * min(1.0, progress * 1.6)) if progress < 0.3125 else \
                0.5 + 0.5 * math.cos(math.pi * (progress - 0.3125) / 0.6875)
            self.fade_level = 1.0 - (1.0 - level) * dip
            ctx.set_brightness(self.fade_level)
            if progress >= 1.0:
                self.fade, self.fade_level = None, 1.0
        # Absolute max: EXTREME melts into white (in place: gradient + background brightness).
        # Step per KICK, so the white builds up with the beat (and without kicks it doesn't move).
        step = 0.0
        if self.white_target > self.white and kick_onset:
            step = self.WHITE_STEP                  # into white: kick by kick
            self.white = min(self.white_target, self.white + step)
        elif self.white_target < self.white:
            # back to the colors: a smooth ease over ~3 s (fast at first, gently landing)
            step = -max(0.004, (self.white - self.white_target) * 0.03)   # 35 fps -> ~3.5 s
            self.white = max(self.white_target, self.white + step)
        white_phase = getattr(self, "white_phase", False)
        if self.white >= 0.75 and not white_phase:
            self.white_phase, self.white_reached = True, now
            ctx.logger.info("dynamic: ABSOLUTE MAX -> white-out")
        elif self.white < 0.75 and white_phase:
            self.white_phase = False
            self.white_cooldown_until = now + self.WHITE_COOLDOWN
            ctx.logger.info("dynamic: back from white (easing into the trippy colors)")
        if self.stage != self.STAGE_DROP and self.white > 0:
            self.white = 0.0                    # left the drop: next drop starts trippy again
        settle = self.white_target == 0.0 and self.white < 0.02 and self.white_pushed > 0.0
        if self.stage == self.STAGE_DROP and (abs(self.white - self.white_pushed) >= 0.05 or settle):
            if self.white < 0.02:
                self.white = 0.0
            for vid in self.driven_virtuals(ctx):
                role = self.role(ctx, vid)
                base = self.kick_white_gradient(ctx) if role == "logo" else self.extreme_gradient(ctx)
                patch = {"gradient": self.whiten(base, self.white, self.white_tint(ctx))}
                if role in ("keyboard", "tv", "mouse"):
                    patch["decay"] = self.extreme_decay(ctx)
                    patch["multiplier"] = self.extreme_multiplier()
                if role in ("keyboard", "tv"):
                    patch["background_brightness"] = round(self.WHITE_BACKGROUND * self.white, 2)
                ctx.push(vid, "blade_power_plus", patch)
            self.white_pushed = self.white
        target = 1.0 if self.drums or self.extreme else 0.0
        current = getattr(self, "gate_now", target)
        self.gate_now = min(target, current + 0.05) if target > current else max(target, current - 0.04)
        gate = self.gate_level()
        changed = self.gate_pushed is None or (gate != self.gate_pushed
                                               and (abs(gate - self.gate_pushed) >= 0.2 or gate == target))
        if changed and self.stage != self.STAGE_CALM:
            for vid in ctx.desk_virtuals:
                role = self.role(ctx, vid)
                if role == "logo":
                    ctx.push(vid, "blade_power_plus", {"multiplier": self.gate_for(role)})

            self.gate_pushed = gate
        if kick_onset and self.drums:
            # flip once this flash has faded, so the NEXT kick comes from the other side
            beats = getattr(ctx, "beats", None)
            kick_at = beats.kick_timestamps[-1] if beats is not None and beats.kick_timestamps else now
            self.flip_due = max(now, kick_at + self.FLIP_ON_KICK * 0.468 / max(0.5, self.tempo_now))
        if self.flip_due is not None and now >= self.flip_due:
            self.flip_due = None
            for vid in self.kick_flip_targets(ctx, self.stage):
                flip = not self.flip_state.get(vid, False)
                ctx.push(vid, "blade_power_plus", {"flip": flip})
                self.flip_state[vid] = flip

    # Loudest parts (EXTREME + loudest scene / white-out): the keyboard + mouse STROBE white along
    # with the TV: a white flash on the kick and one on the off-beat, each ~60 ms, black between.
    # Done by switching the background brightness (no rebuild) from a small timer thread, so the
    # flashes are on time and the frame loop never waits on LedFx.
    STROBE_ON = 0.06

    def strobe_heavy(self, ctx):
        beats = getattr(ctx, "beats", None)
        # strobe = the real top only: the white-out, or the loudest scene held >= 6 s in the drop
        # (before that the drop flashes + eases out; the strobe was coming in too soon)
        max_held = (beats is not None and beats.scene == "max"
                    and time.time() - self.drop_started >= self.STROBE_AFTER_DROP)
        return self.stage == self.STAGE_DROP and self.drums and (max_held or self.white > 0.5)

    STROBE_AFTER_DROP = 6.0
    RISER_STROBE_FROM = 0.4     # the build-up strobe starts halfway the build-up, not right away

    def desk_strobe(self, ctx, kick_onset, now):
        """White strobe on keyboard + mouse + Govee at the loudest parts. With a beat grid the
        strobes are SCHEDULED on the predicted kicks (and the exact half beat), like the TV: no
        detection delay, no drift; without one they follow the live kicks."""
        if not self.strobe_heavy(ctx):
            return
        beats = getattr(ctx, "beats", None)
        target = beats.next_on_grid(now, 1) if beats is not None and hasattr(beats, "next_on_grid") else None
        if target is not None:
            when, step = target
            if when - now <= 0.12 and abs(when - getattr(self, "strobe_sched_for", 0.0)) > step * 0.5:
                self.strobe_sched_for = when
                self.schedule_strobes(ctx, now, when, step)
            return
        if not kick_onset or now - getattr(self, "strobe_sched_for", 0.0) < 0.6:
            return
        targets = [vid for vid in ctx.desk_virtuals if self.role(ctx, vid) in ("keyboard", "mouse")]
        beat = 0.468 / max(0.5, self.tempo_now)
        t = time.monotonic()
        into = time.time() - self.drop_started
        level = 1.0 if into >= 3.0 else round(0.55 + 0.15 * into, 2)    # strobe grows into the drop
        offbeat = beat >= 0.36 and into >= 1.5
        moments = [t] + ([t + beat / 2] if offbeat else [])          # kick + off-beat
        for i, at in enumerate(moments):
            # the strip strobes white at the same moments as keyboard + mouse
            self.share_event({"ev": "strobe", "t": time.time() + (at - t), "level": level, "off_beat": i > 0})
            if targets:
                self.strobe_at(ctx, targets, at, level)
                self.strobe_at(ctx, targets, at + self.STROBE_ON, 0.0)

    def schedule_strobes(self, ctx, now, when, beat):
        targets = [vid for vid in ctx.desk_virtuals if self.role(ctx, vid) in ("keyboard", "mouse")]
        into = now - self.drop_started
        level = 1.0 if into >= 3.0 else round(0.55 + 0.15 * into, 2)
        moments = [when] + ([when + beat / 2] if beat >= 0.36 and into >= 1.5 else [])
        mono = time.monotonic() - now
        for i, at in enumerate(moments):
            self.share_event({"ev": "strobe", "t": at, "level": level, "off_beat": i > 0})
            if targets:
                lead = 0.02                              # LedFx -> OpenRGB takes ~20 ms
                self.strobe_at(ctx, targets, at + mono - lead, level)
                self.strobe_at(ctx, targets, at + mono - lead + self.STROBE_ON, 0.0)

    def strobe_at(self, ctx, targets, at, level):
        self.strobe_patch(ctx, targets, at, None, level)

    def strobe_patch(self, ctx, targets, at, patch, level=None):
        """Queue a small in-place change (no color keys = no rebuild) for the timer thread."""
        if not hasattr(self, "_strobe_events"):
            self._strobe_events, self._strobe_lock = [], threading.Condition()
            threading.Thread(target=self._strobe_loop, args=(ctx,), daemon=True).start()
        with self._strobe_lock:
            self._strobe_seq = getattr(self, "_strobe_seq", 0) + 1
            heapq.heappush(self._strobe_events, (at, self._strobe_seq, tuple(targets), level, patch))
            self._strobe_lock.notify()

    def _strobe_loop(self, ctx):
        while True:
            with self._strobe_lock:
                while not self._strobe_events or self._strobe_events[0][0] > time.monotonic():
                    wait = (self._strobe_events[0][0] - time.monotonic()) if self._strobe_events else None
                    self._strobe_lock.wait(wait)
                at, _, targets, level, patch = heapq.heappop(self._strobe_events)
            if patch is not None:
                for vid in targets:
                    ctx.push(vid, "blade_power_plus", patch)
                continue
            if level > 0 and (time.monotonic() - at > 0.05 or self.stage != self.STAGE_DROP):
                continue                        # late or the drop is over: skip the flash itself
            off = round(self.WHITE_BACKGROUND * self.white, 2) if self.stage == self.STAGE_DROP else None
            for vid in targets:
                if level > 0:
                    ctx.push(vid, "blade_power_plus", {"background_brightness": level})
                elif off is not None:
                    ctx.push(vid, "blade_power_plus", {"background_brightness": off})

    # --- build-up (riser) toward a drop ------------------------------------------------------
    # The energy climbs for seconds (snare roll, riser, filter opening) without being in the drop
    # yet. Keyboard + mouse, TV and Govee then strobe on an ACCELERATING grid (every beat -> every
    # half beat -> every quarter), deeper dark in between and whiter as it climbs: the opbouw that
    # hands over into the drop's strobe.
    RISER_MIN_SECONDS = 2.0
    RISER_FULL_SECONDS = 7.0

    def update_riser(self, ctx, now):
        beats = getattr(ctx, "beats", None)
        if beats is None:
            return
        e = beats.energy
        # REAL loudness (not relative to the song's loud part: that reference fades in silence,
        # which made silence/noise look like a slow build-up)
        rms = getattr(beats, "_rms_scene", 0.0)
        self.music_peak = max(rms, getattr(self, "music_peak", 0.0) * 0.99995)   # forgets in ~5 min
        playing = rms >= max(0.004, 0.2 * self.music_peak) and beats.levels.get("active", True) \
            if hasattr(beats, "levels") else rms >= 0.004
        if not self.energy_hist or now - self.energy_hist[-1][0] >= 0.1:
            self.energy_hist.append((now, rms))
            self.energy_hist = [x for x in self.energy_hist if now - x[0] <= 8.0]
        past = [v for t, v in self.energy_hist if now - t <= 6.0]
        ago = [v for t, v in self.energy_hist if 1.6 <= now - t <= 2.4]
        last_s = [v for t, v in self.energy_hist if 0.8 <= now - t <= 1.2]
        jump = bool(last_s) and rms >= 1.5 * max(1e-4, min(last_s))   # sudden jump = the drop itself
        avg_ago = sum(ago) / len(ago) if ago else rms
        rising = (playing and past and ago and not jump and e < 0.95 and e >= 0.35
                  and rms >= 1.35 * max(1e-4, min(past)) and rms >= 1.06 * avg_ago
                  and not (beats.scene == "max" and beats.kicks_regular))
        climbing = rising or (self.building and not self.calm)      # tempo build-up counts too
        if self.extreme or self.stage == self.STAGE_DROP:
            if self.riser_since is not None:
                self.end_riser(ctx, now)
            return
        if self.riser_since is None:
            if climbing:
                self.rise_start = getattr(self, "rise_start", None) or now
                if now - self.rise_start >= self.RISER_MIN_SECONDS:
                    self.riser_since, self.riser_peak, self.riser_e0 = now, e, max(0.0, e - 0.1)
                    self.riser_anchor, self.riser_sub = now, 0
                    self.riser_grow_at = now
                    ctx.logger.info("dynamic: build-up detected (energy %.2f) -> accelerating strobe", e)
            else:
                self.rise_start = None
            return
        self.riser_peak = max(self.riser_peak, e)
        if rms >= 1.03 * avg_ago:
            self.riser_grow_at = now               # still climbing
        stalled = now - getattr(self, "riser_grow_at", now) > 2.0   # loud but no longer rising, no drop
        falling = e < self.riser_peak - 0.15 or e < 0.3 or not playing or stalled
        if falling:
            self.riser_fall = getattr(self, "riser_fall", None) or now
        else:
            self.riser_fall = None
        if (falling and now - self.riser_fall >= 1.0) or now - self.riser_since > 14.0:
            self.end_riser(ctx, now)           # a short dip inside the build-up doesn't end it
            return
        self.riser_seen = now
        t_part = min(1.0, (now - self.riser_since) / self.RISER_FULL_SECONDS)
        e_part = min(1.0, max(0.0, (e - self.riser_e0) / 0.35))
        self.riser = round(max(self.riser * 0.98, 0.6 * t_part + 0.4 * e_part), 3)

    def end_riser(self, ctx, now):
        if self.riser_since is not None:
            self.riser_seen = now
            ctx.logger.info("dynamic: build-up over (level %.2f)%s", self.riser,
                            " -> DROP" if self.extreme else "")
        self.riser_since, self.riser, self.rise_start, self.riser_fall = None, 0.0, None, None
        targets = [v for v in ctx.desk_virtuals if self.role(ctx, v) in ("keyboard", "mouse")]
        if targets:
            t0 = time.monotonic()
            if self.extreme:
                self.strobe_patch(ctx, targets, t0, {"brightness": 1.0})     # into the drop: full now
            else:
                for i, b in enumerate((0.55, 0.7, 0.85, 1.0)):              # back to normal: eased
                    self.strobe_patch(ctx, targets, t0 + 0.12 * i, {"brightness": b})

    def riser_beat(self):
        """(anchor time, beat length): the kick grid of the music (last seen within 12 s) so the
        build-up strobe lands ON the beats and its subdivisions; else the tempo from riser start."""
        grid = getattr(self, "last_grid", None)
        if grid is not None and time.time() - grid[2] < 12.0:
            return grid[0], grid[1]
        return getattr(self, "riser_anchor", 0.0), 0.468 / max(0.5, self.tempo_now)

    def riser_toggle_len(self):
        """Length of one on- or off-half of the accelerating strobe (seconds)."""
        beat = self.riser_beat()[1]
        sub = 1 if self.riser < 0.6 else (2 if self.riser < 0.85 else 4)
        return beat / sub / 2, sub

    def riser_index(self, t):
        """Toggle index at time t on the riser grid (re-anchored when it speeds up)."""
        length, sub = self.riser_toggle_len()
        if sub != getattr(self, "riser_sub", 0):
            self.riser_epoch = getattr(self, "riser_epoch", 0) + 1
            self.riser_sub = sub
        # the grid's beats stay the anchor: a faster subdivision still starts ON a beat
        anchor = self.riser_beat()[0]
        return self.riser_epoch, int((t - anchor) // max(0.05, length))

    def desk_riser(self, ctx, now):
        if self.riser_since is None or self.riser < self.RISER_STROBE_FROM:
            return
        epoch, idx = self.riser_index(now)
        if (epoch, idx) == getattr(self, "desk_riser_idx", None):
            return
        self.desk_riser_idx = (epoch, idx)
        on = idx % 2 == 0
        sub = self.riser_sub
        roles = ("keyboard",) if sub >= 4 else ("keyboard", "mouse")     # keep LedFx's request rate sane
        targets = [v for v in ctx.desk_virtuals if self.role(ctx, v) in roles]
        depth = 0.15 + 0.75 * max(0.0, self.riser - self.RISER_STROBE_FROM) / (1 - self.RISER_STROBE_FROM)
        self.share_event({"ev": "rise", "t": time.time(), "on": on, "depth": round(depth, 2),
                          "riser": round(self.riser, 2)})
        self.strobe_patch(ctx, targets, time.monotonic(),
                          {"brightness": 1.0 if on else round(1.0 - depth, 2)})

    # ONE room mode for TV + Govee (the strip renders the same mode, sent with the live state), with
    # a hold so a flickering detection can't make them jump back and forth: going UP into the drop
    # or a build-up is instant; anything else must be wanted for 1 s, and a mode stays >= 2.5 s.
    ROOM_RANK = {"idle": 0, "synth": 1, "pulse": 1, "kicks": 2, "rise": 3, "flash": 4}
    ROOM_STAGE = {"idle": "calm", "synth": "synth", "pulse": "pulse", "kicks": "groove",
                  "rise": "build", "flash": "drop"}

    def room_mode_for(self, wanted, now):
        cur = getattr(self, "room_mode", None)
        if cur is None:
            self.room_mode, self.room_since, self.room_want = wanted, now, (wanted, now)
            return wanted
        if wanted == cur:
            self.room_want = (wanted, now)
            return cur
        if getattr(self, "room_want", (None, 0))[0] != wanted:
            self.room_want = (wanted, now)
        up_hit = wanted in ("flash", "rise") and self.ROOM_RANK[wanted] > self.ROOM_RANK.get(cur, 0)
        up_hit = up_hit or cur == "rise"      # a build-up that ended: its strobe stops right away
        held = now - self.room_since >= (5.0 if cur == "flash" else 4.0)   # no flickering between looks
        steady = now - self.room_want[1] >= 1.5
        if up_hit or (held and steady):
            self.room_mode, self.room_since = wanted, now
        return self.room_mode

    def tv_fade_tau_for(self, stage):
        """The TV fades its flashes with the KEYBOARD's animation values: the same part of a beat
        the keyboard's kick takes to fade (decay) in this stage."""
        frac = {self.STAGE_DROP: 0.42 - 0.1 * min(1.0, self.white / 0.85), self.STAGE_GROOVE: 0.55,
                self.STAGE_BUILD: 0.22, self.STAGE_PULSE: 0.4, self.STAGE_SYNTH: 0.6}.get(stage, 1.0)
        beat = 0.468 / max(0.5, self.tempo_now)
        return max(0.12, min(0.6, frac * beat / 2.3 * 2.0))   # x2: the TV's ~8 steps/s smear it shorter

    def retune_tempo(self, ctx, stage, tempo_mult):
        """Tempo-only change: update just the timing keys in place. No color keys,
        so LedFx keeps the running effect instead of rebuilding it (no flicker)."""
        timing_keys = ("decay", "gradient_roll", "scroll_per_sec", "decay_per_sec")
        for vid in self.driven_virtuals(ctx):
            effect_type, cfg = self.desk_effect(ctx, vid, stage, tempo_mult)
            ctx.push(vid, effect_type, {k: v for k, v in cfg.items() if k in timing_keys})

    # --- preset interface ----------------------------------------------
    def start(self, ctx):
        self.apply(ctx, self.STAGE_GROOVE, 1.0, 0.0)
        self.last_push = time.time()
        self.pushed_tempo = 1.0
        self.pushed_layout = (self.STAGE_GROOVE, self.movement_variant)
        ctx.logger.info("dynamic preset: color %s on %s (tv: %s)", ctx.color_name, ctx.desk_virtuals, ctx.tv_virtual)

    def on_frame(self, ctx, tempo_mult, climax_level, kick_onset, now):
        beats = getattr(ctx, "beats", None)
        if beats is not None and beats.bpm:
            # The measured BPM (last confident value); with a regular kick pattern the tempo of the
            # kicks themselves wins when they disagree (the BPM estimate can slip an octave or drift
            # in a drop, making the FX too slow or too fast).
            bpm = beats.bpm
            kick_bpm = beats.kick_bpm(now)
            if beats.bpm_confidence < 0.7 and kick_bpm and abs(kick_bpm - bpm) > 0.12 * kick_bpm:
                bpm = kick_bpm                  # unsure measurement: trust the steady kicks
            tempo_mult = self.sticky_tempo(bpm, now) / 128.0
        self.tempo_now = tempo_mult
        if beats is not None and hasattr(beats, "beat_grid"):
            grid = beats.beat_grid(now)
            if grid is not None:
                self.last_grid = (grid[0], grid[1], now)
        self.update_riser(ctx, now)
        stage = self.stage_for(ctx, climax_level, kick_onset, now)
        self.animate(ctx, kick_onset, now)
        quiet = getattr(ctx, "beats", None) is not None and ctx.beats.scene == "quiet"
        # The TV follows the stage the keyboard SHOWS (incl. its minimum hold), so both switch together.
        shown = self.stage
        tv_mode = {self.STAGE_DROP: "flash", self.STAGE_GROOVE: "kicks", self.STAGE_BUILD: "kicks",
                   self.STAGE_PULSE: "pulse", self.STAGE_SYNTH: "synth"}.get(shown, "idle")
        if self.extreme or getattr(self, "drop_hit", False):
            tv_mode = "flash"         # the drop is detected: the TV strobes right away (no stage hold)
        if quiet and tv_mode == "kicks":
            tv_mode = "pulse"
        if self.riser_since is not None and self.riser >= self.RISER_STROBE_FROM and tv_mode != "flash":
            tv_mode = "rise"          # build-up: the TV strobes along on the accelerating grid
        tv_mode = self.room_mode_for(tv_mode, now)
        self.update_colorful(now)
        self.tv_fade_tau = self.tv_fade_tau_for(shown)
        self.loud_now = self.real_loudness(ctx)
        self.update_melody(ctx, now)
        self.share_state(now)
        self.tv_frame(ctx, tv_mode, now, 0.468 / max(0.5, tempo_mult))
        self.desk_strobe(ctx, kick_onset, now)
        self.desk_riser(ctx, now)
        pushed_stage, pushed_variant = self.pushed_layout

        if kick_onset:
            self.kicks_since_movement_change += 1
            if self.kicks_since_movement_change >= self.KICKS_PER_MOVEMENT_CHANGE:
                self.kicks_since_movement_change = 0
                self.movement_variant = (self.movement_variant + 1) % 4

        since_push = now - self.last_push
        if stage != pushed_stage and not self.may_switch(ctx, pushed_stage, stage, now):
            stage = pushed_stage                      # too soon: let the current stage breathe
        if stage != pushed_stage or self.movement_variant != pushed_variant:
            # New section or new movement: full effect switch, landing on a kick when possible.
            # Leaving calm happens right on the kick that brings the beat back.
            if since_push >= self.MIN_SECONDS_BETWEEN_PUSHES and (kick_onset or since_push >= 2.0):
                if stage != pushed_stage:
                    self.movement_variant = (pushed_variant + 1) % 4   # new section = new movement
                    self.kicks_since_movement_change = 0
                if stage != pushed_stage:
                    self.stage_started = now
                    if stage == self.STAGE_DROP:
                        self.drop_started = now
                self.stage = stage
                self.apply(ctx, stage, tempo_mult, climax_level, new_stage=stage != pushed_stage,
                           came_from=pushed_stage)
                extra = {self.STAGE_CALM: " (melody, your color)",
                         self.STAGE_PULSE: " (kicks in your color)",
                         self.STAGE_DROP: " (EXTREME rainbow blinking)",
                         self.STAGE_BUILD: " (charging)",
                         self.STAGE_SYNTH: " (synth melody)"}.get(stage, "")
                if beats is not None:
                    extra += f" measured={beats.bpm:.0f}bpm conf={beats.bpm_confidence:.2f} used={self.tempo_now * 128:.0f} scene={beats.scene} energy={beats.energy:.2f} regular={beats.kicks_regular}"
                ctx.logger.info("dynamic: stage=%s bpm~%d movement=%d%s", stage, round(128 * tempo_mult),
                                self.movement_variant, extra)
                self.pushed_layout = (stage, self.movement_variant)
                self.pushed_tempo, self.last_push = tempo_mult, now
            return

        if stage == self.STAGE_BUILD and now - self.last_charge_update >= self.CHARGE_UPDATE_SECONDS:
            charge = self.charge_level(ctx, now)
            for vid in self.driven_virtuals(ctx):
                if self.role(ctx, vid) != "mouse":
                    ctx.push(vid, "blade_power_plus", self.charge_settings(ctx, vid, charge))
            self.last_charge_update = now
            return

        # Same section: follow real tempo changes only (hysteresis), on a kick. Calm has no tempo.
        if stage != self.STAGE_CALM and (abs(tempo_mult - self.pushed_tempo) >= self.TEMPO_CHANGE_TO_RETUNE
                and since_push >= self.MIN_SECONDS_BETWEEN_RETUNES and kick_onset):
            self.retune_tempo(ctx, stage, tempo_mult)
            ctx.logger.info("dynamic: retuned to bpm~%d (%s)", round(128 * tempo_mult), stage)
            self.pushed_tempo, self.last_push = tempo_mult, now


PRESETS = {preset.name: preset for preset in (DefaultPreset, DynamicPreset)}


def create_preset(name):
    return PRESETS[name]()
