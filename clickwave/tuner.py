"""Sound tuner: reshape any click with four simple controls.

    soft    0..100     rolls off the bite (low-pass + rounder attack)
    depth   -100..100  more or less low 'thock' (shelf around 260 Hz)
    length  20..100    percent of the original ring kept
    pitch   -6..6      semitones

Everything runs once, when a pack is loaded, never while you play. Also
measures loudness so every pack plays at the same level.
"""

import array
import math

TUNE_DEFAULTS = {"soft": 0, "depth": 0, "length": 100, "pitch": 0}
TUNE_RANGES = {"soft": (0, 100), "depth": (-100, 100), "length": (20, 100), "pitch": (-6, 6)}

TARGET_LOUDNESS = 0.0270     # what 100% volume means, for every pack
MAX_BOOST = 16.0


def clean_tune(data):
    out = dict(TUNE_DEFAULTS)
    if isinstance(data, dict):
        for key, (lo, hi) in TUNE_RANGES.items():
            v = data.get(key)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[key] = max(lo, min(hi, int(v)))
    return out


def tune_key(tune):
    t = clean_tune(tune)
    return tuple(t[k] for k in TUNE_DEFAULTS)


# Semitones per key, in the order the keys were added. The first one keeps the sound exactly as it is.
KEY_TONES = (0.0, 1.2, -1.2, 0.6, -0.6, 1.8, -1.8, 0.9, -0.9)


def key_tones(inputs):
    return {ident: KEY_TONES[i % len(KEY_TONES)] for i, ident in enumerate(inputs)}


def is_flat(tune):
    return tune_key(tune) == tuple(TUNE_DEFAULTS.values())


def _biquad(x, b0, b1, b2, a1, a2):
    out = []
    append = out.append
    z1 = z2 = 0.0
    for v in x:
        y = b0 * v + z1
        z1 = b1 * v - a1 * y + z2
        z2 = b2 * v - a2 * y
        append(y)
    return out


def _lowpass(x, freq, rate):
    w = 2 * math.pi * min(freq, rate * 0.45) / rate
    c, alpha = math.cos(w), math.sin(w) / 1.2     # Q = 0.6: no resonant edge
    a0 = 1 + alpha
    return _biquad(x, (1 - c) / 2 / a0, (1 - c) / a0, (1 - c) / 2 / a0, -2 * c / a0, (1 - alpha) / a0)


def _lowshelf(x, freq, db, rate):
    a = 10 ** (db / 40)
    w = 2 * math.pi * freq / rate
    c, alpha = math.cos(w), math.sin(w) / 1.4
    k = 2 * math.sqrt(a) * alpha
    a0 = (a + 1) + (a - 1) * c + k
    return _biquad(x, a * ((a + 1) - (a - 1) * c + k) / a0, 2 * a * ((a - 1) - (a + 1) * c) / a0,
                   a * ((a + 1) - (a - 1) * c - k) / a0, -2 * ((a - 1) + (a + 1) * c) / a0,
                   ((a + 1) + (a - 1) * c - k) / a0)


def apply_tune(samples, nch, rate, tune):
    """int16 samples in, int16 samples out."""
    t = clean_tune(tune)
    if is_flat(t) or len(samples) < nch:
        return samples
    if t["pitch"]:
        from .decode import resample
        samples = resample(samples, nch, 2 ** (t["pitch"] / 12))
    frames = len(samples) // nch
    if not frames:
        return samples
    keep = t["length"] / 100.0
    tau = 0.004 + 0.045 * keep * keep
    chans = []
    for c in range(nch):
        x = [float(v) for v in samples[c::nch]]
        before = sum(v * v for v in x)
        if t["depth"]:
            x = _lowshelf(x, 260.0, t["depth"] * 0.11, rate)
        if t["soft"]:
            x = _lowpass(x, 12000.0 * (900.0 / 12000.0) ** (t["soft"] / 100.0), rate)
            n = int(0.0025 * rate * t["soft"] / 100.0)          # round the first instant off
            for i in range(min(n, len(x))):
                x[i] *= 0.35 + 0.65 * i / n
        if t["length"] < 100:
            hold = int(0.004 * rate)
            x = [v if i < hold else v * math.exp(-(i - hold) / rate / tau) for i, v in enumerate(x)]
        else:
            after = sum(v * v for v in x)
            if after > 0 and before > 0:
                k = min(4.0, math.sqrt(before / after))
                x = [v * k for v in x]
        chans.append(x)
    peak = max((max(max(x), -min(x)) for x in chans), default=0.0)
    k = min(1.0, 32000.0 / peak) if peak else 1.0
    out = array.array("h", bytes(2 * frames * nch))
    for c, x in enumerate(chans):
        out[c::nch] = array.array("h", [int(v * k) for v in x])
    if t["length"] < 100:        # drop the now-silent end
        last = frames
        while last > int(0.012 * rate) and all(abs(out[(last - 1) * nch + c]) < 8 for c in range(nch)):
            last -= 1
        out = out[:last * nch]
    return out


def loudness(samples, nch, rate):
    """Rough perceived loudness of one click (0..1): energy above ~500 Hz counts most, like hearing."""
    x = samples[0::nch]
    n = min(len(x), int(0.08 * rate))
    a = 1 - math.exp(-2 * math.pi * 500.0 / rate)
    lp = total = 0.0
    for v in x[:n]:
        v /= 32768.0
        lp += a * (v - lp)
        h = v - 0.85 * lp
        total += h * h
    return math.sqrt(total / (0.08 * rate))


def pack_gain(press_clips):
    """One gain for a whole pack so its press clicks land on TARGET_LOUDNESS without clipping."""
    levels, top = [], 0
    for s, n, r in press_clips[:8]:
        if len(s):
            levels.append(loudness(s, n, r))
            top = max(top, max(s), -min(s))
    levels = sorted(v for v in levels if v > 0)
    if not levels or not top:
        return 1.0
    return min(TARGET_LOUDNESS / levels[len(levels) // 2], MAX_BOOST, 32000.0 / top)


def envelope(samples, nch, points=28):
    """Peak outline of a clip for the live waveform, 0..1."""
    x = samples[0::nch]
    if not len(x):
        return [0.0]
    step = max(1, len(x) // points)
    return [max(max(seg), -min(seg)) / 32768.0 for seg in (x[i:i + step] for i in range(0, len(x), step))]
