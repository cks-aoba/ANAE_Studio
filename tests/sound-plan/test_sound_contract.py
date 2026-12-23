"""Unit contract tests for the M3-04 SoundPlan module.

These run without the HTTP service or the native library: they pin the validator
(shape, units, ranges, uniqueness, references, budget), the projection to the
restricted operation vocabulary, the plan→graph mapping and the host capability
statement. The end-to-end pipeline is covered by ``test_planning_pipeline``.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVICE_DIR = REPO_ROOT / "services" / "anae-api"
CORE_PYTHON = REPO_ROOT / "packages" / "anae-core" / "python"
for entry in (str(SERVICE_DIR), str(CORE_PYTHON)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from anae_agent import planning, soundplan  # noqa: E402

CATALOG_PATH = CORE_PYTHON / "anae_sdk" / "module-catalog.json"


def load_catalog() -> list:
    raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    modules = raw["modules"] if isinstance(raw, dict) and "modules" in raw else raw
    return [{"id": module["id"], "version": module["version"],
             "description": module.get("description", ""),
             "inputs": module.get("inputs", []),
             "outputs": module.get("outputs", []),
             "parameters": module.get("parameters", [])}
            for module in modules]


CATALOG = load_catalog()


def metal_plan() -> dict:
    return {
        "schemaVersion": "1.0",
        "intent": {"summary": "清脆金属碰撞", "designType": "oneshot",
                   "durationSeconds": 1.4, "sources": ["metal"],
                   "constraints": [{"kind": "hard", "text": "必须有明显瞬态",
                                    "source": "user"}],
                   "assumptions": [{"field": "material", "value": "steel",
                                    "reason": "用户只说了金属"}]},
        "targets": {"fundamentalHz": 1200, "pitchMotion": "falling",
                    "spectrum": {"lowHz": 200, "highHz": 12000},
                    "attackMs": 2, "decayMs": 700,
                    "randomness": {"kind": "seeded", "seed": 7}},
        "layers": [
            {"layerId": "impact", "name": "冲击瞬态", "role": "短促宽频能量",
             "candidateModules": ["anae.noise-burst@0.1.0"],
             "nodes": [{"nodeId": "impact-burst", "moduleId": "anae.noise-burst",
                        "moduleVersion": "0.1.0",
                        "parameters": {"duration": 0.012}}],
             "relations": [{"layerId": "ring", "kind": "feeds"}]},
            {"layerId": "ring", "name": "金属共振", "role": "非谐波模态共振",
             "nodes": [{"nodeId": "metal-low", "moduleId": "anae.modal-resonator",
                        "moduleVersion": "0.1.0",
                        "parameters": {"frequency": 420, "decay": 0.5,
                                       "gain": 0.7}}],
             "sharedNodeIds": ["metal-out"]},
        ],
        "sharedNodes": [{"nodeId": "metal-out", "moduleId": "anae.gain",
                         "moduleVersion": "0.1.0", "parameters": {"gain": 0.6},
                         "envelopes": {"gain": [
                             {"timeSeconds": 0.0, "value": 0.9},
                             {"timeSeconds": 1.2, "value": 0.0}]}}],
        "connections": [
            {"connectionId": "burst-low",
             "from": {"nodeId": "impact-burst", "portId": "audioOut"},
             "to": {"nodeId": "metal-low", "portId": "audioIn"}},
            {"connectionId": "low-out",
             "from": {"nodeId": "metal-low", "portId": "audioOut"},
             "to": {"nodeId": "metal-out", "portId": "audioIn"}},
        ],
        "output": {"nodeId": "metal-out", "portId": "audioOut"},
        "timeline": [
            {"stageId": "hit", "label": "撞击", "startSeconds": 0.0,
             "endSeconds": 0.05, "layerIds": ["impact"]},
            {"stageId": "ring", "label": "余振", "startSeconds": 0.05,
             "endSeconds": 1.4, "layerIds": ["ring"]},
        ],
        "constraints": {"hard": ["必须有明显瞬态"], "soft": ["更清脆"]},
    }


def engine_plan() -> dict:
    return {
        "schemaVersion": "1.0",
        "intent": {"summary": "随 RPM 变化的引擎声", "designType": "procedural",
                   "sources": ["engine"]},
        "layers": [{"layerId": "power-base", "name": "动力基音",
                    "role": "低频动力基音",
                    "nodes": [{"nodeId": "engine-saw", "moduleId": "anae.sawtooth",
                               "moduleVersion": "0.1.0",
                               "parameters": {"frequency": 60}}]}],
        "connections": [],
        "output": {"nodeId": "engine-saw", "portId": "audioOut"},
        "controls": [
            {"controlId": "rpm", "label": "RPM", "kind": "continuous",
             "unit": "rpm", "minimum": 700, "maximum": 7000, "default": 900,
             "smoothingMs": 120, "mappingText": "基频随 RPM 上升",
             "affectsLayerIds": ["power-base"]},
            {"controlId": "load", "label": "Load", "kind": "continuous",
             "minimum": 0, "maximum": 1, "default": 0.2},
        ],
        "procedural": {
            "continuous": True, "previewSeconds": 5.0,
            "previewConditions": [{"controlId": "rpm", "value": 3000}],
            "states": [{"stateId": "idle", "label": "怠速"},
                       {"stateId": "accel", "label": "加速"}],
            "transitions": [{"from": "idle", "to": "accel", "seconds": 0.8}],
            "events": [{"eventId": "rev", "label": "轰油门", "controlId": "rpm",
                        "description": "短时提高转速"}],
            "random": {"kind": "seeded", "seed": 11},
        },
    }


def codes_of(error: soundplan.SoundPlanError) -> set:
    return {item["code"] for item in error.diagnostics}


class ValidatePlanTest(unittest.TestCase):
    def assert_rejected(self, mutate, expected_code: str) -> soundplan.SoundPlanError:
        plan = metal_plan()
        mutate(plan)
        with self.assertRaises(soundplan.SoundPlanError) as caught:
            soundplan.validate_plan(plan, catalog=CATALOG)
        self.assertIn(expected_code, codes_of(caught.exception),
                      caught.exception.diagnostics)
        return caught.exception

    # -- happy paths ----------------------------------------------------

    def test_canonical_oneshot_plan_is_accepted(self) -> None:
        plan = soundplan.validate_plan(metal_plan(), catalog=CATALOG)
        self.assertEqual(plan["schemaVersion"], "1.0")
        self.assertEqual([layer["layerId"] for layer in plan["layers"]],
                         ["impact", "ring"])
        self.assertEqual(plan["sharedNodes"][0]["nodeId"], "metal-out")
        self.assertEqual(plan["output"], {"nodeId": "metal-out",
                                          "portId": "audioOut"})
        self.assertEqual(len(plan["timeline"]), 2)
        # Host-owned fields are never taken from the model.
        for key in ("planId", "planRevision", "status", "project", "mapping"):
            self.assertNotIn(key, plan)

    def test_canonical_procedural_plan_is_accepted(self) -> None:
        plan = soundplan.validate_plan(engine_plan(), catalog=CATALOG)
        self.assertEqual(plan["intent"]["designType"], "procedural")
        self.assertEqual([control["controlId"] for control in plan["controls"]],
                         ["rpm", "load"])
        self.assertEqual(plan["procedural"]["previewSeconds"], 5.0)
        self.assertEqual(plan["procedural"]["states"][0]["stateId"], "idle")

    def test_model_supplied_identity_is_dropped(self) -> None:
        plan = metal_plan()
        plan.update({"planId": "plan-ffffffffffffffff", "planRevision": 99,
                     "status": "applied", "project": {"sessionId": "spoof"},
                     "draftId": "draft-spoof", "appliedRevision": 12})
        canonical = soundplan.validate_plan(plan, catalog=CATALOG)
        self.assertNotIn("planId", canonical)
        self.assertNotIn("status", canonical)
        self.assertNotIn("draftId", canonical)

    # -- shape and enums ------------------------------------------------

    def test_unsupported_schema_version_is_not_repairable(self) -> None:
        error = self.assert_rejected(
            lambda plan: plan.update({"schemaVersion": "2.0"}),
            "PLAN_UNSUPPORTED_VERSION")
        self.assertFalse(any(item["repairable"] for item in error.diagnostics))

    def test_unknown_field_is_rejected(self) -> None:
        self.assert_rejected(lambda plan: plan["intent"].update({"secret": 1}),
                             "PLAN_INVALID")
        self.assert_rejected(lambda plan: plan.update({"keywords": ["metal"]}),
                             "PLAN_INVALID")

    def test_unknown_enum_values_are_rejected(self) -> None:
        self.assert_rejected(lambda plan: plan["intent"].update(
            {"designType": "loop"}), "PLAN_INVALID")
        self.assert_rejected(lambda plan: plan["targets"].update(
            {"pitchMotion": "up"}), "PLAN_INVALID")
        self.assert_rejected(lambda plan: plan["layers"][0]["relations"][0].update(
            {"kind": "depends-on"}), "PLAN_INVALID")

    def test_missing_layers_is_rejected(self) -> None:
        self.assert_rejected(lambda plan: plan.pop("layers"), "PLAN_INVALID")

    # -- numbers, units, ranges ----------------------------------------

    def test_non_finite_numbers_are_rejected(self) -> None:
        self.assert_rejected(lambda plan: plan["targets"].update(
            {"fundamentalHz": float("inf")}), "PLAN_INVALID")
        self.assert_rejected(lambda plan: plan["layers"][0]["nodes"][0]["parameters"]
                             .update({"duration": float("nan")}), "PLAN_INVALID")

    def test_boolean_is_not_a_number(self) -> None:
        self.assert_rejected(lambda plan: plan["targets"].update(
            {"fundamentalHz": True}), "PLAN_INVALID")

    def test_out_of_range_values_are_rejected_with_the_range_in_the_message(self) -> None:
        error = self.assert_rejected(
            lambda plan: plan["layers"][1]["nodes"][0]["parameters"].update(
                {"frequency": 9000}), "PLAN_INVALID")
        message = " ".join(item["message"] for item in error.diagnostics)
        self.assertIn("2000", message)

        self.assert_rejected(lambda plan: plan["targets"].update(
            {"fundamentalHz": 19}), "PLAN_INVALID")
        self.assert_rejected(lambda plan: plan["targets"].update(
            {"peakDbfs": -61}), "PLAN_INVALID")
        self.assert_rejected(lambda plan: plan["targets"].update(
            {"attackMs": -1}), "PLAN_INVALID")
        self.assert_rejected(lambda plan: plan.update({"timeline": [
            {"stageId": "late", "label": "超出", "startSeconds": 2.0,
             "endSeconds": 9.0}]}), "PLAN_INVALID")

    def test_inverted_band_is_rejected(self) -> None:
        self.assert_rejected(lambda plan: plan["targets"]["spectrum"].update(
            {"lowHz": 9000, "highHz": 200}), "PLAN_INVALID")
        self.assert_rejected(lambda plan: plan["layers"][0].update(
            {"spectrumHz": {"lowHz": 4000, "highHz": 1000}}), "PLAN_INVALID")

    # -- budget ---------------------------------------------------------

    def test_too_many_layers_is_over_budget(self) -> None:
        def mutate(plan):
            plan["layers"] = [dict(plan["layers"][0],
                                   layerId=f"layer-{index}") for index in range(9)]
        self.assert_rejected(mutate, "PLAN_OVER_BUDGET")

    def test_too_many_nodes_is_over_budget(self) -> None:
        def mutate(plan):
            nodes = [{"nodeId": f"sine-{index}", "moduleId": "anae.sine",
                      "moduleVersion": "0.1.0",
                      "parameters": {"frequency": 440}} for index in range(13)]
            plan["layers"][0]["nodes"] = nodes
        self.assert_rejected(mutate, "PLAN_OVER_BUDGET")

    def test_too_many_connections_is_over_budget(self) -> None:
        def mutate(plan):
            plan["connections"] = [
                {"connectionId": f"wire-{index}",
                 "from": {"nodeId": "metal-low", "portId": "audioOut"},
                 "to": {"nodeId": "metal-out", "portId": "audioIn"}}
                for index in range(57)]
        self.assert_rejected(mutate, "PLAN_OVER_BUDGET")

    def test_envelope_point_limit_is_enforced(self) -> None:
        def mutate(plan):
            plan["sharedNodes"][0]["envelopes"]["gain"] = [
                {"timeSeconds": index * 0.01, "value": 0.5} for index in range(33)]
        self.assert_rejected(mutate, "PLAN_OVER_BUDGET")

    # -- uniqueness -----------------------------------------------------

    def test_duplicate_ids_are_rejected(self) -> None:
        self.assert_rejected(lambda plan: plan["layers"].append(
            dict(plan["layers"][0])), "PLAN_DUPLICATE_LAYER")
        self.assert_rejected(lambda plan: plan["layers"][1]["nodes"].append(
            {"nodeId": "impact-burst", "moduleId": "anae.sine",
             "moduleVersion": "0.1.0", "parameters": {}}),
            "PLAN_DUPLICATE_NODE")
        self.assert_rejected(lambda plan: plan["layers"][1]["nodes"].append(
            {"nodeId": "metal-out", "moduleId": "anae.gain",
             "moduleVersion": "0.1.0", "parameters": {}}),
            "PLAN_DUPLICATE_NODE")
        self.assert_rejected(lambda plan: plan["connections"].append(
            dict(plan["connections"][0])), "PLAN_DUPLICATE_CONNECTION")
        self.assert_rejected(lambda plan: plan.update({"timeline": [
            {"stageId": "dup", "label": "a", "startSeconds": 0.0},
            {"stageId": "dup", "label": "b", "startSeconds": 0.1}]}),
            "PLAN_DUPLICATE_STAGE")

    # -- modules, parameters, ports ------------------------------------

    def test_unknown_module_and_version_are_rejected(self) -> None:
        self.assert_rejected(lambda plan: plan["layers"][1]["nodes"][0].update(
            {"moduleId": "anae.does-not-exist"}), "PLAN_UNKNOWN_MODULE")
        self.assert_rejected(lambda plan: plan["layers"][1]["nodes"][0].update(
            {"moduleVersion": "9.9.9"}), "PLAN_UNKNOWN_MODULE")
        self.assert_rejected(lambda plan: plan["layers"][0].update(
            {"candidateModules": ["anae.ghost@0.1.0"]}), "PLAN_UNKNOWN_MODULE")

    def test_unknown_parameter_is_rejected(self) -> None:
        self.assert_rejected(lambda plan: plan["layers"][1]["nodes"][0]["parameters"]
                             .update({"warmth": 3}), "PLAN_UNKNOWN_PARAMETER")

    def test_envelope_on_non_automatable_parameter_is_rejected(self) -> None:
        self.assert_rejected(lambda plan: plan["layers"][1]["nodes"][0].update(
            {"envelopes": {"decay": [{"timeSeconds": 0, "value": 0.5}]}}),
            "PLAN_NOT_AUTOMATABLE")

    def test_envelope_time_must_increase(self) -> None:
        self.assert_rejected(lambda plan: plan["sharedNodes"][0].update(
            {"envelopes": {"gain": [{"timeSeconds": 0.5, "value": 0.2},
                                    {"timeSeconds": 0.2, "value": 0.1}]}}),
            "PLAN_INVALID")

    def test_envelope_value_must_stay_in_range(self) -> None:
        self.assert_rejected(lambda plan: plan["sharedNodes"][0].update(
            {"envelopes": {"gain": [{"timeSeconds": 0.0, "value": 4.0}]}}),
            "PLAN_INVALID")

    def test_unknown_ports_are_rejected(self) -> None:
        self.assert_rejected(lambda plan: plan["connections"][0]["from"].update(
            {"portId": "nope"}), "PLAN_UNKNOWN_PORT")
        self.assert_rejected(lambda plan: plan["output"].update(
            {"portId": "audioIn"}), "PLAN_UNKNOWN_PORT")

    # -- references -----------------------------------------------------

    def test_dangling_references_are_rejected(self) -> None:
        self.assert_rejected(lambda plan: plan["layers"][0]["relations"].append(
            {"layerId": "ghost", "kind": "feeds"}), "PLAN_UNKNOWN_REFERENCE")
        self.assert_rejected(lambda plan: plan["layers"][1].update(
            {"sharedNodeIds": ["nowhere"]}), "PLAN_UNKNOWN_REFERENCE")
        self.assert_rejected(lambda plan: plan.update({"timeline": [
            {"stageId": "stage-x", "label": "x", "startSeconds": 0.0,
             "layerIds": ["ghost"]}]}), "PLAN_UNKNOWN_REFERENCE")
        self.assert_rejected(lambda plan: plan["connections"][0]["to"].update(
            {"nodeId": "ghost"}), "PLAN_UNKNOWN_REFERENCE")

    def test_procedural_reference_rules(self) -> None:
        plan = engine_plan()

        def bad_condition(candidate):
            candidate["procedural"]["previewConditions"] = [
                {"controlId": "ghost", "value": 1}]
        plan_copy = json.loads(json.dumps(plan))
        bad_condition(plan_copy)
        with self.assertRaises(soundplan.SoundPlanError) as caught:
            soundplan.validate_plan(plan_copy, catalog=CATALOG)
        self.assertIn("PLAN_UNKNOWN_REFERENCE", codes_of(caught.exception))

        plan_copy = json.loads(json.dumps(plan))
        plan_copy["procedural"]["transitions"] = [
            {"from": "idle", "to": "warp", "seconds": 1}]
        with self.assertRaises(soundplan.SoundPlanError) as caught:
            soundplan.validate_plan(plan_copy, catalog=CATALOG)
        self.assertIn("PLAN_UNKNOWN_REFERENCE", codes_of(caught.exception))

        plan_copy = json.loads(json.dumps(plan))
        plan_copy["controls"][0]["affectsLayerIds"] = ["ghost"]
        with self.assertRaises(soundplan.SoundPlanError) as caught:
            soundplan.validate_plan(plan_copy, catalog=CATALOG)
        self.assertIn("PLAN_UNKNOWN_REFERENCE", codes_of(caught.exception))

    def test_self_relation_is_rejected(self) -> None:
        self.assert_rejected(lambda plan: plan["layers"][0]["relations"].append(
            {"layerId": "impact", "kind": "feeds"}), "PLAN_INVALID")

    # -- design type rules ---------------------------------------------

    def test_procedural_requires_controls_and_procedural_block(self) -> None:
        plan = engine_plan()
        plan["intent"]["designType"] = "procedural"
        plan.pop("controls")
        with self.assertRaises(soundplan.SoundPlanError) as caught:
            soundplan.validate_plan(plan, catalog=CATALOG)
        self.assertIn("PLAN_INVALID", codes_of(caught.exception))

        plan = engine_plan()
        plan.pop("procedural")
        with self.assertRaises(soundplan.SoundPlanError) as caught:
            soundplan.validate_plan(plan, catalog=CATALOG)
        self.assertIn("PLAN_INVALID", codes_of(caught.exception))

    def test_oneshot_with_controls_is_rejected(self) -> None:
        plan = metal_plan()
        plan["controls"] = [{"controlId": "rpm", "label": "RPM",
                             "kind": "continuous", "minimum": 0, "maximum": 1}]
        with self.assertRaises(soundplan.SoundPlanError) as caught:
            soundplan.validate_plan(plan, catalog=CATALOG)
        self.assertIn("PLAN_INVALID", codes_of(caught.exception))

    def test_control_range_and_default_are_checked(self) -> None:
        plan = engine_plan()
        plan["controls"][0]["minimum"] = 7000
        plan["controls"][0]["maximum"] = 700
        with self.assertRaises(soundplan.SoundPlanError):
            soundplan.validate_plan(plan, catalog=CATALOG)
        plan = engine_plan()
        plan["controls"][0]["default"] = 99999
        with self.assertRaises(soundplan.SoundPlanError):
            soundplan.validate_plan(plan, catalog=CATALOG)

    # -- locks ----------------------------------------------------------

    def test_locked_nodes_and_layers_are_refused(self) -> None:
        graph = {"nodes": [{"id": "metal-out", "locked": True}],
                 "layers": [{"id": "main", "locked": False}],
                 "connections": [], "output": None}
        with self.assertRaises(soundplan.SoundPlanError) as caught:
            soundplan.validate_plan(metal_plan(), catalog=CATALOG, graph=graph)
        self.assertIn("PLAN_LOCKED", codes_of(caught.exception))

        graph = {"nodes": [], "layers": [{"id": "main", "locked": True}],
                 "connections": [], "output": None}
        with self.assertRaises(soundplan.SoundPlanError) as caught:
            soundplan.validate_plan(metal_plan(), catalog=CATALOG, graph=graph)
        self.assertIn("PLAN_LOCKED", codes_of(caught.exception))
        self.assertFalse(any(item["repairable"]
                             for item in caught.exception.diagnostics))

    def test_m3_05b_plan_reusing_an_existing_node_id_is_a_repairable_conflict(self) -> None:
        body = metal_plan()
        node_id = body["layers"][0]["nodes"][0]["nodeId"]
        graph = {"nodes": [{"id": node_id, "moduleId": "anae.sine",
                            "moduleVersion": "0.1.0", "layerId": "main"}],
                 "layers": [{"id": "main", "locked": False}],
                 "connections": [], "output": None}
        with self.assertRaises(soundplan.SoundPlanError) as caught:
            soundplan.validate_plan(body, catalog=CATALOG, graph=graph)
        codes = codes_of(caught.exception)
        self.assertIn("PLAN_NODE_ID_CONFLICT", codes)
        conflict = next(item for item in caught.exception.diagnostics
                        if item["code"] == "PLAN_NODE_ID_CONFLICT")
        self.assertTrue(conflict["repairable"])
        self.assertIn(node_id, conflict["message"])


class ProjectionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.plan = soundplan.validate_plan(metal_plan(), catalog=CATALOG)

    def test_projection_uses_only_whitelisted_operations(self) -> None:
        operations = soundplan.plan_operations(self.plan)
        kinds = {operation["type"] for operation in operations}
        self.assertTrue(kinds <= set(("node.add", "connection.add",
                                      "parameter.set", "envelope.set",
                                      "timeline.add", "output.set")), kinds)
        self.assertLessEqual(len(operations), 128)
        self.assertEqual(operations[-1]["type"], "output.set")

    def test_projection_is_deterministic_and_budget_bounded(self) -> None:
        first = soundplan.plan_operations(self.plan)
        second = soundplan.plan_operations(self.plan)
        self.assertEqual(first, second)
        # Worst case still fits one batch: 40 + 56 + 24 + 1 = 121 operations.
        self.assertLessEqual(
            soundplan.MAX_NODES_TOTAL + soundplan.MAX_CONNECTIONS
            + soundplan.MAX_ENVELOPES + 1, soundplan.MAX_PROJECTED_OPERATIONS)

    def test_conformance_accepts_the_projection(self) -> None:
        operations = soundplan.plan_operations(self.plan)
        self.assertEqual(soundplan.check_operation_conformance(self.plan, operations), [])

    def test_conformance_reports_missing_structure(self) -> None:
        operations = soundplan.plan_operations(self.plan)
        without_node = [operation for operation in operations
                        if operation.get("node", {}).get("id") != "metal-low"]
        codes = {item["code"] for item in
                 soundplan.check_operation_conformance(self.plan, without_node)}
        self.assertIn("PLAN_NODE_MISSING", codes)

        without_envelope = [operation for operation in operations
                            if operation["type"] != "envelope.set"]
        codes = {item["code"] for item in
                 soundplan.check_operation_conformance(self.plan, without_envelope)}
        self.assertIn("PLAN_ENVELOPE_MISSING", codes)

        changed = json.loads(json.dumps(operations))
        for operation in changed:
            if operation.get("node", {}).get("id") == "metal-low":
                operation["node"]["parameters"]["frequency"] = 500
        codes = {item["code"] for item in
                 soundplan.check_operation_conformance(self.plan, changed)}
        self.assertIn("PLAN_PARAMETER_MISMATCH", codes)

        drop_output = [operation for operation in operations
                       if operation["type"] != "output.set"]
        codes = {item["code"] for item in
                 soundplan.check_operation_conformance(self.plan, drop_output)}
        self.assertIn("PLAN_OUTPUT_MISSING", codes)

    def test_extra_helper_nodes_do_not_fail_conformance(self) -> None:
        operations = soundplan.plan_operations(self.plan) + [
            {"type": "node.add", "node": {"id": "helper-gain",
                                          "moduleId": "anae.gain",
                                          "moduleVersion": "0.1.0",
                                          "parameters": {"gain": 0.5}}}]
        self.assertEqual(soundplan.check_operation_conformance(self.plan, operations), [])

    def test_coverage_counts_planned_nodes(self) -> None:
        operations = soundplan.plan_operations(self.plan)
        present, total = soundplan.planned_node_coverage(self.plan, operations)
        self.assertEqual((present, total), (3, 3))
        only_one = [operation for operation in operations
                    if operation.get("node", {}).get("id") == "metal-low"]
        self.assertEqual(soundplan.planned_node_coverage(self.plan, only_one), (1, 3))
        unrelated = [{"type": "node.add", "node": {"id": "cheap", "moduleId": "anae.sine",
                                                  "moduleVersion": "0.1.0"}}]
        self.assertEqual(soundplan.planned_node_coverage(self.plan, unrelated), (0, 3))


class MappingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.plan = soundplan.validate_plan(metal_plan(), catalog=CATALOG)
        self.graph = {
            "revision": 7,
            "nodes": [
                {"id": "impact-burst", "moduleId": "anae.noise-burst",
                 "moduleVersion": "0.1.0", "parameters": {"duration": 0.012}},
                {"id": "metal-low", "moduleId": "anae.modal-resonator",
                 "moduleVersion": "0.1.0",
                 "parameters": {"frequency": 420, "decay": 0.5, "gain": 0.7}},
                {"id": "metal-out", "moduleId": "anae.gain",
                 "moduleVersion": "0.1.0", "parameters": {"gain": 0.6},
                 "envelopes": {"gain": [{"timeSeconds": 0.0, "value": 0.9},
                                        {"timeSeconds": 1.2, "value": 0.0}]}},
            ],
            "connections": [
                {"id": "burst-low",
                 "from": {"nodeId": "impact-burst", "portId": "audioOut"},
                 "to": {"nodeId": "metal-low", "portId": "audioIn"}},
                {"id": "low-out",
                 "from": {"nodeId": "metal-low", "portId": "audioOut"},
                 "to": {"nodeId": "metal-out", "portId": "audioIn"}},
            ],
            "output": {"nodeId": "metal-out", "portId": "audioOut"},
        }

    def test_full_build_is_implemented(self) -> None:
        mapping = soundplan.map_plan_to_graph(self.plan, self.graph, draft_id="draft-1")
        self.assertEqual(mapping["summary"],
                         {"implemented": 2, "partial": 0, "missing": 0,
                          "unsupported": 0, "total": 2})
        self.assertEqual(mapping["graphRevision"], 7)
        self.assertEqual(mapping["draftId"], "draft-1")
        first = mapping["layers"][0]
        self.assertTrue(first["outputPath"])
        self.assertEqual(first["nodeIds"], ["impact-burst"])
        self.assertEqual(first["connectionIds"], ["burst-low"])
        self.assertTrue(all(target["status"] == "matched"
                            for layer in mapping["layers"]
                            for target in layer["parameterTargets"]))

    def test_missing_nodes_make_a_layer_missing(self) -> None:
        graph = json.loads(json.dumps(self.graph))
        graph["nodes"] = [node for node in graph["nodes"]
                          if node["id"] != "metal-low"]
        graph["connections"] = []
        mapping = soundplan.map_plan_to_graph(self.plan, graph)
        statuses = {layer["layerId"]: layer["status"] for layer in mapping["layers"]}
        self.assertEqual(statuses["ring"], "missing")
        self.assertEqual(mapping["layers"][1]["missingNodeIds"], ["metal-low"])

    def test_changed_parameter_is_partial_with_the_real_values(self) -> None:
        graph = json.loads(json.dumps(self.graph))
        graph["nodes"][1]["parameters"]["frequency"] = 500
        mapping = soundplan.map_plan_to_graph(self.plan, graph)
        ring = next(layer for layer in mapping["layers"]
                    if layer["layerId"] == "ring")
        self.assertEqual(ring["status"], "partial")
        target = next(item for item in ring["parameterTargets"]
                      if item["parameterId"] == "frequency")
        self.assertEqual(target["plannedValue"], 420)
        self.assertEqual(target["actualValue"], 500)
        self.assertEqual(target["status"], "mismatched")

    def test_unwired_node_is_partial(self) -> None:
        graph = json.loads(json.dumps(self.graph))
        graph["connections"] = [item for item in graph["connections"]
                                if item["id"] != "burst-low"]
        graph["output"] = {"nodeId": "metal-low", "portId": "audioOut"}
        mapping = soundplan.map_plan_to_graph(self.plan, graph)
        impact = next(layer for layer in mapping["layers"]
                      if layer["layerId"] == "impact")
        self.assertNotEqual(impact["status"], "implemented")
        self.assertFalse(impact["outputPath"])

    def test_mapping_reports_extra_nodes(self) -> None:
        graph = json.loads(json.dumps(self.graph))
        graph["nodes"].append({"id": "helper-gain", "moduleId": "anae.gain",
                               "moduleVersion": "0.1.0", "parameters": {}})
        mapping = soundplan.map_plan_to_graph(self.plan, graph)
        self.assertIn("helper-gain", mapping["unmappedNodeIds"])

    def test_controls_are_never_claimed_as_wired(self) -> None:
        plan = soundplan.validate_plan(engine_plan(), catalog=CATALOG)
        graph = {"revision": 1,
                 "nodes": [{"id": "engine-saw", "moduleId": "anae.sawtooth",
                            "moduleVersion": "0.1.0",
                            "parameters": {"frequency": 60}}],
                 "connections": [],
                 "output": {"nodeId": "engine-saw", "portId": "audioOut"}}
        mapping = soundplan.map_plan_to_graph(plan, graph)
        self.assertEqual([control["status"] for control in mapping["controls"]],
                         ["unsupported", "unsupported"])
        self.assertTrue(all(control["reason"] for control in mapping["controls"]))


class SupportTest(unittest.TestCase):
    def test_capability_support_states_the_real_limits(self) -> None:
        plan = soundplan.validate_plan(engine_plan(), catalog=CATALOG)
        support = soundplan.capability_support(plan)
        features = support["features"]
        self.assertEqual(features["parameterEnvelopes"]["support"], "wired")
        self.assertEqual(features["externalContinuousControls"]["support"],
                         "unsupported")
        self.assertEqual(features["stateTransitions"]["support"], "unsupported")
        self.assertEqual(features["internalModulation"]["support"], "partial")
        unsupported = {item["feature"] for item in support["unsupported"]}
        self.assertIn("externalContinuousControls", unsupported)
        self.assertIn("stateTransitions", unsupported)
        self.assertIn("deterministicSeed", unsupported)

    def test_support_downgrades_layer_claims(self) -> None:
        plan = soundplan.validate_plan(engine_plan(), catalog=CATALOG)
        plan["layers"].append({"layerId": "prose-only", "name": "只有文字",
                               "role": "没有候选节点的声层",
                               "support": "wired"})
        plan = soundplan.apply_support_to_layers(plan)
        statuses = {layer["layerId"]: layer.get("support")
                    for layer in plan["layers"]}
        self.assertEqual(statuses["power-base"], "wired")
        self.assertEqual(statuses["prose-only"], "partial")
        self.assertEqual(plan["controls"][0]["support"], "unsupported")
        self.assertTrue(plan["controls"][0]["supportReason"])

    def test_models_cannot_raise_support(self) -> None:
        plan = soundplan.validate_plan(metal_plan(), catalog=CATALOG)
        plan["layers"][0]["support"] = "wired"
        plan = soundplan.apply_support_to_layers(plan)
        self.assertEqual(plan["layers"][0]["support"], "wired")


class HostIdentityTest(unittest.TestCase):
    def test_identity_is_written_by_the_host(self) -> None:
        canonical = soundplan.validate_plan(metal_plan(), catalog=CATALOG)
        bound = soundplan.bind_host_identity(
            canonical,
            identity={"planId": "plan-0123456789abcdef", "createdAt":
                      "2026-12-14T00:00:00.000Z", "status": "validated",
                      "sessionId": "s-1", "graphId": "g-1", "fileName": "a.soundgraph",
                      "conversationId": "c-1", "requestId": "req-1",
                      "taskId": "draft-task-1", "runId": None,
                      "baseGraphRevision": 4, "baseDefinitionRevision": 0,
                      "draftId": None, "appliedRevision": None, "appliedAt": None},
            model={"model": "m", "provider": "p", "route": "plan",
                   "latencyMs": 12, "usage": {"totalTokens": 5}})
        self.assertEqual(bound["planId"], "plan-0123456789abcdef")
        self.assertEqual(bound["planRevision"], 1)
        self.assertEqual(bound["status"], "validated")
        self.assertEqual(bound["project"], {"sessionId": "s-1", "graphId": "g-1",
                                           "fileName": "a.soundgraph"})
        self.assertEqual(bound["baseGraphRevision"], 4)
        self.assertEqual(bound["model"]["route"], "plan")
        self.assertIn("support", bound)
        # A different revision number yields a new plan revision, same plan.
        again = soundplan.bind_host_identity(
            canonical, identity={"planId": "plan-0123456789abcdef",
                                 "createdAt": "2026-12-14T00:00:00.000Z"},
            plan_revision=2)
        self.assertEqual(again["planRevision"], 2)


class ReplyParsingTest(unittest.TestCase):
    def test_plain_json_reply(self) -> None:
        reply = planning.parse_plan_reply(json.dumps(
            {"summary": "金属", "plan": metal_plan()}, ensure_ascii=False))
        self.assertEqual(reply["summary"], "金属")
        self.assertEqual(reply["plan"]["schemaVersion"], "1.0")

    def test_fenced_reply_is_accepted(self) -> None:
        body = json.dumps({"summary": "x", "plan": metal_plan()}, ensure_ascii=False)
        reply = planning.parse_plan_reply("```json\n" + body + "\n```")
        self.assertEqual(reply["plan"]["layers"][0]["layerId"], "impact")

    def test_prose_around_one_object_is_tolerated(self) -> None:
        body = json.dumps({"summary": "x", "plan": metal_plan()}, ensure_ascii=False)
        reply = planning.parse_plan_reply("好的，这是计划：\n" + body + "\n希望有帮助。")
        self.assertEqual(reply["summary"], "x")

    def test_plan_body_without_wrapper_is_accepted(self) -> None:
        reply = planning.parse_plan_reply(json.dumps(metal_plan(), ensure_ascii=False))
        self.assertEqual(reply["plan"]["intent"]["summary"], "清脆金属碰撞")

    def test_operations_envelope_alone_is_not_a_plan(self) -> None:
        with self.assertRaises(planning.PlanningError):
            planning.parse_plan_reply(json.dumps({"summary": "x", "operations": []}))

    def test_prose_without_json_is_rejected(self) -> None:
        with self.assertRaises(planning.PlanningError):
            planning.parse_plan_reply("这是一段关于金属碰撞的解释，没有 JSON。")

    def test_missing_schema_version_is_defaulted_then_validated(self) -> None:
        body = metal_plan()
        body.pop("schemaVersion")
        reply = planning.parse_plan_reply(json.dumps(
            {"summary": "x", "plan": body}, ensure_ascii=False))
        self.assertEqual(reply["plan"]["schemaVersion"], soundplan.SCHEMA_VERSION)

    def test_wrong_version_survives_parsing_and_fails_validation(self) -> None:
        body = dict(metal_plan(), schemaVersion="9.9")
        reply = planning.parse_plan_reply(json.dumps(
            {"summary": "x", "plan": body}, ensure_ascii=False))
        with self.assertRaises(soundplan.SoundPlanError) as caught:
            soundplan.validate_plan(reply["plan"], catalog=CATALOG)
        self.assertIn("PLAN_UNSUPPORTED_VERSION", codes_of(caught.exception))


class PromptTest(unittest.TestCase):
    def test_plan_prompt_carries_catalog_and_real_capabilities(self) -> None:
        messages = planning.build_plan_prompt(
            "做一声金属碰撞",
            [{"id": "anae.noise-burst", "version": "0.1.0",
              "description": "One short seeded noise impulse",
              "inputs": [], "outputs": [{"id": "audioOut", "kind": "audio"}],
              "parameters": [{"id": "duration", "unit": "s", "minimum": 0.005,
                              "maximum": 0.08, "default": 0.02,
                              "automatable": False}]}],
            {"graphId": "g", "revision": 1, "layers": [{"id": "main", "name": "main",
                                                        "locked": False}],
             "nodes": [], "connections": [], "output": None})
        self.assertEqual(len(messages), 2)
        self.assertIn("ANAE-TASK:sound-plan", messages[0]["content"])
        text = messages[1]["content"]
        self.assertIn("anae.noise-burst", text)
        self.assertIn("duration", text)
        self.assertIn("automatable", text)
        self.assertIn("externalContinuousControls", messages[0]["content"])
        self.assertIn("unsupported", messages[0]["content"])

    def test_plan_prompt_rejects_empty_and_overlong_instructions(self) -> None:
        with self.assertRaises(planning.PlanningError):
            planning.build_plan_prompt("   ", [], {})
        with self.assertRaises(planning.PlanningError):
            planning.build_plan_prompt("x" * 4_001, [], {})

    def test_m3_05b_plan_prompt_has_exact_field_guide_and_catalog_ranges(self) -> None:
        catalog = [{"id": "anae.modal-resonator", "version": "0.1.0",
                    "description": "Modal resonator", "inputs": [], "outputs": [],
                    "parameters": [
                        {"id": "frequency", "unit": "Hz", "minimum": 40,
                         "maximum": 2000, "default": 440, "automatable": True},
                        {"id": "decay", "unit": "s", "minimum": 0.05,
                         "maximum": 1.2, "default": 0.4, "automatable": True}]}]
        messages = planning.build_plan_prompt(
            "做一声金属碰撞", catalog,
            {"graphId": "g", "revision": 1, "layers": [{"id": "main"}],
             "nodes": [], "connections": [], "output": None})
        text = messages[1]["content"]
        self.assertIn("SoundPlan 最小字段表", text)
        self.assertIn("禁止出现：id、type、params", text)
        self.assertIn("合法形状示例", text)
        self.assertIn("nodeId", text)
        self.assertIn("sharedNodes", text)
        self.assertIn("目录参数范围摘要", text)
        self.assertIn("frequency 40–2000 Hz", text)
        self.assertIn("decay 0.05–1.2 s", text)
        self.assertIn("没有音高的噪声/瞬态层可以**整个省略** pitch", text)
        self.assertIn("不能引用自己", text)
        self.assertIn("layerId 必须是本计划 layers 中声明的**其他**逻辑声层", text)
        # The generation prompt separately names the real graph layer ids.
        plan = soundplan.validate_plan(metal_plan(), catalog=CATALOG)
        plan = soundplan.apply_support_to_layers(plan)
        generation = planning.build_generation_prompt(
            "做一声金属碰撞", [], {"graphId": "g", "revision": 1,
                                   "layers": [{"id": "main"}],
                                   "nodes": [{"id": "sine-1"}, {"id": "keep-me"}],
                                   "connections": [], "output": None}, plan)
        gen_text = generation[1]["content"]
        self.assertIn("当前工程的真实 layer id", gen_text)
        self.assertIn('["main"]', gen_text)
        self.assertIn("node.add.layerId", gen_text)
        self.assertIn("当前工程已有节点 id", gen_text)
        self.assertIn('["sine-1", "keep-me"]', gen_text)
        self.assertIn("禁止**再对这些 id 写 node.add", gen_text)

    def test_m3_05b_edit_prompt_has_host_shared_path_hint(self) -> None:
        graph = {
            "nodes": [{"id": n, "moduleId": "x", "moduleVersion": "0.1.0",
                       "layerId": "main", "parameters": {}} for n in
                      ("impact-burst", "metal-high", "metal-low", "metal-mix", "metal-out")],
            "layers": [{"id": "main", "locked": False}],
            "connections": [
                {"id": "w1", "from": {"nodeId": "impact-burst", "portId": "audioOut"},
                 "to": {"nodeId": "metal-high", "portId": "audioIn"}},
                {"id": "w2", "from": {"nodeId": "impact-burst", "portId": "audioOut"},
                 "to": {"nodeId": "metal-low", "portId": "audioIn"}},
                {"id": "w3", "from": {"nodeId": "metal-high", "portId": "audioOut"},
                 "to": {"nodeId": "metal-mix", "portId": "in1"}},
                {"id": "w4", "from": {"nodeId": "metal-low", "portId": "audioOut"},
                 "to": {"nodeId": "metal-mix", "portId": "in2"}},
                {"id": "w5", "from": {"nodeId": "metal-mix", "portId": "audioOut"},
                 "to": {"nodeId": "metal-out", "portId": "audioIn"}},
            ],
            "output": {"nodeId": "metal-out", "portId": "audioOut"},
        }
        applied = {"mapping": {"layers": [
            {"layerId": "impact-transient", "nodeIds": ["impact-burst"]},
            {"layerId": "metal-high", "nodeIds": ["metal-high"]},
            {"layerId": "metal-low", "nodeIds": ["metal-low"]},
        ]}}
        requirements = planning.shared_impact_requirements(graph, applied)
        self.assertEqual(requirements.get("metal-high"),
                         ["impact-transient", "metal-high"])
        self.assertEqual(requirements.get("metal-low"),
                         ["impact-transient", "metal-low"])
        self.assertEqual(requirements.get("metal-mix"),
                         ["impact-transient", "metal-high", "metal-low"])
        messages = planning.build_edit_plan_prompt(
            "保留撞击瞬态，把后面的金属共鸣延长一些。", CATALOG, graph,
            applied_plan=applied)
        text = messages[1]["content"]
        self.assertIn("共享影响提示", text)
        self.assertIn("metal-high: 位于声层 impact-transient, metal-high 的输出路径上",
                      text)
        self.assertIn("affectsLayerIds", text)
        self.assertIn("preserve.layers 只能写**逻辑声层**", text)

    def test_m3_05b_parse_errors_are_distinct_and_repair_prompt_has_feedback(self) -> None:
        with self.assertRaises(planning.PlanningError) as empty:
            planning.parse_plan_reply("   ")
        self.assertEqual(empty.exception.code, "PLAN_EMPTY_CONTENT")
        self.assertIn("content_chars=3", empty.exception.detail)
        with self.assertRaises(planning.PlanningError) as prose:
            planning.parse_plan_reply("没有 JSON，只有解释。")
        self.assertEqual(prose.exception.code, "PLAN_JSON_MISSING")
        with self.assertRaises(planning.PlanningError) as broken:
            planning.parse_plan_reply('{"summary": "x", "plan": {broken')
        self.assertEqual(broken.exception.code, "PLAN_JSON_MISSING")
        with self.assertRaises(planning.PlanningError) as bad_json:
            planning.parse_plan_reply('{"summary": "x", "plan": {"a": 1,}}')
        self.assertEqual(bad_json.exception.code, "PLAN_JSON_INVALID")
        with self.assertRaises(planning.PlanningError) as not_object:
            planning.parse_plan_reply("[1, 2, 3]")
        self.assertEqual(not_object.exception.code, "PLAN_NOT_OBJECT")
        # Markdown fences still parse; they are a formatting nuisance, not a plan.
        fenced = planning.parse_plan_reply(
            "```json\n" + json.dumps({"summary": "x", "plan": metal_plan()},
                                     ensure_ascii=False) + "\n```")
        self.assertEqual(fenced["plan"]["schemaVersion"], "1.0")
        messages = planning.build_plan_prompt(
            "做一声金属碰撞", CATALOG,
            {"graphId": "g", "revision": 1, "layers": [{"id": "main"}],
             "nodes": [], "connections": [], "output": None})
        repair = planning.build_plan_repair_prompt(
            messages, '{"summary": "x", "plan": {"intent": {}}}',
            reason="声音设计计划没有通过宿主校验。",
            diagnostics=[{"path": "$.layers", "message": "$.layers 必填。",
                          "suggestion": "按 SoundPlan 契约补齐该字段。"}])
        self.assertEqual([message["role"] for message in repair],
                         ["system", "user", "assistant", "user"])
        self.assertIn("你上一次的输出无法被宿主接受", repair[-1]["content"])
        self.assertIn("$.layers 必填", repair[-1]["content"])
        self.assertIn("SoundPlan 最小字段表", repair[1]["content"])

    def test_generation_prompt_carries_the_validated_plan(self) -> None:
        plan = soundplan.validate_plan(metal_plan(), catalog=CATALOG)
        plan = soundplan.apply_support_to_layers(plan)
        messages = planning.build_generation_prompt(
            "做一声金属碰撞", [], {"graphId": "g", "revision": 1, "layers": [],
                                 "nodes": [], "connections": [], "output": None},
            plan)
        self.assertIn("ANAE-TASK:sound-program", messages[0]["content"])
        text = messages[1]["content"]
        # The design and the projected operations both reach the model.
        self.assertIn("impact-burst", text)
        self.assertIn("metal-low", text)
        self.assertIn("envelope.set", text)
        self.assertIn("output.set", text)

    def test_skill_text_has_no_per_sound_recipe_table(self) -> None:
        """The skill must teach reasoning, not a keyword → layer template."""

        skill = planning.PLAN_SKILL
        for sound in ("金属", "脚步", "引擎", "雨", "风"):
            self.assertNotIn(f"{sound}-layer", skill)
            self.assertNotIn(f"{sound}层配方", skill)
        # It does state the three-layer *example* is not a template.
        self.assertIn("不要套模板", skill)
        self.assertIn("固定层数", skill)

    def test_request_text_is_the_host_copy(self) -> None:
        plan = soundplan.validate_plan(metal_plan(), catalog=CATALOG)
        text = planning.plan_request_text("  用户原话  ", plan)
        self.assertEqual(text, "用户原话")


if __name__ == "__main__":
    unittest.main()
