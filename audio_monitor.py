"""Audio analysis shared by the light bridges.

AudioLevelMonitor reads LedFx_Bus.monitor through parec and keeps rough
sub / kick / high band levels up to date (same filters the Govee bridge has
always used).

BeatTracker turns those levels into a tempo multiplier and a 'climax level'
(0..1, how intense the drop is). The math is a 1:1 port of the audio branch of
the Govee bridge loop, so the desk devices react the same as before.
"""

import math
import struct
import subprocess
import threading
from collections import deque

CHUNK_SAMPLES = 256
SAMPLE_RATE = 16000
ENVELOPE_RATE = SAMPLE_RATE / CHUNK_SAMPLES     # 62.5 onset-envelope values per second


FFT_SIZE = 512                       # 32 ms at 16 kHz, 31.25 Hz per bin
SYNTH_BINS = range(6, 113)            # ~190 Hz - 3.5 kHz
_HANN = [0.5 - 0.5 * math.cos(2 * math.pi * i / (FFT_SIZE - 1)) for i in range(FFT_SIZE)]
_BITREV = [int(f"{i:09b}"[::-1], 2) for i in range(FFT_SIZE)]
_TWIDDLES = {size: [complex(math.cos(-2 * math.pi * k / size), math.sin(-2 * math.pi * k / size))
                    for k in range(size // 2)] for size in (2 ** p for p in range(1, 10))}


def fft_magnitudes(samples):
    """|FFT| of FFT_SIZE samples (Hann window), bins 0..FFT_SIZE/2. Pure Python radix-2."""
    a = [complex(samples[_BITREV[i]] * _HANN[_BITREV[i]], 0.0) for i in range(FFT_SIZE)]
    size = 2
    while size <= FFT_SIZE:
        half = size // 2
        tw = _TWIDDLES[size]
        for start in range(0, FFT_SIZE, size):
            for k in range(half):
                u = a[start + k]
                v = a[start + k + half] * tw[k]
                a[start + k] = u + v
                a[start + k + half] = u - v
        size *= 2
    return [abs(c) for c in a[: FFT_SIZE // 2 + 1]]


class AudioLevelMonitor:
    def __init__(self, logger=None, source="LedFx_Bus.monitor"):
        self.logger = logger
        self.source = source
        self.levels = {"rms": 0.0, "sub_808": 0.0, "kick_punch": 0.0, "mid_high": 0.0, "active": False,
                       "synth_band": 0.0,   # ~170 Hz - 3.5 kHz: where synth leads / pads / chords live
                       # FFT of the synth band, ~15x per second:
                       "tonality": 0.0,     # 0 = noise (drums, hats) ... 1 = clear notes (synths, vocals)
                       "flux": 1.0,         # how much the notes change frame to frame (vocals/drums move, synths hold)
                       "fft_seq": 0,
                       # bass onset strength per 16 ms chunk, last 8 s (for BPM detection)
                       "onset_env": deque(maxlen=int(ENVELOPE_RATE * 8))}
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._read_audio_forever, daemon=True)
        self._thread.start()
        return self

    def _read_audio_forever(self):
        try:
            cmd = [
                "parec", f"--device={self.source}",
                "--format=s16le", "--rate=16000", "--channels=1",
                "--latency-msec=12", "--property=node.dont-reconnect=true",
            ]
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            chunk_bytes = 512
            lp_sub = 0.0
            lp_kick = 0.0
            alpha_sub = 0.028
            alpha_kick = 0.068
            alpha_air = 0.75      # ~3.5 kHz low-pass: keeps hats / cymbal air out of the synth band
            lp_air = 0.0
            prev_bass = 0.0
            onset_env = self.levels["onset_env"]
            history = deque(maxlen=FFT_SIZE)
            chunk_no = 0
            prev_mags = None

            while True:
                raw = proc.stdout.read(chunk_bytes)
                if not raw or len(raw) < chunk_bytes:
                    err = proc.stderr.read().decode("utf-8", "replace").strip() if proc.poll() is not None else ""
                    if self.logger:
                        self.logger.error("parec audio stream from %s stopped. %s", self.source, err)
                    break
                samples = struct.unpack("<256h", raw)
                history.extend(s / 32768.0 for s in samples)
                chunk_no += 1
                if chunk_no % 4 == 0 and len(history) == FFT_SIZE:
                    prev_mags = self._analyse_spectrum(list(history), prev_mags)
                sum_sq = 0.0
                sub_sq = 0.0
                punch_sq = 0.0
                high_sq = 0.0
                synth_sq = 0.0
                for s in samples:
                    x = s / 32768.0
                    sum_sq += x * x
                    lp_sub += alpha_sub * (x - lp_sub)
                    lp_kick += alpha_kick * (x - lp_kick)
                    sub_sq += lp_sub * lp_sub
                    band_punch = lp_kick - lp_sub
                    punch_sq += band_punch * band_punch
                    band_high = x - lp_kick
                    high_sq += band_high * band_high
                    lp_air += alpha_air * (x - lp_air)
                    band_synth = lp_air - lp_kick
                    synth_sq += band_synth * band_synth

                rms = math.sqrt(sum_sq / 256.0)
                bass = math.log1p(200.0 * (sub_sq + punch_sq) / 256.0)
                onset_env.append(max(0.0, bass - prev_bass))   # only rising bass energy = kicks
                prev_bass = bass
                if rms > 0.0015:
                    self.levels["rms"] = rms
                    self.levels["sub_808"] = math.sqrt(sub_sq / 256.0) * 3.1
                    self.levels["kick_punch"] = math.sqrt(punch_sq / 256.0) * 3.4
                    self.levels["mid_high"] = math.sqrt(high_sq / 256.0)
                    self.levels["synth_band"] = math.sqrt(synth_sq / 256.0)
                    self.levels["active"] = True
        except Exception as exc:  # noqa: BLE001 - log every failure, never crash the bridge
            if self.logger:
                self.logger.exception("Audio monitor crashed: %s", exc)
        self.levels["active"] = False


    def _analyse_spectrum(self, samples, prev_mags):
        mags = fft_magnitudes(samples)
        band = [mags[i] + 1e-7 for i in SYNTH_BINS]
        mean = sum(band) / len(band)
        if mean < 1e-4:
            return band
        geo = math.exp(sum(math.log(m) for m in band) / len(band))
        self.levels["tonality"] = max(0.0, min(1.0, 1.0 - geo / mean))
        if prev_mags is not None:
            self.levels["flux"] = sum(abs(m - p) for m, p in zip(band, prev_mags)) / (sum(band) + 1e-6)
        self.levels["fft_seq"] += 1
        return band


class BeatTracker:
    """Kick onsets -> tempo_mult (0.75..1.6, 1.0 ~ 128 BPM) and climax_level (0..1)."""

    SYNTH_TONAL_MIN = 0.55    # calibrated live: drums ~0.6 tonal / ~0.9 flux, held synth ~0.87 / ~0.38
    SYNTH_FLUX_MAX = 0.55

    def __init__(self, levels):
        self.levels = levels
        self.kick_timestamps = deque(maxlen=16)
        self.ema_punch = 0.05
        self.ema_rms = 0.06
        self.prev_punch = 0.0
        self.smoothed_tempo = 1.0
        self.tempo_mult = 1.0
        self.climax_level = 0.0
        self.kick_onset = False
        self.recent_kicks = 0       # kicks in the last 1.6 s
        self.activity = 0.0         # 0 = quiet/ambient ... 1 = busy; slow-moving (~1-2 s)
        self.rms_short = 0.0        # loudness, ~0.5 s average
        self.rms_long = 0.0         # loudness, ~6 s average
        self.rising_since = None    # time the loudness started climbing (build-up / riser)
        self.bpm = 0.0              # measured tempo (autocorrelation), 0 = unknown yet
        self.bpm_confidence = 0.0   # 0..1, how clearly there is a steady beat
        self.bpm_history = deque(maxlen=40)   # (time, bpm) of confident estimates, ~20 s
        self._raw_bpms = deque(maxlen=5)
        self._next_bpm_time = 0.0
        self._last_confident = 0.0
        # Synth detection: sustained, steady energy in the synth band (leads, supersaws, pads).
        self.synth_level = 0.0      # 0..1
        self.synth = False          # with hysteresis
        self._syn_slow = 0.0
        self._syn_long = 0.0
        self._tonal = 0.0
        self._flux = 1.0
        self._fft_seq_seen = -1
        self._synth_since = None
        self._synth_quiet_since = None

    def estimate_bpm(self, now):
        """Tempo from the autocorrelation of the bass onset envelope over the last 6 s.
        Much steadier than kick-to-kick timing; made for 4-on-the-floor (techno, hardstyle, house)."""
        env = list(self.levels["onset_env"])[-int(ENVELOPE_RATE * 6):]
        if len(env) < ENVELOPE_RATE * 4:
            return
        mean = sum(env) / len(env)
        env = [v - mean for v in env]
        energy = sum(v * v for v in env)
        if energy <= 1e-9:
            self.bpm_confidence = 0.0
            return
        lo, hi = int(ENVELOPE_RATE * 60 / 200), int(ENVELOPE_RATE * 60 / 70) + 1
        n = len(env)
        ac = {lag: sum(env[i] * env[i + lag] for i in range(n - lag)) / energy for lag in range(lo - 1, hi + 2)}

        def bpm_of(lag):
            return 60.0 * ENVELOPE_RATE / lag

        def prior(bpm):  # mild preference for 100-170 BPM
            return math.exp(-0.5 * (math.log2(bpm / 135.0) / 0.8) ** 2)

        best = max(range(lo, hi + 1), key=lambda lag: ac[lag] * prior(bpm_of(lag)))
        # parabolic interpolation for sub-frame precision
        a, b, c = ac[best - 1], ac[best], ac[best + 1]
        denom = a - 2 * b + c
        lag = best + (0.5 * (a - c) / denom if denom < 0 else 0.0)
        bpm = bpm_of(lag)
        # octave errors: prefer the double tempo if the half lag is (almost) as strong
        half = int(round(best / 2))
        if bpm < 100 and half >= lo - 1 and ac.get(half, 0) >= 0.6 * b:
            bpm *= 2
        # stay in the same octave as the tempo we already locked on (150 must not flip to 75 or 300)
        if self.bpm and now - self._last_confident < 10.0:   # a new song after a pause may differ
            for factor in (2.0, 0.5):
                if abs(bpm * factor - self.bpm) <= 0.08 * self.bpm:
                    bpm *= factor
                    break
        self.bpm_confidence = max(0.0, min(1.0, b / 0.35))
        if self.bpm_confidence >= 0.4:
            self._raw_bpms.append(bpm)
            self.bpm = sorted(self._raw_bpms)[len(self._raw_bpms) // 2]   # median of the last 5
            self.bpm_history.append((now, self.bpm))
            self._last_confident = now

    def bpm_climb(self, now, seconds=8.0):
        """How much the measured BPM went up within the last `seconds` (0 if it didn't)."""
        recent = [b for t, b in self.bpm_history if now - t <= seconds]
        if len(recent) < 4 or not self.bpm:
            return 0.0
        return max(0.0, self.bpm - min(recent))

    def bpm_ramp(self, now):
        """How much the tempo has climbed step by step over the last ~12 s: the median BPM of
        each 3 s slice must go up in EVERY slice (>= 1 BPM). Jitter around a steady tempo or an
        octave jump (e.g. 75 -> 150) does not count, so this only fires on a real speed-up."""
        slices = []
        for lo, hi in ((12.0, 9.0), (9.0, 6.0), (6.0, 3.0), (3.0, 0.0)):
            values = sorted(b for t, b in self.bpm_history if hi <= now - t < lo)
            if len(values) < 3:
                return 0.0
            slices.append(values[len(values) // 2])
        steps = [b - a for a, b in zip(slices, slices[1:])]
        total = slices[-1] - slices[0]
        if min(steps) < 1.0 or total > 30.0:
            return 0.0
        return total

    def update_synth(self, lv, now):
        """Synth = clear notes (tonal spectrum) that HOLD (low spectral flux) with real energy in
        the synth band. Drums/hats are noise (low tonality); vocals glide and articulate (high flux)."""
        if lv["fft_seq"] != self._fft_seq_seen:
            self._fft_seq_seen = lv["fft_seq"]
            self._tonal += (lv["tonality"] - self._tonal) * 0.15
            self._flux += (lv["flux"] - self._flux) * 0.15
        if lv["active"]:
            band = lv["synth_band"]
            self._syn_slow += (band - self._syn_slow) * 0.03
            self._syn_long += (band - self._syn_long) * 0.002
        tonal = min(1.0, max(0.0, (self._tonal - self.SYNTH_TONAL_MIN) / 0.2))
        holds = min(1.0, max(0.0, (self.SYNTH_FLUX_MAX - self._flux) / 0.25))
        present = min(1.0, max(0.0, (self._syn_slow / max(1e-4, self._syn_long) - 0.6) / 0.4))
        target = tonal * holds * present if lv["active"] else 0.0
        self.synth_level += (target - self.synth_level) * 0.04
        if self.synth_level >= 0.55:
            self._synth_quiet_since = None
            self._synth_since = self._synth_since or now
            if now - self._synth_since >= 1.0:
                self.synth = True
        elif self.synth_level < 0.35:
            self._synth_since = None
            self._synth_quiet_since = self._synth_quiet_since or now
            if now - self._synth_quiet_since >= 2.0:
                self.synth = False

    def rising_for(self, now):
        """Seconds the music has been getting louder (0 if it isn't)."""
        return 0.0 if self.rising_since is None else now - self.rising_since

    def beats_per_minute(self):
        return round(128.0 * self.tempo_mult)

    def update(self, now):
        lv = self.levels
        active = lv["active"]
        real_rms = lv["rms"]
        real_punch = lv["kick_punch"]
        real_mid_high = lv["mid_high"]

        if active:
            self.ema_rms += (real_rms - self.ema_rms) * (0.04 if real_rms > self.ema_rms else 0.012)
            self.ema_punch += (real_punch - self.ema_punch) * (0.06 if real_punch > self.ema_punch else 0.018)

        punch_rising = (real_punch - self.prev_punch) > max(0.012, self.ema_punch * 0.14)
        punch_above_avg = real_punch >= max(0.035, self.ema_punch * 1.24)
        not_pure_vocal = (real_punch / max(0.015, real_punch + real_mid_high * 0.75)) >= 0.36
        is_punch_hit = active and punch_rising and punch_above_avg and not_pure_vocal
        self.prev_punch = real_punch

        self.kick_onset = False
        if is_punch_hit and (not self.kick_timestamps or (now - self.kick_timestamps[-1]) >= 0.16):
            self.kick_timestamps.append(now)
            self.kick_onset = True

        valid_kicks = [t for t in self.kick_timestamps if (now - t) <= 2.2]
        if len(valid_kicks) >= 2:
            intervals = sorted(valid_kicks[k] - valid_kicks[k - 1] for k in range(1, len(valid_kicks)))
            mid_int = intervals[len(intervals) // 2]
            raw_tempo = max(0.75, min(1.60, 0.468 / max(0.24, mid_int)))
        else:
            raw_tempo = 0.78
        self.smoothed_tempo += (raw_tempo - self.smoothed_tempo) * 0.06
        self.tempo_mult += (self.smoothed_tempo - self.tempo_mult) * 0.10

        recent_kicks = sum(1 for t in valid_kicks if (now - t) <= 1.6)
        self.recent_kicks = recent_kicks
        if active:
            # Same intensity formula as the Govee bridge, smoothed into 'activity'.
            rel_vol = min(1.0, max(0.0, (real_rms - self.ema_rms * 0.55) / max(0.04, self.ema_rms * 0.85)))
            rel_punch = min(1.0, max(0.0, (real_punch - self.ema_punch * 0.60) / max(0.04, self.ema_punch * 0.95)))
            intensity = min(1.0, rel_vol * 0.45 + rel_punch * 0.35 + recent_kicks * 0.06)
        else:
            intensity = 0.0
        self.activity += (intensity - self.activity) * 0.03
        if active:
            self.rms_short += (real_rms - self.rms_short) * 0.04
            self.rms_long += (real_rms - self.rms_long) * 0.004
        rising = self.rms_long > 0.01 and self.rms_short >= self.rms_long * 1.2
        if rising and self.rising_since is None:
            self.rising_since = now
        elif not rising:
            self.rising_since = None
        if active:
            energy_surge = max(0.0, (real_rms / max(0.02, self.ema_rms) - 1.08) / 0.35)
            tempo_gate = max(0.0, (self.tempo_mult - 0.98) / 0.38)
            kick_density_gate = max(0.0, (recent_kicks - 2.5) / 2.2)
            raw_climax = min(1.0, energy_surge * tempo_gate * kick_density_gate)
        else:
            raw_climax = 0.0

        self.update_synth(lv, now)

        if now >= self._next_bpm_time:
            self.estimate_bpm(now)
            self._next_bpm_time = now + 0.5

        rate = 0.25 if raw_climax > self.climax_level else 0.09
        self.climax_level += (raw_climax - self.climax_level) * rate
        return self.tempo_mult, self.climax_level, self.kick_onset
