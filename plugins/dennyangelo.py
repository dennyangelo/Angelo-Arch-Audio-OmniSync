import json, os
import numpy as np
import voluptuous as vol
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect

DEFAULT_GRADIENT = "linear-gradient(90deg, #1a1200 0%, #eab308 55%, #ffffff 100%)"
DEFAULT_BG = "#261c00"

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
            default=1.5,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.2, max=4.0)),
        vol.Optional(
            "blur",
            description="Vloeiende overgang tussen LEDs",
            default=1.5,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=5.0)),
    })

    def on_activate(self, pixel_count):
        self.energy = 0.0

    def config_updated(self, config):
        # Als LedFx bij terug-switchen zijn eigen standaard rainbow/rood gradient meestuurt, vervang door opgeslagen preset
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
        level = min(1.0, (bass * self._config["bass_punch"] * 0.85) + (mids * 0.45))
        if level > self.energy:
            self.energy = 0.80 * level + 0.20 * self.energy
        else:
            self.energy = 0.84 * self.energy

    def render(self):
        p_count = self.pixel_count
        idx = np.linspace(0.0, 1.0, p_count)
        dist = np.abs(idx - 0.5) * 2.0
        spread = max(0.06, self.energy)
        intensity = np.clip(1.0 - (dist / spread), 0.0, 1.0) ** 1.3
        bg = self._config["background_brightness"]
        levels = np.clip(bg + intensity * (1.0 - bg), 0.0, 1.0)
        colors = self.get_gradient_color_vectorized1d(levels)
        self.pixels = colors * self._config["brightness"]
