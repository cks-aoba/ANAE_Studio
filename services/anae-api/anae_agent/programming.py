"""SDK-programming skill for the Studio agent (M3-02c repair round).

The model never writes or executes Python. It receives the real module catalog
(with parameter types, units and ranges) and a compact view of the current
project, and answers with one JSON envelope of bounded graph operations. The host
parses that envelope, checks the operation whitelist and budget, validates every
operation against the real catalog with structured diagnostics, and builds the
draft through the public Python SDK (a temporary session created from the project
document). Only after the user confirms is the operation batch committed to the
authoritative project.

This module deliberately has no FastAPI/agent-service imports so the prompt,
parser, validation and operation checks are unit-testable on their own.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import soundplan

MAX_OPERATIONS = 128
MAX_SUMMARY_CHARS = 2_000
MAX_INSTRUCTION_CHARS = 4_000
MAX_CODE_BYTES = 128 * 1024

# M3-04 added the two remaining operations ``graph.apply`` already supports:
# ``envelope.set`` (parameter automation, i.e. time behaviour) and
# ``timeline.add`` (scheduled trigger events). Both were already public Core
# operations; the agent whitelist simply never included them before.
ALLOWED_OPERATIONS = ("node.add", "connection.add", "parameter.set",
                      "envelope.set", "timeline.add", "output.set")

#: M3-05 additive: iterative edits may remove structures the user explicitly asks
#: to remove. These two operations are accepted in **edit mode only**; the
#: creation pipeline keeps the original six-operation whitelist.
REMOVAL_OPERATIONS = ("node.remove", "connection.remove")
EDIT_OPERATIONS = ALLOWED_OPERATIONS + REMOVAL_OPERATIONS

#: Kept for the M3-02 contract text and for tests that assert the original four
#: operation shapes; the whitelist above is the authoritative list.
LEGACY_OPERATIONS = ("node.add", "connection.add", "parameter.set", "output.set")

MAX_ENVELOPE_POINTS = soundplan.MAX_ENVELOPE_POINTS

SKILL = """你是 ANAE Studio 的声音程序助手。你的任务是用 ANAE Python SDK 的公共图操作，
为用户的自然语言需求编写一份可编辑的声音程序草稿。

规则：
1. 只能使用下方模块目录里真实存在的模块、版本、端口和参数；禁止编造模块、函数或端口。
2. 只输出一个 JSON 对象，不要输出 Markdown 代码块或解释文字。JSON 结构：
   {"summary": "一句话说明这份草稿的声音设计", "operations": [ ... ]}
3. operations 只允许以下六类：
   - {"type":"node.add","node":{"id":"唯一节点 id","moduleId":"目录中的 id","moduleVersion":"目录中的 version","layerId":"main","parameters":{参数: 值}}}
   - {"type":"connection.add","connection":{"id":"唯一连线 id","from":{"nodeId":"...","portId":"输出端口"},"to":{"nodeId":"...","portId":"输入端口"}}}
   - {"type":"parameter.set","nodeId":"已有或本次新增的节点","parameterId":"参数 id","value":数值}
   - {"type":"envelope.set","nodeId":"...","parameterId":"automatable 为 true 的参数","points":[{"timeSeconds":0.0,"value":0.1}, ...]}
   - {"type":"timeline.add","event":{"id":"唯一事件 id","type":"trigger","timeSeconds":0.0,"target":{"nodeId":"...","portId":"事件输入端口"}}}
   - {"type":"output.set","output":{"nodeId":"...","portId":"audioOut"}}
4. 参数必须落在目录给出的 minimum/maximum 之间；数值单位按目录；参数类型都是 number。
   每条 parameter.set 只改一个参数。
4b. envelope.set 的时间点必须严格递增、不超过 32 个，且只能用于 automatable 为 true 的
    参数；用它表达随时间变化（音高上升、衰减、渐强）而不是另造模块。
5. 单次最多 128 条操作。保持工程分层与前缀风格；不要删除既有节点，除非用户明确要求。
6. 音频链最后必须通过 output.set 连接到真正产生声音的节点输出端口。
7. 如果需求无法用现有模块完成，输出 {"summary":"...", "operations":[]} 并说明缺少什么，不要发明模块。
8. 如果给出「上一版校验诊断」，逐条修正：错误值、允许范围、节点/参数 id 都要按诊断处理。
"""


class ProgrammingError(Exception):
    """A structured failure with public diagnostics."""

    def __init__(self, code: str, message: str, *, diagnostics: Optional[List[dict]] = None,
                 retryable: bool = False, detail: Optional[str] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.diagnostics = diagnostics or []
        self.retryable = retryable
        #: Short sanitized fact (lengths / finish reason / parse error position).
        self.detail = detail

    def to_dict(self) -> Dict[str, Any]:
        payload = {"code": self.code, "message": self.message,
                   "diagnostics": self.diagnostics, "retryable": self.retryable}
        if self.detail:
            payload["detail"] = self.detail
        return payload


def module_catalog(session: Any) -> List[dict]:
    """The real catalog the model may choose from, with types and units."""

    entries: List[dict] = []
    try:
        modules = session.modules()
    except Exception:  # pragma: no cover - the session contract owns this
        modules = []
    for module in modules:
        if not isinstance(module, Mapping):
            continue
        entries.append({
            "id": module.get("id"),
            "version": module.get("version"),
            "description": module.get("description", ""),
            "inputs": [{"id": port.get("id"), "kind": port.get("kind")}
                       for port in module.get("inputs", []) if isinstance(port, Mapping)],
            "outputs": [{"id": port.get("id"), "kind": port.get("kind")}
                        for port in module.get("outputs", []) if isinstance(port, Mapping)],
            "parameters": [
                {
                    "id": param.get("id"),
                    "type": "number",
                    "unit": param.get("unit", ""),
                    "minimum": param.get("minimum"),
                    "maximum": param.get("maximum"),
                    "default": param.get("default"),
                    "automatable": bool(param.get("automatable")),
                }
                for param in module.get("parameters", []) if isinstance(param, Mapping)
            ],
        })
    return entries


def graph_summary(graph: Mapping[str, Any], *, limit_nodes: int = 200) -> dict:
    """The compact graph view the model may reason about (no hidden data)."""

    nodes = []
    for node in (graph.get("nodes") or [])[:limit_nodes]:
        if not isinstance(node, Mapping):
            continue
        nodes.append({
            "id": node.get("id"),
            "moduleId": node.get("moduleId"),
            "moduleVersion": node.get("moduleVersion"),
            "layerId": node.get("layerId"),
            "parameters": dict(node.get("parameters") or {}),
            "envelopes": dict(node.get("envelopes") or {}),
        })
    connections = []
    for connection in graph.get("connections") or []:
        if not isinstance(connection, Mapping):
            continue
        from_port = connection.get("from") or {}
        to_port = connection.get("to") or {}
        connections.append({
            "id": connection.get("id"),
            "from": {"nodeId": from_port.get("nodeId"), "portId": from_port.get("portId")},
            "to": {"nodeId": to_port.get("nodeId"), "portId": to_port.get("portId")},
        })
    return {
        "graphId": graph.get("graphId"),
        "revision": graph.get("revision"),
        "layers": [{"id": layer.get("id"), "name": layer.get("name"),
                    "locked": bool(layer.get("locked"))}
                   for layer in graph.get("layers") or [] if isinstance(layer, Mapping)],
        "output": graph.get("output"),
        "nodes": nodes,
        "connections": connections,
    }


def build_context(session: Any) -> dict:
    """The exact project context handed to the model."""

    graph = session.read_graph()
    return {
        "catalog": module_catalog(session),
        "graph": graph_summary(graph),
        "revision": session.revision(),
    }


def _repair_text(diagnostics: Optional[Sequence[Mapping[str, Any]]],
                 previous_operations: Optional[Sequence[Mapping[str, Any]]]) -> str:
    if not diagnostics:
        return ""
    lines = ["上一版草稿没有通过宿主校验。逐条修正下列问题后重新输出完整 operations："]
    for index, diagnostic in enumerate(diagnostics, start=1):
        if not isinstance(diagnostic, Mapping):
            continue
        lines.append(f"{index}. {json.dumps(dict(diagnostic), ensure_ascii=False)}")
    if previous_operations:
        lines.append("上一版 operations：")
        lines.append(json.dumps(list(previous_operations), ensure_ascii=False))
    return "\n".join(lines)


def build_prompt(instruction: str, catalog: Sequence[Mapping[str, Any]],
                 graph: Mapping[str, Any], *,
                 diagnostics: Optional[Sequence[Mapping[str, Any]]] = None,
                 previous_operations: Optional[Sequence[Mapping[str, Any]]] = None) -> List[dict]:
    """The exact messages sent to the provider (one generation, no retry)."""

    if not isinstance(instruction, str) or instruction.strip() == "":
        raise ProgrammingError("INVALID_REQUEST", "声音草稿请求需要一段文字说明。")
    if len(instruction) > MAX_INSTRUCTION_CHARS:
        raise ProgrammingError("INVALID_REQUEST",
                               f"声音草稿请求超过 {MAX_INSTRUCTION_CHARS} 个字符。")
    module_text = json.dumps(list(catalog), ensure_ascii=False, separators=(",", ":"))
    graph_text = json.dumps(graph_summary(graph), ensure_ascii=False, separators=(",", ":"))
    repair = _repair_text(diagnostics, previous_operations)
    return [
        {"role": "system", "content": SKILL},
        {"role": "user", "content": (
            f"用户需求：{instruction.strip()}\n\n"
            f"当前工程（SoundGraph）：\n{graph_text}\n\n"
            f"可用模块目录（唯一允许的来源）：\n{module_text}\n\n"
            + (repair + "\n\n" if repair else "")
            + "请只输出上述 JSON 对象。"
        )},
    ]


def _strip_fence(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.split("\n", 1)[1] if "\n" in stripped else stripped
        if stripped.rstrip().endswith("```"):
            stripped = stripped.rstrip()[:-3]
    return stripped.strip()


def parse_envelope(text: str,
                   allowed: Optional[Sequence[str]] = None) -> Tuple[str, List[dict]]:
    """Parse and shape-check the model's JSON reply. Unknown operations reject all."""

    if not isinstance(text, str) or text.strip() == "":
        raise ProgrammingError("DRAFT_INVALID", "模型没有返回任何内容。")
    try:
        payload = json.loads(_strip_fence(text))
    except json.JSONDecodeError as error:
        raise ProgrammingError("DRAFT_INVALID",
                               f"模型输出不是合法 JSON：{error.msg}。") from None
    if not isinstance(payload, Mapping):
        raise ProgrammingError("DRAFT_INVALID", "模型输出必须是 JSON 对象。")
    summary = payload.get("summary", "")
    if not isinstance(summary, str):
        raise ProgrammingError("DRAFT_INVALID", "summary 必须是字符串。")
    if len(summary) > MAX_SUMMARY_CHARS:
        raise ProgrammingError("DRAFT_INVALID", "summary 过长。")
    raw_operations = payload.get("operations")
    if not isinstance(raw_operations, list):
        raise ProgrammingError("DRAFT_INVALID", "operations 必须是数组。")
    if len(raw_operations) == 0:
        raise ProgrammingError("DRAFT_EMPTY", summary or "模型没有给出可应用的图操作。")
    if len(raw_operations) > MAX_OPERATIONS:
        raise ProgrammingError(
            "DRAFT_OVER_BUDGET",
            f"模型给出 {len(raw_operations)} 条操作，超过单轮上限 {MAX_OPERATIONS} 条。")
    whitelist = tuple(allowed) if allowed is not None else ALLOWED_OPERATIONS
    operations: List[dict] = []
    for index, item in enumerate(raw_operations):
        if not isinstance(item, Mapping):
            raise ProgrammingError("DRAFT_INVALID", f"第 {index + 1} 条操作不是对象。")
        kind = item.get("type")
        if kind not in whitelist:
            raise ProgrammingError(
                "DRAFT_INVALID",
                f"第 {index + 1} 条操作类型 {kind!r} 不在允许列表中。",
                diagnostics=[{"severity": "error", "operationIndex": index + 1,
                              "operationType": str(kind),
                              "message": f"未知操作 {kind!r}",
                              "suggestion": "只使用以下操作：" + " / ".join(whitelist) + "。"}])
        operations.append(dict(item))
    return summary, operations


def fill_module_defaults(catalog: Sequence[Mapping[str, Any]],
                         operations: Sequence[Mapping[str, Any]]
                         ) -> Tuple[List[dict], List[dict]]:
    """Give every ``node.add`` the module's declared defaults.

    The native engine requires a value for every parameter a module declares, so
    a node that omits one builds a document that cannot render. Rather than
    reject an otherwise-correct batch, the host applies the catalog default (the
    same value the Studio palette would create) and reports exactly which
    parameter it filled, so nothing is silently invented.

    Returns ``(operations, filled)`` where ``filled`` lists
    ``{"nodeId", "parameters": [...]}`` entries for the real fills only.
    """

    modules: Dict[str, Mapping[str, Any]] = {}
    for entry in catalog:
        if isinstance(entry, Mapping):
            modules[f"{entry.get('id')}@{entry.get('version')}"] = entry
    result: List[dict] = []
    filled: List[dict] = []
    for operation in operations:
        if not isinstance(operation, Mapping) or operation.get("type") != "node.add":
            result.append(dict(operation) if isinstance(operation, Mapping) else operation)
            continue
        entry = dict(operation)
        node = dict(entry.get("node") or {})
        parameters = dict(node.get("parameters") or {})
        module = modules.get(f"{node.get('moduleId')}@{node.get('moduleVersion')}")
        added: List[str] = []
        for parameter in (module or {}).get("parameters") or []:
            if not isinstance(parameter, Mapping):
                continue
            parameter_id = str(parameter.get("id"))
            if parameter_id in parameters:
                continue
            default = parameter.get("default")
            if isinstance(default, (int, float)) and not isinstance(default, bool):
                parameters[parameter_id] = float(default)
                added.append(parameter_id)
        if added:
            node["parameters"] = parameters
            entry["node"] = node
            filled.append({"nodeId": node.get("id"), "parameters": added})
        result.append(entry)
    return result, filled


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return float(value)


def _connection_touches(connection: Mapping[str, Any], node_id: str) -> bool:
    for side in ("from", "to"):
        port = connection.get(side)
        if isinstance(port, Mapping) and port.get("nodeId") == node_id:
            return True
    return False


def _diagnostic(*, operation_index: int, operation_type: str, code: str,
                message: str, suggestion: str, node_id: Optional[str] = None,
                parameter_id: Optional[str] = None, value: Any = None,
                minimum: Any = None, maximum: Any = None, unit: str = "",
                expected_type: Optional[str] = None,
                repairable: bool = True) -> dict:
    return {
        "severity": "error",
        "code": code,
        "operationIndex": operation_index,
        "operationType": operation_type,
        "nodeId": node_id,
        "moduleId": None,
        "parameterId": parameter_id,
        "value": value,
        "expectedType": expected_type,
        "allowedRange": None if minimum is None and maximum is None
        else {"minimum": minimum, "maximum": maximum},
        "unit": unit,
        "message": message,
        "suggestion": suggestion,
        "repairable": repairable,
    }


def validate_operations(session: Any, catalog: Sequence[Mapping[str, Any]],
                        graph: Mapping[str, Any],
                        operations: Sequence[Mapping[str, Any]], *,
                        allowed: Optional[Sequence[str]] = None,
                        enforce_locks: bool = False) -> List[dict]:
    """Validate every operation against the real catalog before the SDK run.

    Returns structured diagnostics with the node, the wrong value, the allowed
    range/unit and a concrete suggestion. An empty list means the batch may be
    handed to the SDK (which validates the full graph again).

    ``allowed`` defaults to the M3-02 creation whitelist; the M3-05 edit pipeline
    passes :data:`EDIT_OPERATIONS` (adds ``node.remove`` / ``connection.remove``)
    and ``enforce_locks=True`` so locked content is refused before execution.
    """

    whitelist = tuple(allowed) if allowed is not None else ALLOWED_OPERATIONS
    modules: Dict[str, Mapping[str, Any]] = {}
    for entry in catalog:
        if isinstance(entry, Mapping):
            modules[f"{entry.get('id')}@{entry.get('version')}"] = entry
    layers = {str(layer.get("id")) for layer in graph.get("layers") or []
              if isinstance(layer, Mapping)}
    nodes: Dict[str, Mapping[str, Any]] = {}
    for node in graph.get("nodes") or []:
        if isinstance(node, Mapping):
            nodes[str(node.get("id"))] = {
                "moduleId": node.get("moduleId"),
                "moduleVersion": node.get("moduleVersion"),
                "parameters": dict(node.get("parameters") or {}),
                "layerId": node.get("layerId"),
                "locked": bool(node.get("locked")),
            }
    connection_ids = {str(item.get("id")) for item in graph.get("connections") or []
                      if isinstance(item, Mapping)}
    connection_map: Dict[str, Mapping[str, Any]] = {
        str(item.get("id")): item for item in graph.get("connections") or []
        if isinstance(item, Mapping)}
    diagnostics: List[dict] = []
    seen_nodes = set(nodes)
    seen_connections = set(connection_ids)
    layer_locks = {str(layer.get("id")): bool(layer.get("locked"))
                   for layer in graph.get("layers") or [] if isinstance(layer, Mapping)}

    def locked_node(node_id: str) -> bool:
        node = nodes.get(node_id)
        if node is None:
            return False
        return bool(node.get("locked")) or bool(
            layer_locks.get(str(node.get("layerId") or "main")))

    # node.remove / connection.remove declared in this batch (edit mode only):
    # a node may only be removed together with its incident connections and no
    # timeline/output references left dangling.
    scheduled_node_removals = {
        str(operation.get("nodeId")) for operation in operations
        if isinstance(operation, Mapping) and operation.get("type") == "node.remove"
        and isinstance(operation.get("nodeId"), str)}
    scheduled_connection_removals = {
        str(operation.get("connectionId")) for operation in operations
        if isinstance(operation, Mapping) and operation.get("type") == "connection.remove"
        and isinstance(operation.get("connectionId"), str)}
    graph_output = graph.get("output")
    output_node_id = str(graph_output.get("nodeId")) if isinstance(graph_output, Mapping) else None
    batch_sets_output = any(
        isinstance(operation, Mapping) and operation.get("type") == "output.set"
        for operation in operations)
    timeline_targets: Dict[str, List[str]] = {}
    for event in graph.get("timeline") or []:
        if not isinstance(event, Mapping):
            continue
        target = event.get("target")
        target_node = (target.get("nodeId") if isinstance(target, Mapping)
                       else event.get("nodeId"))
        if isinstance(target_node, str):
            timeline_targets.setdefault(target_node, []).append(str(event.get("id")))

    def module_for(node_id: str) -> Optional[Mapping[str, Any]]:
        node = nodes.get(node_id)
        if node is None:
            return None
        return modules.get(f"{node.get('moduleId')}@{node.get('moduleVersion')}")

    def parameter_spec(module: Mapping[str, Any], parameter_id: str) -> Optional[Mapping[str, Any]]:
        for param in module.get("parameters", []):
            if isinstance(param, Mapping) and param.get("id") == parameter_id:
                return param
        return None

    for index, operation in enumerate(operations):
        kind = operation.get("type") if isinstance(operation, Mapping) else None
        if kind not in whitelist:
            diagnostics.append(_diagnostic(
                operation_index=index + 1, operation_type=str(kind), code="UNKNOWN_OPERATION",
                message=f"不支持的操作类型 {kind!r}。",
                suggestion="使用白名单中的操作：" + " / ".join(whitelist) + "。",
                repairable=False))
            continue
        if enforce_locks:
            touched: List[str] = []
            if kind in ("parameter.set", "envelope.set", "node.remove"):
                if isinstance(operation.get("nodeId"), str):
                    touched.append(operation["nodeId"])
            elif kind == "connection.add":
                connection = operation.get("connection") or {}
                for side in ("from", "to"):
                    port = connection.get(side) if isinstance(connection, Mapping) else None
                    if isinstance(port, Mapping) and isinstance(port.get("nodeId"), str):
                        touched.append(port["nodeId"])
            elif kind == "connection.remove":
                target_connection = connection_map.get(str(operation.get("connectionId")))
                if target_connection is not None:
                    for side in ("from", "to"):
                        port = target_connection.get(side) or {}
                        if isinstance(port.get("nodeId"), str):
                            touched.append(port["nodeId"])
            elif kind == "output.set":
                output = operation.get("output")
                if isinstance(output, Mapping) and isinstance(output.get("nodeId"), str):
                    touched.append(output["nodeId"])
            elif kind == "timeline.add":
                event = operation.get("event") or {}
                target = event.get("target") if isinstance(event, Mapping) else None
                target_node = (target.get("nodeId") if isinstance(target, Mapping)
                               else event.get("nodeId") if isinstance(event, Mapping) else None)
                if isinstance(target_node, str):
                    touched.append(target_node)
            for node_id in touched:
                if locked_node(node_id):
                    diagnostics.append(_diagnostic(
                        operation_index=index + 1, operation_type=kind,
                        code="LOCKED_SCOPE", node_id=node_id,
                        message=f"节点 {node_id} 或它所在的层已锁定，不能通过 {kind} 修改。",
                        suggestion="锁定内容保持不变；选择未锁定的目标，或先由用户解锁。",
                        repairable=False))
                    break
        if kind == "node.add":
            node = operation.get("node")
            if not isinstance(node, Mapping):
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="INVALID_NODE",
                    message="node.add 需要 node 对象。", suggestion="补齐 node 字段。"))
                continue
            node_id = node.get("id")
            if not isinstance(node_id, str) or not node_id:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="INVALID_NODE_ID",
                    message="节点缺少 id。", suggestion="给新节点一个唯一 id。"))
                continue
            if node_id in seen_nodes:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="DUPLICATE_NODE_ID",
                    node_id=node_id, message=f"节点 id {node_id} 已存在。",
                    suggestion="换一个唯一 id，或用 parameter.set 修改已有节点。"))
                continue
            module_id = node.get("moduleId")
            module_version = node.get("moduleVersion")
            module = modules.get(f"{module_id}@{module_version}")
            if module is None:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="UNKNOWN_MODULE",
                    node_id=node_id, value=f"{module_id}@{module_version}",
                    message=f"模块 {module_id}@{module_version} 不在真实模块目录中。",
                    suggestion="从模块目录选择 id 与 version，例如 anae.noise-burst@0.1.0。"))
                continue
            layer_id = node.get("layerId", "main")
            if str(layer_id) not in layers:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="UNKNOWN_LAYER",
                    node_id=node_id, value=layer_id, message=f"层 {layer_id} 不存在。",
                    suggestion=f"使用现有层：{', '.join(sorted(layers)) or 'main'}。"))
            parameters = node.get("parameters") or {}
            if not isinstance(parameters, Mapping):
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="INVALID_PARAMETERS",
                    node_id=node_id, message="parameters 必须是对象。",
                    suggestion="参数写成 {\"frequency\": 440}。"))
                parameters = {}
            for parameter_id, raw_value in parameters.items():
                spec = parameter_spec(module, str(parameter_id))
                if spec is None:
                    valid = [str(item.get("id")) for item in module.get("parameters", [])
                             if isinstance(item, Mapping)]
                    diagnostics.append(_diagnostic(
                        operation_index=index + 1, operation_type=kind,
                        code="UNKNOWN_PARAMETER", node_id=node_id,
                        parameter_id=str(parameter_id), value=raw_value,
                        message=f"模块 {module_id} 没有参数 {parameter_id}。",
                        suggestion=f"可用参数：{', '.join(valid) or '（无）'}。"))
                    continue
                number = _number(raw_value)
                minimum = spec.get("minimum")
                maximum = spec.get("maximum")
                if number is None:
                    diagnostics.append(_diagnostic(
                        operation_index=index + 1, operation_type=kind,
                        code="INVALID_VALUE", node_id=node_id,
                        parameter_id=str(parameter_id), value=raw_value,
                        minimum=minimum, maximum=maximum, unit=str(spec.get("unit", "")),
                        message=f"{parameter_id} 的值必须是数字。",
                        suggestion=f"填写 {minimum}–{maximum} 之间的数值。"))
                elif (isinstance(minimum, (int, float)) and number < float(minimum)) or (
                        isinstance(maximum, (int, float)) and number > float(maximum)):
                    diagnostics.append(_diagnostic(
                        operation_index=index + 1, operation_type=kind,
                        code="OUT_OF_RANGE", node_id=node_id,
                        parameter_id=str(parameter_id), value=raw_value,
                        minimum=minimum, maximum=maximum, unit=str(spec.get("unit", "")),
                        message=f"{parameter_id}={raw_value} 超出允许范围 "
                                f"[{minimum}, {maximum}] {spec.get('unit', '')}。",
                        suggestion=f"改为 {minimum}–{maximum} 之间；默认值 {spec.get('default')}。"))
            nodes[node_id] = {"moduleId": module_id, "moduleVersion": module_version,
                              "parameters": dict(parameters),
                              "layerId": layer_id, "locked": False}
            seen_nodes.add(node_id)
        elif kind == "parameter.set":
            node_id = operation.get("nodeId")
            parameter_id = operation.get("parameterId")
            if not isinstance(node_id, str) or node_id not in nodes:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="UNKNOWN_NODE",
                    node_id=str(node_id), message=f"节点 {node_id} 不存在。",
                    suggestion="先用 node.add 创建该节点，或引用当前工程已有节点。"))
                continue
            module = module_for(node_id)
            if module is None:
                continue
            spec = parameter_spec(module, str(parameter_id))
            if spec is None:
                valid = [str(item.get("id")) for item in module.get("parameters", [])
                         if isinstance(item, Mapping)]
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind,
                    code="UNKNOWN_PARAMETER", node_id=node_id,
                    parameter_id=str(parameter_id), value=operation.get("value"),
                    message=f"节点 {node_id} 的模块没有参数 {parameter_id}。",
                    suggestion=f"可用参数：{', '.join(valid) or '（无）'}。"))
                continue
            raw_value = operation.get("value")
            number = _number(raw_value)
            minimum = spec.get("minimum")
            maximum = spec.get("maximum")
            if number is None:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind,
                    code="INVALID_VALUE", node_id=node_id,
                    parameter_id=str(parameter_id), value=raw_value,
                    minimum=minimum, maximum=maximum, unit=str(spec.get("unit", "")),
                    message=f"{parameter_id} 的值必须是数字。",
                    suggestion=f"填写 {minimum}–{maximum} 之间的数值。"))
            elif (isinstance(minimum, (int, float)) and number < float(minimum)) or (
                    isinstance(maximum, (int, float)) and number > float(maximum)):
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind,
                    code="OUT_OF_RANGE", node_id=node_id,
                    parameter_id=str(parameter_id), value=raw_value,
                    minimum=minimum, maximum=maximum, unit=str(spec.get("unit", "")),
                    message=f"{parameter_id}={raw_value} 超出允许范围 "
                            f"[{minimum}, {maximum}] {spec.get('unit', '')}。",
                    suggestion=f"改为 {minimum}–{maximum} 之间；默认值 {spec.get('default')}。"))
        elif kind == "envelope.set":
            node_id = operation.get("nodeId")
            parameter_id = operation.get("parameterId")
            if not isinstance(node_id, str) or node_id not in nodes:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind,
                    code="UNKNOWN_NODE", node_id=str(node_id),
                    message=f"节点 {node_id} 不存在。",
                    suggestion="先用 node.add 创建该节点，或引用当前工程已有节点。"))
                continue
            module = module_for(node_id)
            if module is None:
                continue
            spec = parameter_spec(module, str(parameter_id))
            if spec is None:
                valid = [str(item.get("id")) for item in module.get("parameters", [])
                         if isinstance(item, Mapping)]
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind,
                    code="UNKNOWN_PARAMETER", node_id=node_id,
                    parameter_id=str(parameter_id), value=None,
                    message=f"节点 {node_id} 的模块没有参数 {parameter_id}。",
                    suggestion=f"可用参数：{', '.join(valid) or '（无）'}。"))
                continue
            if spec.get("automatable") is not True:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind,
                    code="NOT_AUTOMATABLE", node_id=node_id,
                    parameter_id=str(parameter_id), value=None,
                    message=f"参数 {parameter_id} 不支持包络自动化。",
                    suggestion="选择 automatable 为 true 的参数，或改用 parameter.set。",
                    repairable=False))
                continue
            points = operation.get("points")
            if not isinstance(points, list) or not points:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, node_id=node_id,
                    parameter_id=str(parameter_id), value=None, code="INVALID_ENVELOPE",
                    message="envelope.set 需要非空的 points 数组。",
                    suggestion='例如 [{"timeSeconds":0,"value":0.2},{"timeSeconds":0.5,"value":0}]。'))
                continue
            if len(points) > MAX_ENVELOPE_POINTS:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, node_id=node_id,
                    parameter_id=str(parameter_id), value=len(points),
                    code="ENVELOPE_OVER_BUDGET",
                    message=f"包络有 {len(points)} 个时间点，超过上限 "
                            f"{MAX_ENVELOPE_POINTS}。",
                    suggestion="减少时间点，或用更少的节点表达变化。"))
                continue
            minimum = spec.get("minimum")
            maximum = spec.get("maximum")
            previous_time = -1.0
            for point_index, point in enumerate(points):
                if not isinstance(point, Mapping):
                    diagnostics.append(_diagnostic(
                        operation_index=index + 1, operation_type=kind, node_id=node_id,
                        parameter_id=str(parameter_id), value=point,
                        code="INVALID_ENVELOPE",
                        message=f"第 {point_index + 1} 个包络点不是对象。",
                        suggestion='每个点写成 {"timeSeconds": 数值, "value": 数值}。'))
                    continue
                time_value = _number(point.get("timeSeconds"))
                level = _number(point.get("value"))
                if time_value is None or level is None:
                    diagnostics.append(_diagnostic(
                        operation_index=index + 1, operation_type=kind, node_id=node_id,
                        parameter_id=str(parameter_id), value=point,
                        code="INVALID_ENVELOPE",
                        message=f"第 {point_index + 1} 个包络点缺少有限的 timeSeconds/value。",
                        suggestion="两个字段都必须是有限数值。"))
                    continue
                if time_value <= previous_time:
                    diagnostics.append(_diagnostic(
                        operation_index=index + 1, operation_type=kind, node_id=node_id,
                        parameter_id=str(parameter_id), value=time_value,
                        code="INVALID_ENVELOPE_TIME",
                        message="包络时间点必须严格递增。",
                        suggestion="按时间从小到大排列，不要出现相同或更早的时间点。"))
                previous_time = max(previous_time, time_value)
                if (isinstance(minimum, (int, float)) and level < float(minimum)) or (
                        isinstance(maximum, (int, float)) and level > float(maximum)):
                    diagnostics.append(_diagnostic(
                        operation_index=index + 1, operation_type=kind,
                        code="OUT_OF_RANGE", node_id=node_id,
                        parameter_id=str(parameter_id), value=level,
                        minimum=minimum, maximum=maximum,
                        unit=str(spec.get("unit", "")),
                        message=f"包络值 {level} 超出 {parameter_id} 的允许范围 "
                                f"[{minimum}, {maximum}]。",
                        suggestion=f"把每个包络点限制在 {minimum}–{maximum}。"))
        elif kind == "timeline.add":
            event = operation.get("event")
            if not isinstance(event, Mapping):
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="INVALID_EVENT",
                    message="timeline.add 需要 event 对象。",
                    suggestion='例如 {"id":"step","type":"trigger","timeSeconds":0,"target":{...}}。'))
                continue
            event_type = event.get("type")
            time_value = _number(event.get("timeSeconds"))
            if time_value is None or time_value < 0:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="INVALID_EVENT",
                    value=event.get("timeSeconds"),
                    message="时间线事件需要非负的 timeSeconds。",
                    suggestion="给出从工程原点起算的秒数。"))
            if event_type == "trigger":
                target = event.get("target")
                target_node = str(target.get("nodeId")) if isinstance(target, Mapping) else ""
                target_port = str(target.get("portId")) if isinstance(target, Mapping) else ""
                module = module_for(target_node)
                if module is None:
                    diagnostics.append(_diagnostic(
                        operation_index=index + 1, operation_type=kind,
                        code="UNKNOWN_NODE", node_id=target_node,
                        message=f"触发事件的目标节点 {target_node} 不存在。",
                        suggestion="把事件指向本次或工程已有的节点。"))
                else:
                    inputs = {str(port.get("id")) for port in module.get("inputs", [])
                              if isinstance(port, Mapping)}
                    if target_port not in inputs:
                        diagnostics.append(_diagnostic(
                            operation_index=index + 1, operation_type=kind,
                            code="UNKNOWN_PORT", node_id=target_node,
                            value=target_port,
                            message=f"节点 {target_node} 没有输入端口 {target_port}。",
                            suggestion=f"可用输入端口：{', '.join(sorted(inputs)) or '（无）'}。"))
            elif event_type == "parameter.set":
                target_node = event.get("nodeId")
                spec = None
                module = module_for(str(target_node)) if isinstance(target_node, str) else None
                if module is None:
                    diagnostics.append(_diagnostic(
                        operation_index=index + 1, operation_type=kind,
                        code="UNKNOWN_NODE", node_id=str(target_node),
                        message=f"定时赋值事件的目标节点 {target_node} 不存在。",
                        suggestion="把事件指向本次或工程已有的节点。"))
                else:
                    spec = parameter_spec(module, str(event.get("parameterId")))
                    if spec is None:
                        diagnostics.append(_diagnostic(
                            operation_index=index + 1, operation_type=kind,
                            code="UNKNOWN_PARAMETER", node_id=str(target_node),
                            parameter_id=str(event.get("parameterId")),
                            value=event.get("value"),
                            message=f"节点 {target_node} 的模块没有参数 "
                                    f"{event.get('parameterId')}。",
                            suggestion="按目录里的参数 id 填写。"))
                if spec is not None:
                    level = _number(event.get("value"))
                    minimum = spec.get("minimum")
                    maximum = spec.get("maximum")
                    if level is None:
                        diagnostics.append(_diagnostic(
                            operation_index=index + 1, operation_type=kind,
                            code="INVALID_VALUE", node_id=str(target_node),
                            parameter_id=str(event.get("parameterId")),
                            value=event.get("value"),
                            message="定时赋值事件需要数值 value。",
                            suggestion="给出有限数值。"))
                    elif (isinstance(minimum, (int, float)) and level < float(minimum)) or (
                            isinstance(maximum, (int, float)) and level > float(maximum)):
                        diagnostics.append(_diagnostic(
                            operation_index=index + 1, operation_type=kind,
                            code="OUT_OF_RANGE", node_id=str(target_node),
                            parameter_id=str(event.get("parameterId")), value=level,
                            minimum=minimum, maximum=maximum,
                            message=f"定时赋值 {level} 超出允许范围 "
                                    f"[{minimum}, {maximum}]。",
                            suggestion=f"改为 {minimum}–{maximum} 之间。"))
            else:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind,
                    code="UNSUPPORTED_CAPABILITY", value=event_type,
                    message=f"时间线事件类型 {event_type!r} 不受支持。",
                    suggestion="只使用 trigger 或 parameter.set。",
                    repairable=False))
        elif kind == "connection.add":
            connection = operation.get("connection")
            if not isinstance(connection, Mapping):
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="INVALID_CONNECTION",
                    message="connection.add 需要 connection 对象。",
                    suggestion="补齐 connection 字段。"))
                continue
            connection_id = connection.get("id")
            if isinstance(connection_id, str) and connection_id in seen_connections:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="DUPLICATE_CONNECTION_ID",
                    value=connection_id, message=f"连线 id {connection_id} 已存在。",
                    suggestion="换一个唯一连线 id。"))
            from_port = connection.get("from") or {}
            to_port = connection.get("to") or {}
            from_node = str(from_port.get("nodeId")) if isinstance(from_port, Mapping) else ""
            to_node = str(to_port.get("nodeId")) if isinstance(to_port, Mapping) else ""
            from_module = module_for(from_node)
            to_module = module_for(to_node)
            if from_module is None:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="UNKNOWN_NODE",
                    node_id=from_node, message=f"连线起点节点 {from_node} 不存在。",
                    suggestion="先创建起点节点。"))
            else:
                outputs = {str(port.get("id")) for port in from_module.get("outputs", [])
                           if isinstance(port, Mapping)}
                if str(from_port.get("portId")) not in outputs:
                    diagnostics.append(_diagnostic(
                        operation_index=index + 1, operation_type=kind, code="UNKNOWN_PORT",
                        node_id=from_node, value=from_port.get("portId"),
                        message=f"节点 {from_node} 没有输出端口 {from_port.get('portId')}。",
                        suggestion=f"可用输出端口：{', '.join(sorted(outputs)) or '（无）'}。"))
            if to_module is None:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="UNKNOWN_NODE",
                    node_id=to_node, message=f"连线终点节点 {to_node} 不存在。",
                    suggestion="先创建终点节点。"))
            else:
                inputs = {str(port.get("id")) for port in to_module.get("inputs", [])
                          if isinstance(port, Mapping)}
                if str(to_port.get("portId")) not in inputs:
                    diagnostics.append(_diagnostic(
                        operation_index=index + 1, operation_type=kind, code="UNKNOWN_PORT",
                        node_id=to_node, value=to_port.get("portId"),
                        message=f"节点 {to_node} 没有输入端口 {to_port.get('portId')}。",
                        suggestion=f"可用输入端口：{', '.join(sorted(inputs)) or '（无）'}。"))
            if isinstance(connection_id, str):
                seen_connections.add(connection_id)
        elif kind == "output.set":
            output = operation.get("output")
            if output is None:
                continue
            if not isinstance(output, Mapping):
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="INVALID_OUTPUT",
                    message="output 必须是 {nodeId, portId} 或 null。",
                    suggestion="例如 {\"nodeId\":\"gain-1\",\"portId\":\"audioOut\"}。"))
                continue
            node_id = str(output.get("nodeId"))
            module = module_for(node_id)
            if module is None:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="UNKNOWN_NODE",
                    node_id=node_id, message=f"输出节点 {node_id} 不存在。",
                    suggestion="把 output.set 指到本次或工程已有的节点。"))
                continue
            outputs = {str(port.get("id")) for port in module.get("outputs", [])
                       if isinstance(port, Mapping)}
            if str(output.get("portId")) not in outputs:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="UNKNOWN_PORT",
                    node_id=node_id, value=output.get("portId"),
                    message=f"节点 {node_id} 没有输出端口 {output.get('portId')}。",
                    suggestion=f"可用输出端口：{', '.join(sorted(outputs)) or '（无）'}。"))
        elif kind == "node.remove":
            node_id = operation.get("nodeId")
            if not isinstance(node_id, str) or node_id not in nodes:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="UNKNOWN_NODE",
                    node_id=str(node_id),
                    message=f"要删除的节点 {node_id} 不在当前工程中。",
                    suggestion="只删除当前工程中真实存在、且在编辑计划中声明的节点。"))
                continue
            incident = [connection_id for connection_id, connection in connection_map.items()
                        if connection_id not in scheduled_connection_removals
                        and _connection_touches(connection, node_id)]
            if incident:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="NODE_IN_USE",
                    node_id=node_id,
                    message=f"节点 {node_id} 仍被连线 {', '.join(sorted(incident))} 引用，不能直接删除。",
                    suggestion="先用 connection.remove 删除这些连线，再 node.remove。"))
            if timeline_targets.get(node_id):
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="NODE_IN_USE",
                    node_id=node_id,
                    message=f"节点 {node_id} 仍被时间线事件 {', '.join(timeline_targets[node_id])} 引用。",
                    suggestion="局部编辑不支持删除时间线事件；保留该节点，或改用参数修改。"))
            if node_id == output_node_id and not batch_sets_output:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind, code="NODE_IN_USE",
                    node_id=node_id,
                    message=f"节点 {node_id} 是当前输出节点，删除前必须用 output.set 指向新的输出。",
                    suggestion="在同一批操作中先用 output.set 改指输出，再删除旧输出节点。"))
            nodes.pop(node_id, None)
            for connection_id in list(connection_map):
                if connection_id in scheduled_connection_removals or _connection_touches(
                        connection_map[connection_id], node_id):
                    connection_map.pop(connection_id, None)
                    seen_connections.discard(connection_id)
        elif kind == "connection.remove":
            connection_id = operation.get("connectionId")
            if not isinstance(connection_id, str) or connection_id not in connection_map:
                diagnostics.append(_diagnostic(
                    operation_index=index + 1, operation_type=kind,
                    code="UNKNOWN_CONNECTION", value=str(connection_id),
                    message=f"要删除的连线 {connection_id} 不在当前工程中。",
                    suggestion="只删除当前工程中真实存在、且在编辑计划中声明的连线。"))
                continue
            connection_map.pop(connection_id, None)
            seen_connections.discard(connection_id)
    # Fill the module id of every diagnostic that references a node so the
    # model (and the Studio UI) can read module, parameter, range and unit from
    # one object. Operation values are the source for newly added nodes.
    operation_modules: Dict[str, str] = {}
    for operation in operations:
        node = operation.get("node") if isinstance(operation, Mapping) else None
        if isinstance(node, Mapping) and isinstance(node.get("id"), str):
            operation_modules[str(node.get("id"))] = str(node.get("moduleId") or "")
    for item in diagnostics:
        node_id = item.get("nodeId")
        if item.get("moduleId") is None and isinstance(node_id, str):
            item["moduleId"] = operation_modules.get(node_id) or (
                str(nodes[node_id].get("moduleId")) if node_id in nodes else None)
    return diagnostics


def _sdk_diagnostics(error: Mapping[str, Any]) -> List[dict]:
    raw = error.get("diagnostics")
    if isinstance(raw, list) and raw:
        result = []
        for item in raw:
            if isinstance(item, Mapping):
                result.append({"severity": "error", "code": str(item.get("code", "DRAFT_INVALID")),
                               "message": str(item.get("message", "SDK 校验失败。")),
                               "path": item.get("path"),
                               "suggestion": "按 SDK 诊断修正节点、端口或参数后重试。"})
        return result
    return [{"severity": "error", "code": str(error.get("code", "DRAFT_INVALID")),
             "message": str(error.get("message") or "草稿操作没有通过 SDK 校验。"),
             "suggestion": "对照模块目录检查节点、端口和参数。"}]


_OPERATION_PATH_INDEX = re.compile(r"operations\[(\d+)\]")


def diagnostics_for_sdk_error(error: Mapping[str, Any],
                              operations: Sequence[Mapping[str, Any]] = ()
                              ) -> List[dict]:
    """Map an SDK/Core failure to public, actionable execution diagnostics.

    The SDK error keeps a JSON ``path`` (for example
    ``operations[5].node.parameters.frequency``); the operation index lets the
    model repair a specific operation and the Studio point at it. Lock and
    revision failures are explicitly not auto-repairable.
    """

    code = str(error.get("code") or "DRAFT_INVALID")
    raw = error.get("diagnostics")
    result: List[dict] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, Mapping):
                continue
            path = item.get("path")
            index = 0
            if isinstance(path, str):
                match = _OPERATION_PATH_INDEX.search(path)
                if match is not None:
                    index = int(match.group(1)) + 1
            operation_type = ""
            if 0 < index <= len(operations):
                candidate = operations[index - 1]
                if isinstance(candidate, Mapping):
                    operation_type = str(candidate.get("type") or "")
            item_code = str(item.get("code") or code)
            diag = _diagnostic(
                operation_index=index, operation_type=operation_type,
                code=item_code,
                message=str(item.get("message") or error.get("message")
                            or "SDK 校验失败。"),
                suggestion="按诊断修正节点、端口或参数后重试。",
                repairable=item_code not in ("LOCKED_SCOPE", "REVISION_CONFLICT"),
            )
            if isinstance(path, str):
                diag["path"] = path
            result.append(diag)
    if not result:
        result.append(_diagnostic(
            operation_index=0, operation_type="", code=code,
            message=str(error.get("message") or "草稿操作没有通过 SDK 校验。"),
            suggestion="对照模块目录检查节点、端口和参数。",
            repairable=code not in ("LOCKED_SCOPE", "REVISION_CONFLICT")))
    return result


def apply_operations(sdk: Any, document: Mapping[str, Any],
                     operations: Sequence[Mapping[str, Any]],
                     code_builder: Optional[Any] = None) -> Dict[str, Any]:
    """Build an isolated draft session through the public SDK."""

    created = sdk.create_session(document)
    if not created.get("ok"):
        error = created.get("error") or {}
        raise ProgrammingError("DRAFT_SESSION_FAILED",
                               str(error.get("message") or "无法从当前工程创建草稿会话。"))
    session = created["value"]
    try:
        applied = session.apply_operations(list(operations))
        if not applied.get("ok"):
            error = applied.get("error") or {}
            raise ProgrammingError("DRAFT_INVALID",
                                   str(error.get("message") or "草稿操作没有通过 SDK 校验。"),
                                   diagnostics=_sdk_diagnostics(error))
        value = applied.get("value") or {}
        graph = value.get("graph") if isinstance(value, Mapping) and "graph" in value \
            else value
        if not isinstance(graph, Mapping) or "nodes" not in graph:
            graph = session.read_graph()
        revision = session.revision()
        code = None
        if code_builder is not None:
            try:
                code = check_code_size(str(code_builder(session)))
            except ProgrammingError:
                raise
            except Exception as error:  # noqa: BLE001 - host projection failure
                raise ProgrammingError(
                    "DRAFT_CODE_FAILED",
                    f"无法把草稿转换为 Python 脚本：{type(error).__name__}: {error}",
                ) from None
        return {"graph": graph, "revision": revision, "code": code}
    finally:
        try:
            sdk.close_session(session.session_id)
        except Exception:  # pragma: no cover - close must never mask the result
            pass


def graph_diff(base: Mapping[str, Any], draft: Mapping[str, Any]) -> dict:
    """A readable difference between the current graph and the draft."""

    def node_map(graph: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
        return {str(node.get("id")): node for node in graph.get("nodes") or []
                if isinstance(node, Mapping)}

    def connection_map(graph: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
        return {str(item.get("id")): item for item in graph.get("connections") or []
                if isinstance(item, Mapping)}

    base_nodes, draft_nodes = node_map(base), node_map(draft)
    base_connections, draft_connections = connection_map(base), connection_map(draft)
    added_nodes = [draft_nodes[key] for key in draft_nodes.keys() - base_nodes.keys()]
    removed_nodes = [base_nodes[key] for key in base_nodes.keys() - draft_nodes.keys()]
    added_connections = [draft_connections[key]
                         for key in draft_connections.keys() - base_connections.keys()]
    removed_connections = [base_connections[key]
                           for key in base_connections.keys() - draft_connections.keys()]
    changed_parameters: List[dict] = []
    for node_id, draft_node in draft_nodes.items():
        base_node = base_nodes.get(node_id)
        if base_node is None:
            continue
        before = dict(base_node.get("parameters") or {})
        after = dict(draft_node.get("parameters") or {})
        for parameter in sorted(set(before) | set(after)):
            if before.get(parameter) != after.get(parameter):
                changed_parameters.append({
                    "nodeId": node_id, "parameterId": parameter,
                    "before": before.get(parameter), "after": after.get(parameter),
                })
    output_before = base.get("output")
    output_after = draft.get("output")
    # M3-04: envelopes and timeline events carry the time behaviour, so a plan
    # that only sweeps a parameter or schedules a trigger still shows a diff.
    added_envelopes: List[dict] = []
    changed_envelopes: List[dict] = []
    removed_envelopes: List[dict] = []
    for node_id, draft_node in draft_nodes.items():
        base_node = base_nodes.get(node_id) or {}
        before_envelopes = dict(base_node.get("envelopes") or {})
        after_envelopes = dict(draft_node.get("envelopes") or {})
        for parameter in sorted(set(before_envelopes) | set(after_envelopes)):
            before_points = before_envelopes.get(parameter)
            after_points = after_envelopes.get(parameter)
            if before_points == after_points:
                continue
            if after_points is None:
                removed_envelopes.append({"nodeId": node_id,
                                          "parameterId": parameter,
                                          "before": before_points})
                continue
            entry = {"nodeId": node_id, "parameterId": parameter,
                     "points": after_points,
                     "before": before_points, "after": after_points}
            if before_points is None:
                added_envelopes.append(entry)
            else:
                changed_envelopes.append(entry)

    def event_map(graph: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
        return {str(item.get("id")): item for item in graph.get("timeline") or []
                if isinstance(item, Mapping)}

    base_events, draft_events = event_map(base), event_map(draft)
    added_events = [draft_events[key] for key in draft_events.keys() - base_events.keys()]
    removed_events = [base_events[key] for key in base_events.keys() - draft_events.keys()]
    return {
        "addedNodes": [{"id": node.get("id"), "moduleId": node.get("moduleId")}
                       for node in added_nodes],
        "removedNodes": [{"id": node.get("id"), "moduleId": node.get("moduleId")}
                         for node in removed_nodes],
        "addedConnections": [{"id": item.get("id"), "from": item.get("from"),
                              "to": item.get("to")} for item in added_connections],
        "removedConnections": [{"id": item.get("id")} for item in removed_connections],
        "changedParameters": changed_parameters,
        "addedEnvelopes": added_envelopes,
        "changedEnvelopes": changed_envelopes,
        "removedEnvelopes": removed_envelopes,
        "addedTimelineEvents": [{"id": item.get("id"), "type": item.get("type"),
                                 "timeSeconds": item.get("timeSeconds")}
                                for item in added_events],
        "removedTimelineEvents": [{"id": item.get("id")} for item in removed_events],
        "outputChanged": output_before != output_after,
        "outputBefore": output_before,
        "outputAfter": output_after,
    }


def check_code_size(code: str) -> str:
    encoded = code.encode("utf-8")
    if len(encoded) > MAX_CODE_BYTES:
        raise ProgrammingError("DRAFT_TOO_LARGE",
                               f"生成的脚本超过 {MAX_CODE_BYTES} 字节。")
    return code


# ---------------------------------------------------------------------------
# Unified agent routing (chat / project question / SDK draft)
# ---------------------------------------------------------------------------

ROUTER_SKILL = """你是 ANAE Studio 的 Agent 调度器。根据用户最新消息与会话上下文，
从当前可用能力中选择最合适的一个，并用模型理解语义，不要依赖关键词匹配：

- "chat"：普通对话、解释、建议，不涉及当前工程的具体内容，也不需要修改工程。
- "project"：用户在询问当前工程的结构、节点、参数、修订或 ANAE 模块能力，回答需要读取工程上下文。
- "draft"：用户想创建或修改声音程序（声音设计、加节点、改参数、连线、输出等）。

另外，当 action="draft" 时，用 mode 区分两种工作方式（M3-05）：
- "create"：用户要**新做一段声音**（当前工程通常还没有 Agent 创作的成品，或用户明确要
  从头做一段新的）。后续会先出完整声音设计计划（SoundPlan）再建图。
- "edit"：用户在**已有声音上做局部修改**（改参数、改包络/衰减、换某层音色、加/删某一层或连线，
  或说「保留……只改……」「把刚才那层……」）。后续只会修改必要部分，其他内容必须保持。
  判断依据：会话里已有创作/应用的上下文，或当前工程里已有用户与 Agent 建好的声音，
  且这次消息是在这个声音上做修改。只是打开一个带默认种子的空工程、要求做一段新声音，
  仍然选 "create"。
如果不确定 create 还是 edit，选 "create"（创建流程也有完整的范围校验）。

规则：
1. 只输出一个 JSON 对象：{"action":"chat"|"project"|"draft","mode":"create"|"edit","instruction":"给声音草稿工具的完整指令","reason":"一句理由"}。
2. instruction 只在 action=draft 时必填：保留用户目标，不要发明模块或参数；后续 SDK 工具会做真实校验。
   指令里必须保留用户的保留要求（例如「保留撞击瞬态」「其他声层不要动」），不要省略。
3. 不确定时选择 "chat"。
"""


def router_project_summary(session: Any) -> dict:
    graph = session.read_graph()
    modules = session.modules()
    nodes = [node for node in graph.get("nodes") or [] if isinstance(node, Mapping)]
    return {
        "graphId": graph.get("graphId"),
        "revision": session.revision(),
        "layers": [layer.get("id") for layer in graph.get("layers") or []
                   if isinstance(layer, Mapping)],
        "nodeCount": len(nodes),
        "nodes": [{"id": node.get("id"), "moduleId": node.get("moduleId"),
                   "layerId": node.get("layerId"),
                   "locked": bool(node.get("locked"))}
                  for node in nodes[:20]],
        "connectionCount": len(graph.get("connections") or []),
        "output": graph.get("output"),
        "moduleIds": [module.get("id") for module in modules
                      if isinstance(module, Mapping)],
    }


def build_router_prompt(text: str, recent_messages: Sequence[Mapping[str, Any]],
                        project_summary: Mapping[str, Any]) -> List[dict]:
    if not isinstance(text, str) or text.strip() == "":
        raise ProgrammingError("INVALID_REQUEST", "消息不能为空。")
    recent = []
    for message in list(recent_messages)[-10:]:
        if not isinstance(message, Mapping):
            continue
        role = message.get("role")
        content = message.get("text")
        if role in ("user", "assistant") and isinstance(content, str):
            recent.append({"role": role, "text": content[:600]})
    return [
        {"role": "system", "content": ROUTER_SKILL},
        {"role": "user", "content": (
            "会话最近消息：\n" + json.dumps(recent, ensure_ascii=False)
            + "\n\n当前工程摘要：\n" + json.dumps(dict(project_summary), ensure_ascii=False)
            + "\n\n用户最新消息：\n" + text.strip()
            + "\n\n请只输出调度 JSON。")},
    ]


def parse_router(text: str) -> dict:
    if not isinstance(text, str) or text.strip() == "":
        raise ProgrammingError("ROUTER_INVALID", "调度器没有返回内容。")
    try:
        payload = json.loads(_strip_fence(text))
    except json.JSONDecodeError as error:
        raise ProgrammingError("ROUTER_INVALID",
                               f"调度输出不是合法 JSON：{error.msg}。") from None
    if not isinstance(payload, Mapping):
        raise ProgrammingError("ROUTER_INVALID", "调度输出必须是 JSON 对象。")
    action = payload.get("action")
    if action not in ("chat", "project", "draft"):
        raise ProgrammingError("ROUTER_INVALID", "调度动作不在允许范围。")
    instruction = payload.get("instruction", "")
    if not isinstance(instruction, str):
        instruction = ""
    instruction = instruction[:MAX_INSTRUCTION_CHARS]
    reason = payload.get("reason", "")
    if not isinstance(reason, str):
        reason = ""
    # M3-05: the router classifies create vs edit. Older replies without a mode
    # stay valid; the host then falls back to the creation flow.
    mode = payload.get("mode")
    if mode not in ("create", "edit"):
        mode = None
    return {"action": action, "instruction": instruction, "reason": reason[:500],
            "mode": mode}


def context_for_action(session: Any, action: str) -> str:
    """The read-only project context injected into a chat/project answer."""

    graph = session.read_graph()
    revision = session.revision()
    if action != "project":
        return json.dumps({
            "graphId": graph.get("graphId"),
            "graphRevision": revision.get("graphRevision"),
            "nodeCount": len(graph.get("nodes") or []),
            "output": graph.get("output"),
            "layers": [layer.get("id") for layer in graph.get("layers") or []
                       if isinstance(layer, Mapping)],
        }, ensure_ascii=False)
    modules = module_catalog(session)
    return json.dumps({
        "revision": revision,
        "graph": graph_summary(graph, limit_nodes=100),
        "modules": modules,
    }, ensure_ascii=False)
