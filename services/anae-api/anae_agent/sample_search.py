"""Offline feature search for trusted, decoded recordings. Never accepts model paths."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Slice:
    source: str
    start: int
    length: int
    attack: float
    brightness: float
    motion: float


def scan(source, pcm, rate):
    """Measure overlapping 600 ms excerpts on a 10 ms energy grid."""
    import numpy as np
    step = rate // 100
    x = np.asarray(pcm, dtype=float)
    original = x.size
    if step < 1 or x.ndim != 1 or not np.isfinite(x).all():
        raise ValueError("Expected finite mono audio")
    if 5*step <= len(x) < 60*step:
        x = np.pad(x, (0, 60*step-len(x)))
    blocks = x[:len(x)//step*step].reshape(-1, step)
    rms = np.sqrt(np.mean(blocks**2, axis=1))
    for i in range(0, len(rms)-59, 5):
        e = rms[i:i+60]
        if e.mean() < .001:
            continue
        y = x[i*step:(i+60)*step]
        if abs(y).max() >= .9999 or y.std() < .001:
            continue
        spectrum = abs(np.fft.rfft(y*np.hanning(len(y))))**2
        bright = spectrum[round(2000*len(y)/rate):].sum()/max(spectrum.sum(), 1e-12)
        attack = max(0., (e[:10].max()-e[0])/e.max())
        motion = min(1., np.mean(abs(np.diff(e)))/e.mean())
        yield Slice(source, i*step, min(original, len(y)), float(attack), float(bright), float(motion))


def choose(slices, target, excluded=()):
    """Target is (early attack, energy above 2 kHz, envelope variation)."""
    if len(target) != 3 or not all(0 <= x <= 1 for x in target):
        raise ValueError("Invalid acoustic target")
    def distance(s):
        return sum((a-b)**2 for a,b in zip((s.attack,s.brightness,s.motion),target))
    return min((s for s in slices if s.source not in excluded), key=distance, default=None)


def assign(slices, targets):
    """Minimize total feature error with one distinct recording per role."""
    if not 1 <= len(targets) <= 8:
        raise ValueError("Expected one to eight layers")
    groups = {}
    for clip in slices:
        groups.setdefault(clip.source, []).append(clip)
    states = {0: (0., [None]*len(targets))}
    for source in sorted(groups):
        candidates = [choose(groups[source], t) for t in targets]
        # Only extend previous states, so a recording cannot fill two roles.
        for mask, (cost, selection) in list(states.items()):
            for i, clip in enumerate(candidates):
                new = mask | (1 << i)
                if new == mask:
                    continue
                features = (clip.attack, clip.brightness, clip.motion)
                total = cost + sum((x-y)**2 for x,y in zip(features, targets[i]))
                if new not in states or total < states[new][0]:
                    updated = selection.copy()
                    updated[i] = clip
                    states[new] = total, updated
    return states.get((1 << len(targets))-1, (None, None))[1]
