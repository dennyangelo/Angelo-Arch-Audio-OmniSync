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

import time

from angelo_common import LedFxError, rgb_to_hex, set_virtual_effect

MAX_GRADIENT_ROLL = 10.0  # LedFx schema maximum


class PresetContext:
    """Everything a preset needs to know about the current angelo run."""

    def __init__(self, palette, color_name, background_enabled, background_hex, background_brightness,
                 background_targets, speed, desk_virtuals, tv_virtual, stock_effects, logger):
        self.background_enabled = background_enabled  # the --bg flag
        self.palette = palette                      # (dark, mid, light) RGB tuples
        self.color_name = color_name
        self.background_hex = background_hex        # settings.conf: [background] color or off_color
        self.background_brightness = background_brightness
        self.background_targets = background_targets  # virtual id substrings that get the bg glow
        self.speed = speed                          # [fx] speed / --speed, 1.0 = normal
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


# ---------------------------------------------------------------------------
# default: the original angelo look (moved here from govee_ledfx.py)
# ---------------------------------------------------------------------------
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


# ---------------------------------------------------------------------------
# dynamic: Trippy Visualizer blinking, locked to the tempo, in your color
# ---------------------------------------------------------------------------
class DynamicPreset(Preset):
    name = "dynamic"
    description = ("Slow FX when calm; fast RGB rainbow blinking (Trippy Visualizer) on the beat; "
                   "charging animation on build-ups; whole keyboard flashes on loud kick sequences/drops")

    govee_args = ["--rainbow-peaks"]   # Govee: white kick flashes become fast rainbow flashes

    MIN_SECONDS_BETWEEN_PUSHES = 0.9
    MIN_SECONDS_BETWEEN_RETUNES = 2.0
    TEMPO_CHANGE_TO_RETUNE = 0.12        # tempo_mult units (~15 BPM)
    KICKS_PER_MOVEMENT_CHANGE = 16      # ~4 bars of four-on-the-floor
    LEDFX_FPS = 60.0

    STAGE_CALM, STAGE_GROOVE, STAGE_BUILD, STAGE_DROP, STAGE_RAVE = "calm", "groove", "build", "drop", "rave"

    # Calm parts (no kicks): slow flowing effects in your color, a different one each time.
    CALM_EFFECTS = ["melt", "lava_lamp", "energy2"]
    SECONDS_WITHOUT_KICKS_FOR_CALM = 2.5
    CALM_ACTIVITY = 0.38          # below this (and no kicks) = calm
    KICKS_TO_LEAVE_CALM = 2       # kicks within 1.6 s that bring the blinking back

    # Kick sequence + loud bass ("slam"): the ENTIRE keyboard flashes on every kick.
    SLAM_ENTER_KICKS, SLAM_ENTER_ACTIVITY = 4, 0.50   # 4 kicks within 1.6 s and loud
    SLAM_EXIT_KICKS, SLAM_EXIT_ACTIVITY = 2, 0.42     # back to blinking below this...
    SLAM_HOLD_SECONDS = 2.5                           # ...for this long (no jumpy flip-flopping)

    # Fast music (techno / hardstyle, measured BPM) or a drop: EXTREME FAST full-power strobe.
    RAVE_ENTER_BPM, RAVE_EXIT_BPM = 138.0, 132.0
    HARDSTYLE_BPM = 150.0          # from here the strobe goes 1/16
    RAVE_HOLD_SECONDS = 3.0
    MIN_BPM_CONFIDENCE = 0.5

    # Build-up: charging animation, only when the measured BPM really climbs.
    BPM_CLIMB_FOR_BUILD = 6.0      # BPM gained within 8 s
    CHARGE_BEATS = 16              # beats to go from empty to fully charged
    CHARGE_UPDATE_SECONDS = 0.2

    def __init__(self):
        self.last_push = 0.0
        self.pushed_tempo = 1.0
        self.pushed_layout = None
        self.movement_variant = 0
        self.kicks_since_movement_change = 0
        self.stage = self.STAGE_GROOVE
        self.calm = False
        self.calm_effect_index = -1
        self.last_kick_time = 0.0
        self.slam = False
        self.slam_last_hot = 0.0
        self.rave = False
        self.rave_last_hot = 0.0
        self.building = False
        self.build_started = 0.0
        self.build_ended = 0.0
        self.last_charge_update = 0.0

    # --- helpers --------------------------------------------------------
    def stage_for(self, ctx, climax_level, kick_onset, now):
        if kick_onset:
            self.last_kick_time = now
        beats = getattr(ctx, "beats", None)
        if beats is not None:
            if self.calm:
                if beats.recent_kicks >= self.KICKS_TO_LEAVE_CALM:
                    self.calm = False          # it gets dynamic again -> blinking
            elif (now - self.last_kick_time) >= self.SECONDS_WITHOUT_KICKS_FOR_CALM \
                    and beats.activity < self.CALM_ACTIVITY and climax_level < 0.2:
                self.calm = True
                self.calm_effect_index = (self.calm_effect_index + 1) % len(self.CALM_EFFECTS)
            # Kick sequence with loud bass -> full-keyboard flashes (with hysteresis).
            if beats.recent_kicks >= self.SLAM_ENTER_KICKS and beats.activity >= self.SLAM_ENTER_ACTIVITY:
                self.slam, self.slam_last_hot = True, now
            elif self.slam:
                if beats.recent_kicks > self.SLAM_EXIT_KICKS and beats.activity >= self.SLAM_EXIT_ACTIVITY:
                    self.slam_last_hot = now           # sequence still going
                elif now - self.slam_last_hot >= self.SLAM_HOLD_SECONDS:
                    self.slam = False
            kicking = (now - self.last_kick_time) < 1.5
            sure = beats.bpm_confidence >= self.MIN_BPM_CONFIDENCE and beats.bpm > 0
            # Fast tempo with kicks (techno / hardstyle) -> extreme fast strobe, held a few seconds.
            if sure and kicking and beats.bpm >= self.RAVE_ENTER_BPM:
                self.rave, self.rave_last_hot = True, now
            elif self.rave:
                if sure and kicking and beats.bpm >= self.RAVE_EXIT_BPM:
                    self.rave_last_hot = now
                elif now - self.rave_last_hot >= self.RAVE_HOLD_SECONDS:
                    self.rave = False
            climbing = sure and kicking and beats.bpm_climb(now) >= self.BPM_CLIMB_FOR_BUILD
        else:
            climbing = False

        if self.rave or climax_level >= 0.55:
            self.building = False
            return self.STAGE_RAVE
        if self.building and self.charge_level(ctx, now) >= 1.0:
            self.building = False
            self.rave, self.rave_last_hot = True, now      # fully charged -> explode
            return self.STAGE_RAVE
        if climbing:
            if not self.building:
                self.building, self.build_started = True, now
            self.build_ended = now
            return self.STAGE_BUILD
        if self.building and (now - self.build_ended) < 2.0:
            return self.STAGE_BUILD          # don't drop out of a build-up on a short pause
        self.building = False
        if self.slam:
            return self.STAGE_DROP
        return self.STAGE_CALM if self.calm else self.STAGE_GROOVE

    def charge_level(self, ctx, now):
        """0 -> 1 over CHARGE_BEATS beats of build-up, faster the more the BPM climbs."""
        beats = getattr(ctx, "beats", None)
        bpm = beats.bpm if beats is not None and beats.bpm else 128.0
        by_time = (now - self.build_started) / (60.0 / bpm) / self.CHARGE_BEATS
        by_climb = beats.bpm_climb(now) / 15.0 if beats is not None else 0.0
        return round(max(0.0, min(1.0, max(by_time, by_climb))), 2)

    def charge_fill_gradient(self, ctx, vid, charge):
        """Keyboard fills up left -> right as the build-up charges: lit keys in your color with a
        white front edge, the rest dark. Fully lit + fast pulsing right before the drop."""
        n = ctx.virtual_pixels.get(vid, 0) if hasattr(ctx, "virtual_pixels") else 0
        if n == len(KEYBOARD_KEY_X) and self.role(ctx, vid) == "keyboard":
            width = max(KEYBOARD_KEY_X)
            positions = [x / width for x in KEYBOARD_KEY_X]
        else:
            n = max(1, n or 8)
            positions = [i / max(1, n - 1) for i in range(n)]
        dark = hex_to_rgb(ctx.hex_dark)
        unlit = "#%02x%02x%02x" % tuple(int(c * 0.25) for c in dark)
        front = charge * 1.04           # reaches past the last key at 100%
        colors = []
        for pos in positions:
            if pos > front:
                colors.append(unlit)
            elif front - pos < 0.07:
                colors.append("#ffffff")  # the charging front
            else:
                colors.append(ctx.hex_mid)
        return pixel_colors_to_gradient(colors)

    def charge_settings(self, ctx, vid, charge):
        """Updated in place several times per second (no color keys -> no effect rebuild)."""
        return {
            "gradient": self.charge_fill_gradient(ctx, vid, charge),
            "modulation_speed": round(0.15 + 0.85 * charge * charge, 2),   # pulse faster as it charges
        }

    STROBE_STEPS = ["1/4 (.o. )", "1/8 (◉◡◉ )", "1/16 (◉﹏◉ )", "1/32 (⊙▃⊙ )"]

    def extreme_strobe(self, ctx, common):
        """The extreme fast strobe: whole device, every flash at full brightness (beat_decay 0),
        locked to LedFx's beat clock. 1/16 notes for hardstyle tempo, 1/8 for techno."""
        beats = getattr(ctx, "beats", None)
        bpm = beats.bpm if beats is not None and beats.bpm else 140.0
        step = 2 if bpm >= self.HARDSTYLE_BPM else 1
        if ctx.speed >= 1.5:
            step += 1
        elif ctx.speed <= 0.6:
            step -= 1
        cfg = {k: v for k, v in common.items() if k != "fix_hues"}
        cfg.update({
            "brightness": 1.0,
            "background_color": "#000000",
            "background_brightness": 0.0,
            "strobe_frequency": self.STROBE_STEPS[max(0, min(len(self.STROBE_STEPS) - 1, step))],
            "strobe_decay": 3.0,          # short, crisp flashes
            "beat_decay": 0.0,            # FULL POWER: no fading over the beat
            "strobe_pattern": "****",
            "blur": 0.0,
            "mirror": False,
            "gradient_roll": self.rainbow_roll(ctx),
        })
        return "strobe", cfg

    def real_strobe_decay_rate(self, tempo_mult, speed, beat_fraction):
        """real_strobe keeps (1 - rate) of the flash per frame: fade to 10% in beat_fraction of a beat."""
        beat_seconds = 0.468 / max(0.5, tempo_mult)
        frames = max(2.0, beat_seconds * beat_fraction / max(0.25, speed) * self.LEDFX_FPS)
        return round(max(0.05, min(1.0, 1.0 - 0.1 ** (1.0 / frames))), 3)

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

    def gradient(self, ctx):
        """Your color in the quiet part, fast RGB rainbow where it used to go white.
        With gradient_roll at max the rainbow cycles every frame -> fast RGB blinking."""
        dark, mid = ctx.hex_dark, ctx.hex_mid
        rainbow = self.RAINBOW if self.movement_variant % 2 == 0 else self.RAINBOW[::-1]
        start, end = 45, 100
        step = (end - start) / (len(rainbow) - 1)
        peaks = ", ".join(f"{c} {round(start + i * step)}%" for i, c in enumerate(rainbow))
        return f"linear-gradient(90deg, {dark} 0%, {mid} 30%, {peaks})"

    def calm_gradient(self, ctx):
        dark, mid = ctx.hex_dark, ctx.hex_mid
        return f"linear-gradient(90deg, {dark} 0%, {mid} 40%, {mid} 70%, {dark} 100%)"

    def calm_effect(self, ctx, vid, role, common):
        """Slow, flowing, still audio-reactive: your color only, no rainbow blinking."""
        cfg = {k: v for k, v in common.items() if k != "fix_hues"}
        cfg.update({"gradient": self.calm_gradient(ctx), "gradient_roll": clamp_roll(0.8 * ctx.speed),
                    "mirror": role in ("keyboard", "tv"), "blur": 2.0 if role != "logo" else 0.0})
        if role == "logo":
            # Logo keeps breathing on the bass, just slower.
            cfg.update({"frequency_range": "Bass", "multiplier": 1.0, "fix_hues": True,
                        "decay": self.flash_decay(1.0, ctx.speed, 0.9), "mirror": False})
            return "blade_power_plus", cfg
        effect_type = self.CALM_EFFECTS[max(0, self.calm_effect_index)]
        if effect_type == "melt":
            cfg.update({"speed": round(min(1.0, 0.25 * ctx.speed), 3), "reactivity": 0.5})
        elif effect_type == "lava_lamp":
            cfg.update({"speed": round(min(15.0, 3.0 * ctx.speed), 2), "contrast": 0.6, "reactivity": 0.35})
        else:  # energy2
            cfg.update({"speed": round(min(1.0, 0.12 * ctx.speed), 3), "reactivity": 0.4})
        return effect_type, cfg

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

    def desk_effect(self, ctx, vid, stage, tempo_mult):
        role = self.role(ctx, vid)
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
        build = stage == self.STAGE_BUILD

        if stage == self.STAGE_CALM:
            return self.calm_effect(ctx, vid, role, common)

        if stage == self.STAGE_RAVE:
            return self.extreme_strobe(ctx, common)

        if role == "logo":
            # G logo + top LEDs: hit straight on the bass (no separate beat clock that can drift),
            # whole 5 LEDs flash in the cycling rainbow, very short so every kick stands apart.
            cfg = dict(common)
            cfg.update({
                "frequency_range": "Bass",
                "multiplier": 1.0,
                "mirror": False,
                "blur": 0.0,
                "decay": self.flash_decay(tempo_mult, ctx.speed, 0.15 if drop else 0.2),
                "gradient_roll": self.rainbow_roll(ctx),
            })
            return "blade_power_plus", cfg

        if drop:
            # Every loud kick fills the ENTIRE device with the next color (your color + rainbow),
            # straight from LedFx's volume-beat detection, then fades before the next kick.
            # FULL POWER STROBE: every hit (kick, snare, clap) flashes the WHOLE device white,
            # loud kicks flash it in the next rainbow color; black in between for max contrast.
            beat_seconds = 0.468 / max(0.5, tempo_mult)
            cfg = {k: v for k, v in common.items() if k != "fix_hues"}
            cfg.update({
                "brightness": 1.0,
                "background_color": "#000000",
                "background_brightness": 0.0,
                "bass_strobe_decay_rate": self.real_strobe_decay_rate(tempo_mult, ctx.speed, 0.45),
                "color_step": 0.125,
                "color_shift_delay": round(beat_seconds * 0.9, 3),
                "strobe_color": "#ffffff",
                "strobe_width": 1000,            # LedFx caps this at the pixel count = whole device
                "strobe_decay_rate": 0.3,        # ~6-8 frames: a real, visible strobe flash
                "blur": 0.0,
                "mirror": False,
                "gradient_roll": 0.0,
            })
            return "real_strobe", cfg

        if build:
            # Charging up: the keyboard (and mouse, logo, TV) fill left -> right over ~16 beats,
            # pulsing faster and faster, until the drop explodes into the full-power strobe.
            charge = self.charge_level(ctx, time.time())
            cfg = {
                "brightness": 1.0,
                "background_color": "#000000",
                "background_brightness": 0.0,
                "blur": 0.0,
                "flip": False,
                "mirror": False,
                "gradient_roll": 0.0,
                "speed": 1.0,
                "modulate": True,
                "modulation_effect": "breath",
            }
            cfg.update(self.charge_settings(ctx, vid, charge))
            return "gradient", cfg

        cfg = dict(common)
        cfg["gradient_roll"] = self.rainbow_roll(ctx)
        if role == "keyboard":
            cfg.update({
                "frequency_range": "Bass",
                "mirror": self.movement_variant != 3,
                "multiplier": 0.57,
                "blur": 2.3,
                "decay": self.flash_decay(tempo_mult, ctx.speed, 0.35),
            })
        elif role == "mouse":
            # 8 LEDs: little blur and a bar that is NOT always full, so the blinks stay visible.
            cfg.update({
                "frequency_range": "Lows (beat+bass)",
                "mirror": True,
                "multiplier": 0.6,
                "blur": 0.5,
                "decay": self.flash_decay(tempo_mult, ctx.speed, 0.3),
            })
        else:  # tv: 3 LEDs left + 3 right, mirrored so both sides blink together
            cfg.update({
                "frequency_range": "Lows (beat+bass)",
                "mirror": True,
                "multiplier": 0.65,
                "blur": 1.0,
                "decay": self.flash_decay(tempo_mult, ctx.speed, 0.35),
            })
        return "blade_power_plus", cfg

    def driven_virtuals(self, ctx):
        return ctx.desk_virtuals + ([ctx.tv_virtual] if ctx.tv_virtual else [])

    def apply(self, ctx, stage, tempo_mult, climax_level):
        for vid in self.driven_virtuals(ctx):
            effect_type, cfg = self.desk_effect(ctx, vid, stage, tempo_mult)
            ctx.push(vid, effect_type, cfg)

    def retune_tempo(self, ctx, stage, tempo_mult):
        """Tempo-only change: update just the timing keys in place. No color keys,
        so LedFx keeps the running effect instead of rebuilding it (no flicker)."""
        timing_keys = ("decay", "gradient_roll", "bass_strobe_decay_rate", "color_shift_delay")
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
        if beats is not None and beats.bpm and beats.bpm_confidence >= self.MIN_BPM_CONFIDENCE:
            tempo_mult = beats.bpm / 128.0     # measured BPM is far steadier than kick timing
        stage = self.stage_for(ctx, climax_level, kick_onset, now)
        pushed_stage, pushed_variant = self.pushed_layout

        if kick_onset:
            self.kicks_since_movement_change += 1
            if self.kicks_since_movement_change >= self.KICKS_PER_MOVEMENT_CHANGE:
                self.kicks_since_movement_change = 0
                self.movement_variant = (self.movement_variant + 1) % 4

        since_push = now - self.last_push
        if stage != pushed_stage or self.movement_variant != pushed_variant:
            # New section or new movement: full effect switch, landing on a kick when possible.
            # Leaving calm happens right on the kick that brings the beat back.
            if since_push >= self.MIN_SECONDS_BETWEEN_PUSHES and (kick_onset or since_push >= 2.0):
                if stage != pushed_stage:
                    self.movement_variant = (pushed_variant + 1) % 4   # new section = new movement
                    self.kicks_since_movement_change = 0
                self.stage = stage
                self.apply(ctx, stage, tempo_mult, climax_level)
                extra = {self.STAGE_CALM: f" fx={self.CALM_EFFECTS[self.calm_effect_index]}",
                         self.STAGE_DROP: " (full-keyboard kicks)",
                         self.STAGE_RAVE: " (EXTREME STROBE)"}.get(stage, "")
                ctx.logger.info("dynamic: stage=%s bpm~%d movement=%d%s", stage, round(128 * tempo_mult),
                                self.movement_variant, extra)
                self.pushed_layout = (stage, self.movement_variant)
                self.pushed_tempo, self.last_push = tempo_mult, now
            return

        if stage == self.STAGE_RAVE and abs(tempo_mult - self.pushed_tempo) >= 0.08 and since_push >= 2.0:
            self.apply(ctx, stage, tempo_mult, climax_level)   # 1/8 <-> 1/16 when the BPM crosses 150
            self.pushed_tempo, self.last_push = tempo_mult, now
            return

        if stage == self.STAGE_BUILD:
            # Charging animation: ramp multiplier / glow / speed in place a few times per second.
            if now - self.last_charge_update >= self.CHARGE_UPDATE_SECONDS:
                charge = self.charge_level(ctx, now)
                for vid in self.driven_virtuals(ctx):
                    ctx.push(vid, "gradient", self.charge_settings(ctx, vid, charge))
                self.last_charge_update = now
            return

        # Same section: follow real tempo changes only (hysteresis), on a kick.
        if (abs(tempo_mult - self.pushed_tempo) >= self.TEMPO_CHANGE_TO_RETUNE
                and since_push >= self.MIN_SECONDS_BETWEEN_RETUNES and kick_onset):
            self.retune_tempo(ctx, stage, tempo_mult)
            ctx.logger.info("dynamic: retuned to bpm~%d (%s)", round(128 * tempo_mult), stage)
            self.pushed_tempo, self.last_push = tempo_mult, now


PRESETS = {preset.name: preset for preset in (DefaultPreset, DynamicPreset)}


def create_preset(name):
    return PRESETS[name]()
