"""SoundPlan v1: sound-design plan contract, host validation and graph mapping.

A SoundPlan is the *design intent* behind a sound program: what the sound should
be, which logical layers realise it, how it behaves in time, which controls it
exposes, and which candidate DSP nodes the build must contain. It is **not** a
second source of truth for the project: the project document stays authoritative,
and a plan only ever describes a *proposal* bound to one base revision.

Responsibilities split:

* the model authors the design (layers, acoustic targets, dynamic behaviour);
* the host owns identity, schema version, revisions, status and run wiring
  (:func:`bind_host_identity`);
* the host validates shape, units, ranges, uniqueness, references, module and
  parameter existence, locks and budget *before* any graph work happens
  (:func:`validate_plan`);
* the host projects the plan into the restricted operation vocabulary
  (:func:`plan_operations`) and checks that the model's own operations really
  implement it (:func:`check_operation_conformance`);
* the host verifies the *built* candidate graph against the plan
  (:func:`map_plan_to_graph`) and degrades any capability claim the SDK does not
  actually have (:func:`capability_support`).

This module has no FastAPI/agent imports so it is unit-testable on its own.
Everything here is additive to SoundGraph: no graph field changes.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

# ---------------------------------------------------------------------------
# Version and identity
# ---------------------------------------------------------------------------

SCHEMA_VERSION = "1.0"
CONTRACT = "anae-sound-plan/1"
PLAN_ID_PATTERN = re.compile(r"^plan-[0-9a-f]{16}$")
PLAN_REVISION_MIN = 1

#: The plan lifecycle. ``validated`` is the only state a build may start from.
PLAN_STATUSES = ("validated", "applied", "discarded", "expired")
#: Statuses that were produced by the host without a successful validation.
PLAN_REJECTED_STATUSES = ("rejected", "cancelled")

#: Outcome of comparing a plan layer with the built candidate graph.
MAPPING_STATUSES = ("implemented", "partial", "missing", "unsupported")
#: What the host can really wire today, per dynamic-control feature.
SUPPORT_LEVELS = ("wired", "partial", "unsupported")

#: Numerical slack when comparing a planned value with the built one. The plan
#: states design values, so a build that lands within this tolerance counts as
#: the same value; anything beyond it is a real difference, not a rounding note.
PARAMETER_TOLERANCE = 1e-6
ENVELOPE_TIME_TOLERANCE = 1e-6
ENVELOPE_VALUE_TOLERANCE = 1e-6

DESIGN_TYPES = ("oneshot", "procedural")
CONSTRAINT_KINDS = ("hard", "soft")
CONSTRAINT_SOURCES = ("user", "model")
RELATION_KINDS = ("feeds", "layers", "modulates", "decorates", "shares-bus")
PITCH_MOTIONS = ("steady", "rising", "falling", "oscillating", "random")
ENVELOPE_SHAPES = ("percussive", "sustained", "swell", "gate", "custom")
SPACE_KINDS = ("dry", "room", "hall", "outdoor", "custom")
RANDOM_KINDS = ("none", "seeded")
CONTROL_KINDS = ("continuous", "event", "state")
PARAMETER_UNITS = ("Hz", "s", "dB", "dBFS", "linear", "ratio", "semitone",
                   "unitless", "percent", "meters")

# ---------------------------------------------------------------------------
# Budgets. A plan that needs more operations than MAX_OPERATIONS is rejected
# before a single graph edit is attempted; these bounds sum to less than the
# 128-operation batch cap so a legal plan always fits one batch.
# ---------------------------------------------------------------------------

MAX_LAYERS = 8
MAX_SHARED_NODES = 8
MAX_NODES_PER_LAYER = 12
MAX_NODES_TOTAL = 40
MAX_CONNECTIONS = 56
MAX_ENVELOPES = 24
MAX_ENVELOPE_POINTS = 32
MAX_TIMELINE_STAGES = 12
MAX_CONTROLS = 12
MAX_CONTROL_LINKS = 8
MAX_RELATIONS = 8
MAX_CONSTRAINTS = 12
MAX_ASSUMPTIONS = 8
MAX_CANDIDATE_MODULES = 12
MAX_PROJECTED_OPERATIONS = 128
MAX_PLAN_BYTES = 192 * 1024
MAX_TEXT = 4_000
MAX_REQUEST_TEXT = 4_000

_ID_PATTERN = re.compile(r"^[a-z][a-z0-9-]{1,31}$")
_NODE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_CONNECTION_ID_PATTERN = _NODE_ID_PATTERN
_MODULE_KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*@[0-9A-Za-z][0-9A-Za-z.+-]*$")

_TOP_KEYS = {
    "schemaVersion", "planId", "planRevision", "createdAt", "project",
    "conversationId", "requestId", "taskId", "runId", "baseGraphRevision",
    "baseDefinitionRevision", "draftId", "appliedRevision", "appliedAt",
    "status", "model", "intent", "targets", "layers", "sharedNodes",
    "connections", "output", "timeline", "controls", "constraints",
    "procedural", "support", "diagnostics", "mapping",
}
_PROJECT_KEYS = {"sessionId", "graphId", "fileName"}
_MODEL_KEYS = {"model", "provider", "route", "latencyMs", "usage",
               # M3-04a: providers mark deterministic mock numbers, and the plan
               # keeps that flag so no UI can present them as a real bill.
               "synthetic",
               # M3-05a: the effective generation parameters of this call.
               "params"}
_USAGE_KEYS = {"inputTokens", "outputTokens", "totalTokens", "reasoningTokens"}
_INTENT_KEYS = {
    "summary", "requestText", "designType", "durationSeconds", "sources",
    "material", "physicalBehavior", "useCase", "style", "spatial",
    "constraints", "assumptions",
}
_CONSTRAINT_KEYS = {"kind", "text", "source"}
_ASSUMPTION_KEYS = {"field", "value", "reason"}
_TARGET_KEYS = {
    "fundamentalHz", "pitchMotion", "pitchRangeSemitones", "spectrum",
    "noiseRatio", "inharmonicity", "attackMs", "decayMs", "sustainMs",
    "releaseMs", "peakDbfs", "distanceMeters", "space", "randomness",
}
_SPECTRUM_KEYS = {"lowHz", "highHz", "centroidStartHz", "centroidEndHz"}
_SPACE_KEYS = {"kind", "wetRatio"}
_RANDOM_KEYS = {"kind", "seed", "timingJitterMs", "levelJitterDb",
                "pitchJitterSemitones"}
_LAYER_KEYS = {
    "layerId", "name", "role", "designNote", "sourceType", "pitch", "timbre",
    "spectrumHz", "transientMs", "amplitude", "time", "relations",
    "candidateModules", "nodes", "sharedNodeIds", "support", "supportReason",
}
_PITCH_KEYS = {"fundamentalHz", "motion", "rangeSemitones"}
_BAND_KEYS = {"lowHz", "highHz"}
_TRANSIENT_KEYS = {"attackMs", "decayMs", "sustainMs", "releaseMs"}
_AMPLITUDE_KEYS = {"peakDbfs", "envelope"}
_TIME_KEYS = {"startSeconds", "durationSeconds", "loop"}
_RELATION_KEYS = {"layerId", "kind"}
_NODE_KEYS = {"nodeId", "moduleId", "moduleVersion", "parameters", "envelopes",
              "label"}
_CONNECTION_KEYS = {"connectionId", "from", "to"}
_ENDPOINT_KEYS = {"nodeId", "portId"}
_OUTPUT_KEYS = {"nodeId", "portId"}
_STAGE_KEYS = {"stageId", "label", "startSeconds", "endSeconds", "layerIds"}
_CONTROL_KEYS = {
    "controlId", "label", "kind", "unit", "minimum", "maximum", "default",
    "smoothingMs", "mappingText", "affectsLayerIds", "support", "supportReason",
}
_CONSTRAINTS_KEYS = {"hard", "soft"}
_PROCEDURAL_KEYS = {
    "continuous", "previewSeconds", "previewConditions", "states",
    "transitions", "events", "random",
}
_STATE_KEYS = {"stateId", "label"}
_TRANSITION_KEYS = {"from", "to", "seconds"}
_EVENT_KEYS = {"eventId", "label", "controlId", "description"}
_SUPPORT_KEYS = {"host", "contract", "features", "unsupported"}
_MAPPING_KEYS = {"checkedAt", "graphRevision", "draftId", "layers", "shared",
                 "controls", "summary", "output",
                 # Candidate nodes the plan never declared (host-added helpers).
                 "unmappedNodeIds"}
_MAPPING_LAYER_KEYS = {
    "layerId", "status", "nodeIds", "connectionIds", "parameterTargets",
    "outputPath", "missingNodeIds", "missingConnectionIds", "reason",
    # M3-04a: the audio path actually used, next to the plan's own connections.
    "pathConnectionIds",
}
_MAPPING_CONTROL_KEYS = {"controlId", "layerIds", "status", "wiredNodeIds",
                         "reason"}
_MAPPING_SUMMARY_KEYS = {"implemented", "partial", "missing", "unsupported",
                         "total"}
#: The shared (bus/effect/output) block advertises its own status and reasons so
#: a broken shared path is never hidden behind per-layer results.
_MAPPING_SHARED_KEYS = {"nodeIds", "status", "reason", "parameterTargets"}
_MAPPING_OUTPUT_KEYS = {"planned", "actual", "matches"}


class SoundPlanError(Exception):
    """A structured plan failure with public diagnostics.

    ``code`` is one of ``PLAN_INVALID``, ``PLAN_OVER_BUDGET``,
    ``PLAN_UNSUPPORTED``, ``PLAN_LOCKED`` or ``PLAN_REVISION_CONFLICT``; the
    diagnostics carry the JSON path of every offending field so the Studio can
    point at it and a repair prompt can quote it verbatim.
    """

    def __init__(self, code: str, message: str,
                 diagnostics: Optional[List[dict]] = None,
                 *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.diagnostics = diagnostics or []
        self.retryable = retryable

    def to_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message,
                "diagnostics": self.diagnostics, "retryable": self.retryable}


# ---------------------------------------------------------------------------
# Small typed readers. Every failure becomes a diagnostic, never an exception,
# so one malformed plan reports every problem instead of only the first.
# ---------------------------------------------------------------------------


class _Report:
    def __init__(self) -> None:
        self.items: List[dict] = []

    def add(self, code: str, path: str, message: str,
            suggestion: str = "", *, severity: str = "error",
            repairable: bool = True) -> None:
        self.items.append({
            "severity": severity, "code": code, "path": path,
            "message": message, "suggestion": suggestion,
            "repairable": repairable,
        })

    def error(self, path: str, message: str, suggestion: str = "按 SoundPlan 契约补齐该字段。",
              code: str = "PLAN_INVALID", *, repairable: bool = True) -> None:
        self.add(code, path, message, suggestion, repairable=repairable)


def _is_number(value: Any) -> bool:
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(float(value)))


def _number(report: _Report, value: Any, path: str, low: float, high: float,
            unit: str) -> Optional[float]:
    if value is None:
        return None
    if not _is_number(value):
        report.error(path, f"{path} 必须是有限数值（单位 {unit}）。")
        return None
    number = float(value)
    if number < low or number > high:
        report.error(path, f"{path}={number} 超出允许范围 [{low}, {high}] {unit}。",
                      f"改为 {low}–{high} 之间的数值（单位 {unit}）。")
        return None
    return number


def _integer(report: _Report, value: Any, path: str, low: int,
             high: int) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        report.error(path, f"{path} 必须是整数。")
        return None
    if value < low or value > high:
        report.error(path, f"{path}={value} 超出允许范围 [{low}, {high}]。")
        return None
    return int(value)


def _text(report: _Report, value: Any, path: str, *, limit: int,
          required: bool = False) -> Optional[str]:
    if value is None:
        if required:
            report.error(path, f"{path} 必填。")
        return None
    if not isinstance(value, str):
        report.error(path, f"{path} 必须是字符串。")
        return None
    text = value.strip()
    if required and text == "":
        report.error(path, f"{path} 不能为空。")
        return None
    if len(text) > limit:
        report.error(path, f"{path} 超过 {limit} 个字符。")
        return text[:limit]
    return text


def _boolean(report: _Report, value: Any, path: str) -> Optional[bool]:
    if value is None:
        return None
    if not isinstance(value, bool):
        report.error(path, f"{path} 必须是布尔值。")
        return None
    return value


def _enum(report: _Report, value: Any, path: str, allowed: Sequence[str],
          *, required: bool = False) -> Optional[str]:
    if value is None:
        if required:
            report.error(path, f"{path} 必填，可选值：{'、'.join(allowed)}。")
        return None
    if not isinstance(value, str) or value not in allowed:
        report.error(path, f"{path}={value!r} 不在允许范围内。",
                     f"使用以下之一：{'、'.join(allowed)}。")
        return None
    return value


def _mapping(report: _Report, value: Any, path: str, allowed: Set[str]) -> Optional[Mapping[str, Any]]:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        report.error(path, f"{path} 必须是对象。")
        return None
    extra = set(value) - allowed
    if extra:
        report.error(
            path,
            f"{path} 含非法扩展字段：{', '.join(sorted(str(item) for item in extra))}。",
            "只使用契约声明的字段；不要发明新字段。")
    return value


def _sequence(report: _Report, value: Any, path: str, *, limit: int,
              required: bool = False, minimum: int = 0) -> Optional[list]:
    if value is None:
        if required:
            report.error(path, f"{path} 必填。")
        return None
    if not isinstance(value, (list, tuple)):
        report.error(path, f"{path} 必须是数组。")
        return None
    if len(value) < minimum:
        report.error(path, f"{path} 至少需要 {minimum} 项。")
    if len(value) > limit:
        report.error(path, f"{path} 最多 {limit} 项，实际 {len(value)} 项。",
                     code="PLAN_OVER_BUDGET")
        return list(value)[:limit]
    return list(value)


def _identifier(report: _Report, value: Any, path: str, *,
                pattern: re.Pattern = _ID_PATTERN) -> Optional[str]:
    if not isinstance(value, str) or pattern.match(value) is None:
        report.error(path, f"{path}={value!r} 不是合法标识符。",
                     "小写字母开头，只含小写字母、数字和连字符，长度 2–32。")
        return None
    return value


# ---------------------------------------------------------------------------
# Plan validation
# ---------------------------------------------------------------------------


def catalog_index(catalog: Sequence[Mapping[str, Any]]) -> Dict[str, Mapping[str, Any]]:
    """``{moduleId@version: entry}`` from the live host catalog."""

    index: Dict[str, Mapping[str, Any]] = {}
    for entry in catalog or []:
        if isinstance(entry, Mapping):
            index[f"{entry.get('id')}@{entry.get('version')}"] = entry
    return index


def _parameter_spec(module: Mapping[str, Any], parameter_id: str) -> Optional[Mapping[str, Any]]:
    for param in module.get("parameters") or []:
        if isinstance(param, Mapping) and param.get("id") == parameter_id:
            return param
    return None


def _ports(module: Mapping[str, Any], direction: str) -> Set[str]:
    return {str(port.get("id")) for port in module.get(direction) or []
            if isinstance(port, Mapping)}


def _check_envelope(report: _Report, value: Any, path: str,
                    module: Mapping[str, Any], parameter_id: str) -> Optional[list]:
    points = _sequence(report, value, path, limit=MAX_ENVELOPE_POINTS,
                       minimum=1, required=True)
    if points is None:
        return None
    spec = _parameter_spec(module, parameter_id)
    low = spec.get("minimum") if isinstance(spec, Mapping) else None
    high = spec.get("maximum") if isinstance(spec, Mapping) else None
    result: List[dict] = []
    previous = -1.0
    for index, point in enumerate(points):
        point_path = f"{path}[{index}]"
        item = _mapping(report, point, point_path, {"timeSeconds", "value"})
        if item is None:
            continue
        time_value = _number(report, item.get("timeSeconds"),
                             f"{point_path}.timeSeconds", 0.0, 60.0, "s")
        level = item.get("value")
        if not _is_number(level):
            report.error(f"{point_path}.value", f"{point_path}.value 必须是有限数值。")
            continue
        level = float(level)
        if time_value is not None and time_value <= previous:
            report.error(f"{point_path}.timeSeconds",
                         "包络时间点必须严格递增。",
                         "按时间从小到大排列，不要出现相同或更早的时间点。")
        if time_value is not None:
            previous = max(previous, time_value)
        if isinstance(low, (int, float)) and isinstance(high, (int, float)):
            if level < float(low) or level > float(high):
                report.error(
                    f"{point_path}.value",
                    f"包络值 {level} 超出参数 {parameter_id} 的范围 "
                    f"[{low}, {high}]。",
                    f"把每个包络点限制在 {low}–{high}。")
        if time_value is not None:
            result.append({"timeSeconds": time_value, "value": level})
    return result


def _node_entries(report: _Report, value: Any, path: str, *,
                  catalog: Mapping[str, Mapping[str, Any]],
                  seen: Set[str], budget_hint: str,
                  limit: int = MAX_NODES_PER_LAYER) -> List[dict]:
    items = _sequence(report, value, path, limit=limit) or []
    result: List[dict] = []
    for index, raw in enumerate(items):
        item_path = f"{path}[{index}]"
        node = _mapping(report, raw, item_path, _NODE_KEYS)
        if node is None:
            continue
        node_id = _identifier(report, node.get("nodeId"), f"{item_path}.nodeId",
                              pattern=_NODE_ID_PATTERN)
        if node_id is None:
            continue
        if node_id in seen:
            report.error(f"{item_path}.nodeId", f"节点 id {node_id} 在计划中重复。",
                         "每个候选节点只能声明一次；共用节点放到 sharedNodes。",
                         code="PLAN_DUPLICATE_NODE")
            continue
        module_id = node.get("moduleId")
        module_version = node.get("moduleVersion")
        key = f"{module_id}@{module_version}"
        if not isinstance(module_id, str) or not isinstance(module_version, str) \
                or _MODULE_KEY_PATTERN.match(key) is None:
            report.error(f"{item_path}.moduleId",
                         f"{item_path} 需要 moduleId 与 moduleVersion。")
            continue
        module = catalog.get(key)
        if module is None:
            report.error(
                f"{item_path}.moduleId",
                f"模块 {key} 不在真实模块目录中。",
                "只使用宿主给出的模块目录条目（id@version）；需要新模块时说明缺失能力。",
                code="PLAN_UNKNOWN_MODULE")
            continue
        seen.add(node_id)
        parameters: Dict[str, float] = {}
        raw_parameters = _mapping(report, node.get("parameters") or {}, f"{item_path}.parameters",
                                 set(node.get("parameters") or {}))
        for parameter_id, raw_value in (raw_parameters or {}).items():
            spec = _parameter_spec(module, str(parameter_id))
            if spec is None:
                valid = [str(p.get("id")) for p in module.get("parameters") or []
                         if isinstance(p, Mapping)]
                report.error(
                    f"{item_path}.parameters.{parameter_id}",
                    f"模块 {key} 没有参数 {parameter_id}。",
                    f"可用参数：{', '.join(valid) or '（无）'}。",
                    code="PLAN_UNKNOWN_PARAMETER")
                continue
            low = spec.get("minimum")
            high = spec.get("maximum")
            unit = str(spec.get("unit", ""))
            number = _number(report, raw_value, f"{item_path}.parameters.{parameter_id}",
                             float(low), float(high), unit)
            if number is not None:
                parameters[str(parameter_id)] = number
        envelopes: Dict[str, list] = {}
        raw_envelopes = _mapping(report, node.get("envelopes") or {},
                                 f"{item_path}.envelopes", set(node.get("envelopes") or {}))
        for parameter_id, raw_points in (raw_envelopes or {}).items():
            spec = _parameter_spec(module, str(parameter_id))
            if spec is None:
                report.error(f"{item_path}.envelopes.{parameter_id}",
                             f"模块 {key} 没有参数 {parameter_id}。",
                             code="PLAN_UNKNOWN_PARAMETER")
                continue
            if spec.get("automatable") is not True:
                report.error(
                    f"{item_path}.envelopes.{parameter_id}",
                    f"参数 {parameter_id} 不支持包络自动化。",
                    "选择 automatable=true 的参数，或改用静态参数值。",
                    code="PLAN_NOT_AUTOMATABLE")
                continue
            points = _check_envelope(report, raw_points,
                                     f"{item_path}.envelopes.{parameter_id}",
                                     module, str(parameter_id))
            if points:
                envelopes[str(parameter_id)] = points
        entry = {
            "nodeId": node_id, "moduleId": module_id,
            "moduleVersion": module_version,
            "parameters": parameters, "envelopes": envelopes,
        }
        label = _text(report, node.get("label"), f"{item_path}.label", limit=80)
        if label:
            entry["label"] = label
        result.append(entry)
    if len(result) > limit:
        report.error(path, f"{budget_hint}超过 {limit} 个节点上限。",
                     code="PLAN_OVER_BUDGET")
    return result


def validate_plan(raw: Any, *, catalog: Sequence[Mapping[str, Any]],
                  graph: Optional[Mapping[str, Any]] = None,
                  allow_locked: bool = False, _preflight: bool = False) -> Dict[str, Any]:
    """Validate a model-authored plan body and return its canonical form.

    Raises :class:`SoundPlanError` when anything is wrong. The returned plan is
    complete except for host identity fields, which
    :func:`bind_host_identity` adds (the model may not invent them).
    """

    report = _Report()
    index = catalog_index(catalog)
    plan = _mapping(report, raw, "$", _TOP_KEYS)
    if plan is None:
        raise SoundPlanError("PLAN_INVALID", "设计计划必须是 JSON 对象。",
                             [{"severity": "error", "code": "PLAN_INVALID",
                               "path": "$", "message": "not an object",
                               "suggestion": "输出契约声明的 plan 对象。",
                               "repairable": True}])
    # The host owns these; a model-supplied value is dropped, not trusted.
    for key in ("planId", "planRevision", "createdAt", "status", "project",
                "draftId", "appliedRevision", "appliedAt", "support",
                "diagnostics", "mapping", "taskId", "runId"):
        plan.pop(key, None)

    version = plan.get("schemaVersion")
    if version != SCHEMA_VERSION:
        report.error("$.schemaVersion",
                     f"schemaVersion 必须是 {SCHEMA_VERSION!r}，实际 {version!r}。",
                     code="PLAN_UNSUPPORTED_VERSION", repairable=False)

    canonical: Dict[str, Any] = {"schemaVersion": SCHEMA_VERSION}

    # -- intent ---------------------------------------------------------
    intent = _mapping(report, plan.get("intent"), "$.intent", _INTENT_KEYS)
    intent_out: Dict[str, Any] = {}
    if intent is None:
        report.error("$.intent", "设计计划缺少 intent（设计目标）。",
                     "至少给出 summary、designType 与 requestText。")
    else:
        summary = _text(report, intent.get("summary"), "$.intent.summary",
                        limit=400, required=True)
        if summary:
            intent_out["summary"] = summary
        # ``requestText`` is the user's own words; the host always overwrites it
        # with the real instruction, so the model only has to echo it when it
        # wants to (an empty or absent value is fine).
        request_text = _text(report, intent.get("requestText"),
                             "$.intent.requestText", limit=MAX_REQUEST_TEXT)
        if request_text:
            intent_out["requestText"] = request_text
        design_type = _enum(report, intent.get("designType"), "$.intent.designType",
                            DESIGN_TYPES, required=True)
        if design_type:
            intent_out["designType"] = design_type
        duration = _number(report, intent.get("durationSeconds"),
                           "$.intent.durationSeconds", 0.02, 60.0, "s")
        if duration is not None:
            intent_out["durationSeconds"] = duration
        sources = _sequence(report, intent.get("sources"), "$.intent.sources", limit=6) or []
        clean_sources: List[str] = []
        for position, item in enumerate(sources):
            text = _text(report, item, f"$.intent.sources[{position}]", limit=60)
            if text:
                clean_sources.append(text)
        if clean_sources:
            intent_out["sources"] = clean_sources
        for key, limit in (("material", 80), ("physicalBehavior", 200),
                           ("useCase", 120), ("style", 120), ("spatial", 120)):
            text = _text(report, intent.get(key), f"$.intent.{key}", limit=limit)
            if text:
                intent_out[key] = text
        constraints = _sequence(report, intent.get("constraints"),
                                "$.intent.constraints", limit=MAX_CONSTRAINTS) or []
        clean_constraints: List[dict] = []
        for position, item in enumerate(constraints):
            path = f"$.intent.constraints[{position}]"
            entry = _mapping(report, item, path, _CONSTRAINT_KEYS)
            if entry is None:
                continue
            kind = _enum(report, entry.get("kind"), f"{path}.kind",
                         CONSTRAINT_KINDS, required=True)
            text = _text(report, entry.get("text"), f"{path}.text", limit=300,
                         required=True)
            source = _enum(report, entry.get("source"), f"{path}.source",
                           CONSTRAINT_SOURCES) or "model"
            if kind and text:
                clean_constraints.append({"kind": kind, "text": text,
                                          "source": source})
        if clean_constraints:
            intent_out["constraints"] = clean_constraints
        assumptions = _sequence(report, intent.get("assumptions"),
                                "$.intent.assumptions", limit=MAX_ASSUMPTIONS) or []
        clean_assumptions: List[dict] = []
        for position, item in enumerate(assumptions):
            path = f"$.intent.assumptions[{position}]"
            entry = _mapping(report, item, path, _ASSUMPTION_KEYS)
            if entry is None:
                continue
            field = _text(report, entry.get("field"), f"{path}.field", limit=40)
            value = _text(report, entry.get("value"), f"{path}.value", limit=120)
            reason = _text(report, entry.get("reason"), f"{path}.reason", limit=200)
            if field and value:
                clean_assumptions.append({"field": field, "value": value,
                                          "reason": reason or ""})
        if clean_assumptions:
            intent_out["assumptions"] = clean_assumptions
    canonical["intent"] = intent_out

    # -- acoustic targets ----------------------------------------------
    targets = _mapping(report, plan.get("targets"), "$.targets", _TARGET_KEYS)
    targets_out: Dict[str, Any] = {}
    if targets is not None:
        for key, low, high, unit in (
            ("fundamentalHz", 20.0, 8000.0, "Hz"),
            ("pitchRangeSemitones", 0.0, 48.0, "semitone"),
            ("noiseRatio", 0.0, 1.0, "ratio"),
            ("inharmonicity", 0.0, 1.0, "ratio"),
            ("attackMs", 0.0, 30_000.0, "ms"),
            ("decayMs", 0.0, 30_000.0, "ms"),
            ("sustainMs", 0.0, 30_000.0, "ms"),
            ("releaseMs", 0.0, 30_000.0, "ms"),
            ("peakDbfs", -60.0, 0.0, "dBFS"),
            ("distanceMeters", 0.0, 200.0, "meters"),
        ):
            value = _number(report, targets.get(key), f"$.targets.{key}", low, high, unit)
            if value is not None:
                targets_out[key] = value
        motion = _enum(report, targets.get("pitchMotion"), "$.targets.pitchMotion",
                       PITCH_MOTIONS)
        if motion:
            targets_out["pitchMotion"] = motion
        spectrum = _mapping(report, targets.get("spectrum"), "$.targets.spectrum",
                            _SPECTRUM_KEYS)
        if spectrum is not None:
            low = _number(report, spectrum.get("lowHz"), "$.targets.spectrum.lowHz",
                          20.0, 20_000.0, "Hz")
            high = _number(report, spectrum.get("highHz"), "$.targets.spectrum.highHz",
                           20.0, 20_000.0, "Hz")
            if low is not None and high is not None and low >= high:
                report.error("$.targets.spectrum.lowHz",
                             "主要频率区域的 lowHz 必须小于 highHz。",
                             "例如 {\"lowHz\": 200, \"highHz\": 8000}。")
            entry: Dict[str, Any] = {}
            if low is not None:
                entry["lowHz"] = low
            if high is not None:
                entry["highHz"] = high
            for key in ("centroidStartHz", "centroidEndHz"):
                value = _number(report, spectrum.get(key),
                                f"$.targets.spectrum.{key}", 20.0, 20_000.0, "Hz")
                if value is not None:
                    entry[key] = value
            if entry:
                targets_out["spectrum"] = entry
        space = _mapping(report, targets.get("space"), "$.targets.space", _SPACE_KEYS)
        if space is not None:
            kind = _enum(report, space.get("kind"), "$.targets.space.kind", SPACE_KINDS)
            wet = _number(report, space.get("wetRatio"), "$.targets.space.wetRatio",
                          0.0, 1.0, "ratio")
            entry = {}
            if kind:
                entry["kind"] = kind
            if wet is not None:
                entry["wetRatio"] = wet
            if entry:
                targets_out["space"] = entry
        randomness = _mapping(report, targets.get("randomness"),
                              "$.targets.randomness", _RANDOM_KEYS)
        if randomness is not None:
            kind = _enum(report, randomness.get("kind"), "$.targets.randomness.kind",
                         RANDOM_KINDS)
            entry = {"kind": kind or "none"}
            seed = _integer(report, randomness.get("seed"), "$.targets.randomness.seed",
                            0, 2_147_483_647)
            if seed is not None:
                entry["seed"] = seed
            for key, low, high, unit in (
                ("timingJitterMs", 0.0, 200.0, "ms"),
                ("levelJitterDb", 0.0, 24.0, "dB"),
                ("pitchJitterSemitones", 0.0, 12.0, "semitone"),
            ):
                value = _number(report, randomness.get(key),
                                f"$.targets.randomness.{key}", low, high, unit)
                if value is not None:
                    entry[key] = value
            if entry["kind"] == "seeded" and "seed" not in entry:
                report.error("$.targets.randomness.seed",
                             "kind=seeded 时必须给出确定性 seed。",
                             "给一个 0–2147483647 的整数种子。")
            targets_out["randomness"] = entry
    canonical["targets"] = targets_out

    # -- layers ---------------------------------------------------------
    raw_layers = _sequence(report, plan.get("layers"), "$.layers",
                           limit=MAX_LAYERS, minimum=1, required=True) or []
    layers: List[dict] = []
    layer_ids: List[str] = []
    node_ids: Set[str] = set()
    node_owner: Dict[str, str] = {}
    candidate_union: Set[str] = set()
    for position, raw_layer in enumerate(raw_layers):
        path = f"$.layers[{position}]"
        layer = _mapping(report, raw_layer, path, _LAYER_KEYS)
        if layer is None:
            continue
        layer_id = _identifier(report, layer.get("layerId"), f"{path}.layerId")
        if layer_id is None:
            continue
        if layer_id in layer_ids:
            report.error(f"{path}.layerId", f"声层 id {layer_id} 重复。",
                         "每个逻辑声层必须有唯一 layerId。",
                         code="PLAN_DUPLICATE_LAYER")
            continue
        layer_ids.append(layer_id)
        entry: Dict[str, Any] = {"layerId": layer_id}
        name = _text(report, layer.get("name"), f"{path}.name", limit=80,
                     required=True)
        if name:
            entry["name"] = name
        role = _text(report, layer.get("role"), f"{path}.role", limit=200,
                     required=True)
        if role:
            entry["role"] = role
        for key, limit in (("designNote", 400), ("sourceType", 80),
                           ("timbre", 200), ("supportReason", 300)):
            text = _text(report, layer.get(key), f"{path}.{key}", limit=limit)
            if text:
                entry[key] = text
        pitch = _mapping(report, layer.get("pitch"), f"{path}.pitch", _PITCH_KEYS)
        if pitch is not None:
            fundamental = _number(report, pitch.get("fundamentalHz"),
                                  f"{path}.pitch.fundamentalHz", 20.0, 8000.0, "Hz")
            motion = _enum(report, pitch.get("motion"), f"{path}.pitch.motion",
                           PITCH_MOTIONS)
            span = _number(report, pitch.get("rangeSemitones"),
                           f"{path}.pitch.rangeSemitones", 0.0, 48.0, "semitone")
            pitch_out = {}
            if fundamental is not None:
                pitch_out["fundamentalHz"] = fundamental
            if motion:
                pitch_out["motion"] = motion
            if span is not None:
                pitch_out["rangeSemitones"] = span
            if pitch_out:
                entry["pitch"] = pitch_out
        band = _mapping(report, layer.get("spectrumHz"), f"{path}.spectrumHz", _BAND_KEYS)
        if band is not None:
            low = _number(report, band.get("lowHz"), f"{path}.spectrumHz.lowHz",
                          20.0, 20_000.0, "Hz")
            high = _number(report, band.get("highHz"), f"{path}.spectrumHz.highHz",
                           20.0, 20_000.0, "Hz")
            if low is not None and high is not None and low >= high:
                report.error(f"{path}.spectrumHz.lowHz",
                             "声层主要频率区域 lowHz 必须小于 highHz。")
            elif low is not None and high is not None:
                entry["spectrumHz"] = {"lowHz": low, "highHz": high}
        transient = _mapping(report, layer.get("transientMs"), f"{path}.transientMs",
                             _TRANSIENT_KEYS)
        if transient is not None:
            transient_out = {}
            for key in ("attackMs", "decayMs", "sustainMs", "releaseMs"):
                value = _number(report, transient.get(key), f"{path}.transientMs.{key}",
                                0.0, 30_000.0, "ms")
                if value is not None:
                    transient_out[key] = value
            if transient_out:
                entry["transientMs"] = transient_out
        amplitude = _mapping(report, layer.get("amplitude"), f"{path}.amplitude",
                             _AMPLITUDE_KEYS)
        if amplitude is not None:
            amplitude_out = {}
            peak = _number(report, amplitude.get("peakDbfs"), f"{path}.amplitude.peakDbfs",
                           -60.0, 0.0, "dBFS")
            if peak is not None:
                amplitude_out["peakDbfs"] = peak
            shape = _enum(report, amplitude.get("envelope"), f"{path}.amplitude.envelope",
                          ENVELOPE_SHAPES)
            if shape:
                amplitude_out["envelope"] = shape
            if amplitude_out:
                entry["amplitude"] = amplitude_out
        timing = _mapping(report, layer.get("time"), f"{path}.time", _TIME_KEYS)
        if timing is not None:
            start = _number(report, timing.get("startSeconds"), f"{path}.time.startSeconds",
                            0.0, 60.0, "s")
            duration = _number(report, timing.get("durationSeconds"),
                               f"{path}.time.durationSeconds", 0.005, 60.0, "s")
            loop = _boolean(report, timing.get("loop"), f"{path}.time.loop")
            timing_out = {}
            if start is not None:
                timing_out["startSeconds"] = start
            if duration is not None:
                timing_out["durationSeconds"] = duration
            if loop is not None:
                timing_out["loop"] = loop
            if timing_out:
                entry["time"] = timing_out
        relations = _sequence(report, layer.get("relations"), f"{path}.relations",
                              limit=MAX_RELATIONS) or []
        relations_out: List[dict] = []
        for position_r, item in enumerate(relations):
            rel_path = f"{path}.relations[{position_r}]"
            relation = _mapping(report, item, rel_path, _RELATION_KEYS)
            if relation is None:
                continue
            target = _identifier(report, relation.get("layerId"),
                                 f"{rel_path}.layerId")
            kind = _enum(report, relation.get("kind"), f"{rel_path}.kind",
                         RELATION_KINDS, required=True)
            if target and kind:
                relations_out.append({"layerId": target, "kind": kind})
        if relations_out:
            entry["relations"] = relations_out
        modules = _sequence(report, layer.get("candidateModules"),
                            f"{path}.candidateModules",
                            limit=MAX_CANDIDATE_MODULES) or []
        clean_modules: List[str] = []
        for position_m, item in enumerate(modules):
            if not isinstance(item, str) or _MODULE_KEY_PATTERN.match(item) is None:
                report.error(f"{path}.candidateModules[{position_m}]",
                             "候选模块必须写成 id@version。")
                continue
            module = index.get(item)
            if module is None:
                report.error(
                    f"{path}.candidateModules[{position_m}]",
                    f"候选模块 {item} 不在真实模块目录中。",
                    "只从宿主提供的模块目录选择。",
                    code="PLAN_UNKNOWN_MODULE")
                continue
            if item not in clean_modules:
                clean_modules.append(item)
                candidate_union.add(item)
        if clean_modules:
            entry["candidateModules"] = clean_modules
        nodes = _node_entries(report, layer.get("nodes"), f"{path}.nodes",
                              catalog=index, seen=node_ids,
                              budget_hint="声层节点 ")
        for node in nodes:
            node_owner[node["nodeId"]] = layer_id
        if nodes:
            entry["nodes"] = nodes
        if nodes and "candidateModules" not in entry:
            entry["candidateModules"] = sorted({
                f"{node['moduleId']}@{node['moduleVersion']}" for node in nodes})
        shared_ids = _sequence(report, layer.get("sharedNodeIds"),
                               f"{path}.sharedNodeIds", limit=MAX_SHARED_NODES) or []
        clean_shared: List[str] = []
        for position_s, item in enumerate(shared_ids):
            if not isinstance(item, str):
                report.error(f"{path}.sharedNodeIds[{position_s}]",
                             "sharedNodeIds 只能包含字符串 id。")
                continue
            clean_shared.append(item)
        if clean_shared:
            entry["sharedNodeIds"] = clean_shared
        support = _enum(report, layer.get("support"), f"{path}.support", SUPPORT_LEVELS)
        if support:
            entry["support"] = support
        layers.append(entry)
    canonical["layers"] = layers

    # -- shared nodes ---------------------------------------------------
    shared_nodes = _node_entries(report, plan.get("sharedNodes"), "$.sharedNodes",
                                 catalog=index, seen=node_ids,
                                 budget_hint="共用节点 ",
                                 limit=MAX_SHARED_NODES)
    canonical["sharedNodes"] = shared_nodes
    shared_ids = {str(node["nodeId"]) for node in shared_nodes}

    total_nodes = len(node_ids)
    if total_nodes > MAX_NODES_TOTAL:
        report.error("$.layers", f"计划共 {total_nodes} 个节点，超过上限 {MAX_NODES_TOTAL}。",
                     code="PLAN_OVER_BUDGET")

    # -- connections ----------------------------------------------------
    raw_connections = _sequence(report, plan.get("connections"), "$.connections",
                                limit=MAX_CONNECTIONS) or []
    connections: List[dict] = []
    connection_ids: Set[str] = set()
    for position, raw_connection in enumerate(raw_connections):
        path = f"$.connections[{position}]"
        connection = _mapping(report, raw_connection, path, _CONNECTION_KEYS)
        if connection is None:
            continue
        connection_id = _identifier(report, connection.get("connectionId"),
                                    f"{path}.connectionId",
                                    pattern=_CONNECTION_ID_PATTERN)
        if connection_id is None:
            continue
        if connection_id in connection_ids:
            report.error(f"{path}.connectionId",
                         f"连线 id {connection_id} 重复。",
                         code="PLAN_DUPLICATE_CONNECTION")
            continue
        connection_ids.add(connection_id)
        endpoints: Dict[str, Any] = {}
        for side in ("from", "to"):
            endpoints[side] = _endpoint(report, connection.get(side), f"{path}.{side}")
        if endpoints["from"] and endpoints["to"]:
            entry = {"connectionId": connection_id,
                     "from": endpoints["from"], "to": endpoints["to"]}
            connections.append(entry)
    canonical["connections"] = connections

    # -- output ---------------------------------------------------------
    output = plan.get("output")
    if output is None:
        canonical["output"] = None
    else:
        endpoint = _endpoint(report, output, "$.output")
        canonical["output"] = endpoint

    # -- timeline stages ------------------------------------------------
    stages_raw = _sequence(report, plan.get("timeline"), "$.timeline",
                            limit=MAX_TIMELINE_STAGES) or []
    stages: List[dict] = []
    stage_ids: Set[str] = set()
    for position, raw_stage in enumerate(stages_raw):
        path = f"$.timeline[{position}]"
        stage = _mapping(report, raw_stage, path, _STAGE_KEYS)
        if stage is None:
            continue
        stage_id = _identifier(report, stage.get("stageId"), f"{path}.stageId")
        if stage_id is None:
            continue
        if stage_id in stage_ids:
            report.error(f"{path}.stageId", f"阶段 id {stage_id} 重复。",
                         code="PLAN_DUPLICATE_STAGE")
            continue
        stage_ids.add(stage_id)
        start = _number(report, stage.get("startSeconds"), f"{path}.startSeconds",
                        0.0, 60.0, "s")
        end = _number(report, stage.get("endSeconds"), f"{path}.endSeconds",
                      0.0, 60.0, "s")
        label = _text(report, stage.get("label"), f"{path}.label", limit=80,
                      required=True)
        if start is None:
            report.error(f"{path}.startSeconds", "阶段需要 startSeconds。")
            continue
        if end is not None and end <= start:
            report.error(f"{path}.endSeconds",
                         f"阶段结束时间 {end}s 不晚于开始时间 {start}s。",
                         "时间阶段的 endSeconds 必须大于 startSeconds。")
            continue
        entry = {"stageId": stage_id, "startSeconds": start}
        if end is not None:
            entry["endSeconds"] = end
        if label:
            entry["label"] = label
        stage_layers = _sequence(report, stage.get("layerIds"), f"{path}.layerIds",
                                 limit=MAX_LAYERS) or []
        clean_layers = [item for item in stage_layers if isinstance(item, str)]
        if clean_layers:
            entry["layerIds"] = clean_layers
        stages.append(entry)
    stages.sort(key=lambda item: item["startSeconds"])
    for position in range(1, len(stages)):
        if stages[position]["startSeconds"] < stages[position - 1]["startSeconds"]:
            report.error("$.timeline", "时间阶段必须按 startSeconds 递增排列。")
            break
    canonical["timeline"] = stages

    # -- dynamic controls ----------------------------------------------
    controls_raw = _sequence(report, plan.get("controls"), "$.controls",
                             limit=MAX_CONTROLS) or []
    controls: List[dict] = []
    control_ids: Set[str] = set()
    for position, raw_control in enumerate(controls_raw):
        path = f"$.controls[{position}]"
        control = _mapping(report, raw_control, path, _CONTROL_KEYS)
        if control is None:
            continue
        control_id = _identifier(report, control.get("controlId"), f"{path}.controlId")
        if control_id is None:
            continue
        if control_id in control_ids:
            report.error(f"{path}.controlId", f"控制 id {control_id} 重复。",
                         code="PLAN_DUPLICATE_CONTROL")
            continue
        control_ids.add(control_id)
        label = _text(report, control.get("label"), f"{path}.label", limit=80,
                      required=True)
        kind = _enum(report, control.get("kind"), f"{path}.kind", CONTROL_KINDS,
                     required=True)
        unit = _text(report, control.get("unit"), f"{path}.unit", limit=24)
        low = _number(report, control.get("minimum"), f"{path}.minimum",
                      -1.0e6, 1.0e6, unit or "unitless")
        high = _number(report, control.get("maximum"), f"{path}.maximum",
                       -1.0e6, 1.0e6, unit or "unitless")
        default = _number(report, control.get("default"), f"{path}.default",
                          -1.0e6, 1.0e6, unit or "unitless")
        if low is not None and high is not None and low >= high:
            report.error(f"{path}.minimum", "控制量的 minimum 必须小于 maximum。")
            continue
        if default is not None and low is not None and high is not None \
                and not (low <= default <= high):
            report.error(f"{path}.default",
                         f"默认值 {default} 不在 [{low}, {high}] 内。")
        smoothing = _number(report, control.get("smoothingMs"),
                            f"{path}.smoothingMs", 0.0, 10_000.0, "ms")
        mapping_text = _text(report, control.get("mappingText"),
                             f"{path}.mappingText", limit=300)
        entry: Dict[str, Any] = {"controlId": control_id}
        if label:
            entry["label"] = label
        if kind:
            entry["kind"] = kind
        if unit:
            entry["unit"] = unit
        for key, value in (("minimum", low), ("maximum", high), ("default", default),
                           ("smoothingMs", smoothing)):
            if value is not None:
                entry[key] = value
        if mapping_text:
            entry["mappingText"] = mapping_text
        affects = _sequence(report, control.get("affectsLayerIds"),
                            f"{path}.affectsLayerIds", limit=MAX_CONTROL_LINKS) or []
        clean_affects = [item for item in affects if isinstance(item, str)]
        if clean_affects:
            entry["affectsLayerIds"] = clean_affects
        controls.append(entry)
    canonical["controls"] = controls

    # -- constraints ----------------------------------------------------
    raw_constraints = _mapping(report, plan.get("constraints"), "$.constraints",
                               _CONSTRAINTS_KEYS)
    constraints_out: Dict[str, List[str]] = {"hard": [], "soft": []}
    if raw_constraints is not None:
        for bucket in ("hard", "soft"):
            items = _sequence(report, raw_constraints.get(bucket),
                              f"$.constraints.{bucket}", limit=MAX_CONSTRAINTS) or []
            for position, item in enumerate(items):
                text = _text(report, item, f"$.constraints.{bucket}[{position}]",
                             limit=300)
                if text:
                    constraints_out[bucket].append(text)
    canonical["constraints"] = constraints_out

    # -- procedural -----------------------------------------------------
    procedural_raw = _mapping(report, plan.get("procedural"), "$.procedural",
                              _PROCEDURAL_KEYS)
    procedural: Optional[Dict[str, Any]] = None
    if procedural_raw is not None:
        procedural = {}
        continuous = _boolean(report, procedural_raw.get("continuous"),
                              "$.procedural.continuous")
        procedural["continuous"] = True if continuous is None else continuous
        preview = _number(report, procedural_raw.get("previewSeconds"),
                          "$.procedural.previewSeconds", 0.5, 10.0, "s")
        if preview is not None:
            procedural["previewSeconds"] = preview
        conditions = _sequence(report, procedural_raw.get("previewConditions"),
                                "$.procedural.previewConditions", limit=8) or []
        clean_conditions: List[dict] = []
        for position, item in enumerate(conditions):
            path = f"$.procedural.previewConditions[{position}]"
            entry = _mapping(report, item, path, {"controlId", "value"})
            if entry is None:
                continue
            control_id = _identifier(report, entry.get("controlId"),
                                     f"{path}.controlId")
            if not _is_number(entry.get("value")):
                report.error(f"{path}.value", "试听条件需要数值 value。")
                continue
            if control_id:
                clean_conditions.append({"controlId": control_id,
                                         "value": float(entry["value"])})
        if clean_conditions:
            procedural["previewConditions"] = clean_conditions
        states = _sequence(report, procedural_raw.get("states"), "$.procedural.states",
                           limit=6) or []
        clean_states: List[dict] = []
        for position, item in enumerate(states):
            path = f"$.procedural.states[{position}]"
            entry = _mapping(report, item, path, _STATE_KEYS)
            if entry is None:
                continue
            state_id = _identifier(report, entry.get("stateId"), f"{path}.stateId")
            label = _text(report, entry.get("label"), f"{path}.label", limit=80)
            if state_id:
                clean_states.append({"stateId": state_id,
                                     "label": label or state_id})
        if clean_states:
            procedural["states"] = clean_states
        transitions = _sequence(report, procedural_raw.get("transitions"),
                                "$.procedural.transitions", limit=8) or []
        clean_transitions: List[dict] = []
        for position, item in enumerate(transitions):
            path = f"$.procedural.transitions[{position}]"
            entry = _mapping(report, item, path, _TRANSITION_KEYS)
            if entry is None:
                continue
            source_id = _identifier(report, entry.get("from"), f"{path}.from")
            target_id = _identifier(report, entry.get("to"), f"{path}.to")
            seconds = _number(report, entry.get("seconds"), f"{path}.seconds",
                              0.0, 60.0, "s")
            if source_id and target_id:
                clean_transitions.append({"from": source_id, "to": target_id,
                                          "seconds": seconds or 0.0})
        if clean_transitions:
            procedural["transitions"] = clean_transitions
        events = _sequence(report, procedural_raw.get("events"),
                           "$.procedural.events", limit=8) or []
        clean_events: List[dict] = []
        for position, item in enumerate(events):
            path = f"$.procedural.events[{position}]"
            entry = _mapping(report, item, path, _EVENT_KEYS)
            if entry is None:
                continue
            event_id = _identifier(report, entry.get("eventId"), f"{path}.eventId")
            label = _text(report, entry.get("label"), f"{path}.label", limit=80,
                          required=True)
            control_id = entry.get("controlId")
            clean_control = None
            if control_id is not None:
                clean_control = _identifier(report, control_id, f"{path}.controlId")
            description = _text(report, entry.get("description"),
                                f"{path}.description", limit=300)
            if event_id and label:
                clean_events.append({
                    "eventId": event_id, "label": label,
                    "controlId": clean_control, "description": description or ""})
        if clean_events:
            procedural["events"] = clean_events
        randomness = _mapping(report, procedural_raw.get("random"),
                              "$.procedural.random", _RANDOM_KEYS)
        if randomness is not None:
            entry: Dict[str, Any] = {"kind": _enum(report, randomness.get("kind"),
                                                   "$.procedural.random.kind",
                                                   RANDOM_KINDS) or "none"}
            seed = _integer(report, randomness.get("seed"),
                            "$.procedural.random.seed", 0, 2_147_483_647)
            if seed is not None:
                entry["seed"] = seed
            if entry["kind"] == "seeded" and "seed" not in entry:
                report.error("$.procedural.random.seed",
                             "kind=seeded 时必须给出确定性 seed。")
            procedural["random"] = entry
        canonical["procedural"] = procedural
    else:
        canonical["procedural"] = None

    design_type = canonical.get("intent", {}).get("designType")
    if design_type == "procedural" and not canonical.get("procedural"):
        report.error("$.procedural",
                     "designType=procedural 时必须给出 procedural 段（控制、试听窗口等）。",
                     "补 procedural.continuous / previewSeconds / 控制或状态。")
        canonical["procedural"] = {"continuous": True}
    if design_type == "procedural" and not controls:
        report.error("$.controls",
                     "程序化声音至少需要一个外部控制量；否则应声明为 oneshot。",
                     "例如 RPM、Throttle、Load、Material、Speed、Weight。")
    if design_type == "oneshot" and controls:
        report.error("$.controls",
                     "designType=oneshot 的计划不应声明动态控制量。",
                     "持续可控的声音请把 designType 设为 procedural。")

    # -- referential integrity -----------------------------------------
    known_nodes = set(node_ids) | shared_ids
    for layer in layers:
        for shared_id in layer.get("sharedNodeIds") or []:
            if shared_id not in shared_ids:
                report.error(
                    "$.layers.sharedNodeIds",
                    f"声层 {layer['layerId']} 引用了未声明的共用节点 {shared_id}。",
                    "在 sharedNodes 中声明该节点，或从 sharedNodeIds 删除。",
                    code="PLAN_UNKNOWN_REFERENCE")
        for relation in layer.get("relations") or []:
            if relation["layerId"] not in layer_ids:
                report.error(
                    "$.layers.relations",
                    f"声层 {layer['layerId']} 指向不存在的声层 "
                    f"{relation['layerId']}。",
                    code="PLAN_UNKNOWN_REFERENCE")
            if relation["layerId"] == layer["layerId"]:
                report.error("$.layers.relations",
                             f"声层 {layer['layerId']} 不能引用自身。",
                             code="PLAN_INVALID")
    for control in controls:
        for layer_id in control.get("affectsLayerIds") or []:
            if layer_id not in layer_ids:
                report.error(
                    "$.controls.affectsLayerIds",
                    f"控制 {control['controlId']} 指向不存在的声层 {layer_id}。",
                    code="PLAN_UNKNOWN_REFERENCE")
    for condition in (procedural or {}).get("previewConditions") or []:
        if condition["controlId"] not in control_ids:
            report.error(
                "$.procedural.previewConditions.controlId",
                f"试听条件引用了不存在的控制 {condition['controlId']}。",
                code="PLAN_UNKNOWN_REFERENCE")
    for item in (procedural or {}).get("events") or []:
        if item.get("controlId") and item["controlId"] not in control_ids:
            report.error(
                "$.procedural.events.controlId",
                f"事件 {item['eventId']} 引用了不存在的控制 "
                f"{item['controlId']}。",
                code="PLAN_UNKNOWN_REFERENCE")
    state_ids = {item["stateId"] for item in (procedural or {}).get("states") or []}
    for transition in (procedural or {}).get("transitions") or []:
        for side in ("from", "to"):
            if transition[side] not in state_ids:
                report.error(
                    "$.procedural.transitions",
                    f"状态转换引用了不存在的状态 {transition[side]}。",
                    code="PLAN_UNKNOWN_REFERENCE")
    for stage in stages:
        for layer_id in stage.get("layerIds") or []:
            if layer_id not in layer_ids:
                report.error(
                    "$.timeline.layerIds",
                    f"时间阶段 {stage['stageId']} 引用了不存在的声层 {layer_id}。",
                    code="PLAN_UNKNOWN_REFERENCE")
    # End time inside the declared duration when both exist.
    duration = canonical.get("intent", {}).get("durationSeconds")
    if duration is not None:
        for stage in stages:
            end = stage.get("endSeconds")
            if end is not None and end > duration + 1e-9:
                report.error(
                    "$.timeline.endSeconds",
                    f"阶段 {stage['stageId']} 结束于 {end}s，超出计划总时长 "
                    f"{duration}s。",
                    "把所有时间阶段限制在 intent.durationSeconds 之内。")
        for layer in layers:
            timing = layer.get("time") or {}
            start = timing.get("startSeconds") or 0.0
            length = timing.get("durationSeconds")
            if length is not None and start + length > duration + 1e-9:
                report.error(
                    "$.layers.time",
                    f"声层 {layer['layerId']} 的时间范围超出计划总时长 {duration}s。")

    # -- connections: node/port existence -------------------------------
    node_modules: Dict[str, Mapping[str, Any]] = {}
    for node in _all_nodes(layers, shared_nodes):
        node_modules[str(node["nodeId"])] = index.get(
            f"{node['moduleId']}@{node['moduleVersion']}") or {}
    occupied = set()
    for connection in connections:
        _check_endpoint(report, connection["from"], "$.connections.from",
                        known_nodes, node_modules, "outputs")
        target = connection["to"]
        key = (target["nodeId"], target["portId"])
        module = node_modules.get(key[0]) or {}
        if not (_preflight and module.get("id") == "anae.noise-burst" and key[1] == "trigger"):
            _check_endpoint(report, target, "$.connections.to", known_nodes, node_modules, "inputs")
        if not _preflight and key in occupied:
            report.error("$.connections", f"{key[0]}.{key[1]} 已有输入。",
                         "每个输入只能接一条线，多路音频先经 mixer 的不同输入汇合。")
        occupied.add(key)
    if canonical.get("output") is not None:
        _check_endpoint(report, canonical["output"], "$.output", known_nodes,
                        node_modules, "outputs")
    elif total_nodes:
        report.error("$.output",
                     "计划声明了节点但没有给出输出端点。",
                     "给出 output={nodeId,portId}，并确保它属于音频输出端口。")

    # Envelope count budget.
    envelope_count = sum(len(node.get("envelopes") or {})
                         for node in _all_nodes(layers, shared_nodes))
    if envelope_count > MAX_ENVELOPES:
        report.error("$.layers.envelopes",
                     f"计划共 {envelope_count} 条包络，超过上限 {MAX_ENVELOPES}。",
                     code="PLAN_OVER_BUDGET")

    # -- locks ----------------------------------------------------------
    if graph is not None and not allow_locked:
        existing_nodes = {
            str(node.get("id")) for node in graph.get("nodes") or []
            if isinstance(node, Mapping) and node.get("id") is not None}
        conflicts = sorted((node_ids | shared_ids) & existing_nodes)
        if conflicts:
            # M3-05b: a creation plan may only declare *new* nodes. Re-using an
            # existing id makes the projection emit node.add for an id that is
            # already in the project; generation would fail with a confusing
            # DRAFT_REPAIR_BUDGET_EXHAUSTED instead of a repairable plan error.
            report.error(
                "$.layers.nodes",
                f"计划声明的节点 id 已存在于当前工程：{', '.join(conflicts)}。",
                "计划中的 nodes/sharedNodes 只能声明新增节点；复用或修改已有节点请勿再次 "
                "node.add，改用对应的现有节点，或为新增节点换一个唯一 id。",
                code="PLAN_NODE_ID_CONFLICT")
        locked_nodes = {str(node.get("id")) for node in graph.get("nodes") or []
                        if isinstance(node, Mapping) and node.get("locked") is True}
        locked_layers = {str(layer.get("id")) for layer in graph.get("layers") or []
                         if isinstance(layer, Mapping) and layer.get("locked") is True}
        touched = (node_ids | shared_ids) & locked_nodes
        if touched:
            report.error(
                "$.layers.nodes",
                f"计划要写入已锁定的节点：{', '.join(sorted(touched))}。",
                "解锁这些节点，或改用未锁定的节点 id。",
                code="PLAN_LOCKED", repairable=False)
        if locked_layers:
            report.error(
                "$.layers",
                f"当前工程存在锁定层：{', '.join(sorted(locked_layers))}。",
                "锁定层内的改动会被工程拒绝；先解锁或在计划中避开。",
                code="PLAN_LOCKED", repairable=False)

    # -- budget ---------------------------------------------------------
    try:
        operations = plan_operations(canonical, catalog)
    except SoundPlanError as error:  # pragma: no cover - defensive
        report.items.extend(error.diagnostics)
        operations = []
    if len(operations) > MAX_PROJECTED_OPERATIONS:
        report.error("$",
                     f"计划需要 {len(operations)} 条图操作，超过单批上限 "
                     f"{MAX_PROJECTED_OPERATIONS}。",
                     "减少声层、节点或连线数量。",
                     code="PLAN_OVER_BUDGET")

    encoded = len(_dumps(canonical).encode("utf-8"))
    if encoded > MAX_PLAN_BYTES:
        report.error("$", f"计划体积 {encoded} 字节，超过上限 {MAX_PLAN_BYTES}。",
                     code="PLAN_OVER_BUDGET")

    if report.items:
        errors = [item for item in report.items if item["severity"] == "error"]
        if errors:
            code = "PLAN_INVALID"
            codes = {item["code"] for item in errors}
            if "PLAN_OVER_BUDGET" in codes:
                code = "PLAN_OVER_BUDGET"
            elif "PLAN_LOCKED" in codes:
                code = "PLAN_LOCKED"
            elif "PLAN_UNSUPPORTED_VERSION" in codes:
                code = "PLAN_UNSUPPORTED_VERSION"
            raise SoundPlanError(
                code,
                "声音设计计划没有通过宿主校验。",
                report.items,
                retryable=any(item.get("repairable") for item in errors))
    return canonical


def _all_nodes(layers: Sequence[Mapping[str, Any]],
               shared: Sequence[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    nodes: List[Mapping[str, Any]] = [node for node in shared]
    for layer in layers:
        nodes.extend(layer.get("nodes") or [])
    return nodes


def _endpoint(report: _Report, value: Any, path: str) -> Optional[dict]:
    item = _mapping(report, value, path, _ENDPOINT_KEYS)
    if item is None:
        return None
    node_id = item.get("nodeId")
    port_id = item.get("portId")
    if not isinstance(node_id, str) or not node_id:
        report.error(f"{path}.nodeId", f"{path}.nodeId 必须是节点 id。")
        return None
    if not isinstance(port_id, str) or not port_id:
        report.error(f"{path}.portId", f"{path}.portId 必须是端口 id。")
        return None
    return {"nodeId": node_id, "portId": port_id}


def _check_endpoint(report: _Report, endpoint: Mapping[str, Any], path: str,
                    known: Set[str],
                    node_modules: Mapping[str, Mapping[str, Any]],
                    direction: str) -> None:
    node_id = endpoint["nodeId"]
    if node_id not in known:
        report.error(f"{path}.nodeId",
                     f"端点引用了不存在的节点 {node_id}。",
                     "连线与输出只能指向计划中声明过的节点。",
                     code="PLAN_UNKNOWN_REFERENCE")
        return
    module = node_modules.get(node_id) or {}
    available = _ports(module, direction)
    if module and endpoint["portId"] not in available:
        report.error(f"{path}.portId",
                     f"节点 {node_id} 没有 {direction} 端口 "
                     f"{endpoint['portId']}。",
                     f"可用端口：{', '.join(sorted(available))}。",
                     code="PLAN_UNKNOWN_PORT")


def _dumps(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


# ---------------------------------------------------------------------------
# Host identity
# ---------------------------------------------------------------------------


def bind_host_identity(plan: Mapping[str, Any], *, identity: Mapping[str, Any],
                       model: Optional[Mapping[str, Any]] = None,
                       plan_revision: int = PLAN_REVISION_MIN) -> Dict[str, Any]:
    """Attach the fields only the host may decide.

    A model cannot set ``planId``, the base revision, the draft id or the
    applied revision; those describe real host state.
    """

    bound = dict(plan)
    bound["schemaVersion"] = SCHEMA_VERSION
    bound["planId"] = identity.get("planId")
    bound["planRevision"] = int(plan_revision)
    bound["createdAt"] = identity.get("createdAt")
    bound["status"] = identity.get("status", "validated")
    bound["project"] = {
        "sessionId": identity.get("sessionId"),
        "graphId": identity.get("graphId"),
        "fileName": identity.get("fileName"),
    }
    bound["conversationId"] = identity.get("conversationId")
    bound["requestId"] = identity.get("requestId")
    bound["taskId"] = identity.get("taskId")
    bound["runId"] = identity.get("runId")
    bound["baseGraphRevision"] = identity.get("baseGraphRevision")
    bound["baseDefinitionRevision"] = identity.get("baseDefinitionRevision")
    bound["draftId"] = identity.get("draftId")
    bound["appliedRevision"] = identity.get("appliedRevision")
    bound["appliedAt"] = identity.get("appliedAt")
    bound["model"] = {
        "model": None if model is None else model.get("model"),
        "provider": None if model is None else model.get("provider"),
        "route": None if model is None else model.get("route"),
        "latencyMs": None if model is None else model.get("latencyMs"),
        "usage": _canonical_usage(None if model is None else model.get("usage")),
        "synthetic": None if model is None else model.get("synthetic"),
        # M3-05a: effective generation parameters of this call (additive).
        "params": None if model is None else model.get("params"),
    }
    bound.setdefault("support", {})
    bound.setdefault("diagnostics", [])
    bound.setdefault("mapping", None)
    return bound


def _canonical_usage(value: Any) -> Optional[Dict[str, Any]]:
    """Normalise provider usage to the plan's camelCase counters.

    M3-04 first persisted whatever the provider adapter returned
    (``input_tokens``/``output_tokens``/``total_tokens`` plus ``reported`` and
    ``synthetic``), which is the agent-contract shape, not the SoundPlan shape.
    The plan now stores the canonical counters; older saved plans keep their
    original keys and remain readable (see the schema's legacy branch).
    """

    if not isinstance(value, Mapping):
        return None
    aliases = {
        "inputTokens": ("inputTokens", "input_tokens", "promptTokens", "prompt_tokens"),
        "outputTokens": ("outputTokens", "output_tokens", "completionTokens",
                         "completion_tokens"),
        "totalTokens": ("totalTokens", "total_tokens"),
        "reasoningTokens": ("reasoningTokens", "reasoning_tokens"),
    }
    result: Dict[str, Any] = {}
    for canonical, sources in aliases.items():
        for source in sources:
            candidate = value.get(source)
            if isinstance(candidate, int) and not isinstance(candidate, bool) \
                    and candidate >= 0:
                result[canonical] = candidate
                break
    return result or None


# ---------------------------------------------------------------------------
# Plan -> operations projection
# ---------------------------------------------------------------------------


def plan_operations(plan: Mapping[str, Any],
                    catalog: Optional[Sequence[Mapping[str, Any]]] = None
                    ) -> List[dict]:
    """The restricted operation batch the plan asks for.

    The host builds this itself so it can (a) prove the plan is expressible in
    the current operation vocabulary and (b) compare the model's own operations
    against the design instead of trusting the model's claims.

    When ``catalog`` is given, every declared parameter a plan node omitted is
    filled with the module definition's default. The native engine requires a
    value for every parameter the module declares, so a projection that skipped
    defaults would build a document that cannot render.
    """

    index = catalog_index(catalog or [])

    def resolved(node: Mapping[str, Any]) -> Dict[str, float]:
        parameters = {str(key): float(value)
                      for key, value in (node.get("parameters") or {}).items()}
        module = index.get(f"{node['moduleId']}@{node['moduleVersion']}")
        for parameter in (module or {}).get("parameters") or []:
            if not isinstance(parameter, Mapping):
                continue
            parameter_id = str(parameter.get("id"))
            if parameter_id in parameters:
                continue
            default = parameter.get("default")
            if isinstance(default, (int, float)) and not isinstance(default, bool):
                parameters[parameter_id] = float(default)
        return parameters

    operations: List[dict] = []
    for node in _all_nodes(plan.get("layers") or [], plan.get("sharedNodes") or []):
        entry = {
            "type": "node.add",
            "node": {
                "id": node["nodeId"],
                "moduleId": node["moduleId"],
                "moduleVersion": node["moduleVersion"],
                "parameters": resolved(node),
            },
        }
        operations.append(entry)
    for connection in plan.get("connections") or []:
        operations.append({
            "type": "connection.add",
            "connection": {
                "id": connection["connectionId"],
                "from": dict(connection["from"]),
                "to": dict(connection["to"]),
            },
        })
    for node in _all_nodes(plan.get("layers") or [], plan.get("sharedNodes") or []):
        for parameter_id, points in (node.get("envelopes") or {}).items():
            operations.append({
                "type": "envelope.set",
                "nodeId": node["nodeId"],
                "parameterId": parameter_id,
                "points": [dict(point) for point in points],
            })
    output = plan.get("output")
    if output is not None:
        operations.append({"type": "output.set", "output": dict(output)})
    return operations


# ---------------------------------------------------------------------------
# Operation conformance: did the model's batch implement the plan?
# ---------------------------------------------------------------------------


def check_operation_conformance(plan: Mapping[str, Any],
                                operations: Sequence[Mapping[str, Any]]
                                ) -> List[dict]:
    """Compare the model's operation batch with the plan's declared structure.

    Returns diagnostics for anything the plan asked for that the batch does not
    build. Extra nodes the plan never mentioned are allowed (the model may need
    a helper), but they are reported as ``info`` so the mapping can show them.
    """

    diagnostics: List[dict] = []
    added: Dict[str, Mapping[str, Any]] = {}
    connections: Dict[str, Mapping[str, Any]] = {}
    output: Optional[Mapping[str, Any]] = None
    envelopes: Dict[Tuple[str, str], Sequence[Mapping[str, Any]]] = {}
    for item in operations:
        if not isinstance(item, Mapping):
            continue
        kind = item.get("type")
        if kind == "node.add":
            node = item.get("node")
            if isinstance(node, Mapping) and isinstance(node.get("id"), str):
                added[str(node["id"])] = node
        elif kind == "connection.add":
            connection = item.get("connection")
            if isinstance(connection, Mapping) and isinstance(connection.get("id"), str):
                connections[str(connection["id"])] = connection
        elif kind == "output.set":
            candidate = item.get("output")
            output = candidate if isinstance(candidate, Mapping) else None
        elif kind == "envelope.set":
            node_id = item.get("nodeId")
            parameter_id = item.get("parameterId")
            points = item.get("points")
            if isinstance(node_id, str) and isinstance(parameter_id, str) \
                    and isinstance(points, (list, tuple)):
                envelopes[(node_id, parameter_id)] = points

    for node in _all_nodes(plan.get("layers") or [], plan.get("sharedNodes") or []):
        node_id = node["nodeId"]
        built = added.get(node_id)
        if built is None:
            diagnostics.append(_conformance(
                "PLAN_NODE_MISSING", f"$nodes.{node_id}",
                f"计划声明的节点 {node_id} 没有出现在生成的图操作里。",
                f"补一条 node.add：{node['moduleId']}@{node['moduleVersion']}。"))
            continue
        if built.get("moduleId") != node["moduleId"] \
                or built.get("moduleVersion") != node["moduleVersion"]:
            diagnostics.append(_conformance(
                "PLAN_MODULE_MISMATCH", f"$nodes.{node_id}.moduleId",
                f"节点 {node_id} 的模块是 {built.get('moduleId')}@"
                f"{built.get('moduleVersion')}，计划要求 {node['moduleId']}@"
                f"{node['moduleVersion']}。",
                "按计划使用同一模块与版本，或修改计划。"))
        built_parameters = built.get("parameters") or {}
        for parameter_id, value in (node.get("parameters") or {}).items():
            actual = built_parameters.get(parameter_id)
            if not _is_number(actual):
                diagnostics.append(_conformance(
                    "PLAN_PARAMETER_MISSING", f"$nodes.{node_id}.{parameter_id}",
                    f"计划要求节点 {node_id} 的 {parameter_id}={value}，实际缺失。",
                    "按计划设置该参数。"))
            elif not _close(value, actual):
                diagnostics.append(_conformance(
                    "PLAN_PARAMETER_MISMATCH", f"$nodes.{node_id}.{parameter_id}",
                    f"计划要求节点 {node_id} 的 {parameter_id}={value}，"
                    f"实际为 {actual}。",
                    "按计划的值设置该参数，或调整计划。"))
        for parameter_id, points in (node.get("envelopes") or {}).items():
            if (node_id, parameter_id) not in envelopes:
                diagnostics.append(_conformance(
                    "PLAN_ENVELOPE_MISSING", f"$nodes.{node_id}.{parameter_id}",
                    f"计划要求节点 {node_id} 的 {parameter_id} 包络没有落实。",
                    "补一条 envelope.set。"))
                continue
            mismatch = _envelope_mismatch(points, envelopes[(node_id, parameter_id)])
            if mismatch is not None:
                diagnostics.append(_conformance(
                    "PLAN_ENVELOPE_MISMATCH", f"$nodes.{node_id}.{parameter_id}",
                    f"计划要求节点 {node_id} 的 {parameter_id} 包络与计划不一致：{mismatch}。",
                    "按计划的包络时间点与数值重写 envelope.set。"))
    for connection in plan.get("connections") or []:
        connection_id = connection["connectionId"]
        built = connections.get(connection_id)
        if built is None:
            diagnostics.append(_conformance(
                "PLAN_CONNECTION_MISSING", f"$connections.{connection_id}",
                f"计划声明的连线 {connection_id} 没有建立。",
                "补一条 connection.add。"))
            continue
        pairs = (("from", "from"), ("to", "to"))
        for plan_side, built_side in pairs:
            expected = connection[plan_side]
            actual = built.get(built_side) or {}
            if expected.get("nodeId") != actual.get("nodeId"):
                diagnostics.append(_conformance(
                    "PLAN_CONNECTION_MISMATCH",
                    f"$connections.{connection_id}.{plan_side}.nodeId",
                    f"连线 {connection_id} 的 {plan_side} 节点与计划不一致。",
                    "按计划连接同一对节点。"))
            if expected.get("portId") != actual.get("portId"):
                diagnostics.append(_conformance(
                    "PLAN_CONNECTION_MISMATCH",
                    f"$connections.{connection_id}.{plan_side}.portId",
                    f"连线 {connection_id} 的 {plan_side} 端口与计划不一致。",
                    "按计划的端口连线。"))
    plan_output = plan.get("output")
    if plan_output is not None:
        if output is None:
            diagnostics.append(_conformance(
                "PLAN_OUTPUT_MISSING", "$.output",
                "计划给出了输出端点，但操作批次没有 output.set。",
                "补一条 output.set。"))
        elif output.get("nodeId") != plan_output.get("nodeId") \
                or output.get("portId") != plan_output.get("portId"):
            diagnostics.append(_conformance(
                "PLAN_OUTPUT_MISMATCH", "$.output",
                "output.set 与计划声明的输出端点不一致。",
                "把输出指向计划里的端点。"))
    return diagnostics


def _conformance(code: str, path: str, message: str, suggestion: str) -> dict:
    return {"severity": "error", "code": code, "path": path, "message": message,
            "suggestion": suggestion, "repairable": True}


def planned_node_coverage(plan: Mapping[str, Any],
                          operations: Sequence[Mapping[str, Any]]) -> Tuple[int, int]:
    """``(planned nodes present in the batch, planned nodes total)``.

    This decides whether a batch bears any relation to the plan. A batch that
    omits *some* planned layers is still a real (partial) attempt and is reported
    through :func:`map_plan_to_graph`; a batch that implements none of the planned
    nodes is a different sound and must not be presented as this design.
    """

    planned = {str(node["nodeId"])
               for node in _all_nodes(plan.get("layers") or [],
                                      plan.get("sharedNodes") or [])}
    if not planned:
        return 0, 0
    present = set()
    for item in operations:
        if not isinstance(item, Mapping) or item.get("type") != "node.add":
            continue
        node = item.get("node")
        if isinstance(node, Mapping) and isinstance(node.get("id"), str):
            if node["id"] in planned:
                present.add(str(node["id"]))
    return len(present), len(planned)


# ---------------------------------------------------------------------------
# Plan -> built graph mapping
# ---------------------------------------------------------------------------


def _reachable_from_output(graph: Mapping[str, Any]) -> Set[str]:
    """Node ids on an audio path into the declared output (or any sink)."""

    output = graph.get("output")
    nodes = {str(node.get("id")): node for node in graph.get("nodes") or []
             if isinstance(node, Mapping)}
    incoming: Dict[str, List[str]] = {}
    for connection in graph.get("connections") or []:
        if not isinstance(connection, Mapping):
            continue
        source = (connection.get("from") or {}).get("nodeId")
        target = (connection.get("to") or {}).get("nodeId")
        if isinstance(source, str) and isinstance(target, str):
            incoming.setdefault(target, []).append(source)
    reached: Set[str] = set()
    stack: List[str] = []
    if isinstance(output, Mapping) and isinstance(output.get("nodeId"), str):
        stack.append(str(output["nodeId"]))
    else:
        # No explicit output: treat every node with no consumers as a sink.
        consumed = {target for target in incoming}
        stack.extend(node_id for node_id in nodes if node_id not in consumed)
    while stack:
        node_id = stack.pop()
        if node_id in reached:
            continue
        reached.add(node_id)
        stack.extend(incoming.get(node_id, []))
    return reached


def _close(planned: Any, actual: Any) -> bool:
    """Whether a built value matches a planned one within the documented slack."""

    if not _is_number(planned) or not _is_number(actual):
        return False
    expected = float(planned)
    return abs(float(actual) - expected) <= PARAMETER_TOLERANCE * max(1.0, abs(expected))


def _envelope_mismatch(planned_points: Sequence[Mapping[str, Any]],
                       actual_points: Any) -> Optional[str]:
    """``None`` when the built envelope matches, otherwise a readable reason."""

    if not isinstance(actual_points, (list, tuple)) or len(actual_points) == 0:
        return "包络缺失"
    if len(actual_points) != len(planned_points):
        return f"包络点数计划 {len(planned_points)}，实际 {len(actual_points)}"
    for index, (planned, actual) in enumerate(zip(planned_points, actual_points), start=1):
        if not isinstance(actual, Mapping):
            return f"第 {index} 个包络点不是对象"
        if not _is_number(actual.get("timeSeconds")) \
                or abs(float(actual["timeSeconds"])
                       - float(planned.get("timeSeconds") or 0.0)) > ENVELOPE_TIME_TOLERANCE:
            return (f"第 {index} 个包络时间计划 "
                    f"{planned.get('timeSeconds')}s，实际 {actual.get('timeSeconds')}")
        if not _is_number(actual.get("value")) \
                or abs(float(actual["value"])
                       - float(planned.get("value") or 0.0)) > ENVELOPE_VALUE_TOLERANCE:
            return (f"第 {index} 个包络值计划 {planned.get('value')}，"
                    f"实际 {actual.get('value')}")
    return None


def _endpoint_matches(planned: Mapping[str, Any], actual: Any) -> bool:
    return (isinstance(actual, Mapping)
            and str(actual.get("nodeId")) == str(planned.get("nodeId"))
            and str(actual.get("portId")) == str(planned.get("portId")))


def _forward_path(connections: Sequence[Mapping[str, Any]], start: str,
                  target: Optional[str]) -> Optional[Tuple[List[str], List[str]]]:
    """Shortest connection path from ``start`` to ``target`` (node-to-node).

    Returns ``(connection ids, node ids)`` including both ends, or ``None`` when
    the node cannot reach the declared output. With no declared output every
    node counts as reaching.
    """

    if target is None:
        return ([], [start])
    forward: Dict[str, List[Tuple[str, str]]] = {}
    for connection in connections:
        if not isinstance(connection, Mapping):
            continue
        source = (connection.get("from") or {}).get("nodeId")
        sink = (connection.get("to") or {}).get("nodeId")
        if isinstance(source, str) and isinstance(sink, str):
            forward.setdefault(source, []).append((sink, str(connection.get("id"))))
    queue: List[Tuple[str, List[str], List[str]]] = [(start, [], [start])]
    seen = {start}
    while queue:
        node_id, used, visited = queue.pop(0)
        if node_id == target:
            return used, visited
        for sink, connection_id in forward.get(node_id, []):
            if sink in seen:
                continue
            seen.add(sink)
            queue.append((sink, used + [connection_id], visited + [sink]))
    return None


def _shared_node_ids(plan: Mapping[str, Any]) -> Set[str]:
    return {str(node["nodeId"]) for node in plan.get("sharedNodes") or []}


def map_plan_to_graph(plan: Mapping[str, Any], graph: Mapping[str, Any], *,
                      catalog: Optional[Sequence[Mapping[str, Any]]] = None,
                      checked_at: Optional[str] = None,
                      draft_id: Optional[str] = None) -> Dict[str, Any]:
    """Verify the plan against the *real* built candidate graph.

    The plan is only obeyed when the built document really carries it, so this
    checks the structure itself, never the presence of an id:

    * every declared node (layer nodes *and* shared nodes) exists with the
      planned module id and version;
    * every declared static parameter is present and equal within tolerance;
    * every declared envelope is present with the same points, times and values;
    * every declared connection exists, with the planned source node/port and the
      planned target node/port (a preserved id with swapped endpoints fails);
    * the graph's output endpoint is the planned one;
    * each layer node can reach that output through the current graph, and the
      path does not run through a node or a connection that failed above.

    A layer therefore degrades when the shared bus it depends on is broken, and
    the shared block reports its own status and reasons. ``implemented`` means
    "the structure matches"; it is not an audio measurement.
    """

    nodes = {str(node.get("id")): node for node in graph.get("nodes") or []
             if isinstance(node, Mapping)}
    connections = {str(item.get("id")): item for item in graph.get("connections") or []
                   if isinstance(item, Mapping)}
    graph_connections = list(connections.values())
    declared_output = plan.get("output")
    graph_output = graph.get("output")
    output_matches = (
        declared_output is None
        or (isinstance(graph_output, Mapping)
            and _endpoint_matches(declared_output, graph_output)))
    output_target = (str(declared_output["nodeId"])
                     if isinstance(declared_output, Mapping) else None)

    # -- node health ----------------------------------------------------
    node_reports: Dict[str, Dict[str, Any]] = {}
    unhealthy: Set[str] = set()
    for node in _all_nodes(plan.get("layers") or [], plan.get("sharedNodes") or []):
        node_id = str(node["nodeId"])
        built = nodes.get(node_id)
        report: Dict[str, Any] = {
            "nodeId": node_id, "present": built is not None,
            "moduleOk": False, "reachable": False,
            "parameterTargets": [], "reason": "",
        }
        if built is None:
            report["reason"] = f"节点 {node_id} 不在候选工程中"
            node_reports[node_id] = report
            unhealthy.add(node_id)
            continue
        module_ok = (built.get("moduleId") == node["moduleId"]
                     and built.get("moduleVersion") == node["moduleVersion"])
        report["moduleOk"] = module_ok
        reasons: List[str] = []
        if not module_ok:
            reasons.append(
                f"节点 {node_id} 模块计划 {node['moduleId']}@{node['moduleVersion']}，"
                f"实际 {built.get('moduleId')}@{built.get('moduleVersion')}")
        built_parameters = built.get("parameters") or {}
        for parameter_id, value in (node.get("parameters") or {}).items():
            actual = built_parameters.get(parameter_id)
            matched = _close(value, actual)
            report["parameterTargets"].append({
                "nodeId": node_id, "parameterId": parameter_id,
                "plannedValue": value, "actualValue": actual,
                "status": "matched" if matched else "mismatched",
            })
            if not matched:
                reasons.append(
                    f"节点 {node_id} 的 {parameter_id} 计划 {value}，实际 {actual}")
        built_envelopes = built.get("envelopes") or {}
        for parameter_id, points in (node.get("envelopes") or {}).items():
            mismatch = _envelope_mismatch(points, built_envelopes.get(parameter_id))
            report["parameterTargets"].append({
                "nodeId": node_id, "parameterId": parameter_id,
                "plannedValue": "envelope",
                "actualValue": "envelope" if mismatch is None else mismatch,
                "status": "matched" if mismatch is None else "mismatched",
            })
            if mismatch is not None:
                reasons.append(f"节点 {node_id} 的 {parameter_id} {mismatch}")
        report["reason"] = "；".join(reasons)
        if reasons:
            unhealthy.add(node_id)
        node_reports[node_id] = report

    # -- connection health (id *and* both endpoints) --------------------
    connection_reports: Dict[str, Dict[str, Any]] = {}
    bad_connections: Set[str] = set()
    for connection in plan.get("connections") or []:
        connection_id = str(connection["connectionId"])
        built = connections.get(connection_id)
        report = {"connectionId": connection_id, "present": built is not None,
                  "endpointsOk": False, "reason": ""}
        if built is None:
            report["reason"] = f"连线 {connection_id} 不在候选工程中"
            connection_reports[connection_id] = report
            bad_connections.add(connection_id)
            continue
        problems = []
        if not _endpoint_matches(connection["from"], built.get("from")):
            problems.append(
                f"起点计划 {connection['from'].get('nodeId')}."
                f"{connection['from'].get('portId')}，实际 "
                f"{(built.get('from') or {}).get('nodeId')}."
                f"{(built.get('from') or {}).get('portId')}")
        if not _endpoint_matches(connection["to"], built.get("to")):
            problems.append(
                f"终点计划 {connection['to'].get('nodeId')}."
                f"{connection['to'].get('portId')}，实际 "
                f"{(built.get('to') or {}).get('nodeId')}."
                f"{(built.get('to') or {}).get('portId')}")
        report["endpointsOk"] = not problems
        if problems:
            report["reason"] = f"连线 {connection_id} " + "；".join(problems)
            bad_connections.add(connection_id)
        connection_reports[connection_id] = report

    # -- shared block ---------------------------------------------------
    # Follow the plan's declaration order so the published mapping is stable
    # (a set would reorder between processes).
    declared_shared = [str(node["nodeId"]) for node in plan.get("sharedNodes") or []]
    shared_ids = set(declared_shared)
    shared_present = [node_id for node_id in declared_shared if node_id in nodes]
    shared_reasons: List[str] = []
    if not shared_ids:
        # A plan may declare no shared bus at all; there is then nothing to
        # verify and nothing to repair. "missing" would read as a defect and
        # would send every such build through the repair budget.
        shared_status = "implemented"
    elif not shared_present:
        shared_status = "missing"
        shared_reasons.append("计划声明的共用节点一个都没有建立")
    else:
        if len(shared_present) != len(shared_ids):
            shared_reasons.append(
                "缺少共用节点 "
                + ", ".join(sorted(shared_ids - set(shared_present))))
        for node_id in shared_present:
            report = node_reports.get(node_id) or {}
            if report.get("reason"):
                shared_reasons.append(report["reason"])
            elif _forward_path(graph_connections, node_id, output_target) is None:
                shared_reasons.append(f"共用节点 {node_id} 没有接到输出")
        for connection in plan.get("connections") or []:
            endpoints = {str(connection["from"].get("nodeId")),
                         str(connection["to"].get("nodeId"))}
            if endpoints and endpoints <= shared_ids:
                report = connection_reports.get(str(connection["connectionId"])) or {}
                if report.get("reason"):
                    shared_reasons.append(report["reason"])
        if not output_matches:
            shared_reasons.append("工程输出与计划的输出端点不一致")
        shared_status = "implemented" if not shared_reasons else "partial"

    # -- layers ---------------------------------------------------------
    layer_results: List[dict] = []
    counts = {status: 0 for status in MAPPING_STATUSES}
    for layer in plan.get("layers") or []:
        layer_id = str(layer["layerId"])
        planned_nodes = list(layer.get("nodes") or [])
        present: List[str] = []
        missing: List[str] = []
        targets: List[dict] = []
        reasons: List[str] = []
        path_connections: List[str] = []
        output_path = False
        for planned in planned_nodes:
            node_id = str(planned["nodeId"])
            report = node_reports.get(node_id) or {}
            if not report.get("present"):
                missing.append(node_id)
                continue
            present.append(node_id)
            targets.extend(report.get("parameterTargets") or [])
            if report.get("reason"):
                reasons.append(report["reason"])
        for node_id in present:
            path = _forward_path(graph_connections, node_id, output_target)
            if path is None:
                reasons.append(f"声层 {layer_id} 的节点 {node_id} 没有接到输出")
                continue
            path_connections.extend(path[0])
            # A broken node anywhere on the way to the output (typically the
            # shared bus the layer routes through) really changes this layer.
            unhealthy_on_path = [item for item in path[1] if item in unhealthy]
            if unhealthy_on_path:
                reasons.append(
                    f"声层 {layer_id} 到输出的路径经过未按计划落实的节点 "
                    + ", ".join(sorted(set(unhealthy_on_path))))
        if present:
            output_path = all(
                _forward_path(graph_connections, node_id, output_target) is not None
                for node_id in present)
        if present and not output_matches:
            reasons.append("工程输出端点与计划不一致")
        # Connections that touch this layer's own nodes must match the plan.
        declared_connections: List[str] = []
        broken_connections: List[str] = []
        for connection in plan.get("connections") or []:
            endpoints = {str(connection["from"].get("nodeId")),
                         str(connection["to"].get("nodeId"))}
            if not endpoints & set(str(node["nodeId"]) for node in planned_nodes):
                continue
            connection_id = str(connection["connectionId"])
            report = connection_reports.get(connection_id) or {}
            if report.get("reason"):
                reasons.append(report["reason"])
                broken_connections.append(connection_id)
            else:
                declared_connections.append(connection_id)
        # A shared bus this layer routes through must really be healthy.
        shared_on_path = sorted(shared_ids & set(present))
        for shared in (layer.get("sharedNodeIds") or []):
            if shared not in shared_ids:
                continue
            if shared not in nodes:
                reasons.append(f"共用节点 {shared} 不在候选工程中")
        if shared_status == "missing" and (layer.get("sharedNodeIds") or []):
            reasons.append("该声层依赖的共用路径没有建立")
        # Deduplicate while keeping order.
        unique_reasons = list(dict.fromkeys(reasons))
        if layer.get("support") == "unsupported":
            status = "unsupported"
            unique_reasons = [layer.get("supportReason")
                              or "当前 SDK 无法实现该声层。"]
        elif not planned_nodes:
            status = "missing"
            unique_reasons = ["计划声层没有声明任何候选节点。"]
        elif not present:
            status = "missing"
        elif unique_reasons:
            status = "partial"
        else:
            status = "implemented"
        counts[status] += 1
        layer_results.append({
            "layerId": layer_id, "status": status,
            "nodeIds": sorted(present),
            # Plan attribution: the declared connections this layer owns.
            "connectionIds": sorted(set(declared_connections)),
            # Audio path actually used to reach the output.
            "pathConnectionIds": sorted(set(path_connections)),
            "parameterTargets": targets,
            "outputPath": bool(output_path),
            "missingNodeIds": sorted(missing),
            "missingConnectionIds": sorted(set(broken_connections)),
            "reason": "；".join(unique_reasons),
        })

    # Connection ids used by a layer's path are real graph content; the plan's
    # own declared connections are reported separately by `shared`/`layers`.
    control_results: List[dict] = []
    node_owner: Dict[str, str] = {}
    for layer in plan.get("layers") or []:
        for node in layer.get("nodes") or []:
            node_owner[str(node["nodeId"])] = str(layer["layerId"])
    for control in plan.get("controls") or []:
        affected = list(control.get("affectsLayerIds") or [])
        wired_nodes: List[str] = []
        for connection in connections.values():
            source = (connection.get("from") or {}).get("nodeId")
            if not isinstance(source, str) or source not in nodes:
                continue
            if str(nodes[source].get("moduleId") or "") != "anae.lfo":
                continue
            target = (connection.get("to") or {}).get("nodeId")
            if isinstance(target, str) and node_owner.get(target) in affected:
                wired_nodes.append(target)
        if wired_nodes:
            control_results.append({
                "controlId": str(control["controlId"]), "layerIds": affected,
                "status": "partial", "wiredNodeIds": sorted(set(wired_nodes)),
                "reason": "只由工程内部 LFO 驱动，没有外部参数绑定。"})
        else:
            control_results.append({
                "controlId": str(control["controlId"]), "layerIds": affected,
                "status": "unsupported", "wiredNodeIds": [],
                "reason": "当前受限操作集没有外部参数/事件绑定，工程内没有对应映射。"})

    summary = {
        "implemented": counts.get("implemented", 0),
        "partial": counts.get("partial", 0),
        "missing": counts.get("missing", 0),
        "unsupported": counts.get("unsupported", 0),
        "total": len(layer_results),
    }
    unmapped = sorted(set(nodes) - set(node_owner) - shared_ids)
    return {
        "checkedAt": checked_at,
        "graphRevision": graph.get("revision"),
        "draftId": draft_id,
        "layers": layer_results,
        "shared": {
            "nodeIds": shared_present,
            "status": shared_status,
            "reason": "；".join(dict.fromkeys(shared_reasons)),
            "parameterTargets": [
                target
                for node_id in shared_present
                for target in (node_reports.get(node_id) or {}).get("parameterTargets") or []
            ],
        },
        "controls": control_results,
        "summary": summary,
        "unmappedNodeIds": unmapped,
        "output": {
            "planned": declared_output,
            "actual": graph_output,
            "matches": output_matches,
        },
    }


def mapping_differences(mapping: Mapping[str, Any]) -> List[dict]:
    """Everything the built graph does not match, in plan order.

    ``unsupported`` layers are not differences: the plan itself says the SDK
    cannot build them, so retrying would not help.
    """

    differences: List[dict] = []
    shared = mapping.get("shared") or {}
    if shared.get("status") in ("missing", "partial"):
        differences.append({
            "kind": "shared", "id": "shared",
            "status": shared.get("status"), "reason": shared.get("reason") or "",
        })
    for layer in mapping.get("layers") or []:
        status = layer.get("status")
        if status == "implemented" or status == "unsupported":
            continue
        differences.append({
            "kind": "layer", "id": str(layer.get("layerId")),
            "status": status, "reason": layer.get("reason") or "",
        })
    return differences


def mapping_diagnostics(mapping: Mapping[str, Any]) -> List[dict]:
    """Repair diagnostics for the generation step, with expected vs actual."""

    diagnostics: List[dict] = []
    for difference in mapping_differences(mapping):
        if difference["kind"] == "shared":
            diagnostics.append({
                "severity": "error", "code": "PLAN_SHARED_PATH_MISMATCH",
                "path": "$.sharedNodes",
                "message": "共用节点或输出路径没有按计划落实："
                           + (difference["reason"] or "结构不一致"),
                "suggestion": "按计划设置共用节点的参数与包络，并保持混音器到输出的连线端点。",
                "repairable": True,
            })
            continue
        layer_id = difference["id"]
        layer = next((item for item in mapping.get("layers") or []
                      if str(item.get("layerId")) == layer_id), {})
        if difference["status"] == "missing":
            missing = ", ".join(layer.get("missingNodeIds") or []) or "（无节点）"
            diagnostics.append({
                "severity": "error", "code": "PLAN_LAYER_MISSING",
                "path": f"$.layers[{layer_id}]", "layerId": layer_id,
                "message": f"声层 {layer_id} 的节点没有建立：{missing}",
                "suggestion": "按计划补上该声层的节点与连线。",
                "repairable": True,
            })
            continue
        mismatched = [target for target in layer.get("parameterTargets") or []
                      if target.get("status") != "matched"]
        details = [difference["reason"]] if difference["reason"] else []
        for target in mismatched[:6]:
            details.append(
                f"{target['nodeId']}.{target['parameterId']} 计划 "
                f"{target.get('plannedValue')}，实际 {target.get('actualValue')}")
        diagnostics.append({
            "severity": "error", "code": "PLAN_LAYER_PARTIAL",
            "path": f"$.layers[{layer_id}]", "layerId": layer_id,
            "message": f"声层 {layer_id} 只部分落实：" + "；".join(details[:8]),
            "suggestion": "按计划修正节点参数、包络、连线端点与输出路径。",
            "repairable": True,
        })
    return diagnostics


# ---------------------------------------------------------------------------
# Capability support: never let the plan claim what the SDK cannot wire
# ---------------------------------------------------------------------------

#: What the restricted operation vocabulary can express today. Kept explicit so
#: a plan that asks for external parameter binding is *degraded*, not faked.
FEATURES = {
    "nodeAndConnectionGraph": {"support": "wired",
                               "detail": "node.add / connection.add 由 Core 校验并落图。"},
    "staticParameters": {"support": "wired",
                         "detail": "parameter.set 接受目录范围内的有限数值。"},
    "parameterEnvelopes": {"support": "wired",
                           "detail": "envelope.set 写入参数包络；Core 校验时间点严格递增。"},
    "scheduledEvents": {"support": "wired",
                        "detail": "event-source 模块与时间线触发事件可表达固定时刻的触发。"},
    "internalModulation": {"support": "partial",
                           "detail": "anae.lfo 的 controlOut 可驱动 gain.modulationIn，速率与深度是静态参数。"},
    "externalContinuousControls": {
        "support": "unsupported",
        "detail": "受限操作集没有公开参数绑定；RPM/Throttle/Speed 等外部量无法写入工程。"},
    "externalEvents": {
        "support": "unsupported",
        "detail": "没有 Step/碰撞等外部事件入口；只能使用工程内 event-source 定时触发。"},
    "stateTransitions": {
        "support": "unsupported",
        "detail": "SoundGraph 没有状态机；状态与转换只在计划里描述。"},
    "deterministicSeed": {
        "support": "partial",
        "detail": "噪声模块的种子由工程决定，计划只能描述期望的随机幅度。"},
}


def capability_support(plan: Mapping[str, Any]) -> Dict[str, Any]:
    """The host's honest statement of what this plan can actually wire."""

    unsupported: List[dict] = []
    design_type = (plan.get("intent") or {}).get("designType")
    if plan.get("controls"):
        unsupported.append({
            "feature": "externalContinuousControls",
            "reason": FEATURES["externalContinuousControls"]["detail"],
        })
    if (plan.get("procedural") or {}).get("states"):
        unsupported.append({"feature": "stateTransitions",
                            "reason": FEATURES["stateTransitions"]["detail"]})
    if (plan.get("procedural") or {}).get("events") and design_type == "procedural":
        unsupported.append({"feature": "externalEvents",
                            "reason": FEATURES["externalEvents"]["detail"]})
    randomness = (plan.get("targets") or {}).get("randomness") \
        or ((plan.get("procedural") or {}).get("random"))
    if isinstance(randomness, Mapping) and randomness.get("kind") == "seeded":
        unsupported.append({"feature": "deterministicSeed",
                            "reason": FEATURES["deterministicSeed"]["detail"]})
    return {
        "host": CONTRACT,
        "contract": CONTRACT,
        "features": {name: dict(value) for name, value in FEATURES.items()},
        "unsupported": unsupported,
    }


def apply_support_to_layers(plan: Dict[str, Any]) -> Dict[str, Any]:
    """Downgrade layer support claims the host cannot honour.

    A layer that declares ``wired`` but only exists in prose (no candidate node)
    becomes ``planned``; a layer that needs an unsupported feature becomes
    ``unsupported`` with a reason. The model can never raise its own support
    level.
    """

    for layer in plan.get("layers") or []:
        if not layer.get("nodes"):
            if layer.get("support") == "wired":
                layer["support"] = "partial"
                layer["supportReason"] = "计划声层没有给出候选节点，宿主无法落实。"
            elif layer.get("support") is None:
                layer["support"] = "unsupported"
                layer["supportReason"] = "计划声层没有给出候选节点。"
        elif layer.get("support") == "unsupported" and layer.get("nodes"):
            # The plan asked for nodes, so the host will try to build them.
            layer["support"] = "wired"
            layer.pop("supportReason", None)
        elif layer.get("support") is None:
            # The host, not the model, states that the layer is buildable.
            layer["support"] = "wired"
            layer.pop("supportReason", None)
    support = capability_support(plan)
    plan["support"] = support
    if plan.get("controls"):
        for control in plan["controls"]:
            control["support"] = "unsupported"
            control["supportReason"] = (
                "受限操作集没有外部参数绑定；该控制只作为设计目标保留。")
    return plan


def plan_status_after_use(status: str) -> str:
    """The only statuses a persisted plan may move to."""

    return status if status in PLAN_STATUSES else "validated"
