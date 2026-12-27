"""Read-only, bounded evidence for draft review. No audio leaves the host."""
import array
import io
import math
import os
import sys
import time
import wave
from statistics import median

RATE = 48000
MAX_SECONDS = 10
MAX_BRANCHES = 4


def _db(ratio):
    return round(20 * math.log10(max(1e-6, ratio)), 1)


def texture(pcm):
    """Proxy bands only. Ignore common silence and near-constant envelopes."""
    hop = RATE // 100
    alpha = 1 - math.exp(-2 * math.pi * 1500 / RATE)
    state = 0.0
    rows = []
    for i in range(0, len(pcm) - hop + 1, hop):
        low = high = total = 0.0
        for sample in pcm[i:i+hop]:
            state += alpha * (sample - state)
            low += state * state
            high += (sample - state) ** 2
            total += sample * sample
        rows.append((math.sqrt(total), math.sqrt(low), math.sqrt(high)))
    if len(rows) < 10:
        return {}
    ceiling = max(row[0] for row in rows)
    active = [r for r in rows if r[0] > ceiling * 10 ** (-36/20)]
    if len(active) < 10:
        return {}
    levels, low, high = zip(*active)
    ordered = sorted(levels)
    result = {"contrast": _db(ordered[int(.9*len(levels))] / ordered[int(.1*len(levels))]),
              "active_pct": round(100*len(active)/len(rows))}
    vectors = []
    for band in (low, high):
        mean = sum(band)/len(band)
        centered = [v - mean for v in band]
        length = math.sqrt(sum(v*v for v in centered))
        if mean < ceiling * .001 or length <= .01 * mean * math.sqrt(len(band)):
            return result
        vectors.append([v / length for v in centered])
    result["correlation"] = round(sum(a*b for a,b in zip(*vectors)), 2)
    return result


def measure(wav):
    with wave.open(io.BytesIO(wav)) as reader:
        if (reader.getsampwidth(), reader.getnchannels(), reader.getframerate()) != (2, 1, RATE):
            raise ValueError("Expected mono PCM16 at 48 kHz")
        frames = reader.getnframes()
        if not 0 < frames <= RATE * MAX_SECONDS:
            raise ValueError("Invalid frame count")
        pcm = array.array("h", reader.readframes(frames))
    if sys.byteorder != "little":
        pcm.byteswap()
    if len(pcm) != frames:
        raise ValueError("Truncated render")
    hop = RATE // 100
    levels, energy = [], 0
    for i in range(0, frames, hop):
        block = pcm[i:i + hop]
        ss = sum(v*v for v in block)
        energy += ss
        levels.append(math.sqrt(ss / len(block)))
    threshold = max(levels) * 10 ** (-36 / 20)
    windows = []
    for i, value in enumerate(levels):
        if value <= threshold:
            continue
        start = i * hop
        end = min(start + hop, frames)
        if windows and start - windows[-1][1] < 6 * hop:
            windows[-1][1] = end
        else:
            windows.append([start, end])
    middle = median(levels)
    mad = median(abs(v - middle) for v in levels)
    limit = max(middle + 4 * mad, threshold)
    # Loud-frame clusters describe envelope contrast, not physical events.
    bursts = sum(v > limit and (i == 0 or levels[i-1] <= limit)
                 for i, v in enumerate(levels))
    peak = max(map(abs, pcm))
    # Time from -20 dB to -3 dB on the first rise, excluding leading silence.
    rise = None
    if peak:
        first = next(i for i, x in enumerate(pcm) if abs(x) >= peak*.1)
        high = next(i for i, x in enumerate(pcm) if abs(x) >= peak*.708)
        rise = (high-first)*1000/RATE
    return pcm, dict(seconds=frames/RATE, energy=energy, peak=peak, rise_ms=rise,
                     rms_db=_db(math.sqrt(energy/frames)/32768),
                     peak_db=_db(peak/32768), bursts=bursts,
                     windows=[(a/RATE, b/RATE) for a, b in windows],
                     full_scale=any(v in (-32768, 32767) for v in pcm))


def _render(sdk, document, seconds, cancel, deadline, muted=None):
    created = sdk.create_session(document)
    if not created.get("ok"):
        return None
    temp = created["value"]
    try:
        if muted:
            # Disconnect just this mixer input in the disposable SDK session.
            # Shared sources may still feed other paths.
            result = temp.apply_operations([
                {"type": "connection.remove", "connectionId": muted}])
            if not result.get("ok"):
                return None
        result = temp.render(durationSeconds=seconds, sampleRate=RATE, channels=1,
                             cancel=lambda: time.monotonic() >= deadline or (cancel is not None and cancel.is_set()))
        if result.get("ok"):
            return result["value"]["wav"]
    finally:
        sdk.close_session(temp.session_id)
    return None


def _branches(graph):
    mixers = {n["id"] for n in graph.get("nodes", []) if n.get("moduleId") == "anae.mixer"}
    for edge in graph.get("connections", []):
        dest = edge["to"]
        if dest["nodeId"] in mixers and dest["portId"].startswith("in"):
            yield edge["from"]["nodeId"], edge["id"]


def loses_stage(before, after):
    """Reject automatic changes that completely erase a previously active stage."""
    for a, b in zip(before.get("phases", []), after.get("phases", [])):
        if (a["seconds"] == b["seconds"] and a["rmsDbfs"] > -60
                and b["crestDb"] is None):
            return True
    return False


def loses_activity(before, after):
    # Windows are evidence of activity, not a semantic action count.
    if loses_stage(before, after):
        return True
    # Both lists are chronological and disjoint. Consume each match once
    # so one sustained sound cannot stand in for multiple separated bursts.
    remaining = iter(after["windows"])
    for start, end in before["windows"]:
        for a, b in remaining:
            if b <= start:
                continue
            if a >= end:
                return True
            break
        else:
            return True
    return False


def revision_rejection(before, after):
    if not after:
        return "未能完成修订版的音频测量"
    if not after["peak"]:
        return "修订版预览全程静音"
    if after["full_scale"]:
        return "修订版预览达到满幅，存在削波风险"
    if loses_activity(before, after):
        return "修订版未保留初稿中的声音阶段或分离的发声片段"
    return ""


def duration(plan):
    plan = plan or {}
    intent = plan.get("intent") or {}
    if intent.get("designType") == "procedural":
        preview = (plan.get("procedural") or {}).get("previewSeconds")
        if preview:
            return float(preview)
    return float(intent.get("durationSeconds") or 3)


def review(sdk, document, plan, cancel=None, *, branches=False, preview=None):
    """Use disposable SDK sessions only. Skip unavailable evidence, never invent it."""
    if not document or os.getenv("ANAE_SOUND_DESIGN", "on") == "off":
        return None
    deadline = time.monotonic() + 3
    try:
        if cancel is not None and cancel.is_set():
            return None
        seconds = min(MAX_SECONDS, duration(plan))
        if not 0 < seconds <= MAX_SECONDS:
            return None
        wav = _render(sdk, document, seconds, cancel, deadline)
        if not wav:
            return None
        pcm, info = measure(wav)
        from .phase_review import stages
        info["phases"] = stages(pcm, plan)
        info["differences"] = {}
        if branches and info["energy"] and time.monotonic() < deadline:
            info.update(texture(pcm))
            for _, wire in list(_branches(document["graph"]))[:MAX_BRANCHES]:
                if time.monotonic() >= deadline or (cancel is not None and cancel.is_set()):
                    break
                try:
                    raw = _render(sdk, document, seconds, cancel, deadline, wire)
                except Exception:
                    continue
                if raw:
                    quiet, _ = measure(raw)
                    if len(quiet) == len(pcm):
                        delta = sum((x-y)**2 for x, y in zip(pcm, quiet))
                        info["differences"][wire] = _db(math.sqrt(delta/info["energy"]))
        if preview is not None:
            preview.append(wav)
        return info
    except Exception:
        # Measurement is optional; rendering issues must not destroy a valid draft.
        return None


def describe(info, *, detailed=False):
    if not info:
        return ""
    prefix = f"实测前 {info['seconds']:g} 秒"
    if not info["peak"]:
        return prefix + "为数字静音，检查触发、增益和输出路径。"
    windows = info["windows"]
    line = (f"{prefix}，采样峰值 {info['peak_db']} dBFS，RMS {info['rms_db']} dBFS，"
            f"检测到 {len(windows)} 段活动")
    if len(windows) <= 4:
        line += "（" + "、".join(f"{a:g}–{b:g} 秒" for a, b in windows) + "）"
    if info["full_scale"]:
        line += "，采样触及满幅，请检查余量"
    if detailed:
        line += (f"。10 ms 窗，低于最强窗 36 dB 且至少 60 ms 才分段。"
                 f"高于中位数加四倍绝对中位差及活动门限的连续窗共 {info['bursts']} 组。"
                 "活动区间不等于实际动作次数。")
        if "contrast" in info:
            line += (f"活动窗占比 {info['active_pct']}%，活动窗 RMS 的 P90 与 P10 "
                     f"相差 {info['contrast']} dB。")
        if "correlation" in info:
            line += (f"约 1.5 kHz 一阶低通与残差在活动窗内的 RMS 相关系数 "
                     f"{info['correlation']}，频带有重叠。")
        if info["differences"]:
            line += "逐条断开混音器输入连线后输出差分相对全混音 RMS（dB，下限 -120）：" + str(info["differences"])
            line += "。差分包含总线响应，仅作排查线索，不能断言可听性。"
    return line
