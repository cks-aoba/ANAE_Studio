"""SoundEditPlan v1: iterative-edit contract, host validation and scope checking.

M3-05 lets the Agent keep working on an *existing* sound program. The model no
longer decides a whole graph; it states a **local edit intent** — which nodes,
parameters, envelopes or structures it will touch, what must stay exactly as it
is, and what it expects to change — and then proposes restricted SDK operations
for that edit.

The project document stays the only source of truth. An edit plan describes a
proposal bound to one base revision; the host owns identity, revisions, status
and the final scope verdict:

* :func:`validate_edit_plan` checks shape, units, references, real modules,
  parameters/ports, locks, preserve/target conflicts and the operation budget
  against the *live* graph (plus the applied SoundPlan as a hint for logical
  layers);
* :func:`semantic_diff` compares the real base graph with the real candidate
  graph, ignoring serialisation order/timestamps;
* :func:`check_edit_scope` verifies that every difference is authorised by the
  plan, that preserved layers/nodes/parameters really stayed the same, and that
  changes which alter the audio path of other layers are declared and visible;
* :func:`scope_diagnostics` returns repair diagnostics for the generation step.

Nothing here mutates a graph, calls a model or renders audio.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from . import soundplan

SCHEMA_VERSION = "1.0"
CONTRACT = "anae-sound-edit-plan/1"
EDIT_ID_PATTERN = re.compile(r"^edit-[0-9a-f]{16}$")

EDIT_TYPES = ("parameter", "envelope", "structure", "clarify")
EDIT_STATUSES = ("validated", "applied", "discarded", "expired", "rejected",
                 "cancelled")
PARAMETER_CHANGES = ("lower", "higher", "set", "unspecified")
INFINITY = float("inf")

MAX_TARGET_LAYERS = 16
MAX_TARGET_NODES = 32
MAX_PARAMETER_TARGETS = 32
MAX_ENVELOPE_TARGETS = 16
MAX_NEW_NODES = 16
MAX_REMOVE_NODES = 16
MAX_NEW_CONNECTIONS = 32
MAX_REMOVE_CONNECTIONS = 16
MAX_PRESERVE_LAYERS = 8
MAX_PRESERVE_NODES = 32
MAX_PRESERVE_PARAMETERS = 32
MAX_SHARED_IMPACT = 8
MAX_EXPECTED_CHANGES = 16
MAX_CONSTRAINTS = 12
MAX_ASSUMPTIONS = 8
MAX_CLARIFICATION_CANDIDATES = 8
MAX_EDIT_PLAN_BYTES = 128 * 1024
MAX_REQUEST_TEXT = 4_000
MAX_SUMMARY_TEXT = 400
MAX_OPERATIONS = 128

NODE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
MODULE_KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*@[0-9A-Za-z][0-9A-Za-z.+-]*$")
LAYER_ID_PATTERN = re.compile(r"^[a-z][a-z0-9-]{1,31}$")

_TOP_KEYS = {
    "schemaVersion", "editId", "editRevision", "createdAt", "status", "project",
    "conversationId", "requestId", "taskId", "runId", "baseGraphRevision",
    "baseDefinitionRevision", "draftId", "appliedRevision", "appliedAt", "model",
    "appliedPlanId", "intent", "clarification", "targets", "preserve",
    "sharedImpact", "expectedChanges", "constraints", "assumptions", "diagnostics",
    "scopeCheck", "planMapping",
}
_INTENT_KEYS = {"summary", "editType", "requestText"}
_CLARIFICATION_KEYS = {"needed", "question", "candidates"}
_CANDIDATE_KEYS = {"kind", "id", "label", "reason"}
_TARGETS_KEYS = {
    "layers", "nodes", "parameters", "envelopes", "newNodes", "removeNodes",
    "newConnections", "removeConnections", "output",
}
_TARGET_LAYER_KEYS = {"layerId", "nodeIds", "reason"}
_TARGET_NODE_KEYS = {"nodeId", "reason"}
_PARAMETER_TARGET_KEYS = {"nodeId", "parameterId", "change", "expectedValue",
                          "reason"}
_ENVELOPE_TARGET_KEYS = {"nodeId", "parameterId", "expectedPoints", "reason"}
_NEW_NODE_KEYS = {"nodeId", "moduleId", "moduleVersion", "layerId", "purpose"}
_REMOVE_NODE_KEYS = {"nodeId", "reason"}
_NEW_CONNECTION_KEYS = {"connectionId", "from", "to", "reason"}
_REMOVE_CONNECTION_KEYS = {"connectionId", "reason"}
_ENDPOINT_KEYS = {"nodeId", "portId"}
_OUTPUT_KEYS = {"nodeId", "portId"}
_PRESERVE_KEYS = {"layers", "nodes", "parameters", "connections"}
_PRESERVE_LAYER_KEYS = {"layerId", "nodeIds", "reason"}
_PRESERVE_NODE_KEYS = {"nodeId", "reason"}
_PRESERVE_PARAMETER_KEYS = {"nodeId", "parameterId", "reason"}
_PRESERVE_CONNECTION_KEYS = {"connectionId", "reason"}
_SHARED_IMPACT_KEYS = {"nodeId", "effect", "affectsLayerIds", "reason"}
_EXPECTED_CHANGE_KEYS = {"target", "before", "after", "reason"}
_CONSTRAINTS_KEYS = {"hard", "soft"}
_ASSUMPTION_KEYS = {"field", "value", "reason"}

PARAMETER_TOLERANCE = 1e-6
ENVELOPE_TOLERANCE = 1e-6

#: Parameters that only enable extra mixer capacity and cannot alter the gain
#: or routing of inputs that already existed. A shared node whose only change is
#: one of these (plus added inputs) counts as an *additive* shared change.
CAPACITY_PARAMETERS: Dict[str, Set[str]] = {"anae.mixer": {"inputs"}}


class EditPlanError(Exception):
    """A structured edit-plan failure with public diagnostics."""

    def __init__(self, code: str, message: str,
                 diagnostics: Optional[List[dict]] = None, *,
                 retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.diagnostics = diagnostics or []
        self.retryable = retryable

    def to_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message,
                "diagnostics": self.diagnostics, "retryable": self.retryable}


class _Report:
    def __init__(self) -> None:
        self.items: List[dict] = []

    def error(self, code: str, path: str, message: str, suggestion: str = "",
              *, repairable: bool = True) -> None:
        self.items.append({
            "severity": "error", "code": code, "path": path,
            "message": message, "suggestion": suggestion,
            "repairable": repairable,
        })


def _is_number(value: Any) -> bool:
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(float(value)))


def _text(report: _Report, value: Any, path: str, *, limit: int,
          required: bool = False) -> Optional[str]:
    if value is None:
        if required:
            report.error("EDIT_INVALID", path, f"{path} 必填。")
        return None
    if not isinstance(value, str):
        report.error("EDIT_INVALID", path, f"{path} 必须是字符串。")
        return None
    text = value.strip()
    if required and text == "":
        report.error("EDIT_INVALID", path, f"{path} 不能为空。")
        return None
    if len(text) > limit:
        report.error("EDIT_INVALID", path, f"{path} 超过 {limit} 个字符。")
        return text[:limit]
    return text


def _enum(report: _Report, value: Any, path: str, allowed: Sequence[str],
          *, required: bool = False) -> Optional[str]:
    if value is None:
        if required:
            report.error("EDIT_INVALID", path,
                         f"{path} 必填，可选值：{'、'.join(allowed)}。")
        return None
    if not isinstance(value, str) or value not in allowed:
        report.error("EDIT_INVALID", path,
                     f"{path}={value!r} 不在允许范围内。",
                     f"使用以下之一：{'、'.join(allowed)}。")
        return None
    return value


def _mapping(report: _Report, value: Any, path: str,
             allowed: Set[str]) -> Optional[Mapping[str, Any]]:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        report.error("EDIT_INVALID", path, f"{path} 必须是对象。")
        return None
    extra = set(value) - allowed
    if extra:
        report.error("EDIT_INVALID", path,
                     f"{path} 含非法扩展字段：{', '.join(sorted(extra))}。",
                     "只使用契约声明的字段。")
    return value


def _sequence(report: _Report, value: Any, path: str, *, limit: int,
              required: bool = False, minimum: int = 0) -> Optional[list]:
    if value is None:
        if required:
            report.error("EDIT_INVALID", path, f"{path} 必填。")
        return None
    if not isinstance(value, (list, tuple)):
        report.error("EDIT_INVALID", path, f"{path} 必须是数组。")
        return None
    if len(value) < minimum:
        report.error("EDIT_INVALID", path, f"{path} 至少需要 {minimum} 项。")
    if len(value) > limit:
        report.error("EDIT_OVER_BUDGET", path,
                     f"{path} 最多 {limit} 项，实际 {len(value)} 项。")
        return list(value)[:limit]
    return list(value)


def _endpoint(report: _Report, value: Any, path: str) -> Optional[dict]:
    item = _mapping(report, value, path, _ENDPOINT_KEYS)
    if item is None:
        return None
    node_id, port_id = item.get("nodeId"), item.get("portId")
    if not isinstance(node_id, str) or not node_id:
        report.error("EDIT_INVALID", f"{path}.nodeId", f"{path}.nodeId 必须是节点 id。")
        return None
    if not isinstance(port_id, str) or not port_id:
        report.error("EDIT_INVALID", f"{path}.portId", f"{path}.portId 必须是端口 id。")
        return None
    return {"nodeId": node_id, "portId": port_id}


# ---------------------------------------------------------------------------
# Graph / plan helpers
# ---------------------------------------------------------------------------


def _graph_nodes(graph: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
    return {str(node.get("id")): node for node in graph.get("nodes") or []
            if isinstance(node, Mapping)}


def _graph_connections(graph: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
    return {str(item.get("id")): item for item in graph.get("connections") or []
            if isinstance(item, Mapping)}


def _graph_layers(graph: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
    return {str(layer.get("id")): layer for layer in graph.get("layers") or []
            if isinstance(layer, Mapping)}


def _catalog_index(catalog: Sequence[Mapping[str, Any]]) -> Dict[str, Mapping[str, Any]]:
    return {f"{entry.get('id')}@{entry.get('version')}": entry
            for entry in catalog if isinstance(entry, Mapping)}


def _parameter_spec(module: Mapping[str, Any], parameter_id: str) -> Optional[Mapping[str, Any]]:
    for parameter in module.get("parameters") or []:
        if isinstance(parameter, Mapping) and parameter.get("id") == parameter_id:
            return parameter
    return None


def _ports(module: Mapping[str, Any], direction: str) -> Set[str]:
    return {str(port.get("id")) for port in module.get(direction) or []
            if isinstance(port, Mapping)}


def _plan_layers(applied_plan: Optional[Mapping[str, Any]]) -> Dict[str, Mapping[str, Any]]:
    if not isinstance(applied_plan, Mapping):
        return {}
    return {str(layer.get("layerId")): layer
            for layer in applied_plan.get("layers") or []
            if isinstance(layer, Mapping)}


def _layer_mapping(applied_plan: Optional[Mapping[str, Any]]) -> Dict[str, List[str]]:
    if not isinstance(applied_plan, Mapping):
        return {}
    mapping = applied_plan.get("mapping")
    result: Dict[str, List[str]] = {}
    if isinstance(mapping, Mapping):
        for layer in mapping.get("layers") or []:
            if isinstance(layer, Mapping) and isinstance(layer.get("layerId"), str):
                result[str(layer["layerId"])] = [
                    str(item) for item in layer.get("nodeIds") or []
                    if isinstance(item, str)]
    for layer_id, layer in _plan_layers(applied_plan).items():
        result.setdefault(layer_id, [
            str(node.get("nodeId")) for node in layer.get("nodes") or []
            if isinstance(node, Mapping) and isinstance(node.get("nodeId"), str)])
    return result


def resolve_logical_layer_nodes(applied_plan: Optional[Mapping[str, Any]]) -> Dict[str, List[str]]:
    """Logical layer id → its node ids (from the applied plan mapping or plan)."""

    return _layer_mapping(applied_plan)


def _node_locked(node: Mapping[str, Any], graph_layers: Mapping[str, Mapping[str, Any]]) -> bool:
    if node.get("locked") is True:
        return True
    layer = graph_layers.get(str(node.get("layerId") or "main"))
    return bool(layer is not None and layer.get("locked") is True)


def _forward_path(connections: Sequence[Mapping[str, Any]], start: str,
                  target: Optional[str]) -> Optional[Tuple[List[str], List[str]]]:
    """Connections/nodes on the shortest path from ``start`` to ``target``."""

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


def _upstream_closure(base_graph: Mapping[str, Any], seeds: Set[str]) -> Set[str]:
    """Nodes whose signal feeds any node in ``seeds`` (including ``seeds``)."""

    incoming: Dict[str, List[str]] = {}
    for connection in base_graph.get("connections") or []:
        if not isinstance(connection, Mapping):
            continue
        source = (connection.get("from") or {}).get("nodeId")
        sink = (connection.get("to") or {}).get("nodeId")
        if isinstance(source, str) and isinstance(sink, str):
            incoming.setdefault(sink, []).append(source)
    result: Set[str] = set()
    stack = list(seeds)
    while stack:
        node_id = stack.pop()
        if node_id in result:
            continue
        result.add(node_id)
        stack.extend(incoming.get(node_id, []))
    return result


def _shared_node_ids_in_graph(base_graph: Mapping[str, Any],
                              applied_plan: Optional[Mapping[str, Any]]) -> Set[str]:
    """Nodes that route more than one existing layer (shared buses/effects)."""

    shared: Set[str] = set()
    if isinstance(applied_plan, Mapping):
        for node in applied_plan.get("sharedNodes") or []:
            if isinstance(node, Mapping) and isinstance(node.get("nodeId"), str):
                shared.add(str(node["nodeId"]))
    nodes = _graph_nodes(base_graph)
    output = base_graph.get("output")
    output_node = output.get("nodeId") if isinstance(output, Mapping) else None
    connections = list(_graph_connections(base_graph).values())
    # A node is shared when audio paths from nodes of two different graph layers
    # pass through it to the output.
    owners: Dict[str, Set[str]] = {}
    for node_id, node in nodes.items():
        path = _forward_path(connections, node_id, str(output_node) if output_node else None)
        if path is None:
            continue
        layer_id = str(node.get("layerId") or "main")
        for visited in path[1]:
            owners.setdefault(visited, set()).add(layer_id)
    for node_id, layer_ids in owners.items():
        if len(layer_ids) > 1:
            shared.add(node_id)
    return shared


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def validate_edit_plan(raw: Any, *, catalog: Sequence[Mapping[str, Any]],
                       graph: Mapping[str, Any],
                       applied_plan: Optional[Mapping[str, Any]] = None
                       ) -> Dict[str, Any]:
    """Validate a model-authored edit-plan body and return its canonical form.

    Raises :class:`EditPlanError` when anything is wrong. Host identity fields
    are not accepted from the model and are added by :func:`bind_edit_identity`.
    Logical layer ids come from the applied SoundPlan (when there is one); node
    ids always refer to the live graph.
    """

    report = _Report()
    index = _catalog_index(catalog)
    plan = _mapping(report, raw, "$", _TOP_KEYS)
    if plan is None:
        raise EditPlanError("EDIT_INVALID", "编辑计划必须是 JSON 对象。",
                            [{"severity": "error", "code": "EDIT_INVALID",
                              "path": "$", "message": "not an object",
                              "suggestion": "输出契约声明的计划对象。",
                              "repairable": True}])
    for host_key in ("editId", "editRevision", "createdAt", "status", "project",
                     "conversationId", "requestId", "taskId", "runId",
                     "baseGraphRevision", "baseDefinitionRevision", "draftId",
                     "appliedRevision", "appliedAt", "model", "appliedPlanId",
                     "diagnostics", "scopeCheck", "planMapping"):
        plan.pop(host_key, None)

    version = plan.get("schemaVersion")
    if version != SCHEMA_VERSION:
        report.error("EDIT_UNSUPPORTED_VERSION", "$.schemaVersion",
                     f"schemaVersion 必须是 {SCHEMA_VERSION!r}，实际 {version!r}。",
                     repairable=False)

    canonical: Dict[str, Any] = {"schemaVersion": SCHEMA_VERSION}
    nodes = _graph_nodes(graph)
    graph_layers = _graph_layers(graph)
    connections = _graph_connections(graph)
    plan_layers = _plan_layers(applied_plan)
    layer_nodes = _layer_mapping(applied_plan)

    # -- intent ---------------------------------------------------------
    intent = _mapping(report, plan.get("intent"), "$.intent", _INTENT_KEYS)
    intent_out: Dict[str, Any] = {}
    if intent is None:
        report.error("EDIT_INVALID", "$.intent", "编辑计划缺少 intent。")
    else:
        summary = _text(report, intent.get("summary"), "$.intent.summary",
                        limit=MAX_SUMMARY_TEXT, required=True)
        if summary:
            intent_out["summary"] = summary
        edit_type = _enum(report, intent.get("editType"), "$.intent.editType",
                          EDIT_TYPES, required=True)
        if edit_type:
            intent_out["editType"] = edit_type
        request_text = _text(report, intent.get("requestText"),
                             "$.intent.requestText", limit=MAX_REQUEST_TEXT)
        if request_text:
            intent_out["requestText"] = request_text
    canonical["intent"] = intent_out
    edit_type = intent_out.get("editType")

    # -- clarification --------------------------------------------------
    mention = _mapping(report, plan.get("clarification"), "$.clarification",
                       _CLARIFICATION_KEYS)
    clarification: Optional[Dict[str, Any]] = None
    if mention is not None:
        needed = mention.get("needed")
        if not isinstance(needed, bool):
            report.error("EDIT_INVALID", "$.clarification.needed",
                         "clarification.needed 必须是布尔值。")
            needed = False
        if needed:
            question = _text(report, mention.get("question"),
                             "$.clarification.question", limit=400, required=True)
            candidates = _sequence(report, mention.get("candidates"),
                                   "$.clarification.candidates",
                                   limit=MAX_CLARIFICATION_CANDIDATES) or []
            clean_candidates = []
            for position, item in enumerate(candidates):
                path = f"$.clarification.candidates[{position}]"
                entry = _mapping(report, item, path, _CANDIDATE_KEYS)
                if entry is None:
                    continue
                kind = _enum(report, entry.get("kind"), f"{path}.kind",
                             ("layer", "node", "parameter"), required=True)
                target_id = _text(report, entry.get("id"), f"{path}.id",
                                  limit=128, required=True)
                label = _text(report, entry.get("label"), f"{path}.label",
                              limit=200)
                reason = _text(report, entry.get("reason"), f"{path}.reason",
                               limit=200)
                if kind and target_id:
                    clean_candidates.append({"kind": kind, "id": target_id,
                                             "label": label or target_id,
                                             "reason": reason or ""})
            clarification = {"needed": True,
                             "question": question or "请说明要修改哪个声音对象。",
                             "candidates": clean_candidates}
        else:
            clarification = None
    if clarification is not None:
        if edit_type != "clarify":
            report.error("EDIT_INVALID", "$.intent.editType",
                         "clarification.needed=true 时 editType 必须是 clarify。")
    elif edit_type == "clarify":
        report.error("EDIT_INVALID", "$.clarification",
                     "editType=clarify 时必须给出 clarification.needed=true 与问题。")
    canonical["clarification"] = clarification

    # -- targets --------------------------------------------------------
    targets_raw = _mapping(report, plan.get("targets"), "$.targets", _TARGETS_KEYS)
    targets: Dict[str, Any] = {
        "layers": [], "nodes": [], "parameters": [], "envelopes": [],
        "newNodes": [], "removeNodes": [], "newConnections": [],
        "removeConnections": [], "output": None,
    }
    target_node_ids: Set[str] = set()
    target_param_keys: Set[Tuple[str, str]] = set()
    target_env_keys: Set[Tuple[str, str]] = set()
    new_node_ids: Set[str] = set()
    remove_node_ids: Set[str] = set()
    new_connection_ids: Set[str] = set()
    remove_connection_ids: Set[str] = set()
    declared_output: Optional[dict] = None

    if targets_raw is not None:
        # target layers
        for position, item in enumerate(_sequence(
                report, targets_raw.get("layers"), "$.targets.layers",
                limit=MAX_TARGET_LAYERS) or []):
            path = f"$.targets.layers[{position}]"
            entry = _mapping(report, item, path, _TARGET_LAYER_KEYS)
            if entry is None:
                continue
            layer_id = _enum(report, entry.get("layerId"), f"{path}.layerId",
                             tuple(plan_layers.keys()), required=True)
            if layer_id is None:
                report.error("EDIT_UNKNOWN_REFERENCE", f"{path}.layerId",
                             f"逻辑声层 {entry.get('layerId')!r} 不在已应用的声音计划中。",
                             "只能使用当前已应用 SoundPlan 的 layerId；没有计划时请按 nodeId 指定目标。",
                             repairable=True)
                continue
            resolved = [node_id for node_id in layer_nodes.get(layer_id, [])
                        if node_id in nodes]
            if not resolved:
                report.error("EDIT_UNKNOWN_REFERENCE", f"{path}.layerId",
                             f"逻辑声层 {layer_id} 在当前工程中没有对应节点。")
                continue
            target_node_ids.update(resolved)
            targets["layers"].append({
                "layerId": layer_id,
                "nodeIds": sorted(resolved),
                "reason": _text(report, entry.get("reason"), f"{path}.reason",
                                limit=200) or "",
            })
        # target nodes
        for position, item in enumerate(_sequence(
                report, targets_raw.get("nodes"), "$.targets.nodes",
                limit=MAX_TARGET_NODES) or []):
            path = f"$.targets.nodes[{position}]"
            entry = _mapping(report, item, path, _TARGET_NODE_KEYS)
            if entry is None:
                continue
            node_id = _text(report, entry.get("nodeId"), f"{path}.nodeId",
                            limit=128, required=True)
            if not node_id:
                continue
            if node_id not in nodes:
                report.error("EDIT_UNKNOWN_REFERENCE", f"{path}.nodeId",
                             f"节点 {node_id} 不在当前工程中。",
                             "只能指定当前工程真实存在的节点。")
                continue
            target_node_ids.add(node_id)
            targets["nodes"].append({
                "nodeId": node_id,
                "reason": _text(report, entry.get("reason"), f"{path}.reason",
                                limit=200) or "",
            })
        # parameter targets
        for position, item in enumerate(_sequence(
                report, targets_raw.get("parameters"), "$.targets.parameters",
                limit=MAX_PARAMETER_TARGETS) or []):
            path = f"$.targets.parameters[{position}]"
            entry = _mapping(report, item, path, _PARAMETER_TARGET_KEYS)
            if entry is None:
                continue
            node_id = _text(report, entry.get("nodeId"), f"{path}.nodeId",
                            limit=128, required=True)
            parameter_id = _text(report, entry.get("parameterId"),
                                 f"{path}.parameterId", limit=128, required=True)
            if not node_id or not parameter_id:
                continue
            node = nodes.get(node_id)
            if node is None:
                report.error("EDIT_UNKNOWN_REFERENCE", f"{path}.nodeId",
                             f"节点 {node_id} 不在当前工程中。")
                continue
            module = index.get(f"{node.get('moduleId')}@{node.get('moduleVersion')}")
            spec = _parameter_spec(module, parameter_id) if module else None
            if spec is None:
                report.error("EDIT_UNKNOWN_PARAMETER", f"{path}.parameterId",
                             f"节点 {node_id} 的模块没有参数 {parameter_id}。",
                             "使用真实模块目录里的参数 id。")
                continue
            if _node_locked(node, graph_layers):
                report.error("EDIT_LOCKED", path,
                             f"节点 {node_id} 或它所在的层已锁定，不能修改参数 {parameter_id}。",
                             "先解锁，或选择未锁定的节点。", repairable=False)
                continue
            change = _enum(report, entry.get("change"), f"{path}.change",
                           PARAMETER_CHANGES) or "unspecified"
            expected = entry.get("expectedValue")
            if expected is not None:
                if not _is_number(expected):
                    report.error("EDIT_INVALID", f"{path}.expectedValue",
                                 "expectedValue 必须是有限数值。")
                    expected = None
                else:
                    low = float(spec.get("minimum", -INFINITY))
                    high = float(spec.get("maximum", INFINITY))
                    if float(expected) < low or float(expected) > high:
                        report.error(
                            "EDIT_INVALID", f"{path}.expectedValue",
                            f"{expected} 超出参数 {parameter_id} 的范围 "
                            f"[{spec.get('minimum')}, {spec.get('maximum')}] "
                            f"{spec.get('unit', '')}。")
                        expected = None
            if (node_id, parameter_id) in target_param_keys:
                report.error("EDIT_DUPLICATE_TARGET", path,
                             f"参数目标 {node_id}.{parameter_id} 重复。")
                continue
            target_param_keys.add((node_id, parameter_id))
            target_node_ids.add(node_id)
            entry_out = {"nodeId": node_id, "parameterId": parameter_id,
                         "change": change,
                         "reason": _text(report, entry.get("reason"),
                                         f"{path}.reason", limit=200) or ""}
            if expected is not None:
                entry_out["expectedValue"] = float(expected)
            targets["parameters"].append(entry_out)
        # envelope targets
        for position, item in enumerate(_sequence(
                report, targets_raw.get("envelopes"), "$.targets.envelopes",
                limit=MAX_ENVELOPE_TARGETS) or []):
            path = f"$.targets.envelopes[{position}]"
            entry = _mapping(report, item, path, _ENVELOPE_TARGET_KEYS)
            if entry is None:
                continue
            node_id = _text(report, entry.get("nodeId"), f"{path}.nodeId",
                            limit=128, required=True)
            parameter_id = _text(report, entry.get("parameterId"),
                                 f"{path}.parameterId", limit=128, required=True)
            if not node_id or not parameter_id:
                continue
            node = nodes.get(node_id)
            if node is None:
                report.error("EDIT_UNKNOWN_REFERENCE", f"{path}.nodeId",
                             f"节点 {node_id} 不在当前工程中。")
                continue
            module = index.get(f"{node.get('moduleId')}@{node.get('moduleVersion')}")
            spec = _parameter_spec(module, parameter_id) if module else None
            if spec is None:
                report.error("EDIT_UNKNOWN_PARAMETER", f"{path}.parameterId",
                             f"节点 {node_id} 的模块没有参数 {parameter_id}。")
                continue
            if spec.get("automatable") is not True:
                report.error("EDIT_NOT_AUTOMATABLE", f"{path}.parameterId",
                             f"参数 {parameter_id} 不支持包络自动化。",
                             "改用 parameter.set 的静态参数，或选择 automatable=true 的参数。",
                             repairable=False)
                continue
            if _node_locked(node, graph_layers):
                report.error("EDIT_LOCKED", path,
                             f"节点 {node_id} 或它所在的层已锁定，不能修改包络。",
                             "先解锁，或选择未锁定的节点。", repairable=False)
                continue
            points_raw = entry.get("expectedPoints")
            points_out = None
            if points_raw is not None:
                point_items = _sequence(report, points_raw,
                                        f"{path}.expectedPoints",
                                        limit=soundplan.MAX_ENVELOPE_POINTS,
                                        minimum=1)
                clean_points = []
                previous = -1.0
                for point_position, point in enumerate(point_items or []):
                    point_path = f"{path}.expectedPoints[{point_position}]"
                    point_entry = _mapping(report, point, point_path,
                                           {"timeSeconds", "value"})
                    if point_entry is None:
                        continue
                    time_value = point_entry.get("timeSeconds")
                    level = point_entry.get("value")
                    if not _is_number(time_value) or not _is_number(level):
                        report.error("EDIT_INVALID", point_path,
                                     "包络点需要有限的 timeSeconds 与 value。")
                        continue
                    if float(time_value) <= previous:
                        report.error("EDIT_INVALID", point_path,
                                     "包络时间点必须严格递增。")
                    previous = max(previous, float(time_value))
                    low = float(spec.get("minimum", -INFINITY))
                    high = float(spec.get("maximum", INFINITY))
                    if float(level) < low or float(level) > high:
                        report.error("EDIT_INVALID", point_path,
                                     f"包络值 {level} 超出参数范围 [{low}, {high}]。")
                        continue
                    clean_points.append({"timeSeconds": float(time_value),
                                         "value": float(level)})
                points_out = clean_points
            if (node_id, parameter_id) in target_env_keys:
                report.error("EDIT_DUPLICATE_TARGET", path,
                             f"包络目标 {node_id}.{parameter_id} 重复。")
                continue
            target_env_keys.add((node_id, parameter_id))
            target_node_ids.add(node_id)
            entry_out = {"nodeId": node_id, "parameterId": parameter_id,
                         "reason": _text(report, entry.get("reason"),
                                         f"{path}.reason", limit=200) or ""}
            if points_out is not None:
                entry_out["expectedPoints"] = points_out
            targets["envelopes"].append(entry_out)
        # new nodes
        claimed_layer = set()
        for position, item in enumerate(_sequence(
                report, targets_raw.get("newNodes"), "$.targets.newNodes",
                limit=MAX_NEW_NODES) or []):
            path = f"$.targets.newNodes[{position}]"
            entry = _mapping(report, item, path, _NEW_NODE_KEYS)
            if entry is None:
                continue
            node_id = _text(report, entry.get("nodeId"), f"{path}.nodeId",
                            limit=128, required=True)
            module_id = _text(report, entry.get("moduleId"), f"{path}.moduleId",
                              limit=128, required=True)
            module_version = _text(report, entry.get("moduleVersion"),
                                   f"{path}.moduleVersion", limit=32, required=True)
            layer_id = _text(report, entry.get("layerId"), f"{path}.layerId",
                             limit=64) or "main"
            if not node_id or not module_id or not module_version:
                continue
            if NODE_ID_PATTERN.match(node_id) is None:
                report.error("EDIT_INVALID", f"{path}.nodeId",
                             f"节点 id {node_id!r} 不是合法标识符。")
                continue
            if node_id in nodes:
                report.error("EDIT_DUPLICATE_TARGET", f"{path}.nodeId",
                             f"节点 id {node_id} 已存在；新增节点必须使用新 id。",
                             "换一个唯一 id，或把它作为已有节点目标修改。")
                continue
            if node_id in new_node_ids:
                report.error("EDIT_DUPLICATE_TARGET", f"{path}.nodeId",
                             f"新增节点 id {node_id} 重复。")
                continue
            module = index.get(f"{module_id}@{module_version}")
            if module is None:
                report.error("EDIT_UNKNOWN_MODULE", f"{path}.moduleId",
                             f"模块 {module_id}@{module_version} 不在真实模块目录中。",
                             "只使用宿主提供的真实模块目录条目。")
                continue
            if layer_id not in graph_layers:
                report.error("EDIT_UNKNOWN_REFERENCE", f"{path}.layerId",
                             f"层 {layer_id} 不存在。",
                             f"使用现有层：{', '.join(sorted(graph_layers)) or 'main'}。")
                continue
            new_node_ids.add(node_id)
            claimed_layer.add(node_id)
            targets["newNodes"].append({
                "nodeId": node_id, "moduleId": module_id,
                "moduleVersion": module_version, "layerId": layer_id,
                "purpose": _text(report, entry.get("purpose"), f"{path}.purpose",
                                 limit=200) or "",
            })
        # removed nodes
        for position, item in enumerate(_sequence(
                report, targets_raw.get("removeNodes"), "$.targets.removeNodes",
                limit=MAX_REMOVE_NODES) or []):
            path = f"$.targets.removeNodes[{position}]"
            entry = _mapping(report, item, path, _REMOVE_NODE_KEYS)
            if entry is None:
                continue
            node_id = _text(report, entry.get("nodeId"), f"{path}.nodeId",
                            limit=128, required=True)
            if not node_id:
                continue
            if node_id not in nodes:
                report.error("EDIT_UNKNOWN_REFERENCE", f"{path}.nodeId",
                             f"要删除的节点 {node_id} 不在当前工程中。")
                continue
            if _node_locked(nodes[node_id], graph_layers):
                report.error("EDIT_LOCKED", f"{path}.nodeId",
                             f"节点 {node_id} 已锁定，不能删除。",
                             "先解锁再删除，或选择未锁定的节点。", repairable=False)
                continue
            if node_id in remove_node_ids or node_id in new_node_ids:
                report.error("EDIT_DUPLICATE_TARGET", f"{path}.nodeId",
                             f"节点 {node_id} 重复或与新增节点冲突。",
                             "删除和新增必须使用不同的 id。")
                continue
            remove_node_ids.add(node_id)
            targets["removeNodes"].append({
                "nodeId": node_id,
                "reason": _text(report, entry.get("reason"), f"{path}.reason",
                                limit=200) or "",
            })
        # new connections
        known_after = set(nodes) | new_node_ids
        for position, item in enumerate(_sequence(
                report, targets_raw.get("newConnections"),
                "$.targets.newConnections", limit=MAX_NEW_CONNECTIONS) or []):
            path = f"$.targets.newConnections[{position}]"
            entry = _mapping(report, item, path, _NEW_CONNECTION_KEYS)
            if entry is None:
                continue
            connection_id = _text(report, entry.get("connectionId"),
                                  f"{path}.connectionId", limit=128, required=True)
            if not connection_id:
                continue
            if connection_id in connections:
                report.error("EDIT_DUPLICATE_TARGET", f"{path}.connectionId",
                             f"连线 id {connection_id} 已存在。",
                             "新连线必须使用新的 id。")
                continue
            if connection_id in new_connection_ids:
                report.error("EDIT_DUPLICATE_TARGET", f"{path}.connectionId",
                             f"连线 id {connection_id} 重复。")
                continue
            from_port = _endpoint(report, entry.get("from"), f"{path}.from")
            to_port = _endpoint(report, entry.get("to"), f"{path}.to")
            if from_port is None or to_port is None:
                continue
            problem = _check_endpoint_port(report, from_port, f"{path}.from",
                                          known_after, nodes, index, new_node_ids,
                                          "outputs")
            problem = problem or _check_endpoint_port(
                report, to_port, f"{path}.to", known_after, nodes, index,
                new_node_ids, "inputs")
            if problem:
                continue
            new_connection_ids.add(connection_id)
            targets["newConnections"].append({
                "connectionId": connection_id, "from": from_port, "to": to_port,
                "reason": _text(report, entry.get("reason"), f"{path}.reason",
                                limit=200) or "",
            })
        # removed connections
        for position, item in enumerate(_sequence(
                report, targets_raw.get("removeConnections"),
                "$.targets.removeConnections", limit=MAX_REMOVE_CONNECTIONS) or []):
            path = f"$.targets.removeConnections[{position}]"
            entry = _mapping(report, item, path, _REMOVE_CONNECTION_KEYS)
            if entry is None:
                continue
            connection_id = _text(report, entry.get("connectionId"),
                                  f"{path}.connectionId", limit=128, required=True)
            if not connection_id:
                continue
            if connection_id not in connections:
                report.error("EDIT_UNKNOWN_REFERENCE", f"{path}.connectionId",
                             f"要删除的连线 {connection_id} 不在当前工程中。")
                continue
            if connection_id in remove_connection_ids:
                report.error("EDIT_DUPLICATE_TARGET", f"{path}.connectionId",
                             f"连线 {connection_id} 重复。")
                continue
            remove_connection_ids.add(connection_id)
            targets["removeConnections"].append({
                "connectionId": connection_id,
                "reason": _text(report, entry.get("reason"), f"{path}.reason",
                                limit=200) or "",
            })
        # output
        output_raw = targets_raw.get("output")
        if output_raw is not None:
            output = _endpoint(report, output_raw, "$.targets.output")
            if output is not None:
                if _check_endpoint_port(report, output, "$.targets.output",
                                        known_after, nodes, index, new_node_ids,
                                        "outputs") is None:
                    declared_output = output
                    targets["output"] = output
        # target on a locked node via a shared declaration or new node? handled
        # in cross checks
        if targets["nodes"]:
            for entry in targets["nodes"]:
                node = nodes.get(entry["nodeId"])
                if node is not None and _node_locked(node, graph_layers):
                    report.error("EDIT_LOCKED", "$.targets.nodes",
                                 f"节点 {entry['nodeId']} 或它所在的层已锁定，不能作为修改目标。",
                                 "先解锁，或选择未锁定的声层。", repairable=False)
        for entry in targets["layers"]:
            for node_id in entry.get("nodeIds") or []:
                node = nodes.get(node_id)
                if node is not None and _node_locked(node, graph_layers):
                    report.error("EDIT_LOCKED", "$.targets.layers",
                                 f"声层 {entry['layerId']} 包含已锁定节点 {node_id}，不能作为修改目标。",
                                 "先解锁，或选择未锁定的声层。", repairable=False)
                    break
    canonical["targets"] = targets

    # -- preserve -------------------------------------------------------
    preserve_raw = _mapping(report, plan.get("preserve"), "$.preserve",
                            _PRESERVE_KEYS)
    preserve: Dict[str, Any] = {"layers": [], "nodes": [], "parameters": [],
                                "connections": []}
    preserved_node_ids: Set[str] = set()
    preserved_param_keys: Set[Tuple[str, str]] = set()
    preserved_connection_ids: Set[str] = set()
    preserve_layer_node_ids: Dict[str, List[str]] = {}
    if preserve_raw is not None:
        for position, item in enumerate(_sequence(
                report, preserve_raw.get("layers"), "$.preserve.layers",
                limit=MAX_PRESERVE_LAYERS) or []):
            path = f"$.preserve.layers[{position}]"
            entry = _mapping(report, item, path, _PRESERVE_LAYER_KEYS)
            if entry is None:
                continue
            layer_id = _text(report, entry.get("layerId"), f"{path}.layerId",
                             limit=64, required=True)
            if not layer_id:
                continue
            resolved: List[str] = []
            if layer_id in layer_nodes:
                resolved = [node_id for node_id in layer_nodes[layer_id]
                            if node_id in nodes]
            elif layer_id in graph_layers:
                resolved = [node_id for node_id, node in nodes.items()
                            if str(node.get("layerId") or "main") == layer_id]
            if not resolved:
                report.error("EDIT_UNKNOWN_REFERENCE", f"{path}.layerId",
                             f"要保留的声层 {layer_id!r} 在当前工程中没有对应节点。")
                continue
            preserve_layer_node_ids[layer_id] = resolved
            preserved_node_ids.update(resolved)
            preserve["layers"].append({
                "layerId": layer_id, "nodeIds": sorted(resolved),
                "reason": _text(report, entry.get("reason"), f"{path}.reason",
                                limit=200) or "",
            })
        for position, item in enumerate(_sequence(
                report, preserve_raw.get("nodes"), "$.preserve.nodes",
                limit=MAX_PRESERVE_NODES) or []):
            path = f"$.preserve.nodes[{position}]"
            entry = _mapping(report, item, path, _PRESERVE_NODE_KEYS)
            if entry is None:
                continue
            node_id = _text(report, entry.get("nodeId"), f"{path}.nodeId",
                            limit=128, required=True)
            if not node_id:
                continue
            if node_id not in nodes:
                report.error("EDIT_UNKNOWN_REFERENCE", f"{path}.nodeId",
                             f"要保留的节点 {node_id} 不在当前工程中。")
                continue
            preserved_node_ids.add(node_id)
            preserve["nodes"].append({
                "nodeId": node_id,
                "reason": _text(report, entry.get("reason"), f"{path}.reason",
                                limit=200) or "",
            })
        for position, item in enumerate(_sequence(
                report, preserve_raw.get("parameters"), "$.preserve.parameters",
                limit=MAX_PRESERVE_PARAMETERS) or []):
            path = f"$.preserve.parameters[{position}]"
            entry = _mapping(report, item, path, _PRESERVE_PARAMETER_KEYS)
            if entry is None:
                continue
            node_id = _text(report, entry.get("nodeId"), f"{path}.nodeId",
                            limit=128, required=True)
            parameter_id = _text(report, entry.get("parameterId"),
                                 f"{path}.parameterId", limit=128, required=True)
            if not node_id or not parameter_id:
                continue
            if node_id not in nodes:
                report.error("EDIT_UNKNOWN_REFERENCE", f"{path}.nodeId",
                             f"要保留参数的节点 {node_id} 不在当前工程中。")
                continue
            module = index.get(f"{nodes[node_id].get('moduleId')}@"
                               f"{nodes[node_id].get('moduleVersion')}")
            if module is None or _parameter_spec(module, parameter_id) is None:
                report.error("EDIT_UNKNOWN_PARAMETER", f"{path}.parameterId",
                             f"节点 {node_id} 的模块没有参数 {parameter_id}。")
                continue
            preserved_param_keys.add((node_id, parameter_id))
            preserve["parameters"].append({
                "nodeId": node_id, "parameterId": parameter_id,
                "reason": _text(report, entry.get("reason"), f"{path}.reason",
                                limit=200) or "",
            })
        for position, item in enumerate(_sequence(
                report, preserve_raw.get("connections"), "$.preserve.connections",
                limit=MAX_PRESERVE_NODES) or []):
            path = f"$.preserve.connections[{position}]"
            entry = _mapping(report, item, path, _PRESERVE_CONNECTION_KEYS)
            if entry is None:
                continue
            connection_id = _text(report, entry.get("connectionId"),
                                  f"{path}.connectionId", limit=128, required=True)
            if not connection_id:
                continue
            if connection_id not in connections:
                report.error("EDIT_UNKNOWN_REFERENCE", f"{path}.connectionId",
                             f"要保留的连线 {connection_id} 不在当前工程中。")
                continue
            preserved_connection_ids.add(connection_id)
            preserve["connections"].append({
                "connectionId": connection_id,
                "reason": _text(report, entry.get("reason"), f"{path}.reason",
                                limit=200) or "",
            })
    canonical["preserve"] = preserve

    # -- shared impact --------------------------------------------------
    shared_impact: List[dict] = []
    for position, item in enumerate(_sequence(
            report, plan.get("sharedImpact"), "$.sharedImpact",
            limit=MAX_SHARED_IMPACT) or []):
        path = f"$.sharedImpact[{position}]"
        entry = _mapping(report, item, path, _SHARED_IMPACT_KEYS)
        if entry is None:
            continue
        node_id = _text(report, entry.get("nodeId"), f"{path}.nodeId",
                        limit=128, required=True)
        if not node_id:
            continue
        if node_id not in nodes and node_id not in new_node_ids:
            report.error("EDIT_UNKNOWN_REFERENCE", f"{path}.nodeId",
                         f"共享影响声明的节点 {node_id} 不在工程或新增节点中。")
            continue
        effect = _enum(report, entry.get("effect"), f"{path}.effect",
                       ("additive", "modifies"), required=True)
        affects = _sequence(report, entry.get("affectsLayerIds"),
                            f"{path}.affectsLayerIds", limit=12) or []
        clean_affects: List[str] = []
        for item_id in affects:
            if not isinstance(item_id, str) or not item_id:
                report.error("EDIT_INVALID", f"{path}.affectsLayerIds",
                             "affectsLayerIds 只能包含声层 id 字符串。")
                continue
            if item_id not in plan_layers and item_id not in graph_layers:
                report.error("EDIT_UNKNOWN_REFERENCE", f"{path}.affectsLayerIds",
                             f"声层 {item_id} 不存在于已应用计划或当前工程中。")
                continue
            clean_affects.append(item_id)
        if effect:
            shared_impact.append({
                "nodeId": node_id, "effect": effect,
                "affectsLayerIds": sorted(set(clean_affects)),
                "reason": _text(report, entry.get("reason"), f"{path}.reason",
                                limit=200) or "",
            })
    canonical["sharedImpact"] = shared_impact

    # -- expected changes / constraints / assumptions -------------------
    expected_changes: List[dict] = []
    for position, item in enumerate(_sequence(
            report, plan.get("expectedChanges"), "$.expectedChanges",
            limit=MAX_EXPECTED_CHANGES) or []):
        path = f"$.expectedChanges[{position}]"
        entry = _mapping(report, item, path, _EXPECTED_CHANGE_KEYS)
        if entry is None:
            continue
        target = _text(report, entry.get("target"), f"{path}.target", limit=200,
                       required=True)
        if not target:
            continue
        before = entry.get("before")
        after = entry.get("after")
        expected_changes.append({
            "target": target,
            "before": before if before is None or _is_number(before) or isinstance(before, str)
            or isinstance(before, list) else None,
            "after": after if after is None or _is_number(after) or isinstance(after, str)
            or isinstance(after, list) else None,
            "reason": _text(report, entry.get("reason"), f"{path}.reason",
                            limit=200) or "",
        })
    canonical["expectedChanges"] = expected_changes
    raw_constraints = _mapping(report, plan.get("constraints"), "$.constraints",
                               _CONSTRAINTS_KEYS)
    constraints: Dict[str, List[str]] = {"hard": [], "soft": []}
    if raw_constraints is not None:
        for bucket in ("hard", "soft"):
            for position, item in enumerate(_sequence(
                    report, raw_constraints.get(bucket), f"$.constraints.{bucket}",
                    limit=MAX_CONSTRAINTS) or []):
                text = _text(report, item, f"$.constraints.{bucket}[{position}]",
                             limit=300)
                if text:
                    constraints[bucket].append(text)
    canonical["constraints"] = constraints
    assumptions: List[dict] = []
    for position, item in enumerate(_sequence(
            report, plan.get("assumptions"), "$.assumptions",
            limit=MAX_ASSUMPTIONS) or []):
        path = f"$.assumptions[{position}]"
        entry = _mapping(report, item, path, _ASSUMPTION_KEYS)
        if entry is None:
            continue
        field = _text(report, entry.get("field"), f"{path}.field", limit=40)
        value = _text(report, entry.get("value"), f"{path}.value", limit=200)
        if field and value:
            assumptions.append({
                "field": field, "value": value,
                "reason": _text(report, entry.get("reason"), f"{path}.reason",
                                limit=200) or ""})
    canonical["assumptions"] = assumptions

    # -- cross checks ---------------------------------------------------
    has_targets = any(targets[key] for key in
                      ("layers", "nodes", "parameters", "envelopes", "newNodes",
                       "removeNodes", "newConnections", "removeConnections")) \
        or targets["output"] is not None
    if edit_type != "clarify":
        if not has_targets:
            report.error("EDIT_INVALID", "$.targets",
                         "编辑计划没有声明任何修改目标。",
                         "至少给出参数、包络或结构变更目标；不确定时请输出 clarify。")
        if edit_type == "parameter" and not targets["parameters"]:
            report.error("EDIT_INVALID", "$.targets",
                         "editType=parameter 时必须在 targets.parameters 中列出要改的参数。")
        if edit_type == "envelope" and not targets["envelopes"]:
            report.error("EDIT_INVALID", "$.targets",
                         "editType=envelope 时必须在 targets.envelopes 中列出要改的包络。")
        if edit_type == "structure" and not (
                targets["newNodes"] or targets["removeNodes"]
                or targets["newConnections"] or targets["removeConnections"]
                or targets["output"]):
            report.error("EDIT_INVALID", "$.targets",
                         "editType=structure 时需要新增/删除节点或连线，或修改输出。")
    elif clarification is not None and has_targets:
        report.error("EDIT_INVALID", "$.targets",
                     "clarify 计划不能同时声明修改目标。",
                     "信息不足时只输出 clarification，不要猜测目标。")
    # preserve/target conflicts
    for node_id in sorted(preserved_node_ids & target_node_ids):
        report.error("EDIT_PRESERVE_CONFLICT", "$.preserve",
                     f"节点 {node_id} 既是修改目标又要求保留。",
                     "从 preserve 中移除它，或改用其他目标。", repairable=True)
    for node_id in sorted(preserved_node_ids & new_node_ids):
        report.error("EDIT_PRESERVE_CONFLICT", "$.preserve",
                     f"新增节点 id {node_id} 与保留节点冲突。")
    for node_id in sorted(preserved_node_ids & remove_node_ids):
        report.error("EDIT_PRESERVE_CONFLICT", "$.preserve",
                     f"节点 {node_id} 既要求保留又要求删除。", repairable=True)
    for parameter_key in sorted(preserved_param_keys & (target_param_keys | target_env_keys)):
        report.error("EDIT_PRESERVE_CONFLICT", "$.preserve",
                     f"参数 {parameter_key[0]}.{parameter_key[1]} 既要求修改又要求保留。")
    for connection_id in sorted(preserved_connection_ids & (new_connection_ids | remove_connection_ids)):
        report.error("EDIT_PRESERVE_CONFLICT", "$.preserve",
                     f"连线 {connection_id} 既要求保留又要求修改或删除。")
    for layer_id, resolved in preserve_layer_node_ids.items():
        overlap = sorted(set(resolved) & target_node_ids)
        if overlap:
            report.error("EDIT_PRESERVE_CONFLICT", "$.preserve.layers",
                         f"要保留的声层 {layer_id} 中的节点 {', '.join(overlap)} "
                         f"同时是修改目标。")

    # -- budget ---------------------------------------------------------
    estimated = (len(targets["newNodes"]) + len(targets["newConnections"])
                 + len(targets["removeNodes"]) + len(targets["removeConnections"])
                 + len(targets["parameters"]) + len(targets["envelopes"])
                 + (1 if targets["output"] is not None else 0))
    if estimated > MAX_OPERATIONS:
        report.error("EDIT_OVER_BUDGET", "$.targets",
                     f"编辑计划需要约 {estimated} 条图操作，超过单批上限 "
                     f"{MAX_OPERATIONS}。",
                     "减少目标数量。")
    encoded = len(_dumps(canonical).encode("utf-8"))
    if encoded > MAX_EDIT_PLAN_BYTES:
        report.error("EDIT_OVER_BUDGET", "$",
                     f"编辑计划体积 {encoded} 字节，超过上限 {MAX_EDIT_PLAN_BYTES}。")

    if any(item["severity"] == "error" for item in report.items):
        errors = [item for item in report.items if item["severity"] == "error"]
        codes = {item["code"] for item in errors}
        code = "EDIT_INVALID"
        for candidate_code in ("EDIT_UNSUPPORTED_VERSION", "EDIT_LOCKED",
                               "EDIT_OVER_BUDGET"):
            if candidate_code in codes:
                code = candidate_code
                break
        raise EditPlanError(code, "声音编辑计划没有通过宿主校验。", report.items,
                            retryable=any(item.get("repairable") for item in errors))
    return canonical


def _check_endpoint_port(report: _Report, endpoint: Mapping[str, Any], path: str,
                         known: Set[str], nodes: Mapping[str, Mapping[str, Any]],
                         index: Mapping[str, Mapping[str, Any]],
                         new_nodes: Set[str], direction: str) -> Optional[str]:
    node_id = str(endpoint.get("nodeId"))
    if node_id not in known:
        report.error("EDIT_UNKNOWN_REFERENCE", f"{path}.nodeId",
                     f"端点引用了不存在的节点 {node_id}。",
                     "端点只能指向当前工程节点或本次新增节点。")
        return "node"
    if node_id in new_nodes:
        # The module of a new node is checked against targets.newNodes later;
        # port existence is checked there in the host operation validation.
        return None
    node = nodes.get(node_id)
    module = index.get(f"{node.get('moduleId')}@{node.get('moduleVersion')}") \
        if node is not None else None
    if module is None:
        return None
    ports = _ports(module, direction)
    if ports and str(endpoint.get("portId")) not in ports:
        report.error("EDIT_UNKNOWN_PORT", f"{path}.portId",
                     f"节点 {node_id} 没有 {direction} 端口 {endpoint.get('portId')}。",
                     f"可用端口：{', '.join(sorted(ports))}。")
        return "port"
    return None


def _dumps(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


# ---------------------------------------------------------------------------
# Host identity
# ---------------------------------------------------------------------------


def bind_edit_identity(plan: Mapping[str, Any], *, identity: Mapping[str, Any],
                       model: Optional[Mapping[str, Any]] = None,
                       edit_revision: int = 1,
                       applied_plan_id: Optional[str] = None) -> Dict[str, Any]:
    """Attach the fields only the host may decide (same rules as SoundPlan)."""

    bound = dict(plan)
    bound["schemaVersion"] = SCHEMA_VERSION
    bound["editId"] = identity.get("editId")
    bound["editRevision"] = int(edit_revision)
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
    bound["appliedPlanId"] = applied_plan_id
    bound["model"] = {
        "model": None if model is None else model.get("model"),
        "provider": None if model is None else model.get("provider"),
        "route": None if model is None else model.get("route"),
        "latencyMs": None if model is None else model.get("latencyMs"),
        "usage": soundplan._canonical_usage(
            None if model is None else model.get("usage")),
        "synthetic": None if model is None else model.get("synthetic"),
        # M3-05a: effective generation parameters (auditable, additive field).
        "params": None if model is None else model.get("params"),
    }
    bound.setdefault("diagnostics", [])
    bound["scopeCheck"] = None
    bound["planMapping"] = None
    return bound


# ---------------------------------------------------------------------------
# Semantic diff (base graph vs candidate graph)
# ---------------------------------------------------------------------------


def _num_equal(left: Any, right: Any) -> bool:
    if _is_number(left) and _is_number(right):
        return abs(float(left) - float(right)) <= PARAMETER_TOLERANCE * max(
            1.0, abs(float(left)), abs(float(right)))
    return left == right


def _values_equal(left: Any, right: Any) -> bool:
    if _is_number(left) and _is_number(right):
        return _num_equal(left, right)
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        if set(left) != set(right):
            return False
        return all(_values_equal(left[key], right[key]) for key in left)
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        if len(left) != len(right):
            return False
        return all(_values_equal(a, b) for a, b in zip(left, right))
    return left == right


def _envelope_equal(left: Any, right: Any) -> bool:
    if left is None and right is None:
        return True
    if not isinstance(left, (list, tuple)) or not isinstance(right, (list, tuple)):
        return _values_equal(left, right)
    if len(left) != len(right):
        return False
    for a, b in zip(left, right):
        if not isinstance(a, Mapping) or not isinstance(b, Mapping):
            return _values_equal(a, b)
        if not _num_equal(a.get("timeSeconds"), b.get("timeSeconds")):
            return False
        if not _num_equal(a.get("value"), b.get("value")):
            return False
    return True


def semantic_diff(base: Mapping[str, Any], candidate: Mapping[str, Any]) -> Dict[str, Any]:
    """Differences that matter to the sound, ignoring serialisation noise.

    Node ids, module/version/layer/lock fields, individual parameter values,
    envelope points, connection endpoints, the output, layers and timeline
    events are compared. Key order, whitespace and timestamps never matter.
    """

    base_nodes, candidate_nodes = _graph_nodes(base), _graph_nodes(candidate)
    base_connections = _graph_connections(base)
    candidate_connections = _graph_connections(candidate)

    added_nodes = []
    for node_id, node in candidate_nodes.items():
        if node_id in base_nodes:
            continue
        added_nodes.append({
            "nodeId": node_id, "moduleId": node.get("moduleId"),
            "moduleVersion": node.get("moduleVersion"),
            "layerId": node.get("layerId"),
            "parameters": dict(node.get("parameters") or {}),
        })
    removed_nodes = []
    for node_id, node in base_nodes.items():
        if node_id in candidate_nodes:
            continue
        removed_nodes.append({
            "nodeId": node_id, "moduleId": node.get("moduleId"),
            "moduleVersion": node.get("moduleVersion"),
            "layerId": node.get("layerId"),
        })
    changed_nodes = []
    for node_id in sorted(set(base_nodes) & set(candidate_nodes)):
        before, after = base_nodes[node_id], candidate_nodes[node_id]
        changes: List[dict] = []
        for field in ("moduleId", "moduleVersion", "layerId"):
            if before.get(field) != after.get(field):
                changes.append({"field": field, "before": before.get(field),
                                "after": after.get(field)})
        if bool(before.get("locked")) != bool(after.get("locked")):
            changes.append({"field": "locked", "before": bool(before.get("locked")),
                            "after": bool(after.get("locked"))})
        before_params = dict(before.get("parameters") or {})
        after_params = dict(after.get("parameters") or {})
        for parameter_id in sorted(set(before_params) | set(after_params)):
            if not _num_equal(before_params.get(parameter_id),
                              after_params.get(parameter_id)):
                changes.append({
                    "field": "parameters", "parameterId": parameter_id,
                    "before": before_params.get(parameter_id),
                    "after": after_params.get(parameter_id)})
        before_env = dict(before.get("envelopes") or {})
        after_env = dict(after.get("envelopes") or {})
        for parameter_id in sorted(set(before_env) | set(after_env)):
            if not _envelope_equal(before_env.get(parameter_id),
                                   after_env.get(parameter_id)):
                changes.append({
                    "field": "envelopes", "parameterId": parameter_id,
                    "before": before_env.get(parameter_id),
                    "after": after_env.get(parameter_id)})
        if changes:
            changed_nodes.append({"nodeId": node_id, "changes": changes})

    added_connections = []
    for connection_id, connection in candidate_connections.items():
        if connection_id in base_connections:
            continue
        added_connections.append({
            "connectionId": connection_id,
            "from": dict(connection.get("from") or {}),
            "to": dict(connection.get("to") or {}),
        })
    removed_connections = []
    for connection_id, connection in base_connections.items():
        if connection_id in candidate_connections:
            continue
        removed_connections.append({
            "connectionId": connection_id,
            "from": dict(connection.get("from") or {}),
            "to": dict(connection.get("to") or {}),
        })
    changed_connections = []
    for connection_id in sorted(set(base_connections) & set(candidate_connections)):
        before, after = base_connections[connection_id], candidate_connections[connection_id]
        for side in ("from", "to"):
            if not _values_equal(before.get(side), after.get(side)):
                changed_connections.append({
                    "connectionId": connection_id, "field": side,
                    "before": before.get(side), "after": after.get(side)})
    before_output = base.get("output")
    after_output = candidate.get("output")
    output_changed = not _values_equal(before_output, after_output)

    def layered(graph: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
        return _graph_layers(graph)

    base_layers, candidate_layers = layered(base), layered(candidate)
    added_layers = [{"layerId": layer_id, "name": layer.get("name")}
                    for layer_id, layer in candidate_layers.items()
                    if layer_id not in base_layers]
    removed_layers = [{"layerId": layer_id, "name": layer.get("name")}
                      for layer_id, layer in base_layers.items()
                      if layer_id not in candidate_layers]
    changed_layers = []
    for layer_id in sorted(set(base_layers) & set(candidate_layers)):
        before, after = base_layers[layer_id], candidate_layers[layer_id]
        for field in ("name", "locked"):
            if bool(before.get(field)) != bool(after.get(field)):
                changed_layers.append({"layerId": layer_id, "field": field,
                                       "before": before.get(field),
                                       "after": after.get(field)})

    def event_map(graph: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
        return {str(item.get("id")): item for item in graph.get("timeline") or []
                if isinstance(item, Mapping)}

    base_events, candidate_events = event_map(base), event_map(candidate)
    added_events = [{"eventId": event_id, "type": event.get("type")}
                    for event_id, event in candidate_events.items()
                    if event_id not in base_events]
    removed_events = [{"eventId": event_id, "type": event.get("type")}
                      for event_id, event in base_events.items()
                      if event_id not in candidate_events]
    changed_events = []
    for event_id in sorted(set(base_events) & set(candidate_events)):
        if not _values_equal(base_events[event_id], candidate_events[event_id]):
            changed_events.append({"eventId": event_id})

    counts = {
        "addedNodes": len(added_nodes), "removedNodes": len(removed_nodes),
        "changedNodes": len(changed_nodes),
        "changedParameters": sum(1 for node in changed_nodes
                                 for change in node["changes"]
                                 if change["field"] == "parameters"),
        "changedEnvelopes": sum(1 for node in changed_nodes
                                for change in node["changes"]
                                if change["field"] == "envelopes"),
        "addedConnections": len(added_connections),
        "removedConnections": len(removed_connections),
        "changedConnections": len(changed_connections),
        "addedLayers": len(added_layers), "removedLayers": len(removed_layers),
        "changedLayers": len(changed_layers),
        "outputChanged": 1 if output_changed else 0,
        "addedTimelineEvents": len(added_events),
        "removedTimelineEvents": len(removed_events),
        "changedTimelineEvents": len(changed_events),
    }
    empty = not any(counts[key] for key in counts)
    return {
        "empty": empty,
        "nodes": {"added": added_nodes, "removed": removed_nodes,
                  "changed": changed_nodes},
        "connections": {"added": added_connections,
                        "removed": removed_connections,
                        "changed": changed_connections},
        "layers": {"added": added_layers, "removed": removed_layers,
                   "changed": changed_layers},
        "timeline": {"added": added_events, "removed": removed_events,
                     "changed": changed_events},
        "output": {"changed": output_changed, "before": before_output,
                   "after": after_output},
        "counts": counts,
    }


# ---------------------------------------------------------------------------
# Scope and preserve verification
# ---------------------------------------------------------------------------


def _changed_sets(diff: Mapping[str, Any]) -> Tuple[Set[str], Set[str], Dict[str, Dict[str, Any]]]:
    changed_node_ids = {item["nodeId"] for item in diff["nodes"]["changed"]}
    added_node_ids = {item["nodeId"] for item in diff["nodes"]["added"]}
    removed_node_ids = {item["nodeId"] for item in diff["nodes"]["removed"]}
    changed_fields: Dict[str, Dict[str, Any]] = {
        item["nodeId"]: {"fields": set(), "parameters": set(), "envelopes": set()}
        for item in diff["nodes"]["changed"]}
    for node in diff["nodes"]["changed"]:
        for change in node["changes"]:
            changed_fields[node["nodeId"]]["fields"].add(change["field"])
            if change["field"] == "parameters":
                changed_fields[node["nodeId"]]["parameters"].add(change["parameterId"])
            elif change["field"] == "envelopes":
                changed_fields[node["nodeId"]]["envelopes"].add(change["parameterId"])
    return changed_node_ids, added_node_ids, changed_fields


def _endpoint_of(value: Any) -> Tuple[str, str]:
    if not isinstance(value, Mapping):
        return ("", "")
    return (str(value.get("nodeId") or ""), str(value.get("portId") or ""))


def _connection_feeds(connection: Mapping[str, Any], node_id: str) -> bool:
    """True when this connection is an *incoming* wire of ``node_id``."""

    return str((connection.get("to") or {}).get("nodeId")) == node_id


def _connection_incident(connection: Mapping[str, Any], node_ids: Set[str]) -> bool:
    source = (connection.get("from") or {}).get("nodeId")
    sink = (connection.get("to") or {}).get("nodeId")
    return source in node_ids or sink in node_ids


def _impact_analysis(base_graph: Mapping[str, Any],
                      applied_plan: Optional[Mapping[str, Any]], *,
                      changed_nodes: Set[str], removed_nodes: Set[str],
                      added_nodes: Set[str],
                      added_connections: Sequence[Mapping[str, Any]],
                      removed_connections: Sequence[Mapping[str, Any]],
                      changed_connections: Sequence[Mapping[str, Any]],
                      output_changed: bool,
                      additive_shared: Set[str]) -> Dict[str, Any]:
    """Which existing nodes/layers a local edit really touches.

    Two different questions are answered here:

    * ``alteredPath`` — nodes whose *own* signal processing changed (parameter,
      envelope, module, removal, output). Every layer whose path passes through
      one of them really changes.
    * ``behaviorChanged`` — those nodes plus the nodes whose *input* set changed
      (a wire was added/removed, or they feed a changed node). A layer is
      "affected" if one of its own nodes is in this set, which is how changing a
      layer's excitation (its upstream layer) also changes it.

    A changed leaf therefore does not mark its upstream excitation layer as
    affected, while a changed shared bus/output marks every layer that routes
    through it. ``additive`` shared nodes (extra mixer input + capacity only)
    change nothing that already existed.
    """

    base_nodes = _graph_nodes(base_graph)
    base_connections = _graph_connections(base_graph)
    base_list = list(base_connections.values())
    forward: Dict[str, List[str]] = {}
    for connection in base_list:
        source = (connection.get("from") or {}).get("nodeId")
        sink = (connection.get("to") or {}).get("nodeId")
        if isinstance(source, str) and isinstance(sink, str):
            forward.setdefault(source, []).append(sink)

    def downstream(seeds: Set[str]) -> Set[str]:
        result: Set[str] = set()
        stack = [node_id for node_id in seeds if isinstance(node_id, str)]
        while stack:
            node_id = stack.pop()
            if node_id in result:
                continue
            result.add(node_id)
            stack.extend(forward.get(node_id, []))
        return result

    additive = set(additive_shared)
    altered: Set[str] = (set(changed_nodes) - additive) & set(base_nodes)
    altered |= set(removed_nodes) & set(base_nodes)
    routing: Set[str] = set()
    for entry in added_connections:
        target = str((entry.get("to") or {}).get("nodeId"))
        if target in base_nodes and target not in additive:
            routing.add(target)
    for entry in removed_connections:
        # The target loses an input. The source's own output does not change; if
        # it lost its only route to the output, that breaks the layer's path and
        # is caught by the preserve/path check on the real candidate.
        target = str((entry.get("to") or {}).get("nodeId"))
        if target in base_nodes and target not in additive:
            routing.add(target)
    for entry in changed_connections:
        before = entry.get("before") or {}
        after = entry.get("after") or {}
        for side in ("from", "to"):
            for port in (before.get(side), after.get(side)):
                node_id = str((port or {}).get("nodeId"))
                if node_id in base_nodes and node_id not in additive:
                    routing.add(node_id)
    if output_changed:
        altered |= set(base_nodes)
    behavior: Set[str] = set(altered) | set(routing)
    behavior |= downstream(behavior)
    behavior &= set(base_nodes)
    altered &= set(base_nodes)
    affected_existing = behavior | altered

    layer_nodes = _layer_mapping(applied_plan)
    output = base_graph.get("output")
    output_node = str(output.get("nodeId")) if isinstance(output, Mapping) \
        and output.get("nodeId") else None
    removed_or_changed_conn = {
        str(item.get("connectionId")) for item in removed_connections
    } | {str(item.get("connectionId")) for item in changed_connections}
    affected_layers: Set[str] = set()
    for layer_id, ids in layer_nodes.items():
        owned = [node_id for node_id in ids if node_id in base_nodes]
        if any(node_id in behavior or node_id in altered for node_id in owned):
            affected_layers.add(layer_id)
        for owned_node in owned:
            path = _forward_path(base_list, owned_node, output_node)
            if path is None:
                affected_layers.add(layer_id)
                continue
            if any(node_id in altered for node_id in path[1]) \
                    or any(connection_id in removed_or_changed_conn
                           for connection_id in path[0]):
                affected_layers.add(layer_id)
    graph_layers = sorted({
        str((base_nodes.get(node_id) or {}).get("layerId") or "main")
        for node_id in altered})
    return {
        "behaviorChanged": sorted(behavior),
        "alteredPath": sorted(altered),
        "affectedExisting": sorted(affected_existing),
        "affectedPlanLayers": sorted(affected_layers),
        "affectedGraphLayers": graph_layers,
    }


def check_edit_scope(base_graph: Mapping[str, Any],
                     candidate_graph: Mapping[str, Any],
                     edit_plan: Mapping[str, Any], *,
                     applied_plan: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Verify the candidate's real difference against the authorised edit plan.

    Returns ``{"passed", "diff", "violations", "preserve", "sharedImpact",
    "summary", "appliedPlanMapping"}``. A violation means the candidate must not
    become a draft.
    """

    diff = semantic_diff(base_graph, candidate_graph)
    targets = edit_plan.get("targets") or {}
    preserve = edit_plan.get("preserve") or {}
    shared_declared = {str(item.get("nodeId")): item
                       for item in edit_plan.get("sharedImpact") or []
                       if isinstance(item, Mapping)}
    graph_layers = _graph_layers(base_graph)
    base_nodes = _graph_nodes(base_graph)
    base_connections = _graph_connections(base_graph)
    violations: List[dict] = []

    def violation(code: str, message: str, *, path: str = "", target: str = "",
                  suggestion: str = "") -> None:
        violations.append({"code": code, "message": message, "path": path,
                           "target": target, "suggestion": suggestion,
                           "repairable": True})

    layer_nodes = _layer_mapping(applied_plan)
    target_layer_ids = {str(item.get("layerId")) for item in targets.get("layers") or []}
    target_node_ids: Set[str] = {str(item.get("nodeId")) for item in targets.get("nodes") or []}
    for layer_id in target_layer_ids:
        target_node_ids.update(layer_nodes.get(layer_id, []))
    parameter_targets = {(str(item.get("nodeId")), str(item.get("parameterId")))
                         for item in targets.get("parameters") or []}
    envelope_targets = {(str(item.get("nodeId")), str(item.get("parameterId")))
                        for item in targets.get("envelopes") or []}
    for node_id, _parameter in parameter_targets | envelope_targets:
        target_node_ids.add(node_id)
    allowed_new_nodes = {str(item.get("nodeId")): item
                         for item in targets.get("newNodes") or []}
    allowed_remove_nodes = {str(item.get("nodeId"))
                            for item in targets.get("removeNodes") or []}
    target_node_ids.update(allowed_remove_nodes)
    allowed_new_connections = {str(item.get("connectionId")): item
                               for item in targets.get("newConnections") or []}
    allowed_remove_connections = {str(item.get("connectionId"))
                                  for item in targets.get("removeConnections") or []}
    declared_output = targets.get("output")
    allowed_output = declared_output if isinstance(declared_output, Mapping) else None

    changed_node_ids, added_node_ids, changed_fields = _changed_sets(diff)
    removed_node_ids = {item["nodeId"] for item in diff["nodes"]["removed"]}

    def node_locked(node_id: str) -> bool:
        node = base_nodes.get(node_id)
        return bool(node is not None and _node_locked(node, graph_layers))

    # 1. added nodes
    for entry in diff["nodes"]["added"]:
        node_id = entry["nodeId"]
        declared = allowed_new_nodes.get(node_id)
        if declared is None:
            violation("EDIT_NEW_NODE_UNDECLARED",
                      f"候选工程新增了计划未声明的节点 {node_id}"
                      f"（{entry.get('moduleId')}@{entry.get('moduleVersion')}）。",
                      path="$.targets.newNodes", target=node_id,
                      suggestion="只新增 targets.newNodes 中声明的节点；局部编辑不能重建整个工程。")
            continue
        if entry.get("moduleId") != declared.get("moduleId") \
                or entry.get("moduleVersion") != declared.get("moduleVersion"):
            violation("EDIT_NEW_NODE_MISMATCH",
                      f"新增节点 {node_id} 的模块是 {entry.get('moduleId')}@"
                      f"{entry.get('moduleVersion')}，计划声明的是 "
                      f"{declared.get('moduleId')}@{declared.get('moduleVersion')}。",
                      path="$.targets.newNodes", target=node_id)
    # 2. removed nodes
    for entry in diff["nodes"]["removed"]:
        node_id = entry["nodeId"]
        if node_locked(node_id):
            violation("EDIT_LOCKED", f"候选工程删除了已锁定的节点 {node_id}。",
                      path="$.targets.removeNodes", target=node_id,
                      suggestion="锁定节点不能删除。")
        elif node_id not in allowed_remove_nodes:
            violation("EDIT_NODE_REMOVAL_UNAUTHORIZED",
                      f"候选工程删除了计划未声明的节点 {node_id}。",
                      path="$.targets.removeNodes", target=node_id,
                      suggestion="局部编辑不能删除无关节点；只删除 targets.removeNodes 中明确列出的节点。")
    # 3. changed nodes
    for entry in diff["nodes"]["changed"]:
        node_id = entry["nodeId"]
        fields = changed_fields.get(node_id) or {"fields": set(), "parameters": set(),
                                                  "envelopes": set()}
        locked = node_locked(node_id)
        for change in entry["changes"]:
            field = change["field"]
            if field in ("moduleId", "moduleVersion"):
                violation("EDIT_MODULE_CHANGE_NOT_ALLOWED",
                          f"候选工程修改了已有节点 {node_id} 的模块（{change['before']} → {change['after']}）。",
                          path="$.targets", target=node_id,
                          suggestion="局部编辑不修改已有节点的模块；需要换模块时请新增节点并声明删除旧节点。")
            elif field == "layerId":
                violation("EDIT_LAYER_CHANGE_NOT_ALLOWED",
                          f"候选工程移动了节点 {node_id} 到另一个层。",
                          path="$.targets", target=node_id)
            elif field == "locked":
                violation("EDIT_LOCKED", f"候选工程修改了节点 {node_id} 的锁定状态。",
                          path="$.targets", target=node_id, repairable=False)
            elif field == "parameters":
                parameter_id = change["parameterId"]
                if node_id not in target_node_ids or (node_id, parameter_id) not in parameter_targets:
                    violation("EDIT_PARAMETER_CHANGE_UNAUTHORIZED",
                              f"候选工程修改了未声明的参数 {node_id}.{parameter_id}"
                              f"（{change['before']} → {change['after']}）。",
                              path="$.targets.parameters", target=f"{node_id}.{parameter_id}",
                              suggestion="在 targets.parameters 中声明要修改的每个参数，其他参数保持不变。")
                elif locked:
                    violation("EDIT_LOCKED",
                              f"候选工程修改了已锁定节点 {node_id} 的参数 {parameter_id}。",
                              path="$.targets.parameters", target=f"{node_id}.{parameter_id}",
                              suggestion="锁定节点或锁定层内的参数不能修改。")
            elif field == "envelopes":
                parameter_id = change["parameterId"]
                if node_id not in target_node_ids or (node_id, parameter_id) not in envelope_targets:
                    violation("EDIT_ENVELOPE_CHANGE_UNAUTHORIZED",
                              f"候选工程修改了未声明的包络 {node_id}.{parameter_id}。",
                              path="$.targets.envelopes", target=f"{node_id}.{parameter_id}",
                              suggestion="在 targets.envelopes 中声明要修改的每个包络。")
                elif locked:
                    violation("EDIT_LOCKED",
                              f"候选工程修改了已锁定节点 {node_id} 的包络 {parameter_id}。",
                              path="$.targets.envelopes", target=f"{node_id}.{parameter_id}")
    # 4. added connections
    for entry in diff["connections"]["added"]:
        connection_id = entry["connectionId"]
        declared = allowed_new_connections.get(connection_id)
        from_port, to_port = entry.get("from") or {}, entry.get("to") or {}
        for side, port in (("from", from_port), ("to", to_port)):
            node_id = str(port.get("nodeId"))
            if node_locked(node_id):
                violation("EDIT_LOCKED",
                          f"候选工程新增了连到已锁定节点 {node_id} 的连线 {connection_id}。",
                          path="$.targets.newConnections", target=connection_id)
        if declared is None:
            violation("EDIT_NEW_CONNECTION_UNDECLARED",
                      f"候选工程新增了计划未声明的连线 {connection_id}"
                      f"（{from_port.get('nodeId')}:{from_port.get('portId')} → "
                      f"{to_port.get('nodeId')}:{to_port.get('portId')}）。",
                      path="$.targets.newConnections", target=connection_id)
            continue
        if _endpoint_of(from_port) != _endpoint_of(declared.get("from")) \
                or _endpoint_of(to_port) != _endpoint_of(declared.get("to")):
            violation("EDIT_NEW_CONNECTION_MISMATCH",
                      f"新增连线 {connection_id} 的端点与计划不一致。",
                      path="$.targets.newConnections", target=connection_id)
        # A new *incoming* wire to an existing node changes that node's input, so
        # the target must be authorised (target node / sharedImpact) or new. A new
        # *outgoing* branch from an existing node does not change the source's own
        # signal or its existing routes, so it needs no separate authorisation.
        to_node = str(to_port.get("nodeId"))
        if to_node in added_node_ids or to_node in target_node_ids \
                or to_node in shared_declared:
            continue
        violation("EDIT_CONNECTION_ENDPOINT_UNAUTHORIZED",
                  f"新增连线 {connection_id} 的终点 {to_node} 未在计划中授权。",
                  path="$.targets.newConnections", target=connection_id,
                  suggestion="新连线的终点必须是新增节点、目标节点或 sharedImpact 声明的共享节点；"
                             "从既有节点引出新分支不需要额外授权。")
    # 5. removed connections
    for entry in diff["connections"]["removed"]:
        connection_id = entry["connectionId"]
        for side in ("from", "to"):
            node_id = str((entry.get(side) or {}).get("nodeId"))
            if node_locked(node_id):
                violation("EDIT_LOCKED",
                          f"候选工程删除了涉及已锁定节点 {node_id} 的连线 {connection_id}。",
                          path="$.targets.removeConnections", target=connection_id)
        if connection_id not in allowed_remove_connections:
            violation("EDIT_CONNECTION_REMOVAL_UNAUTHORIZED",
                      f"候选工程删除了计划未声明的连线 {connection_id}。",
                      path="$.targets.removeConnections", target=connection_id)
    # 6. changed connections
    for entry in diff["connections"]["changed"]:
        connection_id = entry["connectionId"]
        for side in ("from", "to"):
            node_id = str((entry.get("before") or {}).get("nodeId"))
            if node_locked(node_id):
                violation("EDIT_LOCKED",
                          f"候选工程修改了涉及已锁定节点 {node_id} 的连线 {connection_id}。",
                          path="$.targets", target=connection_id)
        violation("EDIT_CONNECTION_CHANGE_NOT_ALLOWED",
                  f"候选工程原地修改了连线 {connection_id} 的端点。",
                  path="$.targets", target=connection_id,
                  suggestion="删除旧连线并新增一条新 id 的连线，两者都要在 targets 中声明。")
    # 7. output
    if diff["output"]["changed"]:
        output_locked = False
        for side in ("before", "after"):
            node_id = str((diff["output"].get(side) or {}).get("nodeId") or "")
            if node_id and node_locked(node_id):
                output_locked = True
                violation("EDIT_LOCKED",
                          f"候选工程修改了涉及已锁定节点 {node_id} 的输出端点。",
                          path="$.targets.output", target=node_id)
        if not output_locked:
            if allowed_output is None:
                violation("EDIT_OUTPUT_CHANGE_UNAUTHORIZED",
                          "候选工程修改了输出端点，但计划没有声明输出变化。",
                          path="$.targets.output",
                          suggestion="若确实需要改输出，在 targets.output 中声明；否则保持不变。")
            elif not _values_equal(diff["output"]["after"], allowed_output):
                violation("EDIT_OUTPUT_CHANGE_MISMATCH",
                          "候选工程的输出端点与计划声明的目标不一致。",
                          path="$.targets.output")
    # 8. layers
    if diff["layers"]["added"] or diff["layers"]["removed"] or diff["layers"]["changed"]:
        violation("EDIT_LAYER_CHANGE_NOT_ALLOWED",
                  "候选工程新增、删除或修改了工程层；局部编辑不支持这类变化。",
                  path="$.targets")
    # 9. timeline
    if (diff["timeline"]["added"] or diff["timeline"]["removed"]
            or diff["timeline"]["changed"]):
        violation("EDIT_TIMELINE_CHANGE_NOT_ALLOWED",
                  "候选工程新增、删除或修改了时间线事件；本轮局部编辑不支持时间线变化。",
                  path="$.targets")
    # 10. no-op
    if diff["empty"]:
        violation("EDIT_NO_CHANGE", "候选工程与当前工程完全相同，没有任何实际修改。",
                  path="$.targets",
                  suggestion="按用户要求修改至少一个参数、包络或局部结构。")

    # -- shared impact analysis ----------------------------------------
    shared_candidates = _shared_node_ids_in_graph(base_graph, applied_plan)
    base_connections_list = list(base_connections.values())
    # A shared node the plan calls "additive" may only gain inputs and capacity;
    # anything else (lost/changed connection, other parameter) changes existing
    # signals and is treated as a real modification.
    additive_shared_nodes: Set[str] = set()
    for node_id, declared in shared_declared.items():
        if declared.get("effect") != "additive" or node_id not in base_nodes:
            continue
        if node_id not in shared_candidates or node_id in removed_node_ids:
            continue
        capacity = CAPACITY_PARAMETERS.get(
            str(base_nodes[node_id].get("moduleId")), set())
        if changed_fields.get(node_id, {}).get("parameters", set()) - capacity:
            continue
        if any(_connection_incident(entry, {node_id})
               for entry in diff["connections"]["removed"]):
            continue
        if any(_connection_incident(entry, {node_id})
               for entry in diff["connections"]["changed"]):
            continue
        additive_shared_nodes.add(node_id)

    impact = _impact_analysis(
        base_graph, applied_plan,
        changed_nodes=changed_node_ids, removed_nodes=removed_node_ids,
        added_nodes=added_node_ids,
        added_connections=diff["connections"]["added"],
        removed_connections=diff["connections"]["removed"],
        changed_connections=diff["connections"]["changed"],
        output_changed=diff["output"]["changed"],
        additive_shared=additive_shared_nodes)
    behavior_changed_nodes = set(impact["behaviorChanged"])
    altered_path_nodes = set(impact["alteredPath"])
    affected_existing = set(impact["affectedExisting"])
    affected_plan_layers = list(impact["affectedPlanLayers"])
    affected_graph_layers = list(impact["affectedGraphLayers"])
    target_plan_layers = set(target_layer_ids)
    for layer_id, ids in layer_nodes.items():
        if any(node_id in target_node_ids for node_id in ids):
            target_plan_layers.add(layer_id)
    target_graph_layers = {
        str((base_nodes.get(node_id) or {}).get("layerId") or "main")
        for node_id in target_node_ids}
    other_affected_plan_layers = sorted(
        layer_id for layer_id in affected_plan_layers
        if layer_id not in target_plan_layers)
    other_affected_graph_layers = sorted(
        layer_id for layer_id in affected_graph_layers
        if layer_id not in target_graph_layers)

    output_node = (base_graph.get("output") or {}).get("nodeId") \
        if isinstance(base_graph.get("output"), Mapping) else None
    shared_impact: List[dict] = []
    for node_id in sorted(altered_path_nodes | set(shared_declared)):
        if node_id not in base_nodes:
            continue
        declared = shared_declared.get(node_id)
        layer_paths: List[str] = []
        for layer_id, ids in layer_nodes.items():
            for owned in ids:
                path = _forward_path(base_connections_list, owned,
                                     str(output_node) if output_node else None)
                if path is not None and node_id in path[1]:
                    layer_paths.append(layer_id)
                    break
        declares_other = [layer for layer in (declared or {}).get("affectsLayerIds") or []
                          if layer in layer_nodes or layer in graph_layers]
        # Report a shared-impact entry only when the node is genuinely shared:
        # declared by the plan, listed as a shared node of the applied plan, or
        # sitting on more than one logical layer's audio path. A changed leaf
        # that only affects its own layer is simply the target, not shared impact.
        if node_id not in shared_declared and node_id not in shared_candidates \
                and len(set(layer_paths)) <= 1:
            continue
        shared_impact.append({
            "nodeId": node_id,
            "effect": (declared or {}).get("effect") or (
                "additive" if node_id in additive_shared_nodes else "modifies"),
            "declared": node_id in shared_declared,
            "additive": node_id in additive_shared_nodes,
            "affectsLayerIds": sorted(set(layer_paths) | set(declares_other)),
            "affectsGraphLayers": affected_graph_layers,
            "reason": (declared or {}).get("reason") or "",
        })
    # A modified shared/structural node that alters another layer's audio path
    # must be declared in sharedImpact, so the impact is visible in the plan
    # instead of silently changing another layer.
    touched_existing: Set[str] = set()
    touched_existing.update(node_id for node_id in changed_node_ids
                            if node_id in target_node_ids)
    touched_existing.update(node_id for node_id in removed_node_ids
                            if node_id in target_node_ids)
    for entry in diff["connections"]["added"] + diff["connections"]["removed"]:
        for side in ("from", "to"):
            node_id = str((entry.get(side) or {}).get("nodeId"))
            if node_id in base_nodes:
                touched_existing.add(node_id)
    if other_affected_plan_layers or other_affected_graph_layers:
        undeclared = sorted(node_id for node_id in touched_existing
                            if node_id not in shared_declared
                            and node_id not in additive_shared_nodes)
        if undeclared:
            violation("EDIT_SHARED_IMPACT_UNDECLARED",
                      "本次修改会改变其他声层的音频路径，但没有在 sharedImpact 中声明："
                      + ", ".join(undeclared[:8])
                      + "。受影响的声层："
                      + ", ".join(sorted(set(other_affected_plan_layers)
                                         | set(other_affected_graph_layers))[:8]),
                      path="$.sharedImpact",
                      suggestion="把被修改的共享节点写入 sharedImpact（effect=modifies 或 additive）"
                                 "并说明影响；若只需改目标声层，请改用它自己的节点或新增独立节点。")

    # -- preserve verification -----------------------------------------
    preserve_results: List[dict] = []
    candidate_nodes = _graph_nodes(candidate_graph)
    candidate_connections = _graph_connections(candidate_graph)
    candidate_connections_list = list(candidate_connections.values())
    output_node = str((candidate_graph.get("output") or {}).get("nodeId")) \
        if isinstance(candidate_graph.get("output"), Mapping) else None

    def layer_preserved(layer_id: str, ids: List[str]) -> Tuple[bool, str]:
        if not ids:
            return False, f"声层 {layer_id} 当前没有可核对的节点。"
        for node_id in ids:
            before = base_nodes.get(node_id)
            after = candidate_nodes.get(node_id)
            if after is None:
                return False, f"声层 {layer_id} 的节点 {node_id} 被删除。"
            if before is not None:
                for field in ("moduleId", "moduleVersion", "layerId"):
                    if before.get(field) != after.get(field):
                        return False, f"声层 {layer_id} 的节点 {node_id} 的 {field} 被修改。"
                if not _values_equal(before.get("parameters") or {},
                                     after.get("parameters") or {}):
                    return False, f"声层 {layer_id} 的节点 {node_id} 的参数被修改。"
                if not _envelope_equal_map(before.get("envelopes"),
                                           after.get("envelopes")):
                    return False, f"声层 {layer_id} 的节点 {node_id} 的包络被修改。"
                # incident connections must be identical
                before_incident = {str(item.get("id")): item for item in base_connections_list
                                   if _connection_feeds(item, node_id)}
                after_incident = {str(item.get("id")): item for item in candidate_connections_list
                                  if _connection_feeds(item, node_id)}
                if set(before_incident) != set(after_incident) or any(
                        not _values_equal(before_incident[key].get("from"),
                                          after_incident[key].get("from"))
                        or not _values_equal(before_incident[key].get("to"),
                                             after_incident[key].get("to"))
                        for key in before_incident):
                    return False, (f"声层 {layer_id} 的节点 {node_id} 的输入连线被修改、"
                                   f"新增或删除。")
            path = _forward_path(candidate_connections_list, node_id, output_node)
            if path is None:
                return False, f"声层 {layer_id} 的节点 {node_id} 不再接到输出。"
            for connection_id in path[0]:
                connection = candidate_connections.get(connection_id)
                if connection is None:
                    return False, f"声层 {layer_id} 的输出路径断开。"
                before_connection = base_connections.get(connection_id)
                if before_connection is None:
                    return False, (f"声层 {layer_id} 的输出路径经过新增连线 "
                                   f"{connection_id}。")
                if not _values_equal(before_connection.get("from"), connection.get("from")) \
                        or not _values_equal(before_connection.get("to"), connection.get("to")):
                    return False, f"声层 {layer_id} 的输出路径经过被修改的连线 {connection_id}。"
            for visited in path[1]:
                # A shared node whose only change is extra capacity/inputs
                # (declared additive) does not alter this layer's own signal.
                if visited in additive_shared_nodes:
                    continue
                if visited in changed_node_ids or visited in added_node_ids \
                        or visited in removed_node_ids:
                    return False, (f"声层 {layer_id} 的输出路径经过被修改的节点 {visited}。")
        return True, ""

    for entry in preserve.get("layers") or []:
        layer_id = str(entry.get("layerId"))
        resolved = layer_nodes.get(layer_id) or [
            node_id for node_id, node in base_nodes.items()
            if str(node.get("layerId") or "main") == layer_id]
        ok, reason = layer_preserved(layer_id, resolved)
        preserve_results.append({"kind": "layer", "id": layer_id,
                                 "layerId": layer_id, "ok": ok,
                                 "reason": reason})
        if not ok:
            violation("EDIT_PRESERVE_VIOLATION",
                      f"要求保留的声层 {layer_id} 被改变：{reason}",
                      path="$.preserve.layers", target=layer_id,
                      suggestion="只修改目标声层的节点/参数；不要改共享总线或其他声层的连线。")
    for entry in preserve.get("nodes") or []:
        node_id = str(entry.get("nodeId"))
        before = base_nodes.get(node_id)
        after = candidate_nodes.get(node_id)
        ok, reason = True, ""
        if after is None:
            ok, reason = False, f"节点 {node_id} 被删除。"
        elif before is not None:
            for field in ("moduleId", "moduleVersion", "layerId"):
                if before.get(field) != after.get(field):
                    ok, reason = False, f"节点 {node_id} 的 {field} 被修改。"
            if ok and not _values_equal(before.get("parameters") or {},
                                        after.get("parameters") or {}):
                ok, reason = False, f"节点 {node_id} 的参数被修改。"
            if ok and not _envelope_equal_map(before.get("envelopes"),
                                              after.get("envelopes")):
                ok, reason = False, f"节点 {node_id} 的包络被修改。"
            if ok:
                before_incident = {str(item.get("id")): item for item in base_connections_list
                                   if _connection_feeds(item, node_id)}
                after_incident = {str(item.get("id")): item for item in candidate_connections_list
                                  if _connection_feeds(item, node_id)}
                if set(before_incident) != set(after_incident) or any(
                        not _values_equal(before_incident[key], after_incident[key])
                        for key in before_incident):
                    ok, reason = False, f"节点 {node_id} 的输入连线被修改、新增或删除。"
        preserve_results.append({"kind": "node", "id": node_id, "nodeId": node_id,
                                 "ok": ok, "reason": reason})
        if not ok:
            violation("EDIT_PRESERVE_VIOLATION",
                      f"要求保留的节点 {node_id} 被改变：{reason}",
                      path="$.preserve.nodes", target=node_id)
    for entry in preserve.get("parameters") or []:
        node_id, parameter_id = str(entry.get("nodeId")), str(entry.get("parameterId"))
        before = base_nodes.get(node_id) or {}
        after = candidate_nodes.get(node_id) or {}
        before_value = (before.get("parameters") or {}).get(parameter_id)
        after_value = (after.get("parameters") or {}).get(parameter_id)
        ok = node_id in candidate_nodes and _num_equal(before_value, after_value)
        preserve_results.append({
            "kind": "parameter", "id": f"{node_id}.{parameter_id}",
            "nodeId": node_id, "parameterId": parameter_id, "ok": ok,
            "reason": "" if ok else
            f"参数 {node_id}.{parameter_id} 从 {before_value} 变成 {after_value}。"})
        if not ok:
            violation("EDIT_PRESERVE_VIOLATION",
                      f"要求保留的参数 {node_id}.{parameter_id} 被修改"
                      f"（{before_value} → {after_value}）。",
                      path="$.preserve.parameters", target=f"{node_id}.{parameter_id}")
    for entry in preserve.get("connections") or []:
        connection_id = str(entry.get("connectionId"))
        before = base_connections.get(connection_id)
        after = candidate_connections.get(connection_id)
        ok = before is not None and after is not None \
            and _values_equal(before.get("from"), after.get("from")) \
            and _values_equal(before.get("to"), after.get("to"))
        preserve_results.append({
            "kind": "connection", "id": connection_id, "ok": ok,
            "reason": "" if ok else f"连线 {connection_id} 被修改或删除。"})
        if not ok:
            violation("EDIT_PRESERVE_VIOLATION",
                      f"要求保留的连线 {connection_id} 被修改或删除。",
                      path="$.preserve.connections", target=connection_id)

    # Preserved layers/nodes that are affected by the shared path also violate.
    preserved_layer_ids = {str(item.get("layerId")) for item in preserve.get("layers") or []}
    if preserved_layer_ids and affected_plan_layers:
        for layer_id in sorted(preserved_layer_ids & set(affected_plan_layers)):
            if not any(item["id"] == layer_id and not item["ok"]
                       for item in preserve_results):
                violation("EDIT_SHARED_IMPACT_ON_PRESERVED",
                          f"修改会经过或改变要求保留的声层 {layer_id} 的音频路径。",
                          path="$.sharedImpact", target=layer_id,
                          suggestion="通过单独属于目标声层的节点修改，避免改动共享总线/共享输出。")
    preserved_node_ids_for_impact = {str(item.get("nodeId"))
                                     for item in preserve.get("nodes") or []}
    for node_id in sorted(preserved_node_ids_for_impact & altered_path_nodes):
        if node_id in target_node_ids:
            continue
        if not any(item.get("kind") == "node" and item.get("id") == node_id
                   and not item.get("ok") for item in preserve_results):
            violation("EDIT_SHARED_IMPACT_ON_PRESERVED",
                      f"修改会经过要求保留的节点 {node_id}。",
                      path="$.sharedImpact", target=node_id)

    passed = not violations
    summary = dict(diff["counts"])
    summary.update({
        "violations": len(violations),
        "preserveChecked": len(preserve_results),
        "preserveFailed": sum(1 for item in preserve_results if not item["ok"]),
        "affectedExistingNodes": len(affected_existing),
        "affectedPlanLayers": sorted(affected_plan_layers),
        "affectedGraphLayers": affected_graph_layers,
        "targetNodes": sorted(target_node_ids),
        "targetLayers": sorted(target_plan_layers),
    })
    return {
        "passed": passed,
        "editId": None,
        "diff": diff,
        "violations": violations,
        "preserve": preserve_results,
        "sharedImpact": shared_impact,
        "summary": summary,
        "affectedNodeIds": sorted(affected_existing),
        "affectedLayerIds": sorted(affected_plan_layers),
        "affectedGraphLayers": sorted(affected_graph_layers),
    }


def _envelope_equal_map(left: Any, right: Any) -> bool:
    before = dict(left or {})
    after = dict(right or {})
    if set(before) != set(after):
        return False
    return all(_envelope_equal(before[key], after[key]) for key in before)


def _target_nodes_from_record(record: Mapping[str, Any]) -> Tuple[Set[str], Set[str]]:
    """(nodes the edit targets, nodes the edit deliberately removed)."""

    plan = record.get("editPlan") if isinstance(record.get("editPlan"), Mapping) else {}
    targets = plan.get("targets") if isinstance(plan.get("targets"), Mapping) else {}
    targeted: Set[str] = set()
    for name in ("nodes", "parameters", "envelopes"):
        for item in targets.get(name) or []:
            if isinstance(item, Mapping) and isinstance(item.get("nodeId"), str):
                targeted.add(item["nodeId"])
    for name in ("layers",):
        for item in targets.get(name) or []:
            if not isinstance(item, Mapping):
                continue
            for node_id in item.get("nodeIds") or []:
                if isinstance(node_id, str):
                    targeted.add(node_id)
    for item in targets.get("newNodes") or []:
        if isinstance(item, Mapping) and isinstance(item.get("nodeId"), str):
            targeted.add(item["nodeId"])
    removed: Set[str] = set()
    for item in targets.get("removeNodes") or []:
        if isinstance(item, Mapping) and isinstance(item.get("nodeId"), str):
            removed.add(item["nodeId"])
    return targeted - removed, removed


def _after_changes(record: Mapping[str, Any]) -> List[dict]:
    scope = record.get("scopeCheck") if isinstance(record.get("scopeCheck"), Mapping) else {}
    diff = scope.get("diff") if isinstance(scope.get("diff"), Mapping) else {}
    nodes = diff.get("nodes") if isinstance(diff.get("nodes"), Mapping) else {}
    changes: List[dict] = []
    for node in nodes.get("changed") or []:
        if not isinstance(node, Mapping):
            continue
        node_id = node.get("nodeId")
        if not isinstance(node_id, str):
            continue
        for change in node.get("changes") or []:
            if isinstance(change, Mapping):
                changes.append({"nodeId": node_id,
                                "field": change.get("field"),
                                "parameterId": change.get("parameterId"),
                                "after": change.get("after")})
    return changes


def _after_state_holds(record: Mapping[str, Any],
                       graph: Mapping[str, Any]) -> bool:
    """Whether the recorded post-edit values are still the live values."""

    nodes = {str(node.get("id")): node for node in graph.get("nodes") or []
             if isinstance(node, Mapping)}
    for change in _after_changes(record):
        node = nodes.get(change.get("nodeId"))
        if node is None:
            return False
        field = change.get("field")
        parameter_id = change.get("parameterId")
        after = change.get("after")
        if field == "parameters":
            if not isinstance(parameter_id, str):
                return False
            actual = (node.get("parameters") or {}).get(parameter_id)
            if not _values_equal(actual, after):
                return False
        elif field == "envelopes":
            if not isinstance(parameter_id, str):
                return False
            actual_points = (node.get("envelopes") or {}).get(parameter_id)
            if not _envelope_equal(actual_points, after):
                return False
    return True


def select_reference_edit(records: Sequence[Mapping[str, Any]],
                          graph: Mapping[str, Any], *,
                          conversation_id: Any = None,
                          current_revision: Optional[int] = None
                          ) -> Optional[Dict[str, Any]]:
    """Pick the *one* prior edit this turn may refer to ("刚才那层").

    Display history is complete and separate from this: only a record that

    * was actually **applied** (never discarded / failed / expired / pending),
    * belongs to the **same conversation** (a new conversation must not inherit
      the previous one's references),
    * was applied at or before the current graph revision and is not older than
      any history clear (the caller already filtered generations),
    * still has its target nodes in the live graph,

    may act as a reference. ``state`` says whether the recorded post-edit values
    are still live (``applied``) or the user has since undone/hand-edited them
    (``modified``); the prompt always adds the live graph, so either way the
    current document wins. Returns ``None`` when nothing qualifies.
    """

    if not isinstance(conversation_id, str) or conversation_id == "":
        return None
    nodes = {str(node.get("id")) for node in graph.get("nodes") or []
             if isinstance(node, Mapping)}
    candidates: List[dict] = []
    for record in records:
        if not isinstance(record, Mapping):
            continue
        if record.get("status") != "applied":
            continue
        if record.get("conversationId") != conversation_id:
            continue
        applied = record.get("appliedRevision")
        if isinstance(applied, bool) or not isinstance(applied, int):
            continue
        if isinstance(current_revision, int) and not isinstance(current_revision, bool) \
                and applied > current_revision:
            continue
        targeted, removed = _target_nodes_from_record(record)
        missing = sorted(node_id for node_id in targeted if node_id not in nodes)
        present = sorted(node_id for node_id in targeted if node_id in nodes)
        if missing or not present:
            # The target no longer exists (user deleted it, or a structural edit
            # removed everything it named): it cannot be the object "that layer".
            continue
        still_applied = _after_state_holds(record, graph)
        candidates.append({
            "record": record,
            "present": present,
            "missing": missing,
            "removed": sorted(removed),
            "stillApplied": still_applied,
            "appliedRevision": applied,
            "createdAt": str(record.get("createdAt") or ""),
        })
    if not candidates:
        return None
    # Prefer a record whose targets and post-edit values are still live, then the
    # most recently applied revision (not merely the newest createdAt).
    candidates.sort(key=lambda item: (
        item["stillApplied"], item["appliedRevision"], item["createdAt"]), reverse=True)
    chosen = candidates[0]
    record = chosen["record"]
    plan = record.get("editPlan") if isinstance(record.get("editPlan"), Mapping) else {}
    targets = plan.get("targets") if isinstance(plan.get("targets"), Mapping) else {}

    def _trim(items: Any, key: str) -> List[dict]:
        result: List[dict] = []
        for item in items or []:
            if not isinstance(item, Mapping):
                continue
            entry = {"nodeId": item.get("nodeId")}
            if isinstance(item.get(key), str):
                entry[key] = item[key]
            if isinstance(item.get("layerId"), str):
                entry["layerId"] = item["layerId"]
            if isinstance(item.get("reason"), str) and item["reason"]:
                entry["reason"] = item["reason"][:120]
            result.append(entry)
        return result

    return {
        "editId": record.get("editId"),
        "summary": record.get("summary"),
        "editType": record.get("editType"),
        "status": record.get("status"),
        "state": "applied" if chosen["stillApplied"] else "modified",
        "conversationId": conversation_id,
        "appliedRevision": chosen["appliedRevision"],
        "createdAt": record.get("createdAt"),
        "targetNodes": chosen["present"],
        "missingTargetNodes": chosen["missing"],
        "removedTargetNodes": chosen["removed"],
        "targets": {
            "nodes": _trim(targets.get("nodes"), "nodeId"),
            "parameters": _trim(targets.get("parameters"), "parameterId"),
            "envelopes": _trim(targets.get("envelopes"), "parameterId"),
            "layers": [{"layerId": item.get("layerId")}
                       for item in targets.get("layers") or []
                       if isinstance(item, Mapping) and isinstance(item.get("layerId"), str)],
        },
        "preserve": plan.get("preserve") if isinstance(plan.get("preserve"), Mapping) else {},
    }


def scope_diagnostics(scope: Mapping[str, Any]) -> List[dict]:
    """Repair diagnostics for violations found on the real candidate graph."""

    diagnostics: List[dict] = []
    for item in scope.get("violations") or []:
        code = str(item.get("code") or "EDIT_SCOPE_VIOLATION")
        diagnostics.append({
            "severity": "error", "code": code,
            "path": item.get("path") or "$",
            "message": item.get("message") or "候选工程超出了编辑计划的授权范围。",
            "suggestion": item.get("suggestion") or
            "只修改计划 targets 中声明的对象；保留 preserve 中要求不变的内容。",
            "target": item.get("target") or "",
            "repairable": True,
        })
    return diagnostics


def preview_impact(base_graph: Mapping[str, Any],
                   edit_plan: Mapping[str, Any], *,
                   applied_plan: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Static pre-check before spending a generation call.

    Models which existing nodes/layers would really change and blocks when a
    layer/node the user asked to preserve would be altered, or when a change to
    a shared node is not declared. The authoritative verdict is still
    :func:`check_edit_scope` on the real candidate graph.
    """

    targets = edit_plan.get("targets") or {}
    preserve = edit_plan.get("preserve") or {}
    shared_declared = {str(item.get("nodeId")): item
                       for item in edit_plan.get("sharedImpact") or []
                       if isinstance(item, Mapping)}
    base_nodes = _graph_nodes(base_graph)
    base_connections = _graph_connections(base_graph)
    shared_candidates = _shared_node_ids_in_graph(base_graph, applied_plan)
    layer_nodes = _layer_mapping(applied_plan)

    changed: Set[str] = set()
    for item in targets.get("nodes") or []:
        if str(item.get("nodeId")) in base_nodes:
            changed.add(str(item.get("nodeId")))
    parameter_targets = {(str(item.get("nodeId")), str(item.get("parameterId")))
                         for item in targets.get("parameters") or []}
    for item in targets.get("parameters") or []:
        if str(item.get("nodeId")) in base_nodes:
            changed.add(str(item.get("nodeId")))
    for item in targets.get("envelopes") or []:
        if str(item.get("nodeId")) in base_nodes:
            changed.add(str(item.get("nodeId")))
    for layer_id in {str(item.get("layerId")) for item in targets.get("layers") or []}:
        changed.update(node_id for node_id in layer_nodes.get(layer_id, [])
                       if node_id in base_nodes)
    removed = {str(item.get("nodeId")) for item in targets.get("removeNodes") or []
               if str(item.get("nodeId")) in base_nodes}
    added_nodes = {str(item.get("nodeId")) for item in targets.get("newNodes") or []}
    added_connections = list(targets.get("newConnections") or [])
    removed_connections = []
    for item in targets.get("removeConnections") or []:
        connection = base_connections.get(str(item.get("connectionId")))
        if connection is not None:
            removed_connections.append({
                "connectionId": str(item.get("connectionId")),
                "from": connection.get("from"), "to": connection.get("to")})
    declared_output = targets.get("output")
    output_changed = isinstance(declared_output, Mapping) and not _values_equal(
        base_graph.get("output"), declared_output)

    additive: Set[str] = set()
    for node_id, declared in shared_declared.items():
        if declared.get("effect") != "additive" or node_id not in base_nodes:
            continue
        if node_id not in shared_candidates or node_id in removed:
            continue
        capacity = CAPACITY_PARAMETERS.get(
            str(base_nodes[node_id].get("moduleId")), set())
        declared_params = {parameter_id for target_node, parameter_id
                           in parameter_targets if target_node == node_id}
        if declared_params - capacity:
            continue
        additive.add(node_id)
    changed -= additive

    impact = _impact_analysis(
        base_graph, applied_plan, changed_nodes=changed, removed_nodes=removed,
        added_nodes=added_nodes, added_connections=added_connections,
        removed_connections=removed_connections, changed_connections=[],
        output_changed=output_changed, additive_shared=additive)
    affected = set(impact["affectedExisting"])
    altered = set(impact["alteredPath"])
    affected_plan_layers = list(impact["affectedPlanLayers"])
    affected_graph_layers = list(impact["affectedGraphLayers"])

    target_node_ids = set(changed) | set(removed)
    for layer_id in {str(item.get("layerId")) for item in targets.get("layers") or []}:
        target_node_ids.update(layer_nodes.get(layer_id, []))
    target_layers = {str(item.get("layerId")) for item in targets.get("layers") or []}
    for layer_id, ids in layer_nodes.items():
        if any(node_id in target_node_ids for node_id in ids):
            target_layers.add(layer_id)
    target_graph_layers = {
        str((base_nodes.get(node_id) or {}).get("layerId") or "main")
        for node_id in target_node_ids}
    other_plan_layers = sorted(set(affected_plan_layers) - target_layers)
    other_graph_layers = sorted(set(affected_graph_layers) - target_graph_layers)

    blockers: List[dict] = []
    preserved_layer_ids = {str(item.get("layerId")) for item in preserve.get("layers") or []}
    for layer_id in sorted(preserved_layer_ids & set(affected_plan_layers)):
        blockers.append({
            "code": "EDIT_SHARED_IMPACT_ON_PRESERVED",
            "target": layer_id,
            "message": f"本次修改会改变要求保留的声层 {layer_id} 的音频路径"
                       f"（受影响节点：{', '.join(sorted(affected)[:8])}）。",
        })
    preserved_nodes = {str(item.get("nodeId")) for item in preserve.get("nodes") or []}
    for node_id in sorted(preserved_nodes & altered):
        blockers.append({
            "code": "EDIT_SHARED_IMPACT_ON_PRESERVED",
            "target": node_id,
            "message": f"本次修改会经过要求保留的节点 {node_id}。",
        })
    touched: Set[str] = set(changed) | set(removed)
    for entry in added_connections + removed_connections:
        for side in ("from", "to"):
            node_id = str((entry.get(side) or {}).get("nodeId"))
            if node_id in base_nodes:
                touched.add(node_id)
    undeclared = sorted(node_id for node_id in touched
                        if node_id not in shared_declared and node_id not in additive)
    if (other_plan_layers or other_graph_layers) and undeclared:
        blockers.append({
            "code": "EDIT_SHARED_IMPACT_UNDECLARED",
            "target": ",".join(undeclared[:8]),
            "message": "修改会影响其他声层（"
                       + ", ".join(sorted(set(other_plan_layers) | set(other_graph_layers))[:8])
                       + "），但没有在 sharedImpact 中声明："
                       + ", ".join(undeclared[:8]) + "。",
        })
    return {
        "blocked": bool(blockers),
        "blockers": blockers,
        "affectedNodeIds": sorted(affected),
        "affectedPlanLayers": affected_plan_layers,
        "affectedGraphLayers": affected_graph_layers,
        "otherAffectedPlanLayers": other_plan_layers,
        "otherAffectedGraphLayers": other_graph_layers,
        "targetLayers": sorted(target_layers),
        "sharedCandidates": sorted(shared_candidates),
        "additiveSharedNodes": sorted(additive),
    }


def edit_request_text(instruction: str) -> str:
    return instruction.strip()[:MAX_REQUEST_TEXT]


def targets_summary(edit_plan: Mapping[str, Any]) -> Dict[str, Any]:
    """A compact, user-visible summary of what the edit plan will touch."""

    targets = edit_plan.get("targets") or {}
    return {
        "layers": [item.get("layerId") for item in targets.get("layers") or []],
        "nodes": [item.get("nodeId") for item in targets.get("nodes") or []],
        "parameters": [
            {"nodeId": item.get("nodeId"), "parameterId": item.get("parameterId"),
             "change": item.get("change"),
             "expectedValue": item.get("expectedValue")}
            for item in targets.get("parameters") or []],
        "envelopes": [
            {"nodeId": item.get("nodeId"), "parameterId": item.get("parameterId")}
            for item in targets.get("envelopes") or []],
        "newNodes": [item.get("nodeId") for item in targets.get("newNodes") or []],
        "removeNodes": [item.get("nodeId") for item in targets.get("removeNodes") or []],
        "newConnections": [item.get("connectionId")
                           for item in targets.get("newConnections") or []],
        "removeConnections": [item.get("connectionId")
                              for item in targets.get("removeConnections") or []],
        "output": targets.get("output"),
    }
