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
    flatness: float = 0.
    # Estimated high-band energy at speeds 0.5, 0.6, ..., 1.5.
    brightness_curve: tuple = ()

    def brightness_at(self, speed):
        if not self.brightness_curve:
            return self.brightness
        if len(self.brightness_curve) != 11 or not .5 <= speed <= 1.5:
            raise ValueError("Invalid playback curve")
        position = speed*10-5
        index = min(int(position), 9)
        left, right = self.brightness_curve[index:index+2]
        return left+(right-left)*(position-index)

    def distance(self, target, speed=1.):
        return sum((a-b)**2 for a,b in zip(
            (self.attack, self.brightness_at(speed), self.motion, self.flatness), target))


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
        # At speed s, 2 kHz in the result corresponds to 2 kHz / s in
        # the source. Cache the response so Studio needs no FFT dependency.
        tail = np.cumsum(spectrum[::-1])[::-1]
        curve = tuple(round(float(tail[min(len(tail)-1, round(20000*len(y)/(rate*k)))]
                                  / max(tail[0], 1e-12)), 6) for k in range(5, 16))
        bright = curve[5]
        attack = max(0., (e[:10].max()-e[0])/e.max())
        motion = min(1., np.mean(abs(np.diff(e)))/e.mean())
        # Compare spectral texture in octave bands, avoiding a bias against
        # dark recordings. Normalize the geometric/arithmetic ratio for noise.
        bands = []
        for low in (125, 250, 500, 1000, 2000, 4000):
            if 2*low > rate/2:
                continue
            band = spectrum[round(low*len(y)/rate):round(2*low*len(y)/rate)]
            power = band.mean() if len(band) else 0
            if power > spectrum.mean()*1e-4:
                bands.append(np.exp(np.log(band/power+1e-12).mean()))
        flatness = min(1., float(np.median(bands))/.56) if bands else 0.
        yield Slice(source, i*step, min(original, len(y)), float(attack),
                    float(bright), float(motion), flatness, curve)


def choose(slices, target, excluded=(), *, speed=1.):
    """Target is (early attack, energy above 2 kHz, envelope variation[, flatness])."""
    if len(target) not in (3, 4) or not all(0 <= x <= 1 for x in target):
        raise ValueError("Invalid acoustic target")
    return min((s for s in slices if s.source not in excluded), key=lambda s: s.distance(target, speed), default=None)


def assign(slices, targets, *, speeds=None):
    """Minimize total feature error with one distinct recording per role."""
    if not 1 <= len(targets) <= 8:
        raise ValueError("Expected one to eight layers")
    speeds = [1.]*len(targets) if speeds is None else speeds
    if len(speeds) != len(targets) or not all(.5 <= v <= 1.5 for v in speeds):
        raise ValueError("Invalid playback speeds")
    groups = {}
    for clip in slices:
        groups.setdefault(clip.source, []).append(clip)
    states = {0: (0., [None]*len(targets))}
    for source in sorted(groups):
        candidates = [choose(groups[source], t, speed=v) for t,v in zip(targets, speeds)]
        # Only extend previous states, so a recording cannot fill two roles.
        for mask, (cost, selection) in list(states.items()):
            for i, clip in enumerate(candidates):
                new = mask | (1 << i)
                if new == mask:
                    continue
                total = cost + clip.distance(targets[i], speeds[i])
                if new not in states or total < states[new][0]:
                    updated = selection.copy()
                    updated[i] = clip
                    states[new] = total, updated
    return states.get((1 << len(targets))-1, (None, None))[1]


def alternatives(pool, selected, targets, speeds):
    """Change one role at a time. Do not count adjacent windows as new sources."""
    used = {clip.source for clip in selected}
    choices = []
    for i, (original, target, speed) in enumerate(zip(selected, targets, speeds)):
        best = {}
        for clip in pool:
            if clip.source in used:
                continue
            cost = clip.distance(target, speed)
            if clip.source not in best or cost < best[clip.source][0]:
                best[clip.source] = cost, clip
        for cost, clip in best.values():
            extra = cost - original.distance(target, speed)
            # Keep alternatives close to the original acoustic brief.
            if extra <= .04:
                choices.append((extra, i, clip))
    replaced = set()
    for extra, i, clip in sorted(choices, key=lambda item: item[:2]):
        if clip.source in used or (i in replaced and len(selected) > 1):
            continue
        used.add(clip.source)
        replaced.add(i)
        yield selected[:i] + [clip] + selected[i+1:], extra
