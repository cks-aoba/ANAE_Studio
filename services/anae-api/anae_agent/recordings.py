"""Host-only recording resolution. No model-provided paths, ids or bytes."""
import array
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import wave

from .sample_search import Slice, assign, alternatives
from .soundplan import SoundPlanError
from .programming import ProgrammingError

GUIDE = """
可按声层自由混用真实录音和合成。真实材料的微小变化、摩擦与复杂激励优先考虑录音，
精确音高、动态控制可用合成。按听觉需求选材，不受原物体类别限制。最多四个录音源。
在 layers[].nodes 里使用 anae.sample-player@0.2.0，输出 audioOut，
parameters 为 {"sampleId":1,"loop":0}，另在节点同级加 sampleTarget，
例如 "sampleTarget":{"attack":0.8,"brightness":0.2,"motion":0.4,"speed":0.7}。
前三项均为0到1，依次表示前100ms能量上升、变速后2kHz以上能量占比、短时包络波动。
可在 sampleTarget 中另加 flatness（0到1），低值找有音高的窄带纹理，高值找噪声质感。
speed 为0.5到1.5倍，音高随速度变化。每段最长0.6秒再变速，默认从零时播放。
用下游增益包络、滤波和混音塑形，持续纹理可设loop为1，避免明显重复。
在 designNote 中说明选材依据和加工。不要提供文件名、路径、URL或资产数据。
"""


def library():
    root = os.getenv("ANAE_SAMPLE_LIBRARY")
    if os.getenv("ANAE_SOUND_DESIGN") != "off" and root and (Path(root) / "index.json").is_file():
        return Path(root)
    return None


def extract(body, root):
    """Consume private planner hints before strict public SoundPlan validation."""
    requests = {}
    if not isinstance(body, dict) or not isinstance(body.get("layers"), list):
        return requests
    for layer in body["layers"]:
        if not isinstance(layer, dict) or not isinstance(layer.get("nodes"), list):
            continue
        for node in layer["nodes"]:
            if not isinstance(node, dict) or node.get("moduleId") != "anae.sample-player":
                continue
            target = node.pop("sampleTarget", None)
            keys = ("attack", "brightness", "motion", "speed")
            if isinstance(target, dict) and "flatness" in target:
                keys = (*keys[:-1], "flatness", "speed")
            if (not root or len(requests) >= 4 or not isinstance(node.get("nodeId"), str)
                    or not isinstance(target, dict) or set(target) != set(keys)
                    or any(type(target[k]) not in (int, float) for k in keys)
                    or not all(0 <= target[k] <= 1 for k in keys[:-1])
                    or not .5 <= target["speed"] <= 1.5):
                raise SoundPlanError("PLAN_INVALID", "录音库不可用或选材目标无效，请检查 sampleTarget 或改用合成。")
            requests[node["nodeId"]] = tuple(target[k] for k in keys)
    return requests


def excerpt(root, source, clip, speed):
    digest, rate = source["digest"], source["rate"]
    if not re.fullmatch("[a-f0-9]{64}", digest) or not 8000 <= rate <= 96000:
        raise ValueError
    path = root / (digest + ".pcm")
    if path.is_symlink() or path.stat().st_size > 2*360*rate:
        raise ValueError
    data = path.read_bytes()
    if (hashlib.sha256(data).hexdigest() != digest or clip.start < 0
            or not rate//20 <= clip.length <= rate or 2*(clip.start+clip.length) > len(data)):
        raise ValueError
    x = array.array("h", data[2*clip.start:2*(clip.start+clip.length)])
    if sys.byteorder != "little":
        x.byteswap()
    mean = sum(x)/len(x)
    gain = 16000 / max(1, max(x)-mean, mean-min(x))
    # Change playback rate in the embedded WAV, leaving resampling to the engine.
    hz = round(rate*speed)
    for i, value in enumerate(x):
        fade = min(1, i/(.002*hz), (len(x)-1-i)/(.02*hz))
        x[i] = round((value-mean)*gain*fade)
    if sys.byteorder != "little":
        x.byteswap()
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setparams((1, 2, hz, 0, "NONE", ""))
        wav.writeframes(x.tobytes())
    return out.getvalue(), hz, len(x)/hz


def _bundle(root, data, requests, selected, cache):
    assets, bindings = [], {}
    for (node, target), clip in zip(requests.items(), selected):
        cache_key = (clip.source, clip.start, clip.length, target[-1])
        if cache_key in cache:
            asset, binding = cache[cache_key]
            assets.append(asset)
            bindings[node] = binding
            continue
        source = data["sources"][clip.source]
        wav, rate, duration = excerpt(root, source, clip, target[-1])
        key = hashlib.sha256(wav).hexdigest()
        name = f"{source['sha256'][:12]}-{clip.start}-{clip.length}-{target[-1]:g}x.wav"
        assets.append({"type": "asset.put", "asset": {
            "assetId": key, "name": name, "mimeType": "audio/wav",
            "bytes": base64.b64encode(wav).decode("ascii")}})
        bindings[node] = dict(assetId=key, name=name, channels=1,
                              sampleRate=rate, durationSeconds=duration)
        cache[cache_key] = assets[-1], bindings[node]
    return assets, bindings


_LIBRARY_ERRORS = (OSError, ValueError, KeyError, TypeError, OverflowError, AttributeError)


def candidates(root, requests):
    """Yield the original selection first, then at most two local substitutions."""
    from itertools import islice
    try:
        index = root / "index.json"
        if index.stat().st_size > 32*1024**2:
            raise ValueError
        data = json.loads(index.read_text(encoding="utf8"))
        if data["version"] != 2:
            raise ValueError
        pool = [Slice(**s) for s in data["windows"]]
        targets = [v[:-1] for v in requests.values()]
        speeds = [v[-1] for v in requests.values()]
        selected = assign(pool, targets, speeds=speeds)
        if not selected:
            raise ValueError
    except _LIBRARY_ERRORS:
        raise ProgrammingError("DRAFT_FAILED", "本地音库损坏或可用录音不足，请重建音库或使用合成。") from None

    cache = {}
    try:
        initial = _bundle(root, data, requests, selected, cache)
    except _LIBRARY_ERRORS:
        raise ProgrammingError("DRAFT_FAILED", "首选录音缺失、校验失败或区域无效，请检查本地采样包并重建索引。") from None
    yield initial, 0.
    for clips, extra in islice(alternatives(pool, selected, targets, speeds), 2):
        yield _try_bundle(root, data, requests, clips, cache), extra


def _try_bundle(root, data, requests, clips, cache):
    try:
        return _bundle(root, data, requests, clips, cache)
    except _LIBRARY_ERRORS:
        return None


def resolve(root, requests):
    for bundle, _ in candidates(root, requests):
        if bundle:
            return bundle
    raise ProgrammingError("DRAFT_FAILED", "未找到完整可用的采样组合。")


def commit(session, operations, bundle, **kwargs):
    assets, bindings = bundle
    doc = session.read_document()
    known = {a["assetId"] for a in doc.get("assets") or []}
    edits = [{"type": "graph.apply", "command": session.build_command(operations)}]
    for item in assets:
        key = item["asset"]["assetId"]
        if key not in known:
            edits.append(item)
            known.add(key)
    edits.append({"type": "metadata.set", "sampleBindings": {
        **(doc.get("sampleBindings") or {}), **bindings}})
    return session.commit_operations(edits, **kwargs)
