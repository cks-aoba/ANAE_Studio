"""Bounded acoustic evidence from the rendered timeline, independent of scene names."""
import math
from .acoustic_review import RATE, _db


def stages(pcm, plan):
    spans = []
    for stage in (plan or {}).get("timeline") or []:
        start, end = stage.get("startSeconds"), stage.get("endSeconds")
        if isinstance(start, (int, float)) and isinstance(end, (int, float)) and end > start >= 0:
            spans.append((start, end, stage.get("stageId")))
    if not spans:
        spans = [(i, i+1, None) for i in range(math.ceil(len(pcm)/RATE))]
    result = []
    for start, end, key in spans[:12]:
        a, b = int(start*RATE), min(len(pcm), int(end*RATE))
        if b <= a:
            continue
        data = pcm[a:b]
        power = sum(x*x for x in data)
        peak = max(map(abs, data))
        rms = math.sqrt(power/len(data))
        result.append(dict(stage=key, seconds=[a/RATE, b/RATE], rmsDbfs=_db(rms/32768),
                           crestDb=_db(peak/rms) if rms else None))
    return result


def feedback_context(graph, ids, catalog, plan, measured):
    from .acoustic_review import describe
    modules = {n["moduleId"] for n in graph["nodes"] if n["id"] in ids}
    limits = {m["id"]: {p["id"]: [p.get("minimum"), p.get("maximum"), p.get("unit"),
                                     p.get("automatable")] for p in m.get("parameters", [])}
              for m in catalog if m["id"] in modules}
    paths = [[e["from"]["nodeId"], e["to"]["nodeId"], e["to"]["portId"]]
             for e in graph["connections"] if e["from"]["nodeId"] in ids and e["to"]["nodeId"] in ids]
    return {"paths": paths, "ranges_min_max_unit_automatable": limits,
            "phases": (measured or {}).get("phases", []),
            "measurements": describe(measured, detailed=True) if measured else ""}
