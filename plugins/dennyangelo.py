import json, os, time
import numpy as np
import voluptuous as vol
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect

DEFAULT_GRADIENT = "linear-gradient(90deg, #000000 0%, #5f4e00 24%, #eab308 72%, #ffffff 100%)"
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
            default=0.16,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=1.0)),
        vol.Optional(
            "bass_punch",
            description="Gevoeligheid voor bass en kicks",
            default=1.5,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.2, max=4.0)),
        vol.Optional(
            "climax_strobe",
            description="Witte knipper-FX op heftige drops en climax",
            default=1.0,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=1.0)),
        vol.Optional(
            "blur",
            description="Vloeiende overgang tussen LEDs",
            default=1.4,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=5.0)),
    })

    def on_activate(self, pixel_count):
        self.energy = 0.0
        self.climax = 0.0
        self.prev_bass = 0.0
        self.kick_white = 0.0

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

        # Vloeiende gele basis op normale stukken
        level = min(0.80, (bass * punch * 0.65) + (mids * 0.35))
        if level > self.energy:
            self.energy = 0.62 * level + 0.38 * self.energy
        else:
            self.energy = 0.88 * self.energy

        # Snelle climax-opbouw bij energieke drops/eindstukken
        raw_intense = min(1.0, (bass * 0.65 + highs * 0.55 + mids * 0.25) * punch)
        if raw_intense > 0.48:
            self.climax = min(1.0, self.climax + 0.14 * (raw_intense - 0.42))
        else:
            self.climax = max(0.0, self.climax - 0.035)

        # Witte kick-flits bij stevige bass-transients of hoge climax
        transient = max(0.0, bass - self.prev_bass)
        self.prev_bass = 0.65 * self.prev_bass + 0.35 * bass
        if transient > 0.13 or (self.climax > 0.45 and bass > 0.52):
            self.kick_white = min(1.0, max(self.kick_white, (transient * 2.5 + self.climax * 0.6) * punch))
        else:
            self.kick_white *= 0.76

    def render(self):
        p_count = self.pixel_count
        idx = np.linspace(0.0, 1.0, p_count)
        dist = np.abs(idx - 0.5) * 2.0
        spread = max(0.12, self.energy)
        intensity = np.clip(1.0 - (dist / spread), 0.0, 1.0) ** 1.35
        bg = self._config["background_brightness"]
        # Tot 0.78 blijft het puur geel; daarboven (0.78 -> 1.0) gaat het naar helder wit
        levels = np.clip(bg + intensity * (0.78 - bg), 0.0, 0.78)

        strobe_amt = self._config["climax_strobe"]
        if strobe_amt > 0.05:
            # Witte kick-piek in het midden op stevige kicks
            if self.kick_white > 0.25:
                center_mask = np.clip(1.0 - (dist / 0.65), 0.0, 1.0)
                levels = np.clip(levels + center_mask * self.kick_white * 0.45 * strobe_amt, 0.0, 1.0)
            # Volle witte knipper-FX bij heftige climax (climax > 0.45)
            if self.climax > 0.45:
                climax_strength = min(1.0, (self.climax - 0.45) / 0.45)
                strobe_on = ((time.monotonic() * (14.0 + climax_strength * 8.0)) % 1.0) < 0.50
                if strobe_on:
                    levels = np.clip(levels + (0.28 + 0.45 * climax_strength) * strobe_amt, 0.0, 1.0)
                else:
                    levels = levels * (1.0 - 0.58 * climax_strength * strobe_amt)

        colors = self.get_gradient_color_vectorized1d(levels)
        self.pixels = colors * self._config["brightness"]
