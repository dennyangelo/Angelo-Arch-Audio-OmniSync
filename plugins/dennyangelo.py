import colorsys, json, math, os, time
import numpy as np
import voluptuous as vol
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect

DEFAULT_GRADIENT = "linear-gradient(90deg, #000000 0%, #5f4e00 24%, #ffdc00 74%, #ffffff 100%)"
DEFAULT_BG = "#1a1200"

def load_active_dennyangelo_colors():
    try:
        cfg_path = os.path.expanduser("~/.ledfx/config.json")
        if os.path.exists(cfg_path):
            with open(cfg_path, "r") as f:
                cfg = json.load(f)
            presets = cfg.get("user_presets", {}).get("dennyangelo", {})
            if presets:
                first_preset = next(iter(presets.values()))
                return first_preset.get("gradient", DEFAULT_GRADIENT), first_preset.get("background_color", DEFAULT_BG)
    except Exception:
        pass
    return DEFAULT_GRADIENT, DEFAULT_BG

class DennyangeloAudioEffect(AudioReactiveEffect, GradientEffect):
    NAME = "Dennyangelo"
    CATEGORY = "Atmospheric"
    HIDDEN_KEYS = ["gradient_roll"]

    CONFIG_SCHEMA = GradientEffect.CONFIG_SCHEMA.extend({
        vol.Optional(
            "gradient",
            description="Kleurenverloop voor audio-reactie",
            default=DEFAULT_GRADIENT,
        ): str,
        vol.Optional(
            "background_color",
            description="Achtergrondkleur",
            default=DEFAULT_BG,
        ): str,
        vol.Optional(
            "brightness",
            description="Maximale helderheid",
            default=1.0,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=1.0)),
        vol.Optional(
            "background_brightness",
            description="Basisgloed op rustige stukken",
            default=0.14,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=1.0)),
        vol.Optional(
            "bass_punch",
            description="Gevoeligheid voor echte sub-bass kicks",
            default=1.25,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.2, max=4.0)),
        vol.Optional(
            "blur",
            description="Vloeiende overgang tussen LEDs",
            default=1.2,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=5.0)),
    })

    def on_activate(self, pixel_count):
        self.energy = 0.0
        self.kick_env = 0.0
        self.climax = 0.0
        self.prev_sub = 0.0
        self.frame = 0

    def config_updated(self, config):
        saved_grad, saved_bg = load_active_dennyangelo_colors()
        grad = self._config.get("gradient", "")
        # Als LedFx zijn eigen standaard rainbow/rood-groen-blauw gradient laadt bij wisselen, zet jouw gekozen kleur terug
        if not grad or "rgb(255, 0, 0)" in grad or "rgb(0, 255, 0)" in grad:
            self._config["gradient"] = saved_grad
            self._config["background_color"] = saved_bg
        super().config_updated(self._config)

    def audio_data_updated(self, data):
        try:
            mel = self.melbank(filtered=True)
        except Exception:
            mel = data.melbank() if hasattr(data, "melbank") else None
        if mel is None or len(mel) == 0:
            return
        n = len(mel)
        # Alleen de echte laagste sub-bass/kick banden (niet vocals/mids!)
        sub_kick = float(np.mean(mel[: max(1, n // 7)]))
        highs = float(np.mean(mel[(3 * n) // 4 :]))
        punch = self._config["bass_punch"]

        # Smooth beweging op bass
        target_e = min(0.76, sub_kick * punch * 0.72)
        if target_e > self.energy:
            self.energy = 0.52 * target_e + 0.48 * self.energy
        else:
            self.energy = 0.89 * self.energy

        # Alleen echte harde kick-slagen triggeren kick_env (geen ruis of zang)
        kick_hit = max(0.0, sub_kick - self.prev_sub)
        self.prev_sub = 0.75 * self.prev_sub + 0.25 * sub_kick
        if kick_hit > 0.18 and sub_kick > 0.48:
            self.kick_env = min(1.0, kick_hit * punch * 2.2)
        else:
            self.kick_env *= 0.78

        # Climax bouwt alleen op bij aanhoudende zware drops
        drop_energy = min(1.0, (sub_kick * 0.75 + highs * 0.45) * punch)
        if drop_energy > 0.62:
            self.climax = min(1.0, self.climax + 0.05)
        else:
            self.climax = max(0.0, self.climax - 0.04)

    def render(self):
        self.frame += 1
        p_count = self.pixel_count
        idx = np.linspace(0.0, 1.0, p_count)
        dist = np.abs(idx - 0.5) * 2.0
        spread = max(0.10, self.energy)
        intensity = np.clip(1.0 - (dist / spread), 0.0, 1.0) ** 1.35
        bg = self._config["background_brightness"]
        # Rustige basis blijft netjes onder 0.76 (geen te snel wit!)
        levels = np.clip(bg + intensity * (0.76 - bg), 0.0, 0.76)

        # Witte flits + snelle strobe alleen bij zware climax-drops
        if self.climax > 0.58:
            strobe_on = ((time.monotonic() * 14.0) % 1.0) < 0.50
            if strobe_on:
                levels = np.clip(levels + (0.28 + 0.45 * self.kick_env), 0.0, 1.0)
            else:
                levels = levels * 0.48
        elif self.kick_env > 0.55:
            levels = np.clip(levels + (self.kick_env - 0.50) * 0.55, 0.0, 0.96)

        colors = self.get_gradient_color_vectorized1d(levels)

        # Jouw subtiele originele RGB/hue-beweging binnen het gekozen palet
        for i in range(p_count):
            r, g, b = colors[i] / 255.0
            if r + g + b > 0.08:
                h, s, v = colorsys.rgb_to_hsv(float(r), float(g), float(b))
                swing = (0.014 if (0.11 <= h <= 0.22) else 0.024) * (0.55 + 0.45 * self.climax)
                wave = math.sin(self.frame * 0.65 + (i // 3) * 1.1)
                nr, ng, nb = colorsys.hsv_to_rgb((h + wave * swing) % 1.0, s, v)
                colors[i] = [nr * 255.0, ng * 255.0, nb * 255.0]

        self.pixels = colors * self._config["brightness"]
