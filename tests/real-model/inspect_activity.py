"""Offline evidence for isolated-event experiments, not a perceptual score."""
import argparse
import array
import json
import math
from pathlib import Path
import sys
import wave


def inspect_pcm(samples, rate, channels, *, floor_db=-36, gap_ms=60):
    """Estimate sustained active regions, retaining energy across all channels."""
    if not samples or rate < 100 or channels < 1 or len(samples) % channels:
        raise ValueError("expected nonempty complete frames")
    if not -120 <= floor_db < 0 or gap_ms < 1:
        raise ValueError("invalid relative threshold or minimum gap")
    hop = round(rate / 100)
    stride = hop * channels
    levels = []
    energy = 0
    for offset in range(0, len(samples), stride):
        window = samples[offset:offset + stride]
        ss = sum(x*x for x in window)
        energy += ss
        levels.append(math.sqrt(ss / len(window)))
    peak = max(map(abs, samples))
    rms = math.sqrt(energy / len(samples))
    limit = max(levels) * 10 ** (floor_db / 20)
    regions = []
    for i, level in enumerate(levels):
        if level <= limit:
            continue
        start = i * hop
        end = min(start + hop, len(samples) // channels)
        if regions and (start - regions[-1][1]) * 1000 < rate * gap_ms:
            regions[-1][1] = end
        else:
            regions.append([start, end])
    return {
        "duration_s": len(samples) / channels / rate,
        "peak_pcm16": peak,
        "crest_db": round(20 * math.log10(peak / rms), 2) if rms else None,
        "threshold_db_relative_to_max_window_rms": floor_db,
        "minimum_gap_ms": gap_ms,
        "window_frames": hop,
        "active_regions_s": [[round(v / rate, 5) for v in r] for r in regions],
    }


def inspect_file(path, **settings):
    with wave.open(str(path), "rb") as reader:
        if reader.getsampwidth() != 2 or reader.getcomptype() != "NONE":
            raise ValueError("expected PCM16 WAV")
        data = array.array("h", reader.readframes(reader.getnframes()))
        if sys.byteorder != "little":
            data.byteswap()
        if len(data) != reader.getnframes() * reader.getnchannels():
            raise ValueError("truncated WAV")
        return inspect_pcm(data, reader.getframerate(), reader.getnchannels(), **settings)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--floor-db", type=float, default=-36)
    parser.add_argument("--gap-ms", type=int, default=60)
    args = parser.parse_args()
    for path in args.files:
        print(json.dumps({"path": str(path), **inspect_file(
            path, floor_db=args.floor_db, gap_ms=args.gap_ms)}))
