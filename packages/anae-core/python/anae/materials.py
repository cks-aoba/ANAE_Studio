"""Offline, opt-in sample preparation. Never run on the audio callback."""
from __future__ import annotations

import hashlib
import copy
import io
import json
import math
import random
import re
import wave
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

MAX_BYTES = 144 * 1024**2
RIGHTS = ("commercial", "modify", "redistribute_original", "distribute_derivative",
          "embed", "attribution_required")


class MaterialError(ValueError):
    def __init__(self, code, detail):
        self.code = code
        super().__init__(f"{code}: {detail}")


def _read(path, limit=MAX_BYTES):
    try:
        if path.is_symlink() or not path.is_file():
            raise MaterialError("MISSING", path.name)
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
    except OSError as exc:
        raise MaterialError("MISSING", path.name) from exc
    if len(data) > limit:
        raise MaterialError("SIZE_LIMIT", path.name)
    return data


def _decode(raw):
    import numpy as np
    import soundfile as sf

    if raw[:4] not in (b"RIFF", b"fLaC"):
        raise MaterialError("UNSUPPORTED_FORMAT", "Expected WAV or FLAC")
    if raw[:4] == b"RIFF" and int.from_bytes(raw[4:8], "little") + 8 > len(raw):
        raise MaterialError("DECODE_FAILED", "Truncated RIFF container")
    try:
        with sf.SoundFile(io.BytesIO(raw)) as stream:
            rate, frames = stream.samplerate, stream.frames
            if stream.format not in ("WAV", "WAVEX", "FLAC"):
                raise MaterialError("UNSUPPORTED_FORMAT", stream.format)
            if not (1 <= stream.channels <= 2 and 8000 <= rate <= 96000
                    and 0 < frames <= rate * 360):
                raise MaterialError("UNSUPPORTED_DIMENSIONS", "1–2 channels, 8–96 kHz, up to 360 s")
            pcm = stream.read(frames, dtype="float32", always_2d=True)
    except (RuntimeError, OSError) as exc:
        raise MaterialError("DECODE_FAILED", str(exc)) from exc
    if len(pcm) != frames or not np.isfinite(pcm).all():
        raise MaterialError("DECODE_FAILED", "Incomplete or non-finite samples")
    return pcm, rate


def _features(pcm, rate):
    import numpy as np

    # Aggregate power across channels, including anti-phase stereo.
    power = np.zeros(1025)
    window = np.hanning(2048)
    envelope = []
    step = rate // 100
    for start in range(0, len(pcm), 100 * step):
        chunk = pcm[start:start + 100 * step].astype(float)
        energy = np.mean(chunk**2, axis=1)
        envelope.extend(np.sqrt(np.add.reduceat(energy, np.arange(0, len(chunk), step))
                                / np.minimum(step, len(chunk) - np.arange(0, len(chunk), step))))
        padded = np.pad(chunk, ((0, -len(chunk) % 2048), (0, 0)))
        blocks = padded.reshape(-1, 2048, pcm.shape[1])
        power += (abs(np.fft.rfft(blocks * window[None, :, None], axis=1))**2).sum(axis=(0, 2))
    result = dict(duration=len(pcm)/rate, sample_rate=rate, channels=pcm.shape[1],
                  peak=float(np.max(abs(pcm))), rms=float(np.sqrt(np.mean(pcm**2, dtype=float))),
                  zcr=float(np.mean(np.diff(np.signbit(pcm), axis=0))) if len(pcm) > 1 else None,
                  centroid=None, bandwidth=None, rolloff=None, low=None, mid=None, high=None,
                  attack=None, decay=None, transient=None, loudness=None, pitch=None)
    if power.sum() > 0:
        power /= power.sum()
        freq = np.fft.rfftfreq(2048, 1/rate)
        centroid = float(power @ freq)
        result.update(centroid=centroid, bandwidth=float(np.sqrt(power @ (freq-centroid)**2)),
                      rolloff=float(freq[np.searchsorted(power.cumsum(), .85)]),
                      low=float(power[freq < 250].sum()), high=float(power[freq >= 2000].sum()),
                      mid=float(power[(freq >= 250) & (freq < 2000)].sum()))
    env = np.asarray(envelope)
    if env.max() > 0 and len(env) > 1:
        env /= env.max()
        peak = int(env.argmax())
        onset = int(np.argmax(env >= .1))
        tail = np.flatnonzero(env[peak:] <= .1)
        result.update(attack=(peak-onset)*step/rate,
                      decay=int(tail[0])*step/rate if tail.size else None,
                      transient=float(np.maximum(0, np.diff(env)).max()))
    return result


@dataclass(frozen=True)
class Material:
    asset_id: str
    name: str
    origin: str
    pack: str
    version: str
    _metadata: dict = field(repr=False, compare=False)
    features: dict = field(compare=False)
    _path: Path = field(repr=False)
    manifest_digest: str = ""

    @property
    def metadata(self):
        return copy.deepcopy(self._metadata)

    def decode(self):
        raw = _read(self._path)
        if hashlib.sha256(raw).hexdigest() != self.asset_id:
            raise MaterialError("CHECKSUM_MISMATCH", self.asset_id)
        return _decode(raw)

    def preview(self, *, start=0., end=None, playback_rate=1., reverse=False,
                gain=1., fade_in=0., fade_out=0.):
        """Produce an independent PCM16 WAV region. Times in seconds, end exclusive."""
        import numpy as np

        pcm, rate = self.decode()
        end = len(pcm)/rate if end is None else end
        if not math.isfinite(playback_rate) or not 0 < playback_rate <= 24:
            raise MaterialError("INVALID_REGION", "Invalid playback rate")
        hz = round(rate * playback_rate)
        if not (0 <= start < end <= len(pcm)/rate and 8000 <= hz <= 192000
                and 0 <= gain <= 64 and 0 <= fade_in <= 360 and 0 <= fade_out <= 360):
            raise MaterialError("INVALID_REGION", self.asset_id)
        clip = pcm[round(start*rate):round(end*rate)]
        if not len(clip):
            raise MaterialError("INVALID_REGION", "Empty region")
        if reverse:
            clip = clip[::-1]
        clip = clip * gain
        for view, seconds in ((clip, fade_in), (clip[::-1], fade_out)):
            n = min(len(view), round(seconds*hz))
            if n:
                view[:n] *= np.linspace(0, 1, n)[:, None]
        out = io.BytesIO()
        with wave.open(out, "wb") as wav:
            wav.setparams((clip.shape[1], 2, hz, 0, "NONE", ""))
            wav.writeframes(np.clip(np.rint(clip*32768), -32768, 32767).astype("<i2").tobytes())
        return out.getvalue()


def _validate_record(row, official):
    for key in ("name", "author", "source_url", "source_platform", "license", "license_url",
                "original_filename", "checksum", "imported_at", "redistribution_status", "file"):
        if not isinstance(row.get(key), str) or not row[key].strip():
            raise MaterialError("INVALID_RECORD", key)
    for key in ("source_url", "license_url", "evidence_url"):
        url = urlsplit(row[key])
        if url.scheme != "https" or not url.hostname:
            raise MaterialError("INVALID_RECORD", key)
    if not (datetime.fromisoformat(row["imported_at"].replace("Z", "+00:00")).tzinfo
            and isinstance(row["rights"], dict)
            and isinstance(row["attribution"], str)
            and all(isinstance(row.get(k), list) and all(isinstance(s, str) for s in row[k])
                    for k in ("modification_history", "tags"))
            and all(type(row["rights"][k]) is bool for k in RIGHTS)
            and re.fullmatch(r"[a-f0-9]{64}", row["checksum"])):
        raise MaterialError("INVALID_RECORD", row["name"])
    if official and not (row["license"] == "CC0-1.0"
                         and row["license_url"].rstrip("/") == "https://creativecommons.org/publicdomain/zero/1.0"
                         and row["redistribution_status"] == "reviewed"
                         and all(row["rights"][k] for k in RIGHTS[:-1])
                         and not row["rights"]["attribution_required"]):
        raise MaterialError("RIGHTS_DENIED", row["name"])


class EmbeddingProvider(Protocol):
    model: str
    version: str
    preprocessing: str

    def text(self, query: str): ...
    def audio(self, pcm, rate: int): ...


class SampleLibrary:
    """In-memory provenance index. Official trust pins come from the host only."""

    def __init__(self, *, official_digests=()):
        self._pins = frozenset(official_digests)
        self._entries = {}
        self._packs = {}
        self._vectors = {}
        self.diagnostics = []

    def _inspect(self, path, origin, pack="", version="", row=None, manifest_digest=""):
        raw = _read(path)
        digest = hashlib.sha256(raw).hexdigest()
        if row is not None and row["checksum"] != digest:
            raise MaterialError("CHECKSUM_MISMATCH", path.name)
        pcm, rate = _decode(raw)
        meta = row if row is not None else dict(original_filename=path.name)
        return Material(digest, meta.get("name", path.stem), origin, pack, version,
                        meta, _features(pcm, rate), path, manifest_digest)

    def import_file(self, path):
        path = Path(path).absolute()
        item = self._inspect(path, "private")
        self._entries[("private", path)] = item
        return item

    def scan(self, folder):
        items = []
        root = Path(folder).absolute()
        if not root.is_dir():
            raise MaterialError("MISSING", root.name)
        for path in sorted(root.rglob("*")):
            if path.suffix.lower() in (".wav", ".flac"):
                try:
                    if not path.resolve().is_relative_to(root.resolve()):
                        raise MaterialError("INVALID_PATH", path.name)
                    items.append(self.import_file(path))
                except MaterialError as exc:
                    self.diagnostics.append((path.name, exc.code))
        return items

    def load_pack(self, folder, *, version=None):
        root = Path(folder).resolve()
        raw = _read(root / "pack.json", 4*1024**2)
        digest = hashlib.sha256(raw).hexdigest()
        official = digest in self._pins
        origin = "official" if official else "third_party"
        try:
            data = json.loads(raw)
            if data["schema"] != 1 or not isinstance(data["assets"], list) or not data["assets"]:
                raise MaterialError("INVALID_PACK", "schema or assets")
            pack, revision = data["pack"], data["version"]
            if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,79}", pack) or not re.fullmatch(r"\d+\.\d+\.\d+", revision):
                raise MaterialError("INVALID_PACK", "pack or version")
            key = origin, pack, revision
            if (version is not None and revision != version) or self._packs.get(key, digest) != digest:
                raise MaterialError("VERSION_MISMATCH", pack)
            items = []
            for row in data["assets"]:
                _validate_record(row, official)
                name = row["file"]
                if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(wav|flac)", name, re.I):
                    raise MaterialError("INVALID_PATH", pack)
                items.append(self._inspect(root / name, origin, pack, revision, row, digest))
        except MaterialError:
            raise
        except (KeyError, TypeError, ValueError, AttributeError, RecursionError) as exc:
            raise MaterialError("INVALID_PACK", str(exc)) from exc
        self._packs[key] = digest
        self._entries.update({(*key, i): item for i, item in enumerate(items)})
        return items

    def resolve(self, asset_id):
        matches = [m for m in self._entries.values() if m.asset_id == asset_id]
        if not matches:
            raise MaterialError("MISSING", asset_id)
        if len(matches) > 1:
            raise MaterialError("AMBIGUOUS_SOURCE", asset_id)
        matches[0].decode()
        return matches[0]

    def search(self, query="", *, limit=8, provider: EmbeddingProvider | None = None,
               similar=None, **filters):
        """Exact metadata, inclusive feature_min/max and optional local cosine ranking."""
        import numpy as np

        if type(limit) is not int or limit < 0:
            raise ValueError("Invalid limit")
        terms = query.casefold().split()
        ranked = []
        for item in self._entries.values():
            fields = {**item.metadata, "origin": item.origin, "pack": item.pack,
                      "version": item.version, "name": item.name, "asset_id": item.asset_id}
            if not _matches(fields, item.features, filters):
                continue
            haystack = " ".join(str(fields.get(k, "")) for k in (
                "name", "original_filename", "description", "category", "tags", "material",
                "action", "author", "origin", "source_platform", "license", "pack")).casefold()
            score = sum(term in haystack for term in terms)
            ranked.append((item, score))

        def unit(vector):
            vector = np.asarray(vector, dtype=float)
            norm = np.linalg.norm(vector)
            if vector.ndim != 1 or not np.isfinite(norm) or not norm:
                raise ValueError("Invalid embedding")
            return vector/norm

        if provider is not None and (terms or similar is not None):
            def embed(item):
                key = (provider.model, provider.version, provider.preprocessing, item.asset_id)
                if key not in self._vectors:
                    self._vectors[key] = unit(provider.audio(*item.decode()))
                return self._vectors[key]
            try:
                target = embed(similar) if similar is not None else unit(provider.text(query))
                ranked = [(item, float(target @ embed(item)) + hits/max(1, len(terms)))
                          for item, hits in ranked]
            except MaterialError:
                raise
            except (ImportError, OSError, RuntimeError, ValueError):
                self.diagnostics.append(("provider", "EMBEDDING_UNAVAILABLE"))
                provider = None
        if provider is None:
            if similar is not None:
                raise MaterialError("EMBEDDING_UNAVAILABLE", "Similarity needs a local provider")
            ranked = [(item, hits) for item, hits in ranked if hits == len(terms)]
        ranked.sort(key=lambda pair: (-pair[1], pair[0].asset_id))
        return [item for item, _ in ranked[:limit]]


def _matches(fields, features, filters):
    for key, value in filters.items():
        feature, _, bound = key.rpartition("_")
        if bound in ("min", "max") and feature in features:
            actual = features[feature]
            if actual is None or (actual < value if bound == "min" else actual > value):
                return False
        elif key == "tag":
            if value not in fields.get("tags", []):
                return False
        elif fields.get(key, features.get(key)) != value:
            return False
    return True


class SampleSelector:
    """Seeded authoring-time selection, one draw per trigger."""
    def __init__(self, items, *, seed, weights=None, avoid_repeat=True):
        self.items = tuple(items)
        self.weights = tuple(weights) if weights is not None else (1.,)*len(self.items)
        if (len(self.items) != len(self.weights) or not all(math.isfinite(w) and w >= 0 for w in self.weights)
                or not any(self.weights)):
            raise ValueError("Expected non-negative weights with at least one positive weight")
        self._rng = random.Random(seed)
        self._last = None
        self.avoid_repeat = avoid_repeat

    def trigger(self):
        weights = [0 if self.avoid_repeat and item.asset_id == self._last else w
                   for item, w in zip(self.items, self.weights)]
        choice = self._rng.choices(self.items, weights if any(weights) else self.weights)[0]
        self._last = choice.asset_id
        return choice
