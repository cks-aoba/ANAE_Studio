"""Build a portable local PCM library from screened recordings."""
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import numpy as np
import soundfile as sf
from anae_agent.sample_search import scan

from sample_intake import collect


def vorbis_stream(data):
    # Wikimedia Ogg files can carry a separate Skeleton index stream.
    offset, serial = 0, None
    pages = []
    while offset < len(data):
        header = data[offset:offset+27]
        if len(header) != 27 or header[:4] != b"OggS":
            raise ValueError("Invalid Ogg page")
        start = offset+27+header[26]
        end = start+sum(data[offset+27:start])
        if end > len(data):
            raise ValueError("Truncated Ogg page")
        if serial is None and data[start:start+7] == b"\x01vorbis":
            serial = header[14:18]
        if header[14:18] == serial:
            pages.append(data[offset:end])
        offset = end
    return io.BytesIO(b"".join(pages))


def decode(path, start=0, length=None):
    raw = path.read_bytes()
    stream = vorbis_stream(raw) if raw.startswith(b"OggS") else io.BytesIO(raw)
    with sf.SoundFile(stream) as f:
        if not (8000 <= f.samplerate <= 96000 and f.channels <= 2 and 0 < f.frames <= 360*f.samplerate):
            raise ValueError("unsupported audio dimensions")
        f.seek(start)
        frames = min(f.frames-start, length or f.samplerate*30)
        return f.read(frames, always_2d=True).mean(axis=1), f.samplerate, f.frames



def index(files):
    pool, sources = [], {}
    for row,path,entry in files:
        key = row["candidate_id"]
        try:
            clips, offset = [], 0
            while True:
                mono, rate, total = decode(path, offset)
                clips.extend(replace(c, start=c.start+offset) for c in scan(key, mono, rate))
                offset += len(mono)
                if offset >= total or not len(mono):
                    break
            if not clips:
                raise ValueError("no usable windows")
            entry["windows"] = len(clips)
            pool.extend(clips)
            sources[key] = path, rate, row
        except (ValueError,RuntimeError,OSError) as exc:
            entry["reason"] = str(exc)
    return pool, sources


if __name__ == "__main__":
    root = Path("work/m3-05s")
    out = root/"studio-library"
    out.mkdir(exist_ok=True)
    files, report = collect(Path("docs/research/m3-05s/recordings.csv"),
                            root/"research", root/"sample-cache")
    pool, sources = index(files)
    if not pool:
        raise ValueError("No screened recordings; keeping existing index")
    manifest = {}
    for key, (path, rate, row) in sources.items():
        pcm, _, _ = decode(path, length=360*rate)
        raw = np.round(np.clip(pcm, -1, 1)*32767).astype("<i2").tobytes()
        digest = hashlib.sha256(raw).hexdigest()
        target = out/(digest+".pcm")
        if not target.exists():
            target.write_bytes(raw)
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError("Corrupt cached PCM")
        manifest[key] = dict(rate=rate, digest=digest, **{
            k: row[k] for k in ("creator", "title", "license", "origin_page_url",
                                "license_evidence_url", "download_url", "sha256")})
    data = dict(version=2, sources=manifest, windows=[vars(s) for s in pool])
    tmp = out/"index.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
    tmp.replace(out/"index.json")
    print(len(manifest), len(pool))
