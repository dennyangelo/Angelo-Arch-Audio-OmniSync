import json, os, time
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
            description="Gevoeligheid voor bass, kicks en knipper-FX",
            default=1.65,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.2, max=4.0)),
        vol.Optional(
            "strobe_intensity",
            description="Snelle knipper-FX op drops en kicks",
            default=0.85,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=1.0)),
        vol.Optional(
            "blur",
            description="Vloeiende overgang tussen LEDs",
            default=1.2,
        ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=5.0)),
    })

    def on_activate(self, pixel_count):
        self.energy = 0.0
        self.kick_flash = 0.0
        self.prev_bass = 0.0
        self.climax = 0.0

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
        level = min(1.0, (bass * punch * 0.85) + (mids * 0.45))

        # Detecteer snelle kick-transients voor directe knipper-FX
        transient = max(0.0, bass - self.prev_bass)
        self.prev_bass = 0.65 * self.prev_bass + 0.35 * bass
        if transient > 0.14 or bass > 0.68:
            self.kick_flash = min(1.0, max(self.kick_flash, transient * punch * 2.2))
        else:
            self.kick_flash *= 0.68

        self.climax = 0.92 * self.climax + 0.08 * min(1.0, (bass * 0.7 + highs * 0.6) * punch)
        if level > self.energy:
            self.energy = 0.85 * level + 0.15 * self.energy
        else:
            self.energy = 0.80 * self.energy

    def render(self):
        p_count = self.pixel_count
        idx = np.linspace(0.0, 1.0, p_count)
        dist = np.abs(idx - 0.5) * 2.0
        spread = max(0.08, self.energy)
        intensity = np.clip(1.0 - (dist / spread), 0.0, 1.0) ** 1.25
        bg = self._config["background_brightness"]
        levels = np.clip(bg + intensity * (1.0 - bg), 0.0, 1.0)

        # Snelle knipper-FX & witte kick-pieken bij hoge energy/climax
        strobe_amt = self._config["strobe_intensity"]
        if strobe_amt > 0.05 and (self.kick_flash > 0.25 or self.climax > 0.45):
            phase = (time.monotonic() * (14.0 + self.climax * 12.0)) % 1.0
            if phase < 0.45:
                # Felle witte/lichte kick-flits door de zones heen
                zone_mask = ((np.arange(p_count) + int(time.monotonic() * 20)) % 3) == 0
                boost = self.kick_flash * strobe_amt
                levels = np.where(zone_mask, np.clip(levels + boost * 0.85, 0.0, 1.0), levels)
            else:
                # Snelle donkere dip tussen flitsen voor echt strobe-gevoel
                dip = 1.0 - (0.65 * strobe_amt * max(self.kick_flash, self.climax))
                levels = levels * max(0.18, dip)

        colors = self.get_gradient_color_vectorized1d(levels)
        self.pixels = colors * self._config["brightness"]
