"""Compare local mixes with the same graph. Never send audio to a provider."""
import math
import time

from . import acoustic_review, recordings
from .programming import ProgrammingError


def _cost(info, goals):
    # A 6 dB peak error and a factor-of-two rise-time error each cost one.
    loss = 0.
    if "peakDbfs" in goals:
        loss += abs(info["peak_db"] - goals["peakDbfs"]) / 6
    if "attackMs" in goals and info.get("rise_ms") is not None:
        loss += abs(math.log2((info["rise_ms"]+5)/(goals["attackMs"]+5)))
    return loss


def _lost_activity(before, after):
    # Windows are evidence of activity, not a semantic action count.
    if acoustic_review.loses_stage(before, after):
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


def select(sdk, document, operations, graph, plan, library, targets, cancel):
    goals = plan.get("targets") or {}
    deadline = time.monotonic() + 6
    options = recordings.candidates(library, targets)
    winner = None
    baseline = None
    count = 0
    for index in range(3):
        if cancel is not None and cancel.is_set():
            raise ProgrammingError("CANCELLED", "已取消本地选材。")
        if index and (time.monotonic() >= deadline or
                      acoustic_review.duration(plan) > acoustic_review.MAX_SECONDS):
            break
        option = next(options, None)
        if option is None:
            break
        bundle, extra = option
        if not bundle:
            continue
        session = sdk.create_session(document)
        if not session.get("ok"):
            continue
        temp = session["value"]
        try:
            applied = recordings.commit(temp, operations, bundle)
            if not applied.get("ok") or temp.read_graph() != graph:
                continue
            candidate = temp.read_document()
        finally:
            sdk.close_session(temp.session_id)
        info = acoustic_review.review(sdk, candidate, plan, cancel)
        if not info:
            continue
        count += 1
        if not info["energy"] or info["full_scale"]:
            continue
        if baseline is None:
            baseline = info
        elif _lost_activity(baseline, info):
            continue
        cost = _cost(info, goals) + 10*extra
        if winner is None or cost + .1 < winner[0]:
            winner = cost, bundle, candidate, index, info
        if not ({"peakDbfs", "attackMs"} & goals.keys()) or winner[0] <= .1:
            break
    if cancel is not None and cancel.is_set():
        raise ProgrammingError("CANCELLED", "已取消本地选材。")
    if winner is None:
        raise ProgrammingError("DRAFT_FAILED", "没有可用的采样混音，请检查音库、静音、触发时间和满幅风险。")
    _, bundle, candidate, index, selected = winner
    decision = "已替换一个声源" if index else "保留首选录音"
    note = f"本地测量了 {count} 份混音，{decision}。"
    if index and baseline is not selected:
        note += (f"混音上升时间估计从 {baseline['rise_ms']:.1f} 变为 {selected['rise_ms']:.1f} 毫秒，"
                 f"峰值从 {baseline['peak_db']} 变为 {selected['peak_db']} dBFS。")
    return bundle, candidate, note
