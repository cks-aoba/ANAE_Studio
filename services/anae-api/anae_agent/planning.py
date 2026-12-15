"""Sound-planning skill (M3-04).

The model authors a *design* — logical layers, acoustic goals, time behaviour,
dynamic controls and the candidate nodes that realise them — before it writes a
single graph operation. The host then validates the plan (:mod:`soundplan`),
hands the *validated* plan back to the model as the input of the generation
step, and verifies the built candidate graph against it.

Three things this module deliberately does **not** do:

* it does not contain per-sound recipes (no keyword → layer template table). The
  skill states *how* to reason about a sound, and the model decides the layers;
* it does not re-send the whole project: the prompt carries the compact graph
  view plus parameter shapes, not every node parameter;
* it does not decide support. The host states what it can wire
  (``soundplan.FEATURES``) and the plan is degraded accordingly.

No FastAPI/agent imports, so prompts and parsing are unit-testable alone.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional, Sequence

from . import editplan, soundplan

MAX_PLAN_SUMMARY_CHARS = 400
MAX_CATALOG_CHARS = 48 * 1024

#: Explicit delimiters around the machine-readable blocks of a prompt. They make
#: the prompt self-describing for a deterministic provider (the mock test mode)
#: and for a human reading a captured prompt, without any hidden side channel.
CATALOG_BEGIN = "BEGIN_ANAE_CATALOG"
CATALOG_END = "END_ANAE_CATALOG"
PLAN_BEGIN = "BEGIN_ANAE_PLAN"
PLAN_END = "END_ANAE_PLAN"
EDIT_PLAN_BEGIN = "BEGIN_ANAE_EDIT_PLAN"
EDIT_PLAN_END = "END_ANAE_EDIT_PLAN"
EDIT_CONTEXT_BEGIN = "BEGIN_ANAE_EDIT_CONTEXT"
EDIT_CONTEXT_END = "END_ANAE_EDIT_CONTEXT"

# ---------------------------------------------------------------------------
# Skill text. Versioned with the contract; M3-04 · skill v1.
# ---------------------------------------------------------------------------

SKILL_VERSION = "sound-planning/1"
EDIT_SKILL_VERSION = "sound-editing/1"

PLAN_SKILL = """ANAE-TASK:sound-plan
你是 ANAE Studio 的声音设计规划师。用户会用自然语言描述想要的声音。
你的任务**不是**立刻写节点，而是先产出一份结构化的声音设计计划（SoundPlan）：
说明这是什么声音、由哪些逻辑声层构成、每层负责什么、声学特征与时间行为如何、
有哪些外部控制量，以及拟用哪些真实模块与节点去实现。

一、工作方式
1. 先判断设计类型：
   - "oneshot"：一次性音效，有明确时长与收尾（碰撞、点击、提示音、固定时长环境片段）。
   - "procedural"：程序化动态资产，需要持续运行并受外部参数驱动（脚步、引擎、天气）。
   用户明确指定时按用户说的；没说就按需求本身判断，不要要求用户选模式。
2. 再拆逻辑声层。声层是设计概念，不等于工程图层，也不要求一层对应一个工程 layer。
   常见拆法是「激励 / 共振体 / 细节 / 空间与尾巴」，但**必须按这个声音本身的物理
   与感知结构决定**，不要套模板，不要固定层数。简单声音一层就够。
   多个声层可以共用混音、总线与后处理节点（写进 sharedNodes 与 sharedNodeIds）。
3. 每个声层写清：职责（role）、可见设计说明（designNote）、声源类型、音高/频率、
   音色、频谱区域、瞬态、振幅包络、时间范围、与其他声层的关系。
4. 声学目标写进 targets，只写与这个需求相关的字段，数值必须带单位语义且落在范围内。
   这些是**设计目标**，不是测量结果；禁止把推断写成已经测得的声学事实。
5. 用户明确提出的要求（时长、禁止的元素、必须有的特征）写进 intent.constraints，
   kind="hard" 表示不可违背。你自己补全的信息写进 intent.assumptions，
   两者必须分开，不要把自己猜的当成用户要求。

二、动态行为
1. procedural 必须给出 controls：每个控制量的含义、单位、最小值、最大值、默认值、
   平滑时间、以及它如何映射到声音（mappingText）。
2. 持续运行时长与离线试听窗口是两件事：procedural.previewSeconds 只是离线试听长度，
   不要把持续运行的引擎当成固定 5 秒音效来设计。
3. 事件（如脚步触发）写进 procedural.events；状态与转换写进 states / transitions。
4. 当前受限操作集**没有**外部参数绑定与外部事件入口。因此 controls 会被宿主标记为
   "unsupported" 并保留为设计目标；不要声称已经实现实时控制，也不要在计划里假装
   可以做到。把「现在能落图的部分」写实：静态参数、参数包络、工程内 LFO 调制、
   工程内定时触发（anae.event-source）。

三、可用能力（宿主提供真实目录，必须只用目录里的 id@version）
- 只有 automatable=true 的参数可以写 envelopes，时间点必须严格递增。
- 包络是表达时间变化（音高上升、衰减、渐强）的主要手段。
- anae.lfo 的 controlOut 只能接 modulationIn，速率与深度是静态参数。
- 端口必须真实存在于模块定义中；输出必须指向真正产生声音的节点。

四、输出格式
只输出一个 JSON 对象，不要 Markdown 代码块，不要解释文字：
{"summary": "一句话设计说明", "plan": { ...SoundPlan... }}
plan 必须含 schemaVersion="1.0"、intent、layers（至少一层）。
plan 中**不要**写 planId、planRevision、createdAt、status、project、draftId、
appliedRevision、support、mapping —— 这些由宿主决定，写了也会被丢弃。

五、诚实原则
1. 模块、版本、端口、参数只能来自目录；做不到就说做不到。
2. 用户目标与现有能力冲突时，保留设计目标，同时在计划里如实写明哪部分是设计目标、
   哪部分可以实际落图。
3. 不要因为需求有可选项就堆砌字段；只写与这个声音相关的信息。
"""

GENERATION_SKILL = """ANAE-TASK:sound-program
你是 ANAE Studio 的声音程序助手。宿主已经校验过本次的声音设计计划
（SoundPlan）。你的任务是把这份计划**落实**成受限的图操作，而不是重新设计声音。

规则：
1. 严格按计划建立节点：nodeId、moduleId、moduleVersion 必须与计划完全一致；
   计划里给出的每个参数值都要写入，不要自行改动。
2. 计划里每个声层的节点都必须建立；计划的每条连线都必须建立；output 必须与计划一致。
3. 计划里给定的参数包络必须用 envelope.set 落实，时间点与数值照抄计划。
4. 只能使用目录里真实存在的模块、版本、端口和参数；端口方向必须匹配。
5. 只输出一个 JSON 对象：{"summary": "一句话说明本次落实", "operations": [ ... ]}
   operations 只允许以下六类：
   - {"type":"node.add","node":{"id","moduleId","moduleVersion","layerId","parameters":{}}}
   - {"type":"connection.add","connection":{"id","from":{"nodeId","portId"},"to":{"nodeId","portId"}}}
   - {"type":"parameter.set","nodeId","parameterId","value"}
   - {"type":"envelope.set","nodeId","parameterId","points":[{"timeSeconds","value"}]}
   - {"type":"timeline.add","event":{"id","type":"trigger","timeSeconds","target":{"nodeId","portId"}}}
   - {"type":"output.set","output":{"nodeId","portId"}}
6. 单次最多 128 条操作。为了满足计划，允许新增计划没有提到的辅助节点（例如混音或增益），
   但**不要删除**既有节点，也不要修改用户已锁定的内容。
7. 如果计划里要求的某一部分确实无法用现有模块表达，不要发明模块：跳过它，并在
   summary 里说明跳过了什么。
8. 如果给出「上一版校验诊断」，逐条修正后重新输出完整 operations。
"""

EDIT_PLAN_SKILL = """ANAE-TASK:sound-edit-plan
你是 ANAE Studio 的局部编辑规划师。用户正在**已有的**声音工程上继续创作；
你要先产出一份结构化的局部编辑计划（SoundEditPlan），说明这一轮到底改什么、不改什么。

一、铁律
1. 只做用户要求的那一处或那几处修改。**禁止**重新设计、重建或替换整个工程；
   本轮的编辑计划不支持整图替换，写了也过不了宿主校验。
2. 当前工程文档是唯一真源，可能已被用户手工改过；不要用旧计划覆盖当前工程。
3. 你只能声明受限操作能表达的修改：已有节点的参数、已有参数的包络（automatable=true）、
   新增节点、删除明确要求删除的节点、新增/删除连线、修改输出。不能改已有节点的模块、
   不能改工程层、不能改时间线事件、不能改锁定内容。
4. 只使用宿主提供的真实模块目录与当前工程中真实存在的节点、参数、端口。
5. 用户明确说「保留 / 不要动 / 其他不变」的对象写进 preserve；你自己推断的写进 assumptions。

二、怎么定位目标
1. 优先用「当前已应用的声音计划（SoundPlan）」的逻辑声层与它的映射定位；
   没有计划或计划已与当前工程不一致时，按当前工程真实节点（id、模块、参数、连线）定位。
2. 用户说「刚才那层」「它」等指代时，参考「上一次编辑记录」的目标与最近对话；
   仍不能唯一确定时，输出 clarify，不要猜。
3. 一个目标如果对应多个合理候选，且用户没有明确指定，也必须 clarify。
   能唯一确定时直接给计划，不要反复询问。

三、共享结构
1. 如果修改的节点/连线会影响其他声层（共享混音、共享效果、共享输出、共享包络，
   或新增输入接到已有节点），必须写进 sharedImpact：nodeId、effect（additive 表示只增加
   输入/容量、不改变已有输入的路由；modifies 表示会改变已有信号）、affectsLayerIds、reason。
2. 若用户要求保留的声层会受到修改影响，不要试图绕过：改用只属于目标声层的节点，
   或输出 clarify 说明影响与可选方案。

四、输出格式
只输出一个 JSON 对象，不要 Markdown 代码块，不要解释文字：
{"summary": "一句话说明本轮编辑", "editPlan": { ...SoundEditPlan... }}
必须包含：schemaVersion="1.0"、intent（summary、editType：parameter|envelope|structure|clarify）、
targets（layers/nodes/parameters/envelopes/newNodes/removeNodes/newConnections/removeConnections/output）、
preserve（layers/nodes/parameters/connections）、sharedImpact、expectedChanges。
不需要改的数组给空数组；output 不改时给 null。
不要写 editId、editRevision、createdAt、status、project、draftId、appliedRevision、scopeCheck
—— 这些由宿主决定。
信息不足时输出：{"summary": "...", "editPlan": {"schemaVersion": "1.0",
"intent": {"summary": "...", "editType": "clarify"},
"clarification": {"needed": true, "question": "要问用户的问题",
"candidates": [{"kind": "layer|node|parameter", "id": "...", "label": "...", "reason": "..."}]}}},
其他数组留空；此时不要声明任何 targets。

五、包络与参数
1. 若目标参数已由包络（envelopes）自动化，只改静态值可能不改变实际听感。
   要改变声音时，请把该参数的包络写进 targets.envelopes（时间点与数值照实际意图给出）；
   宿主会同时核对其静态值与包络。
2. 参数值必须落在真实模块目录的 minimum/maximum 之间；不确定具体数值时可以把
   expectedValue 留空，由后续受限操作给出最终值。
"""

EDIT_GENERATION_SKILL = """ANAE-TASK:sound-edit-program
你是 ANAE Studio 的声音程序助手。宿主已经校验过本轮的局部编辑计划（SoundEditPlan），
你的任务是把这份**局部差量**落实成受限的图操作，而不是重新设计或重建声音。

规则：
1. 只修改编辑计划 targets 中声明的对象。计划没写到的节点、参数、包络、连线必须保持原样。
2. 只能使用以下七类操作（timeline.add 等其余操作本轮局部编辑不使用）：
   - {"type":"node.add","node":{"id","moduleId","moduleVersion","layerId","parameters":{}}}
   - {"type":"node.remove","nodeId"}
   - {"type":"connection.add","connection":{"id","from":{"nodeId","portId"},"to":{"nodeId","portId"}}}
   - {"type":"connection.remove","connectionId"}
   - {"type":"parameter.set","nodeId","parameterId","value"}
   - {"type":"envelope.set","nodeId","parameterId","points":[{"timeSeconds","value"}]}
   - {"type":"output.set","output":{"nodeId","portId"}}
   node.remove / connection.remove 只用于计划 targets.removeNodes / removeConnections 里明确列出的对象；
   删除节点前先删除它的连线；不要用「删掉再重建」冒充局部修改。
3. 新增节点必须与 targets.newNodes 的 nodeId/moduleId/moduleVersion 完全一致，并给出全部参数
   （缺的用模块默认值补齐也可以，但新节点所有参数都必须合法）。
4. 新增连线必须与 targets.newConnections 的 connectionId、from、to 完全一致；端口方向必须匹配。
5. 要修改的参数写 parameter.set；计划的 targets.envelopes 用 envelope.set 落实，时间点严格递增、
   数值在合法范围内。不要顺手改动计划外的参数或包络。
6. 不要删除、修改计划外的任何东西，不要修改锁定内容，不要改模块与工程层。
7. 宿主会对比候选工程与当前工程的真实差异；超出计划的改动会被拒绝并要求你重做。
8. 只输出一个 JSON 对象：{"summary": "一句话说明本次落实", "operations": [ ... ]}。
9. 如果给出「上一版校验诊断」，逐条修正后重新输出完整 operations。
"""

# ---------------------------------------------------------------------------
# Prompt building
# ---------------------------------------------------------------------------


class PlanningError(Exception):
    """A planning-stage failure with a public code."""

    def __init__(self, code: str, message: str,
                 diagnostics: Optional[List[dict]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.diagnostics = diagnostics or []

    def to_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message,
                "diagnostics": self.diagnostics, "retryable": False}


def _catalog_text(catalog: Sequence[Mapping[str, Any]]) -> str:
    """The catalog as the model sees it: id, version, ports, parameter shapes."""

    compact: List[dict] = []
    for entry in catalog:
        if not isinstance(entry, Mapping):
            continue
        compact.append({
            "id": entry.get("id"),
            "version": entry.get("version"),
            "description": str(entry.get("description") or "")[:160],
            "inputs": [{"id": port.get("id"), "kind": port.get("kind")}
                       for port in entry.get("inputs") or []
                       if isinstance(port, Mapping)],
            "outputs": [{"id": port.get("id"), "kind": port.get("kind")}
                        for port in entry.get("outputs") or []
                        if isinstance(port, Mapping)],
            "parameters": [
                {"id": param.get("id"), "unit": param.get("unit"),
                 "minimum": param.get("minimum"), "maximum": param.get("maximum"),
                 "default": param.get("default"),
                 "automatable": bool(param.get("automatable"))}
                for param in entry.get("parameters") or []
                if isinstance(param, Mapping)
            ],
        })
    text = json.dumps(compact, ensure_ascii=False, separators=(",", ":"))
    if len(text) > MAX_CATALOG_CHARS:
        # Never silently truncate mid-structure: drop whole module entries.
        while compact and len(json.dumps(compact, ensure_ascii=False,
                                         separators=(",", ":"))) > MAX_CATALOG_CHARS:
            compact.pop()
        text = json.dumps(compact, ensure_ascii=False, separators=(",", ":"))
    return text


def _support_text() -> str:
    lines = ["宿主当前真实能力（不由你决定）："]
    for name, feature in soundplan.FEATURES.items():
        lines.append(f"- {name}: {feature['support']} — {feature['detail']}")
    return "\n".join(lines)


def build_plan_prompt(instruction: str,
                      catalog: Sequence[Mapping[str, Any]],
                      graph: Mapping[str, Any], *,
                      revision: Optional[Mapping[str, Any]] = None,
                      context_note: str = "") -> List[dict]:
    """Messages for the single planning call.

    ``graph`` is the compact project view from ``programming.graph_summary``; the
    prompt does not carry the whole document.
    """

    if not isinstance(instruction, str) or instruction.strip() == "":
        raise PlanningError("INVALID_REQUEST", "声音设计计划需要一段文字需求。")
    from .programming import MAX_INSTRUCTION_CHARS, graph_summary

    if len(instruction) > MAX_INSTRUCTION_CHARS:
        raise PlanningError(
            "INVALID_REQUEST",
            f"需求超过 {MAX_INSTRUCTION_CHARS} 个字符。")
    summary = graph_summary(graph, limit_nodes=60)
    project_text = json.dumps({
        "graphId": summary.get("graphId"),
        "revision": dict(revision or {}),
        "layers": summary.get("layers"),
        "nodeCount": len(summary.get("nodes") or []),
        "existingNodes": [
            {"id": node.get("id"), "moduleId": node.get("moduleId"),
             "moduleVersion": node.get("moduleVersion")}
            for node in (summary.get("nodes") or [])[:40]
        ],
        "output": summary.get("output"),
    }, ensure_ascii=False, separators=(",", ":"))
    extra = f"\n补充上下文：{context_note.strip()}\n" if context_note.strip() else ""
    return [
        {"role": "system", "content": PLAN_SKILL + "\n" + _support_text() + "\n"},
        {"role": "user", "content": (
            f"用户需求：{instruction.strip()}\n"
            f"{extra}\n"
            f"当前工程（紧凑视图，不要删除或改写既有节点）：\n{project_text}\n\n"
            f"可用模块目录（唯一允许的来源，id@version 必须精确匹配）：\n"
            f"{CATALOG_BEGIN}\n{_catalog_text(catalog)}\n{CATALOG_END}\n\n"
            "请按 skill 只输出 {\"summary\": ..., \"plan\": ...} 这一个 JSON 对象。")},
    ]


def build_generation_prompt(instruction: str,
                            catalog: Sequence[Mapping[str, Any]],
                            graph: Mapping[str, Any],
                            plan: Mapping[str, Any], *,
                            diagnostics: Optional[Sequence[Mapping[str, Any]]] = None,
                            previous_operations: Optional[Sequence[Mapping[str, Any]]] = None
                            ) -> List[dict]:
    """Messages for the generation call: the validated plan is the input.

    The prompt carries the plan's *projected* operation list so the model applies
    the design instead of re-interpreting it. The host still revalidates every
    operation and re-checks conformance afterwards.
    """

    from .programming import (MAX_INSTRUCTION_CHARS, _repair_text,
                              graph_summary)

    if not isinstance(instruction, str) or instruction.strip() == "":
        raise PlanningError("INVALID_REQUEST", "声音程序请求需要一段文字需求。")
    if len(instruction) > MAX_INSTRUCTION_CHARS:
        raise PlanningError("INVALID_REQUEST",
                            f"需求超过 {MAX_INSTRUCTION_CHARS} 个字符。")
    plan_text = json.dumps(_prompt_plan(plan), ensure_ascii=False,
                           separators=(",", ":"))
    projected = soundplan.plan_operations(plan, catalog)
    projected_text = json.dumps(projected, ensure_ascii=False,
                                separators=(",", ":"))
    graph_text = json.dumps(graph_summary(graph, limit_nodes=80),
                            ensure_ascii=False, separators=(",", ":"))
    repair = _repair_text(diagnostics, previous_operations)
    return [
        {"role": "system", "content": GENERATION_SKILL},
        {"role": "user", "content": (
            f"用户需求：{instruction.strip()}\n\n"
            f"已经宿主校验的声音设计计划（SoundPlan，必须落实）：\n"
            f"{PLAN_BEGIN}\n{plan_text}\n{PLAN_END}\n\n"
            f"宿主按计划推导出的必备图操作（照着实现，端口可从目录核对）：\n"
            f"{projected_text}\n\n"
            f"当前工程（SoundGraph 紧凑视图）：\n{graph_text}\n\n"
            f"可用模块目录（唯一允许的来源）：\n"
            f"{CATALOG_BEGIN}\n{_catalog_text(catalog)}\n{CATALOG_END}\n\n"
            + (repair + "\n\n" if repair else "")
            + "请只输出 {\"summary\": ..., \"operations\": [...]} 这一个 JSON 对象。")},
    ]


def _prompt_plan(plan: Mapping[str, Any]) -> dict:
    """The plan as shown to the generation model: design + structure, no host noise."""

    return {
        "schemaVersion": plan.get("schemaVersion"),
        "intent": plan.get("intent"),
        "targets": plan.get("targets"),
        "layers": [
            {key: layer.get(key) for key in
             ("layerId", "name", "role", "designNote", "sourceType", "time",
              "relations", "nodes", "sharedNodeIds", "support", "supportReason")
             if layer.get(key) not in (None, [], {})}
            for layer in plan.get("layers") or []
        ],
        "sharedNodes": plan.get("sharedNodes") or [],
        "connections": plan.get("connections") or [],
        "output": plan.get("output"),
        "timeline": plan.get("timeline") or [],
        "controls": plan.get("controls") or [],
        "procedural": plan.get("procedural"),
        "constraints": plan.get("constraints") or {},
    }


# ---------------------------------------------------------------------------
# Iterative editing (M3-05): edit-plan prompt and edit-generation prompt
# ---------------------------------------------------------------------------


def _edit_graph_text(graph: Mapping[str, Any], *, limit_nodes: int = 80) -> str:
    """The live graph as the edit planner sees it: real ids, values and locks."""

    layers = {
        str(layer.get("id")): layer for layer in graph.get("layers") or []
        if isinstance(layer, Mapping)}
    nodes = []
    for node in (graph.get("nodes") or [])[:limit_nodes]:
        if not isinstance(node, Mapping):
            continue
        layer_id = str(node.get("layerId") or "main")
        layer_locked = bool((layers.get(layer_id) or {}).get("locked"))
        nodes.append({
            "id": node.get("id"), "moduleId": node.get("moduleId"),
            "moduleVersion": node.get("moduleVersion"), "layerId": layer_id,
            "locked": bool(node.get("locked")) or layer_locked,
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
    return json.dumps({
        "graphId": graph.get("graphId"),
        "revision": graph.get("revision"),
        "layers": [{"id": layer.get("id"), "name": layer.get("name"),
                    "locked": bool(layer.get("locked"))}
                   for layer in graph.get("layers") or [] if isinstance(layer, Mapping)],
        "output": graph.get("output"),
        "nodes": nodes,
        "connections": connections,
        "timeline": graph.get("timeline") or [],
    }, ensure_ascii=False, separators=(",", ":"))


def _edit_applied_plan_text(applied_plan: Optional[Mapping[str, Any]],
                            mapping: Optional[Mapping[str, Any]],
                            *, current_revision: Optional[int] = None,
                            stale: Optional[bool] = None) -> str:
    """The applied SoundPlan as a targeting hint, with its freshness marked."""

    if not isinstance(applied_plan, Mapping):
        return "（本工程没有已应用的声音计划；请只按当前工程真实节点定位目标。）"
    intent = applied_plan.get("intent") or {}
    mapping_layers = {}
    if isinstance(mapping, Mapping):
        for layer in mapping.get("layers") or []:
            if isinstance(layer, Mapping):
                mapping_layers[str(layer.get("layerId"))] = [
                    str(item) for item in layer.get("nodeIds") or []]
    layers = []
    for layer in applied_plan.get("layers") or []:
        if not isinstance(layer, Mapping):
            continue
        layer_id = str(layer.get("layerId"))
        layers.append({
            "layerId": layer_id, "name": layer.get("name"),
            "role": layer.get("role"),
            "nodeIds": mapping_layers.get(layer_id, []),
        })
    mapping_revision = None
    if isinstance(mapping, Mapping):
        mapping_revision = mapping.get("graphRevision")
    if stale is None:
        stale = (mapping_revision is not None and current_revision is not None
                 and mapping_revision != current_revision)
    payload = {
        "planId": applied_plan.get("planId"),
        "summary": intent.get("summary"),
        "designType": intent.get("designType"),
        "requestText": intent.get("requestText"),
        "layers": layers,
        "sharedNodeIds": [
            str(node.get("nodeId")) for node in applied_plan.get("sharedNodes") or []
            if isinstance(node, Mapping)],
        "output": applied_plan.get("output"),
        "mappingGraphRevision": mapping_revision,
        "currentGraphRevision": current_revision,
        "stale": stale,
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _recent_text(recent_messages: Sequence[Mapping[str, Any]], *, limit: int = 6,
                 per_message: int = 500) -> str:
    lines = []
    for message in list(recent_messages)[-limit:]:
        if not isinstance(message, Mapping):
            continue
        role = message.get("role") or message.get("author") or "user"
        text = message.get("text") or message.get("content") or ""
        if not isinstance(text, str) or text.strip() == "":
            continue
        lines.append(f"- {role}: {text.strip()[:per_message]}")
    return "\n".join(lines) if lines else "（没有更早的对话记录）"


def build_edit_plan_prompt(instruction: str,
                           catalog: Sequence[Mapping[str, Any]],
                           graph: Mapping[str, Any], *,
                           revision: Optional[Mapping[str, Any]] = None,
                           applied_plan: Optional[Mapping[str, Any]] = None,
                           mapping: Optional[Mapping[str, Any]] = None,
                           last_edit: Optional[Mapping[str, Any]] = None,
                           recent_messages: Sequence[Mapping[str, Any]] = (),
                           context_note: str = "",
                           plan_stale: Optional[bool] = None) -> List[dict]:
    """Messages for the single edit-planning call on an existing project."""

    from .programming import MAX_INSTRUCTION_CHARS

    if not isinstance(instruction, str) or instruction.strip() == "":
        raise PlanningError("INVALID_REQUEST", "局部编辑需要一段文字需求。")
    if len(instruction) > MAX_INSTRUCTION_CHARS:
        raise PlanningError("INVALID_REQUEST",
                            f"需求超过 {MAX_INSTRUCTION_CHARS} 个字符。")
    current_revision = (revision or {}).get("graphRevision")
    if current_revision is None and isinstance(graph.get("revision"), int):
        current_revision = graph.get("revision")
    baseline = json.dumps({
        "graphId": (revision or {}).get("graphId") or graph.get("graphId"),
        "graphRevision": current_revision,
        "definitionRevision": (revision or {}).get("definitionRevision"),
    }, ensure_ascii=False, separators=(",", ":"))
    plan_text = _edit_applied_plan_text(applied_plan, mapping,
                                        current_revision=current_revision,
                                        stale=plan_stale)
    last_text = json.dumps(last_edit, ensure_ascii=False, separators=(",", ":")) \
        if isinstance(last_edit, Mapping) else "（没有之前的编辑记录）"
    extra = f"\n补充上下文：{context_note.strip()}\n" if context_note.strip() else ""
    return [
        {"role": "system", "content": EDIT_PLAN_SKILL},
        {"role": "user", "content": (
            f"用户本轮需求：{instruction.strip()}\n"
            f"{extra}\n"
            f"编辑基线（必须与当前工程一致）：{baseline}\n\n"
            f"当前工程（唯一真源；locked=true 的节点/参数不能修改）：\n"
            f"{EDIT_CONTEXT_BEGIN}\n{_edit_graph_text(graph)}\n{EDIT_CONTEXT_END}\n\n"
            f"当前已应用的声音计划（仅用于定位逻辑声层；stale=true 表示它对应的图修订已过期，"
            f"以当前工程为准，不要用旧计划覆盖用户刚才的修改）：\n{plan_text}\n\n"
            f"上一次有效编辑（只用于理解指代：state=applied 表示修改仍在当前工程中，"
            f"state=modified 表示已被撤销或被用户手改，仍以当前工程为准；没有则为空）：\n{last_text}\n\n"
            f"最近对话：\n{_recent_text(recent_messages)}\n\n"
            f"可用模块目录（新增节点只能来自这里，id@version 必须精确匹配）：\n"
            f"{CATALOG_BEGIN}\n{_catalog_text(catalog)}\n{CATALOG_END}\n\n"
            "请按 skill 只输出 {\"summary\": ..., \"editPlan\": ...} 这一个 JSON 对象；"
            "若信息不足以确定目标，输出 clarification.needed=true。")},
    ]


def build_edit_generation_prompt(instruction: str,
                                 catalog: Sequence[Mapping[str, Any]],
                                 graph: Mapping[str, Any],
                                 edit_plan: Mapping[str, Any], *,
                                 diagnostics: Optional[Sequence[Mapping[str, Any]]] = None,
                                 previous_operations: Optional[Sequence[Mapping[str, Any]]] = None,
                                 applied_plan: Optional[Mapping[str, Any]] = None
                                 ) -> List[dict]:
    """Messages for the edit-generation call: the validated edit plan is the input."""

    from .programming import MAX_INSTRUCTION_CHARS, _repair_text

    if not isinstance(instruction, str) or instruction.strip() == "":
        raise PlanningError("INVALID_REQUEST", "局部编辑需要一段文字需求。")
    if len(instruction) > MAX_INSTRUCTION_CHARS:
        raise PlanningError("INVALID_REQUEST",
                            f"需求超过 {MAX_INSTRUCTION_CHARS} 个字符。")
    targets = edit_plan.get("targets") or {}
    preserve = edit_plan.get("preserve") or {}
    edit_text = json.dumps({
        "intent": edit_plan.get("intent"),
        "targets": targets,
        "preserve": preserve,
        "sharedImpact": edit_plan.get("sharedImpact") or [],
        "expectedChanges": edit_plan.get("expectedChanges") or [],
        "constraints": edit_plan.get("constraints") or {},
        "baseGraphRevision": edit_plan.get("baseGraphRevision"),
    }, ensure_ascii=False, separators=(",", ":"))
    graph_text = _edit_graph_text(graph)
    repair = _repair_text(diagnostics, previous_operations)
    legacy = ""
    if isinstance(applied_plan, Mapping):
        layer_map = _layer_mapping_for_prompt(applied_plan)
        if layer_map:
            legacy = ("已应用声音计划的逻辑声层 → 节点（仅作定位参考）：\n"
                      + json.dumps(layer_map, ensure_ascii=False,
                                   separators=(",", ":")) + "\n\n")
    return [
        {"role": "system", "content": EDIT_GENERATION_SKILL},
        {"role": "user", "content": (
            f"用户本轮需求：{instruction.strip()}\n\n"
            f"宿主已校验的局部编辑计划（SoundEditPlan，必须严格按它落实）：\n"
            f"{EDIT_PLAN_BEGIN}\n{edit_text}\n{EDIT_PLAN_END}\n\n"
            f"{legacy}"
            f"当前工程（SoundGraph，局部修改的基线）：\n{graph_text}\n\n"
            f"可用模块目录（唯一允许的来源）：\n"
            f"{CATALOG_BEGIN}\n{_catalog_text(catalog)}\n{CATALOG_END}\n\n"
            + (repair + "\n\n" if repair else "")
            + "请只输出 {\"summary\": ..., \"operations\": [...]} 这一个 JSON 对象；"
              "只改动编辑计划声明的对象。")},
    ]


def _layer_mapping_for_prompt(applied_plan: Mapping[str, Any]) -> Dict[str, List[str]]:
    mapping = applied_plan.get("mapping")
    result: Dict[str, List[str]] = {}
    if isinstance(mapping, Mapping):
        for layer in mapping.get("layers") or []:
            if isinstance(layer, Mapping) and isinstance(layer.get("layerId"), str):
                result[str(layer["layerId"])] = [
                    str(item) for item in layer.get("nodeIds") or []]
    if not result:
        for layer in applied_plan.get("layers") or []:
            if isinstance(layer, Mapping) and isinstance(layer.get("layerId"), str):
                result[str(layer["layerId"])] = [
                    str(node.get("nodeId")) for node in layer.get("nodes") or []
                    if isinstance(node, Mapping)]
    return result


# ---------------------------------------------------------------------------
# Parsing the model reply
# ---------------------------------------------------------------------------


def _strip_fence(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.split("\n", 1)[1] if "\n" in stripped else stripped
        if stripped.rstrip().endswith("```"):
            stripped = stripped.rstrip()[:-3]
    return stripped.strip()


def parse_plan_reply(text: str) -> Dict[str, Any]:
    """Extract ``{summary, plan}`` from the model reply.

    This is *parsing only*: the returned plan body is untrusted until
    :func:`soundplan.validate_plan` accepts it. Markdown prose around one JSON
    object is tolerated so a chatty model does not fail the run, but prose alone
    (or prose containing unrelated JSON) never becomes a plan.
    """

    if not isinstance(text, str) or text.strip() == "":
        raise PlanningError("PLAN_INVALID", "模型没有返回声音设计计划。")
    body = _strip_fence(text)
    payload: Any = None
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        candidate = _extract_first_object(body)
        if candidate is None:
            raise PlanningError(
                "PLAN_INVALID",
                "模型输出里没有可解析的 SoundPlan JSON 对象。") from None
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError as error:
            raise PlanningError(
                "PLAN_INVALID",
                f"模型输出的计划 JSON 不合法：{error.msg}。") from None
    if not isinstance(payload, Mapping):
        raise PlanningError("PLAN_INVALID", "模型输出必须是 JSON 对象。")
    summary = payload.get("summary", "")
    if not isinstance(summary, str):
        summary = ""
    summary = summary.strip()[:MAX_PLAN_SUMMARY_CHARS]
    plan = payload.get("plan")
    if plan is None:
        if "operations" in payload:
            # The model answered the *programming* question at the planning step.
            # Say so instead of failing later with "missing layers".
            raise PlanningError(
                "PLAN_INVALID",
                "模型返回的是图操作（operations），不是声音设计计划（plan）。")
        # Be forgiving: a reply that is itself the plan body is accepted, but it
        # still has to pass full host validation before anything is built.
        plan = {key: value for key, value in payload.items()
                if key not in ("summary", "operations")}
    if not isinstance(plan, Mapping):
        raise PlanningError("PLAN_INVALID", "计划必须是一个 JSON 对象。")
    if "schemaVersion" not in plan:
        plan = {**dict(plan), "schemaVersion": soundplan.SCHEMA_VERSION}
    return {"summary": summary, "plan": dict(plan)}


def _extract_first_object(text: str) -> Optional[str]:
    """The first balanced ``{...}`` span, ignoring braces inside strings."""

    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        character = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    return None


def plan_failure(error: soundplan.SoundPlanError) -> PlanningError:
    """Translate a validation failure into the planning-stage error."""

    return PlanningError(error.code, error.message, error.diagnostics)


def plan_request_text(instruction: str, plan: Mapping[str, Any]) -> str:
    """The user's own words, as the host records them (never the model's copy)."""

    text = instruction.strip()
    return text[:soundplan.MAX_REQUEST_TEXT]


def parse_edit_plan_reply(text: str) -> Dict[str, Any]:
    """Extract ``{summary, editPlan}`` from the edit-planning reply.

    Parsing only: the returned body is untrusted until
    :func:`editplan.validate_edit_plan` accepts it.
    """

    if not isinstance(text, str) or text.strip() == "":
        raise PlanningError("EDIT_PLAN_INVALID", "模型没有返回局部编辑计划。")
    body = _strip_fence(text)
    payload: Any = None
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        candidate = _extract_first_object(body)
        if candidate is None:
            raise PlanningError(
                "EDIT_PLAN_INVALID",
                "模型输出里没有可解析的 SoundEditPlan JSON 对象。") from None
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError as error:
            raise PlanningError(
                "EDIT_PLAN_INVALID",
                f"模型输出的编辑计划 JSON 不合法：{error.msg}。") from None
    if not isinstance(payload, Mapping):
        raise PlanningError("EDIT_PLAN_INVALID", "模型输出必须是 JSON 对象。")
    summary = payload.get("summary", "")
    if not isinstance(summary, str):
        summary = ""
    summary = summary.strip()[:MAX_PLAN_SUMMARY_CHARS]
    plan = payload.get("editPlan")
    if plan is None:
        if "operations" in payload:
            raise PlanningError(
                "EDIT_PLAN_INVALID",
                "模型返回的是图操作（operations），不是局部编辑计划（editPlan）。")
        if "plan" in payload and isinstance(payload.get("plan"), Mapping):
            raise PlanningError(
                "EDIT_PLAN_INVALID",
                "模型返回的是完整声音设计计划（plan），本轮需要的是局部编辑计划（editPlan）。")
        plan = {key: value for key, value in payload.items()
                if key not in ("summary", "operations")}
    if not isinstance(plan, Mapping):
        raise PlanningError("EDIT_PLAN_INVALID", "编辑计划必须是一个 JSON 对象。")
    if "schemaVersion" not in plan:
        plan = {**dict(plan), "schemaVersion": editplan.SCHEMA_VERSION}
    if "intent" not in plan and summary:
        plan = {**dict(plan), "intent": {"summary": summary}}
    return {"summary": summary, "editPlan": dict(plan)}


def edit_request_text(instruction: str) -> str:
    """The user's own words for this edit, as the host records them."""

    return instruction.strip()[:editplan.MAX_REQUEST_TEXT]
