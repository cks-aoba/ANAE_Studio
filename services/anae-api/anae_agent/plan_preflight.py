"""Preflight of model-authored one-shot plans, before host identity binding."""
from copy import deepcopy

from . import soundplan

_CONTINUOUS = {"anae.sine", "anae.triangle", "anae.sawtooth", "anae.square",
               "anae.white-noise", "anae.pink-noise", "anae.fm"}
_FILTERS = {"anae.lowpass", "anae.highpass", "anae.bandpass", "anae.notch"}


def capabilities(catalog):
    """Derive usable modulation targets from this host, not a static recipe."""
    targets = sorted({f"{entry['id']}.{port['id']}"
                      for entry in catalog if isinstance(entry, dict) and entry.get("id")
                      for port in entry.get("inputs") or []
                      if isinstance(port, dict) and port.get("kind") == "control" and port.get("id")})
    return (
        f"执行预算：全图新增节点≤{soundplan.MAX_NODES_TOTAL}，连接≤{soundplan.MAX_CONNECTIONS}，"
        f"包络≤{soundplan.MAX_ENVELOPES}，每条≤{soundplan.MAX_ENVELOPE_POINTS}点。"
        "每个输入端口只接一个源，多路音频先用 mixer 分别接 in1、in2 等。gate 开关不能同时触发。noise-burst 没有 trigger。"
        "独立短峰若每次使用起、峰、落三个点，要预留静音边界；超限时减少细节或分配到独立支路。"
        "参数可写包络不代表可接控制线。当前控制输入：" + ("、".join(targets) or "无") +
        "。无事件输入的声源不能用事件线重新触发。用目录中真实单位，勿把衰减率当作衰减时长。"
    )


def _terminal_gain(nodes, edges, sources_allowed=_CONTINUOUS):
    """Only a private unbranched source -> filters -> gain."""
    by_id = {node["nodeId"]: node for node in nodes}
    sources = [n for n in nodes if n["moduleId"] in sources_allowed]
    if len(sources) != 1:
        return None
    node = sources[0]
    seen = set()
    while node["nodeId"] not in seen:
        key = node["nodeId"]
        seen.add(key)
        incoming = [e for e in edges if e["to"]["nodeId"] == key]
        if len(incoming) != (0 if node is sources[0] else 1):
            return None
        outgoing = [e for e in edges if e["from"]["nodeId"] == key]
        if len(outgoing) != 1:
            return None
        dest = outgoing[0]["to"]["nodeId"]
        if node["moduleId"] == "anae.gain":
            return node if len(seen) == len(nodes) and dest not in by_id else None
        if node is not sources[0] and node["moduleId"] not in _FILTERS:
            return None
        if dest not in by_id:
            return None
        node = by_id[dest]
    return None


def _check_expired_burst(layer, edges, index):
    """Detect an excitation that ends before its first gain can open."""
    nodes = layer.get("nodes") or []
    gain = _terminal_gain(nodes, edges, sources_allowed={"anae.noise-burst"})
    if not gain:
        return
    source = next(n for n in nodes if n["moduleId"] == "anae.noise-burst")
    end = source.get("parameters", {}).get("duration")
    points = gain.get("envelopes", {}).get("gain", [])
    if not end or len(points) < 2 or points[0]["timeSeconds"] != 0:
        return
    first = next((i for i, p in enumerate(points) if p["value"] > 0), None)
    if not first or points[first - 1]["timeSeconds"] < end:
        return
    opening = points[first - 1]["timeSeconds"]
    if len(nodes) > 2:
        # A filter can ring after excitation. Only flag an explicit later attack,
        # never a resonator, delay, wet return, shared chain or intentional tail.
        if (layer.get("time") or {}).get("startSeconds", 0) < opening or opening <= end:
            return
    message = (f"{source['nodeId']} 的一次激励在 {end:g} 秒结束，"
               f"{gain['nodeId']} 直到 {opening:g} 秒后才放行，无法传递原始起音。")
    raise soundplan.SoundPlanError("PLAN_INVALID", message, [{
        "severity": "error", "code": "PLAN_INVALID", "message": message,
        "path": f"$.layers[{index}].nodes[{nodes.index(gain)}].envelopes.gain",
        "repairable": True,
        "suggestion": "保留动作时刻。可用持续噪声配合短增益包络塑形；需要响尾时先激励响应体。"
    }])



def _anchor(points, start):
    # Preserve explicit pre-roll and avoid hard cuts at already nonzero points.
    if not points or points[0]["timeSeconds"] > start:
        return None
    early = [p for p in points if p["timeSeconds"] <= start]
    if any(p["value"] != 0 for p in early):
        return None
    if not any(p["value"] > 0 for p in points):
        return None
    anchors = []
    if points[0]["timeSeconds"] > 0:
        anchors.append({"timeSeconds": 0.0, "value": 0.0})
    if early[-1]["timeSeconds"] < start and points[len(early)]["value"] > 0:
        anchors.append({"timeSeconds": start, "value": 0.0})
    if not anchors:
        return None
    return sorted(points + anchors, key=lambda point: point["timeSeconds"])


def validate_generated(body, *, catalog, graph, changes=None):
    """Validate before and after adjustment. Never touch a saved plan or graph."""
    from . import plan_wiring
    plan = soundplan.validate_plan(body, catalog=catalog, graph=graph, _preflight=True)
    if plan_wiring.normalize(plan, catalog, graph):
        body = plan
        if changes is not None:
            changes.append("routing")
    plan = soundplan.validate_plan(body, catalog=catalog, graph=graph)
    if plan["intent"]["designType"] != "oneshot":
        return plan
    revised = None
    for index, layer in enumerate(plan["layers"]):
        _check_expired_burst(layer, plan.get("connections") or [], index)
        timing = layer.get("time") or {}
        start = timing.get("startSeconds", 0)
        if not start or timing.get("loop"):
            continue
        nodes = layer.get("nodes") or []
        gain = _terminal_gain(nodes, plan.get("connections") or [])
        if not gain:
            continue
        consumer = next(e["to"]["nodeId"] for e in plan["connections"]
                        if e["from"]["nodeId"] == gain["nodeId"])
        if not any(n["nodeId"] == consumer and n["moduleId"] == "anae.mixer"
                   for n in plan.get("sharedNodes") or []):
            continue
        points = _anchor((gain.get("envelopes") or {}).get("gain"), start)
        if not points:
            continue
        if revised is None:
            revised = deepcopy(body)
        target = next(n for n in revised["layers"][index]["nodes"]
                      if n["nodeId"] == gain["nodeId"])
        target["envelopes"]["gain"] = points
    if revised is None:
        return plan
    # In particular, overflowing the point budget triggers normal plan repair.
    return soundplan.validate_plan(revised, catalog=catalog, graph=graph)
