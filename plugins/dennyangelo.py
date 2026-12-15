import colorsys, json, math, os, time
import numpy as np
import voluptuous as vol
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect

DEFAULT_GRADIENT = "linear-gradient(90deg, #000000 0%, #5f4e00 24%, #ffdc00 74%, #ffffff 100%)"
DEFAULT_BG = "#1a1200"

def load_saved_dennyangelo_defaults():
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
            description="Gevoeligheid voor bass en kicks",
            default=1.55,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.2, max=4.0)),
        vol.Optional(
            "chromatic_flicker",
            description="Snelle chromatische kleur-swing & strobe op kicks",
            default=0.85,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=1.0)),
        vol.Optional(
            "blur",
            description="Vloeiende overgang tussen LEDs",
            default=0.6,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=5.0)),
    })

    def on_activate(self, pixel_count):
        self.energy = 0.0
        self.kick_env = 0.0
        self.climax = 0.0
        self.prev_bass = 0.0
        self.frame = 0

    def config_updated(self, config):
        saved_grad, saved_bg = load_saved_dennyangelo_defaults()
        grad = self._config.get("gradient", "")
        if not grad or "rgb(255, 0, 0)" in grad or "#ff0000" in grad.lower():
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
        bass = float(np.max(mel[: max(1, n // 4)]))
        mids = float(np.mean(mel[n // 4 : max(2, (2 * n) // 3)]))
        highs = float(np.mean(mel[(2 * n) // 3 :]))
        punch = self._config["bass_punch"]

        transient = max(0.0, bass - self.prev_bass)
        self.prev_bass = 0.60 * self.prev_bass + 0.40 * bass
        if transient > 0.12 or bass > 0.62:
            self.kick_env = min(1.0, max(self.kick_env, transient * punch * 2.4))
        else:
            self.kick_env *= 0.72

        self.climax = 0.90 * self.climax + 0.10 * min(1.0, (bass * 0.65 + highs * 0.65) * punch)
        level = min(1.0, (bass * punch * 0.85) + (mids * 0.45))
        if level > self.energy:
            self.energy = 0.85 * level + 0.15 * self.energy
        else:
            self.energy = 0.80 * self.energy

    def render(self):
        self.frame += 1
        p_count = self.pixel_count
        idx = np.linspace(0.0, 1.0, p_count)
        dist = np.abs(idx - 0.5) * 2.0
        spread = max(0.08, self.energy)
        intensity = np.clip(1.0 - (dist / spread), 0.0, 1.0) ** 1.15
        bg = self._config["background_brightness"]
        levels = np.clip(bg + intensity * (1.0 - bg), 0.0, 1.0)

        flicker = self._config["chromatic_flicker"]
        strobe_on = ((time.monotonic() * (13.0 + self.climax * 10.0)) % 1.0) < 0.52
        if flicker > 0.05 and (self.kick_env > 0.22 or self.climax > 0.30):
            if not strobe_on:
                levels = levels * (1.0 - 0.58 * flicker)
            else:
                # Duw hoge pieken door naar het witte uiteinde van de gradient
                levels = np.clip(levels + (self.kick_env * 0.55 * flicker), 0.0, 1.0)

        colors = self.get_gradient_color_vectorized1d(levels)

        # Snelle chromatische hue-shift per LED-zone (net zoals op de Govee-strip)
        if flicker > 0.05:
            for i in range(p_count):
                r, g, b = colors[i] / 255.0
                if r + g + b > 0.08:
                    h, s, v = colorsys.rgb_to_hsv(float(r), float(g), float(b))
                    swing = (0.022 if (0.11 <= h <= 0.22) else 0.036) * flicker * (0.55 + 0.65 * self.climax)
                    wave = math.sin(self.frame * 1.45 + (i // 2) * 1.5)
                    nr, ng, nb = colorsys.hsv_to_rgb((h + wave * swing) % 1.0, s, v)
                    colors[i] = [nr * 255.0, ng * 255.0, nb * 255.0]

        self.pixels = colors * self._config["brightness"]
