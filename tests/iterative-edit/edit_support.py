"""Shared fixtures for the M3-05 iterative-editing suites.

Everything here mirrors the *real* metal-collision project that M3-04 creates:
the graph is the result of applying ``metal_operations()`` to a seeded project
(plus the untouched seed node), and the applied SoundPlan is the plan whose
mapping points at those node ids. Unit tests use these pure-Python fixtures;
integration tests create the same state through real HTTP + isolated execution.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVICE_DIR = REPO_ROOT / "services" / "anae-api"
CORE_PYTHON = REPO_ROOT / "packages" / "anae-core" / "python"
SOUND_PLAN_TESTS = REPO_ROOT / "tests" / "sound-plan"
AGENT_PROVIDER_TESTS = REPO_ROOT / "tests" / "agent-provider"
for _entry in (str(SERVICE_DIR), str(CORE_PYTHON), str(SOUND_PLAN_TESTS),
               str(AGENT_PROVIDER_TESTS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from anae_agent import editplan  # noqa: E402
from anae_agent import programming as sdk_programming  # noqa: E402
from test_planning_pipeline import (  # noqa: E402
    metal_operations, metal_plan, plan_reply, types_of, wav_frames,
)

PROJECTS = "/api/anae/v1/projects"
AGENT = "/api/anae/v1/agent"

CATALOG_PATH = CORE_PYTHON / "anae_sdk" / "module-catalog.json"


def load_catalog() -> list:
    raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    modules = raw["modules"] if isinstance(raw, dict) and "modules" in raw else raw
    return [{
        "id": module["id"], "version": module["version"],
        "description": module.get("description", ""),
        "inputs": module.get("inputs", []),
        "outputs": module.get("outputs", []),
        "parameters": module.get("parameters", []),
    } for module in modules]


CATALOG = load_catalog()


def metal_graph() -> dict:
    """The graph the real M3-04 pipeline produces for the metal plan."""

    return {
        "graphId": "metal-graph",
        "revision": 2,
        "layers": [{"id": "main", "name": "主层", "locked": False}],
        "output": {"nodeId": "metal-out", "portId": "audioOut"},
        "nodes": [
            {"id": "sine-1", "moduleId": "anae.sine", "moduleVersion": "0.1.0",
             "layerId": "main", "parameters": {"frequency": 220}},
            {"id": "impact-burst", "moduleId": "anae.noise-burst",
             "moduleVersion": "0.1.0", "layerId": "main",
             "parameters": {"duration": 0.012}},
            {"id": "metal-low", "moduleId": "anae.modal-resonator",
             "moduleVersion": "0.1.0", "layerId": "main",
             "parameters": {"frequency": 420, "decay": 0.55, "gain": 0.7}},
            {"id": "metal-high", "moduleId": "anae.modal-resonator",
             "moduleVersion": "0.1.0", "layerId": "main",
             "parameters": {"frequency": 1900, "decay": 0.18, "gain": 0.45}},
            {"id": "metal-mix", "moduleId": "anae.mixer",
             "moduleVersion": "0.1.0", "layerId": "main",
             "parameters": {"inputs": 2}},
            {"id": "metal-out", "moduleId": "anae.gain",
             "moduleVersion": "0.1.0", "layerId": "main",
             "parameters": {"gain": 0.6},
             "envelopes": {"gain": [
                 {"timeSeconds": 0.0, "value": 0.9},
                 {"timeSeconds": 0.08, "value": 0.6},
                 {"timeSeconds": 1.3, "value": 0.0}]}},
        ],
        "connections": [
            {"id": "wire-burst-low",
             "from": {"nodeId": "impact-burst", "portId": "audioOut"},
             "to": {"nodeId": "metal-low", "portId": "audioIn"}},
            {"id": "wire-burst-high",
             "from": {"nodeId": "impact-burst", "portId": "audioOut"},
             "to": {"nodeId": "metal-high", "portId": "audioIn"}},
            {"id": "wire-low-mix",
             "from": {"nodeId": "metal-low", "portId": "audioOut"},
             "to": {"nodeId": "metal-mix", "portId": "in1"}},
            {"id": "wire-high-mix",
             "from": {"nodeId": "metal-high", "portId": "audioOut"},
             "to": {"nodeId": "metal-mix", "portId": "in2"}},
            {"id": "wire-mix-out",
             "from": {"nodeId": "metal-mix", "portId": "audioOut"},
             "to": {"nodeId": "metal-out", "portId": "audioIn"}},
        ],
        "timeline": [],
    }


def applied_metal_plan(*, graph_revision: int = 2) -> dict:
    """The metal SoundPlan as an applied plan with a live mapping."""

    plan = metal_plan()
    plan["planId"] = "plan-0123456789abcdef"
    plan["planRevision"] = 1
    plan["status"] = "applied"
    plan["appliedRevision"] = graph_revision
    plan["appliedAt"] = "2026-12-14T00:00:00Z"
    plan["mapping"] = {
        "checkedAt": "2026-12-14T00:00:00Z",
        "graphRevision": graph_revision,
        "draftId": "draft-0000000000000000",
        "layers": [
            {"layerId": "impact-transient", "nodeIds": ["impact-burst"],
             "connectionIds": [], "status": "implemented"},
            {"layerId": "metal-low", "nodeIds": ["metal-low"],
             "connectionIds": ["wire-low-mix"], "status": "implemented"},
            {"layerId": "metal-high", "nodeIds": ["metal-high"],
             "connectionIds": ["wire-high-mix"], "status": "implemented"},
        ],
        "shared": {"nodeIds": ["metal-mix", "metal-out"], "status": "implemented"},
        "controls": [],
        "summary": {"implemented": 3, "partial": 0, "missing": 0,
                    "unsupported": 0, "total": 3},
        "unmappedNodeIds": ["sine-1"],
    }
    return plan


def metal_edit_plan(**overrides) -> dict:
    """Round 2 of scenario A: extend the high resonance, keep the transient."""

    plan = {
        "schemaVersion": "1.0",
        "intent": {"summary": "延长高频金属共鸣的衰减", "editType": "parameter"},
        "targets": {
            "parameters": [{
                "nodeId": "metal-high", "parameterId": "decay",
                "change": "higher", "expectedValue": 0.6,
                "reason": "让高频金属余振拖得更长"}],
        },
        "preserve": {
            "layers": [
                {"layerId": "impact-transient", "reason": "保留撞击瞬态"},
                {"layerId": "metal-low", "reason": "低频层保持不变"},
            ],
        },
        "sharedImpact": [],
        "expectedChanges": [{
            "target": "metal-high.decay", "before": 0.18, "after": 0.6,
            "reason": "高频模态衰减延长"}],
    }
    plan.update(overrides)
    return plan


def gain_edit_plan(**overrides) -> dict:
    """Round 3: lower just the layer that was edited last round."""

    plan = {
        "schemaVersion": "1.0",
        "intent": {"summary": "把刚才那层的音量降低一点", "editType": "parameter"},
        "targets": {
            "parameters": [{
                "nodeId": "metal-high", "parameterId": "gain",
                "change": "lower", "expectedValue": 0.25,
                "reason": "降低高频层音量"}],
        },
        "preserve": {
            "layers": [
                {"layerId": "impact-transient", "reason": "保留撞击瞬态"},
                {"layerId": "metal-low", "reason": "低频层保持不变"},
            ],
        },
        "sharedImpact": [],
        "expectedChanges": [{
            "target": "metal-high.gain", "before": 0.45, "after": 0.25}],
    }
    plan.update(overrides)
    return plan


def low_mech_edit_plan() -> dict:
    """Round 4: add one low mechanical resonance layer into the shared mixer."""

    return {
        "schemaVersion": "1.0",
        "intent": {"summary": "增加一层轻微的低频机械共振", "editType": "structure"},
        "targets": {
            "newNodes": [{
                "nodeId": "mech-low", "moduleId": "anae.modal-resonator",
                "moduleVersion": "0.1.0", "layerId": "main",
                "purpose": "低频机械共振层"}],
            "parameters": [{
                "nodeId": "metal-mix", "parameterId": "inputs",
                "change": "higher", "expectedValue": 3,
                "reason": "为新层启用第三个混音输入"}],
            "newConnections": [
                {"connectionId": "wire-burst-mech",
                 "from": {"nodeId": "impact-burst", "portId": "audioOut"},
                 "to": {"nodeId": "mech-low", "portId": "audioIn"},
                 "reason": "用撞击瞬态激励低频机械共振"},
                {"connectionId": "wire-mech-mix",
                 "from": {"nodeId": "mech-low", "portId": "audioOut"},
                 "to": {"nodeId": "metal-mix", "portId": "in3"},
                 "reason": "把低频共振并入共享混音"},
            ],
        },
        "preserve": {
            "layers": [
                {"layerId": "impact-transient", "reason": "保留撞击瞬态"},
                {"layerId": "metal-low", "reason": "保留低频金属"},
                {"layerId": "metal-high", "reason": "保留高频金属"},
            ],
        },
        "sharedImpact": [{
            "nodeId": "metal-mix", "effect": "additive",
            "affectsLayerIds": ["impact-transient", "metal-low", "metal-high"],
            "reason": "只增加一个混音输入，不改变已有输入的增益与路由"}],
        "expectedChanges": [{
            "target": "metal-mix.inputs", "before": 2, "after": 3,
            "reason": "启用第三输入"}],
    }


def low_mech_operations() -> list:
    return [
        {"type": "node.add", "node": {
            "id": "mech-low", "moduleId": "anae.modal-resonator",
            "moduleVersion": "0.1.0", "layerId": "main",
            "parameters": {"frequency": 130, "decay": 0.7, "gain": 0.4}}},
        {"type": "connection.add", "connection": {
            "id": "wire-burst-mech",
            "from": {"nodeId": "impact-burst", "portId": "audioOut"},
            "to": {"nodeId": "mech-low", "portId": "audioIn"}}},
        {"type": "parameter.set", "nodeId": "metal-mix",
         "parameterId": "inputs", "value": 3},
        {"type": "connection.add", "connection": {
            "id": "wire-mech-mix",
            "from": {"nodeId": "mech-low", "portId": "audioOut"},
            "to": {"nodeId": "metal-mix", "portId": "in3"}}},
    ]


def edit_plan_reply(plan: dict, summary: str = "局部编辑计划") -> str:
    return json.dumps({"summary": summary, "editPlan": plan}, ensure_ascii=False)


def edit_ops_reply(operations: list, summary: str = "落实局部修改") -> str:
    return json.dumps({"summary": summary, "operations": operations},
                      ensure_ascii=False)


def candidate(base: dict, mutate) -> dict:
    result = copy.deepcopy(base)
    mutate(result)
    return result


def node_of(graph: dict, node_id: str) -> dict:
    return next(node for node in graph["nodes"] if node["id"] == node_id)


def connection_of(graph: dict, connection_id: str) -> dict:
    return next(item for item in graph["connections"] if item["id"] == connection_id)
