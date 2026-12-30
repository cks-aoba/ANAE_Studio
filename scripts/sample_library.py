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


def cache_pcm(out, pcm):
    raw = np.round(np.clip(pcm, -1, 1)*32767).astype("<i2").tobytes()
    digest = hashlib.sha256(raw).hexdigest()
    target = out/(digest+".pcm")
    if not target.exists():
        with target.open("xb") as stream:
            stream.write(raw)
    if target.is_symlink() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
        raise ValueError("Corrupt cached PCM")
    return digest


def publish_index(out, manifest, pool):
    import tempfile
    if not pool:
        raise ValueError("No screened recordings; keeping existing index")
    data = dict(version=2, sources=manifest, windows=[vars(s) for s in pool])
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
    if len(raw) > 32*1024**2:
        raise ValueError("Index exceeds Studio limit")
    with tempfile.NamedTemporaryFile(dir=out, delete=False) as stream:
        stream.write(raw)
    Path(stream.name).replace(out/"index.json")
    print(len(manifest), len(pool))


def build_packs(folders, out, approved=()):
    from anae import SampleLibrary
    pins = json.loads(Path(__file__).with_name("official-samples.json").read_text("utf8"))
    library = SampleLibrary(official_digests=pins["manifests"])
    manifest, pool = {}, []
    out.mkdir(parents=True, exist_ok=True)
    for folder in folders:
        items = library.load_pack(folder)
        for item in items:
            row = item.metadata
            rights = row["rights"]
            if ((item.origin != "official" and item.manifest_digest not in approved)
                    or row["redistribution_status"] != "reviewed"
                    or not all(rights[k] for k in ("modify", "embed", "commercial",
                                                   "redistribute_original", "distribute_derivative"))
                    or rights["attribution_required"]):
                raise ValueError(f"Unapproved source: {item.asset_id}")
            key = item.asset_id
            record = dict(pack=item.pack, version=item.version, origin=item.origin,
                          manifest=item.manifest_digest, record=row)
            if key in manifest:
                manifest[key]["provenance"].append(record)
                continue
            pcm, rate = item.decode()
            mono = pcm.mean(axis=1)
            clips = list(scan(key, mono, rate))
            if clips:
                pool.extend(clips)
                manifest[key] = dict(rate=rate, digest=cache_pcm(out, mono), sha256=key,
                                     provenance=[record])
    publish_index(out, manifest, pool)


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--pack", type=Path, action="append")
    parser.add_argument("--approved-digest", action="append", default=[])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.pack:
        if not args.out:
            parser.error("Specify --out for pack indexes")
        return build_packs(args.pack, args.out, args.approved_digest)
    root = Path("work/m3-05s")
    out = args.out or root/"studio-library"
    out.mkdir(parents=True, exist_ok=True)
    files, report = collect(Path("docs/research/m3-05s/recordings.csv"),
                            root/"research", root/"sample-cache")
    pool, sources = index(files)
    manifest = {}
    for key, (path, rate, row) in sources.items():
        pcm, _, _ = decode(path, length=360*rate)
        digest = cache_pcm(out, pcm)
        manifest[key] = dict(rate=rate, digest=digest, **{
            k: row[k] for k in ("creator", "title", "license", "origin_page_url",
                                "license_evidence_url", "download_url", "sha256")})
    publish_index(out, manifest, pool)


if __name__ == "__main__":
    main()
