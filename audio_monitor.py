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
import time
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
            self.reset_analysis()
            while True:
                raw = proc.stdout.read(chunk_bytes)
                if not raw or len(raw) < chunk_bytes:
                    err = proc.stderr.read().decode("utf-8", "replace").strip() if proc.poll() is not None else ""
                    if self.logger:
                        self.logger.error("parec audio stream from %s stopped. %s", self.source, err)
                    break
                self.process_chunk(struct.unpack("<256h", raw), time.time())
        except Exception as exc:  # noqa: BLE001 - log every failure, never crash the bridge
            if self.logger:
                self.logger.exception("Audio monitor crashed: %s", exc)
        self.levels["active"] = False

    # --- analysis (separate from the audio source so it can be tested offline) ---------
    KICK_MIN_GAP = 0.2            # s, max ~300 BPM
    KICK_TONAL_GATE = 0.72        # above this the music is mostly notes (piano, vocals): be strict
    KICK_MIN_RISE = 0.25          # log-energy jump of the deep band
    KICK_MELODIC = 0.6            # tonality above this: confirm kicks by their fast fade
    KICK_DECAY = 0.9              # log drop from the peak that confirms a kick...
    KICK_CONFIRM_SECONDS = 0.16   # ...within this time
    KICK_NOTES_ONLY = 0.86        # tonality: piano+vocals ~0.92-0.98, EDM drums ~0.3-0.6, kicks under piano ~0.8
    KICK_LOUD_RANGE = 1.6         # within ~5x of the loudest low end of the last 3 s (no quiet blips)
    KICK_DEEP_SHARE = 0.08        # the low end must carry a real part of ALL energy (vocals: ~0)

    def reset_analysis(self):
        self._lp_sub = self._lp_kick = self._lp_air = 0.0
        self._deep = [0.0, 0.0, 0.0]          # 3x cascaded low-pass ~110 Hz: kick body, no vocals
        self._prev_bass = self._prev_mid = self._prev_deep = 0.0
        self._history = deque(maxlen=FFT_SIZE)
        self._chunk_no = 0
        self._prev_mags = None
        self._median = 0.05
        self._p90 = 0.2
        self._deep_env = deque(maxlen=190)    # ~3 s of deep-band rises
        self._deep_levels = deque(maxlen=190)
        self._deep_loud = 0.0
        self._tonal_ema = 0.0
        self._last_kick = -10.0
        self._pending = None
        self.levels.update({"kick_seq": 0, "kick_time": 0.0, "kick_cand_seq": 0})

    def process_chunk(self, samples, now):
        """One 256-sample chunk (16 ms): band levels, onset envelope, FFT features and the
        kick detector. A kick = a sharp rise of bass energy that clearly beats the rise in the
        mids (piano / vocal attacks rise in the mids), and is big compared to what is normal
        in this song (adaptive threshold), stricter when the music is mostly notes."""
        self._history.extend(v / 32768.0 for v in samples)
        self._chunk_no += 1
        if self._chunk_no % 4 == 0 and len(self._history) == FFT_SIZE:
            self._prev_mags = self._analyse_spectrum(list(self._history), self._prev_mags)
            self._tonal_ema += (self.levels["tonality"] - self._tonal_ema) * 0.2
        alpha_sub, alpha_kick, alpha_air = 0.028, 0.068, 0.75
        lp_sub, lp_kick, lp_air = self._lp_sub, self._lp_kick, self._lp_air
        d1, d2, d3 = self._deep
        alpha_deep = 0.042
        sum_sq = sub_sq = punch_sq = high_sq = synth_sq = deep_sq = 0.0
        for v in samples:
            x = v / 32768.0
            d1 += alpha_deep * (x - d1)
            d2 += alpha_deep * (d1 - d2)
            d3 += alpha_deep * (d2 - d3)
            deep_sq += d3 * d3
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
        self._lp_sub, self._lp_kick, self._lp_air = lp_sub, lp_kick, lp_air
        self._deep = [d1, d2, d3]

        rms = math.sqrt(sum_sq / 256.0)
        bass = math.log1p(200.0 * (sub_sq + punch_sq) / 256.0)
        mid = math.log1p(200.0 * synth_sq / 256.0)
        bass_rise = max(0.0, bass - self._prev_bass)
        mid_rise = max(0.0, mid - self._prev_mid)
        deep = math.log1p(2000.0 * deep_sq / 256.0)
        deep_rise = max(0.0, deep - self._prev_deep)
        self._prev_bass, self._prev_mid, self._prev_deep = bass, mid, deep
        deep_env = self._deep_env
        deep_env.append(deep_rise)
        onset_env = self.levels["onset_env"]
        onset_env.append(bass_rise)            # only rising bass energy = kicks (also used for BPM)
        if self._chunk_no % 8 == 0 and len(deep_env) > 60:
            recent = sorted(deep_env)
            self._median = recent[len(recent) // 2]
            self._p90 = recent[int(len(recent) * 0.9)]

        # A kick: the deep band (< ~110 Hz) jumps up sharply, more than the mids do, and stands
        # out against this song's normal deep-band movement. Strict when it's mostly notes.
        threshold = max(self.KICK_MIN_RISE, 3.0 * self._median, 0.6 * self._p90)
        if self._tonal_ema >= self.KICK_TONAL_GATE:
            threshold *= 1.6
        self._deep_levels.append(deep)
        if self._chunk_no % 8 == 0 and len(self._deep_levels) > 60:
            levels = sorted(self._deep_levels)
            self._deep_loud = levels[int(len(levels) * 0.9)]
        if self._pending is not None:
            start, peak = self._pending
            if now - start <= 0.05:
                self._pending = (start, max(peak, deep))
            elif peak - deep >= self.KICK_DECAY:
                self._pending = None
                self.levels["kick_seq"] += 1
                self.levels["kick_time"] = start
            elif now - start >= self.KICK_CONFIRM_SECONDS:
                self._pending = None          # still ringing: a note, not a kick
        notes_only = self._tonal_ema >= self.KICK_NOTES_ONLY   # piano / singing / pads: no drums at all
        if (rms > 0.0015 and not notes_only and deep_rise >= threshold and deep_rise >= 1.2 * mid_rise
                and deep >= self._deep_loud - self.KICK_LOUD_RANGE
                and deep_sq >= self.KICK_DEEP_SHARE * sum_sq
                and now - self._last_kick >= self.KICK_MIN_GAP):
            self._last_kick = now
            self.levels["kick_cand_seq"] += 1
            if self._tonal_ema < self.KICK_MELODIC:
                # Drum-heavy music: count it right away (no delay). Hardstyle tails ring long,
                # so no fade test here; the pattern check decides if it's really drums.
                self.levels["kick_seq"] += 1
                self.levels["kick_time"] = now
            else:
                # Melodic music (piano, vocals): only a hit whose low end dies fast is a kick;
                # piano bass notes keep ringing.
                self._pending = (now, deep)

        if rms > 0.0015:
            self.levels["rms"] = rms
            self.levels["sub_808"] = math.sqrt(sub_sq / 256.0) * 3.1
            self.levels["kick_punch"] = math.sqrt(punch_sq / 256.0) * 3.4
            self.levels["mid_high"] = math.sqrt(high_sq / 256.0)
            self.levels["synth_band"] = math.sqrt(synth_sq / 256.0)
            self.levels["active"] = True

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
        self._kick_seq_seen = 0
        self._cand_seen = 0
        self.kick_candidate = False
        self.kicks_regular = False
        # Scene: how loud it is right now compared to the loudest part of this song so far.
        self.loud_ref = 0.0         # slow-decaying peak of the ~1 s loudness
        self._rms_scene = 0.0
        self._heard_since = None
        self.energy = 0.0           # rms_short / loud_ref, 0..1
        self.scene = "normal"       # "quiet" (breakdown / slow part) / "normal" / "max" (loudest part)
        self.scene_since = 0.0
        self._scene_candidate = ("normal", 0.0)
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

    def regular_kicks(self, now, count=4, tolerance=0.15):
        """True when the last `count` kick intervals are steady (a real kick pattern, e.g.
        4-on-the-floor or half-time): each within 13% of the median, or of half/double it.
        Piano chords and sung syllables don't land that evenly."""
        kicks = [t for t in self.kick_timestamps if now - t <= 4.0]
        if len(kicks) < count + 1:
            return False
        intervals = [b - a for a, b in zip(kicks[-count - 1:], kicks[-count:])]
        base = sorted(intervals)[len(intervals) // 2]
        same = [i for i in intervals if abs(i - base) <= 0.25 * base]
        med = sum(same) / len(same)            # average of the main interval (timing jitter ~1-2 chunks)
        if not 0.2 <= med <= 1.2:
            return False
        def fits(i):
            return any(abs(i - med * f) <= tolerance * med * f for f in (0.5, 1.0, 2.0))
        return all(fits(i) for i in intervals)

    def kick_period(self):
        """Median interval of the last few kicks (seconds), or None."""
        kicks = list(self.kick_timestamps)[-6:]
        if len(kicks) < 3:
            return None
        intervals = sorted(b - a for a, b in zip(kicks, kicks[1:]))
        return intervals[len(intervals) // 2]

    def kick_bpm(self, now):
        """Tempo straight from a regular kick pattern, folded into 80-180 BPM (half-time kicks of a
        150 track -> 150). Far steadier inside a drop than the autocorrelation BPM."""
        if not self.kicks_regular:
            return None
        period = self.kick_period()
        if not period:
            return None
        bpm = 60.0 / period
        while bpm < 80:
            bpm *= 2
        while bpm > 180:
            bpm /= 2
        return bpm

    def kicks_match_bpm(self, now, tolerance=0.1):
        """Fast path: the last 3 kick intervals each match the measured beat (or half / double
        of it). With a confident tempo that's enough proof after just 4 kicks."""
        if not self.bpm or self.bpm_confidence < 0.6:
            return False
        kicks = [t for t in self.kick_timestamps if now - t <= 3.0]
        if len(kicks) < 4:
            return False
        period = 60.0 / self.bpm
        intervals = [b - a for a, b in zip(kicks[-4:-1], kicks[-3:])]
        return all(any(abs(i - period * f) <= tolerance * period * f for f in (0.5, 1.0, 2.0)) for i in intervals)

    def kicks_on_grid(self, now, window=0.12, needed=0.7):
        """True when most recent kicks land on the beat grid of the measured BPM (same phase),
        so one stray piano/vocal hit in between doesn't break it. Random hits don't line up."""
        if not self.bpm or self.bpm_confidence < 0.5:
            return False
        kicks = [t for t in self.kick_timestamps if now - t <= 5.0]
        if len(kicks) < 6:
            return False
        period = 60.0 / self.bpm
        phases = [(t % period) / period for t in kicks]
        best = 0
        for ref in phases:                      # densest phase cluster
            hits = sum(1 for p in phases if min(abs(p - ref), 1 - abs(p - ref)) <= window)
            best = max(best, hits)
        return best >= needed * len(kicks)

    SCENE_QUIET, SCENE_FULL, SCENE_MAX = 0.42, 0.62, 0.9

    def update_scene(self, now):
        """Scene changes from loudness relative to this song's loud parts: a breakdown / slow part
        is 'quiet' within ~0.4 s (no waiting for kicks to stop), the loudest parts are 'max'."""
        if self.levels["active"]:
            self._rms_scene += (self.levels["rms"] - self._rms_scene) * 0.025   # ~1 s average, kicks don't pump it
        if self._rms_scene > self.loud_ref:
            self.loud_ref += (self._rms_scene - self.loud_ref) * 0.05
        else:
            self.loud_ref *= 0.9997                 # forgets slowly (~40 s), adapts to the next song
        self.energy = min(1.0, self._rms_scene / max(0.005, self.loud_ref))
        if self.energy < self.SCENE_QUIET:
            want, delay = "quiet", 0.3
        elif self.energy >= self.SCENE_MAX and self.kicks_regular and self.loud_ref_age(now) >= 8.0:
            want, delay = "max", 1.5
        elif self.energy >= self.SCENE_FULL:
            want, delay = "normal", 0.6 if self.scene == "quiet" else 1.0
        elif self.scene == "max":
            want, delay = "normal", 1.0
        else:
            want, delay = self.scene, 0.0
        if self.scene == "max" and want == "normal" and self.energy >= self.SCENE_MAX - 0.12:
            want = "max"                            # hysteresis: stay at max through small dips
        if want == self.scene:
            self._scene_candidate = (want, now)
            return
        if self._scene_candidate[0] != want:
            self._scene_candidate = (want, now)
        if now - self._scene_candidate[1] >= delay:
            self.scene, self.scene_since = want, now

    def loud_ref_age(self, now):
        """Seconds of audio heard: 'max' needs a few seconds to know how loud this song gets."""
        if self._heard_since is None:
            self._heard_since = now
        return now - self._heard_since

    def beat_grid(self, now):
        """(phase time, period) of the kick grid: the measured BPM, aligned to where the recent
        kicks actually landed. None without a confident tempo and a regular kick pattern.
        Used to fire flashes slightly BEFORE the next kick, so slow devices (the TV) land on it."""
        if not self.kicks_regular:
            return None
        kicks = [t for t in self.kick_timestamps if now - t <= 4.0]
        if len(kicks) < 4:
            return None
        # The period of the KICKS themselves (the BPM estimate can be off by an octave or drift;
        # the grid must land on the kicks, not on the estimate).
        period = self.kick_period()
        if not period or not 0.25 <= period <= 1.2:
            return None
        x = sum(math.cos(2 * math.pi * (t % period) / period) for t in kicks)
        y = sum(math.sin(2 * math.pi * (t % period) / period) for t in kicks)
        if math.hypot(x, y) / len(kicks) < 0.65:
            return None             # kicks don't line up well -> no prediction, follow live kicks
        phase = (math.atan2(y, x) / (2 * math.pi)) % 1.0 * period
        return phase, period

    def next_on_grid(self, now, subdivision=1):
        """Next grid time after `now` (subdivision 2 = every half beat), or None."""
        grid = self.beat_grid(now)
        if grid is None:
            return None
        phase, period = grid
        step = period / subdivision
        base = now - ((now - phase) % step)
        return base + step, step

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

        self.prev_punch = real_punch
        # Kicks come from the monitor's onset detector (runs on every 16 ms chunk, see process_chunk).
        self.kick_onset = False
        cand = lv.get("kick_cand_seq", 0)
        self.kick_candidate = cand != self._cand_seen   # possible kick right now (confirmed ~0.17 s later)
        self._cand_seen = cand
        seq = lv.get("kick_seq", 0)
        if seq != self._kick_seq_seen:
            self._kick_seq_seen = seq
            self.kick_timestamps.append(lv.get("kick_time", now))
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
        self.kicks_regular = self.regular_kicks(now) or self.kicks_on_grid(now) or self.kicks_match_bpm(now)
        if self.kicks_regular and self.kick_timestamps:
            # The pattern is only 'on' while the kicks keep coming: ~2 missed kicks and it's over
            # (the history windows above would otherwise keep it on for 4-5 s into a breakdown).
            gap = self.kick_period() or 0.5
            if now - self.kick_timestamps[-1] > max(0.8, 2.2 * gap):
                self.kicks_regular = False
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
        self.update_scene(now)

        if now >= self._next_bpm_time:
            self.estimate_bpm(now)
            self._next_bpm_time = now + 0.5

        rate = 0.25 if raw_climax > self.climax_level else 0.09
        self.climax_level += (raw_climax - self.climax_level) * rate
        return self.tempo_mult, self.climax_level, self.kick_onset
