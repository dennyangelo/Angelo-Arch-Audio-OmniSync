import voluptuous as vol
import numpy as np
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect

class DennyangeloAudioEffect(AudioReactiveEffect, GradientEffect):
    NAME = "Dennyangelo"
    CATEGORY = "Atmospheric"
    HIDDEN_KEYS = ["gradient_roll"]

    CONFIG_SCHEMA = vol.Schema({
        vol.Optional(
            "brightness",
            description="Maximale helderheid van de sync",
            default=1.0,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=1.0)),
        vol.Optional(
            "background_brightness",
            description="Basisgloed op rustige stukken",
            default=0.14,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=1.0)),
        vol.Optional(
            "bass_punch",
            description="Gevoeligheid voor 808 sub-bass en kicks",
            default=1.35,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.2, max=3.0)),
        vol.Optional(
            "blur",
            description="Vloeiende overgang tussen LEDs",
            default=1.5,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=5.0)),
    })

    def on_activate(self, pixel_count):
        self.energy = 0.0

    def config_updated(self, config):
        pass

    def audio_data_updated(self, data):
        mel = data.melbank()
        if mel is None or len(mel) == 0:
            return
        n = len(mel)
        bass = float(np.mean(mel[: max(1, n // 5)]))
        mids = float(np.mean(mel[n // 5 : max(2, (3 * n) // 5)]))
        level = min(1.0, (bass * self._config["bass_punch"] * 0.75) + (mids * 0.35))
        if level > self.energy:
            self.energy = 0.75 * level + 0.25 * self.energy
        else:
            self.energy = 0.86 * self.energy

    def render(self):
        p_count = self.pixel_count
        idx = np.linspace(0.0, 1.0, p_count)
        dist = np.abs(idx - 0.5) * 2.0
        spread = max(0.08, self.energy)
        intensity = np.clip(1.0 - (dist / spread), 0.0, 1.0) ** 1.4
        bg = self._config["background_brightness"]
        levels = np.clip(bg + intensity * (1.0 - bg), 0.0, 1.0)
        colors = self.get_gradient_color_vectorized1d(levels)
        self.pixels = colors * self._config["brightness"]
