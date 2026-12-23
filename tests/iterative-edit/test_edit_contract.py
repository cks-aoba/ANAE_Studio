"""M3-05: SoundEditPlan v1 contract, semantic diff and scope/preserve checks.

Pure-Python: no model, no isolated execution, no native engine. These tests pin
the *local-edit rules*: only declared changes may appear in the candidate, the
preserved layers/nodes/parameters really stay identical, shared-structure impact
must be declared and can never silently change protected layers, locked content
is never editable, and replacing the whole graph is refused.
"""

from __future__ import annotations

import copy
import unittest

import edit_support as support
from anae_agent import editplan

BASE = support.metal_graph()
PLAN = support.applied_metal_plan()
CATALOG = support.CATALOG


def validate(raw: dict, *, graph=None, plan=PLAN) -> dict:
    return editplan.validate_edit_plan(
        raw, catalog=CATALOG, graph=BASE if graph is None else graph,
        applied_plan=plan)


def scope(raw_plan: dict, mutate, *, graph=None, plan=PLAN) -> dict:
    base = BASE if graph is None else graph
    candidate = support.candidate(base, mutate)
    canonical = validate(raw_plan, graph=base, plan=plan)
    return editplan.check_edit_scope(base, candidate, canonical, applied_plan=plan)


def codes(result: dict) -> list:
    return [item["code"] for item in result["violations"]]


def set_param(node_id: str, parameter_id: str, value):
    def mutate(graph: dict) -> None:
        support.node_of(graph, node_id)["parameters"][parameter_id] = value
    return mutate


class ValidationTests(unittest.TestCase):
    def test_minimal_parameter_plan_is_canonicalised(self) -> None:
        plan = validate(support.metal_edit_plan())
        self.assertEqual(plan["schemaVersion"], "1.0")
        self.assertEqual(plan["intent"]["editType"], "parameter")
        self.assertEqual(plan["targets"]["parameters"][0]["nodeId"], "metal-high")
        self.assertEqual(plan["targets"]["parameters"][0]["expectedValue"], 0.6)
        # host-only fields are stripped from model input
        self.assertNotIn("editId", plan)
        self.assertNotIn("scopeCheck", plan)
        self.assertEqual(plan["clarification"], None)
        self.assertEqual(plan["sharedImpact"], [])
        self.assertEqual(plan["preserve"]["nodes"], [])

    def test_logical_layer_target_resolves_to_its_nodes(self) -> None:
        plan = validate({
            "schemaVersion": "1.0",
            "intent": {"summary": "整体降低高频层", "editType": "parameter"},
            "targets": {
                "layers": [{"layerId": "metal-high", "reason": "高频层"}],
                "parameters": [{"nodeId": "metal-high",
                                "parameterId": "gain", "change": "lower"}],
            },
        })
        self.assertEqual(plan["targets"]["layers"][0]["nodeIds"], ["metal-high"])

    def test_unknown_layer_without_plan_is_rejected(self) -> None:
        raw = {"schemaVersion": "1.0",
               "intent": {"summary": "x", "editType": "parameter"},
               "targets": {
                   "layers": [{"layerId": "metal-high"}],
                   "parameters": [{"nodeId": "metal-high",
                                   "parameterId": "gain", "change": "lower"}]}}
        with self.assertRaises(editplan.EditPlanError) as caught:
            validate(raw, plan=None)
        self.assertIn("EDIT_UNKNOWN_REFERENCE",
                      {item["code"] for item in caught.exception.diagnostics})

    def test_unknown_node_parameter_module_and_port_are_rejected(self) -> None:
        bad_node = support.metal_edit_plan()
        bad_node["targets"]["parameters"][0]["nodeId"] = "ghost-node"
        self.assertIn("EDIT_UNKNOWN_REFERENCE",
                      {item["code"] for item in _error(bad_node).diagnostics})
        bad_param = support.metal_edit_plan()
        bad_param["targets"]["parameters"][0]["parameterId"] = "no-such-param"
        self.assertIn("EDIT_UNKNOWN_PARAMETER",
                      {item["code"] for item in _error(bad_param).diagnostics})
        bad_module = {
            "schemaVersion": "1.0",
            "intent": {"summary": "加层", "editType": "structure"},
            "targets": {"newNodes": [{"nodeId": "x-1", "moduleId": "anae.nope",
                                      "moduleVersion": "0.1.0"}]},
        }
        self.assertIn("EDIT_UNKNOWN_MODULE",
                      {item["code"] for item in _error(bad_module).diagnostics})
        bad_port = {
            "schemaVersion": "1.0",
            "intent": {"summary": "接线", "editType": "structure"},
            "targets": {
                "newNodes": [{"nodeId": "mech-low",
                              "moduleId": "anae.modal-resonator",
                              "moduleVersion": "0.1.0"}],
                "newConnections": [{
                    "connectionId": "wire-x",
                    "from": {"nodeId": "mech-low", "portId": "audioOut"},
                    "to": {"nodeId": "metal-mix", "portId": "in9"}}],
            },
        }
        self.assertIn("EDIT_UNKNOWN_PORT",
                      {item["code"] for item in _error(bad_port).diagnostics})

    def test_out_of_range_and_out_of_scope_expected_values_are_rejected(self) -> None:
        raw = support.metal_edit_plan()
        raw["targets"]["parameters"][0]["expectedValue"] = 999
        self.assertIn("EDIT_INVALID",
                      {item["code"] for item in _error(raw).diagnostics})

    def test_locked_targets_are_refused_at_validation(self) -> None:
        graph = copy.deepcopy(BASE)
        support.node_of(graph, "metal-high")["locked"] = True
        raw = support.metal_edit_plan()
        with self.assertRaises(editplan.EditPlanError) as caught:
            validate(raw, graph=graph)
        self.assertEqual(caught.exception.code, "EDIT_LOCKED")
        # a locked node is refused as a remove/new-connection target too
        remove = {"schemaVersion": "1.0",
                  "intent": {"summary": "删层", "editType": "structure"},
                  "targets": {"removeNodes": [{"nodeId": "metal-high"}]}}
        with self.assertRaises(editplan.EditPlanError):
            validate(remove, graph=graph)
        # a locked layer refuses its nodes too
        layered = copy.deepcopy(BASE)
        layered["layers"][0]["locked"] = True
        with self.assertRaises(editplan.EditPlanError):
            validate(support.metal_edit_plan(), graph=layered)

    def test_preserve_and_target_conflicts_are_refused(self) -> None:
        raw = support.metal_edit_plan()
        raw["preserve"]["nodes"] = [{"nodeId": "metal-high"}]
        self.assertIn("EDIT_PRESERVE_CONFLICT",
                      {item["code"] for item in _error(raw).diagnostics})
        raw = support.metal_edit_plan()
        raw["preserve"]["layers"].append({"layerId": "metal-high"})
        self.assertIn("EDIT_PRESERVE_CONFLICT",
                      {item["code"] for item in _error(raw).diagnostics})
        raw = support.metal_edit_plan()
        raw["preserve"]["parameters"] = [
            {"nodeId": "metal-high", "parameterId": "decay"}]
        self.assertIn("EDIT_PRESERVE_CONFLICT",
                      {item["code"] for item in _error(raw).diagnostics})

    def test_replacing_the_whole_graph_is_not_an_edit_type(self) -> None:
        raw = support.metal_edit_plan()
        raw["intent"]["editType"] = "replace"
        errors = _error(raw).diagnostics
        self.assertIn("EDIT_INVALID", {item["code"] for item in errors})

    def test_empty_targets_are_rejected(self) -> None:
        raw = {"schemaVersion": "1.0",
               "intent": {"summary": "什么都不改", "editType": "parameter"}}
        self.assertIn("EDIT_INVALID",
                      {item["code"] for item in _error(raw).diagnostics})

    def test_envelope_targets_must_be_automatable_and_ordered(self) -> None:
        raw = {"schemaVersion": "1.0",
               "intent": {"summary": "改包络", "editType": "envelope"},
               "targets": {"envelopes": [{
                   "nodeId": "metal-out", "parameterId": "gain",
                   "expectedPoints": [{"timeSeconds": 0.0, "value": 0.9},
                                      {"timeSeconds": 1.5, "value": 0.0}]}]}}
        plan = validate(raw)
        self.assertEqual(len(plan["targets"]["envelopes"][0]["expectedPoints"]), 2)
        bad = copy.deepcopy(raw)
        bad["targets"]["envelopes"][0]["expectedPoints"] = [
            {"timeSeconds": 1.0, "value": 0.5},
            {"timeSeconds": 1.0, "value": 0.2}]
        errors = _error(bad).diagnostics
        self.assertIn("EDIT_INVALID", {item["code"] for item in errors})
        non_auto = copy.deepcopy(raw)
        non_auto["targets"]["envelopes"][0]["parameterId"] = "inputs"
        non_auto["targets"]["envelopes"][0]["nodeId"] = "metal-mix"
        self.assertIn("EDIT_NOT_AUTOMATABLE",
                      {item["code"] for item in _error(non_auto).diagnostics})

    def test_clarification_plan_is_valid_only_with_a_question(self) -> None:
        raw = {
            "schemaVersion": "1.0",
            "intent": {"summary": "不确定调哪一层", "editType": "clarify"},
            "clarification": {
                "needed": True, "question": "你要调低的是低频还是高频金属层？",
                "candidates": [
                    {"kind": "layer", "id": "metal-low", "label": "低频金属模态"},
                    {"kind": "layer", "id": "metal-high", "label": "高频金属模态"},
                ]},
        }
        plan = validate(raw)
        self.assertTrue(plan["clarification"]["needed"])
        self.assertEqual(len(plan["clarification"]["candidates"]), 2)
        missing = copy.deepcopy(raw)
        missing["clarification"]["question"] = ""
        self.assertIn("EDIT_INVALID",
                      {item["code"] for item in _error(missing).diagnostics})
        conflict = support.metal_edit_plan()
        conflict["intent"]["editType"] = "clarify"
        conflict["clarification"] = {"needed": True, "question": "?"}
        self.assertIn("EDIT_INVALID",
                      {item["code"] for item in _error(conflict).diagnostics})

    def test_new_node_id_cannot_reuse_an_existing_or_removed_id(self) -> None:
        reuse_existing = {
            "schemaVersion": "1.0",
            "intent": {"summary": "加层", "editType": "structure"},
            "targets": {"newNodes": [{"nodeId": "metal-high",
                                      "moduleId": "anae.gain",
                                      "moduleVersion": "0.1.0"}]},
        }
        self.assertIn("EDIT_DUPLICATE_TARGET",
                      {item["code"] for item in _error(reuse_existing).diagnostics})
        remove_then_add = {
            "schemaVersion": "1.0",
            "intent": {"summary": "换掉高频层", "editType": "structure"},
            "targets": {
                "removeNodes": [{"nodeId": "metal-high"}],
                "newNodes": [{"nodeId": "metal-high", "moduleId": "anae.gain",
                              "moduleVersion": "0.1.0"}],
            },
        }
        self.assertIn("EDIT_DUPLICATE_TARGET",
                      {item["code"] for item in _error(remove_then_add).diagnostics})

    def test_unknown_shared_impact_reference_is_rejected(self) -> None:
        raw = support.metal_edit_plan()
        raw["sharedImpact"] = [{"nodeId": "ghost", "effect": "modifies",
                                "affectsLayerIds": ["metal-high"]}]
        self.assertIn("EDIT_UNKNOWN_REFERENCE",
                      {item["code"] for item in _error(raw).diagnostics})

    def test_host_fields_are_ignored_and_bound_by_bind(self) -> None:
        raw = support.metal_edit_plan(editId="edit-ffffffffffffffff",
                                      status="applied", draftId="draft-x")
        plan = validate(raw)
        self.assertNotIn("editId", plan)
        bound = editplan.bind_edit_identity(
            plan, identity={
                "editId": "edit-0123456789abcdef",
                "createdAt": "2026-12-14T00:00:00Z", "status": "validated",
                "sessionId": "s-1", "graphId": "metal-graph",
                "fileName": "metal.soundgraph", "conversationId": "c-1",
                "requestId": "req-1", "taskId": "t-1", "runId": None,
                "baseGraphRevision": 2, "baseDefinitionRevision": 1,
                "draftId": None, "appliedRevision": None, "appliedAt": None},
            model={"model": "fake-chat", "provider": "fake", "route": "edit-plan",
                   "latencyMs": 12, "usage": {"input_tokens": 10,
                                              "output_tokens": 5},
                   "synthetic": True},
            applied_plan_id="plan-0123456789abcdef")
        self.assertEqual(bound["editId"], "edit-0123456789abcdef")
        self.assertEqual(bound["project"]["sessionId"], "s-1")
        self.assertEqual(bound["model"]["usage"]["inputTokens"], 10)
        self.assertTrue(bound["model"]["synthetic"])
        self.assertEqual(bound["appliedPlanId"], "plan-0123456789abcdef")


def _error(raw: dict) -> editplan.EditPlanError:
    try:
        validate(raw)
    except editplan.EditPlanError as error:
        return error
    raise AssertionError("expected the edit plan to be rejected")


class SemanticDiffTests(unittest.TestCase):
    def test_identical_graph_with_reordered_arrays_is_empty(self) -> None:
        reordered = copy.deepcopy(BASE)
        reordered["nodes"] = list(reversed(reordered["nodes"]))
        reordered["connections"] = list(reversed(reordered["connections"]))
        diff = editplan.semantic_diff(BASE, reordered)
        self.assertTrue(diff["empty"], diff["counts"])

    def test_parameter_envelope_node_and_connection_changes(self) -> None:
        def mutate(graph: dict) -> None:
            support.node_of(graph, "metal-high")["parameters"]["decay"] = 0.6
            support.node_of(graph, "metal-out")["envelopes"]["gain"] = [
                {"timeSeconds": 0.0, "value": 0.9},
                {"timeSeconds": 1.6, "value": 0.0}]
            graph["nodes"].append({
                "id": "mech-low", "moduleId": "anae.modal-resonator",
                "moduleVersion": "0.1.0", "layerId": "main",
                "parameters": {"frequency": 130, "decay": 0.7, "gain": 0.4}})
            graph["connections"].append({
                "id": "wire-mech-mix",
                "from": {"nodeId": "mech-low", "portId": "audioOut"},
                "to": {"nodeId": "metal-mix", "portId": "in3"}})
            graph["connections"] = [
                item for item in graph["connections"]
                if item["id"] != "wire-burst-low"]
        diff = editplan.semantic_diff(BASE, support.candidate(BASE, mutate))
        counts = diff["counts"]
        self.assertEqual(counts["changedParameters"], 1)
        self.assertEqual(counts["changedEnvelopes"], 1)
        self.assertEqual(counts["addedNodes"], 1)
        self.assertEqual(counts["addedConnections"], 1)
        self.assertEqual(counts["removedConnections"], 1)
        self.assertFalse(diff["empty"])
        changed = diff["nodes"]["changed"]
        self.assertEqual({node["nodeId"] for node in changed},
                         {"metal-high", "metal-out"})

    def test_tiny_float_noise_is_not_a_change(self) -> None:
        noisy = copy.deepcopy(BASE)
        support.node_of(noisy, "metal-high")["parameters"]["decay"] = 0.18 + 1e-12
        self.assertTrue(editplan.semantic_diff(BASE, noisy)["empty"])

    def test_output_and_timeline_changes_are_detected(self) -> None:
        changed = copy.deepcopy(BASE)
        changed["output"] = {"nodeId": "metal-mix", "portId": "audioOut"}
        changed["timeline"] = [{"id": "ev-1", "type": "trigger",
                                "timeSeconds": 0.0,
                                "target": {"nodeId": "impact-burst",
                                           "portId": "trigger"}}]
        diff = editplan.semantic_diff(BASE, changed)
        self.assertTrue(diff["output"]["changed"])
        self.assertEqual(diff["counts"]["addedTimelineEvents"], 1)


class ScopeTests(unittest.TestCase):
    def test_declared_parameter_change_passes_and_preserves_other_layers(self) -> None:
        result = scope(support.metal_edit_plan(),
                       set_param("metal-high", "decay", 0.6))
        self.assertTrue(result["passed"], result["violations"])
        self.assertEqual(result["diff"]["counts"]["changedParameters"], 1)
        preserved = {item["id"]: item["ok"] for item in result["preserve"]}
        self.assertEqual(preserved,
                         {"impact-transient": True, "metal-low": True})
        self.assertEqual(result["summary"]["affectedPlanLayers"], ["metal-high"])
        self.assertEqual(result["violations"], [])

    def test_undeclared_parameter_change_is_rejected(self) -> None:
        def mutate(graph: dict) -> None:
            support.node_of(graph, "metal-high")["parameters"]["decay"] = 0.6
            support.node_of(graph, "metal-low")["parameters"]["gain"] = 0.1
        result = scope(support.metal_edit_plan(), mutate)
        self.assertFalse(result["passed"])
        self.assertIn("EDIT_PARAMETER_CHANGE_UNAUTHORIZED", codes(result))
        self.assertIn("EDIT_PRESERVE_VIOLATION", codes(result))

    def test_adding_an_undeclared_node_is_rejected(self) -> None:
        def mutate(graph: dict) -> None:
            set_param("metal-high", "decay", 0.6)(graph)
            graph["nodes"].append({
                "id": "sneaky", "moduleId": "anae.gain",
                "moduleVersion": "0.1.0", "layerId": "main",
                "parameters": {"gain": 0.2}})
        result = scope(support.metal_edit_plan(), mutate)
        self.assertFalse(result["passed"])
        self.assertIn("EDIT_NEW_NODE_UNDECLARED", codes(result))

    def test_rebuilding_the_whole_graph_is_rejected(self) -> None:
        # The failure case from the brief: model returns a full replacement
        # (delete everything, recreate a similar graph under new ids).
        def mutate(graph: dict) -> None:
            graph["nodes"] = [
                {"id": "new-burst", "moduleId": "anae.noise-burst",
                 "moduleVersion": "0.1.0", "layerId": "main",
                 "parameters": {"duration": 0.012}},
                {"id": "new-low", "moduleId": "anae.modal-resonator",
                 "moduleVersion": "0.1.0", "layerId": "main",
                 "parameters": {"frequency": 420, "decay": 0.55, "gain": 0.7}},
                {"id": "new-high", "moduleId": "anae.modal-resonator",
                 "moduleVersion": "0.1.0", "layerId": "main",
                 "parameters": {"frequency": 1900, "decay": 0.6, "gain": 0.45}},
                {"id": "new-mix", "moduleId": "anae.mixer",
                 "moduleVersion": "0.1.0", "layerId": "main",
                 "parameters": {"inputs": 2}},
                {"id": "new-out", "moduleId": "anae.gain",
                 "moduleVersion": "0.1.0", "layerId": "main",
                 "parameters": {"gain": 0.6}},
            ]
            graph["connections"] = []
            graph["output"] = {"nodeId": "new-out", "portId": "audioOut"}
        result = scope(support.metal_edit_plan(), mutate)
        self.assertFalse(result["passed"])
        self.assertIn("EDIT_NODE_REMOVAL_UNAUTHORIZED", codes(result))
        self.assertIn("EDIT_NEW_NODE_UNDECLARED", codes(result))

    def test_swap_connection_endpoints_is_rejected(self) -> None:
        # Keeping ids while swapping mixer destinations must not pass.
        def mutate(graph: dict) -> None:
            support.connection_of(graph, "wire-low-mix")["to"] = {
                "nodeId": "metal-mix", "portId": "in2"}
            support.connection_of(graph, "wire-high-mix")["to"] = {
                "nodeId": "metal-mix", "portId": "in1"}
        canonical = validate(support.metal_edit_plan())
        outcome = editplan.check_edit_scope(
            BASE, support.candidate(BASE, mutate), canonical, applied_plan=PLAN)
        self.assertIn("EDIT_CONNECTION_CHANGE_NOT_ALLOWED", codes(outcome))

    def test_declared_removal_is_allowed_and_locked_removal_is_not(self) -> None:
        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "移除高频层", "editType": "structure"},
            "targets": {"removeNodes": [{"nodeId": "metal-high"}],
                        "removeConnections": [
                            {"connectionId": "wire-burst-high"},
                            {"connectionId": "wire-high-mix"}]},
            "preserve": {"nodes": [{"nodeId": "metal-low"}],
                         "layers": [{"layerId": "impact-transient"}]},
        }

        def mutate(graph: dict) -> None:
            graph["nodes"] = [n for n in graph["nodes"] if n["id"] != "metal-high"]
            graph["connections"] = [
                c for c in graph["connections"]
                if c["id"] not in ("wire-burst-high", "wire-high-mix")]
        result = scope(plan, mutate)
        self.assertTrue(result["passed"], result["violations"])
        self.assertEqual({n["nodeId"] for n in result["diff"]["nodes"]["removed"]},
                         {"metal-high"})
        # undeclared removal of the same node is refused
        undeclared = support.metal_edit_plan()
        outcome = editplan.check_edit_scope(
            BASE, support.candidate(BASE, mutate),
            validate(undeclared), applied_plan=PLAN)
        self.assertIn("EDIT_NODE_REMOVAL_UNAUTHORIZED", codes(outcome))
        # a locked node cannot be removed even when the plan declares it
        locked = copy.deepcopy(BASE)
        support.node_of(locked, "metal-high")["locked"] = True
        with self.assertRaises(editplan.EditPlanError):
            validate(plan, graph=locked)

    def test_removing_a_node_that_is_still_wired_is_rejected(self) -> None:
        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "移除高频层", "editType": "structure"},
            "targets": {"removeNodes": [{"nodeId": "metal-high"}]},
        }
        def mutate(graph: dict) -> None:
            graph["nodes"] = [n for n in graph["nodes"] if n["id"] != "metal-high"]
            graph["connections"] = [
                c for c in graph["connections"]
                if c["id"] not in ("wire-burst-high", "wire-high-mix")]
        outcome = editplan.check_edit_scope(
            BASE, support.candidate(BASE, mutate), validate(plan),
            applied_plan=PLAN)
        self.assertIn("EDIT_CONNECTION_REMOVAL_UNAUTHORIZED", codes(outcome))

    def test_changing_a_shared_output_is_refused_when_other_layers_are_preserved(self) -> None:
        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "把总线增益降一点", "editType": "parameter"},
            "targets": {"parameters": [{"nodeId": "metal-out",
                                        "parameterId": "gain", "change": "lower",
                                        "expectedValue": 0.3}]},
            "preserve": {"layers": [{"layerId": "impact-transient",
                                     "reason": "保留撞击瞬态"}]},
        }
        result = scope(plan, set_param("metal-out", "gain", 0.3))
        self.assertFalse(result["passed"])
        self.assertIn("EDIT_SHARED_IMPACT_UNDECLARED", codes(result))
        self.assertIn("EDIT_PRESERVE_VIOLATION", codes(result))
        # declaring the impact does not override the user's preserve constraint
        plan["sharedImpact"] = [{"nodeId": "metal-out", "effect": "modifies",
                                 "affectsLayerIds": ["impact-transient",
                                                     "metal-low", "metal-high"]}]
        result = scope(plan, set_param("metal-out", "gain", 0.3))
        self.assertFalse(result["passed"])
        self.assertNotIn("EDIT_SHARED_IMPACT_UNDECLARED", codes(result))
        self.assertIn("EDIT_PRESERVE_VIOLATION", codes(result))

    def test_shared_change_with_declared_impact_and_no_preserve_passes(self) -> None:
        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "整体降低输出增益", "editType": "parameter"},
            "targets": {"parameters": [{"nodeId": "metal-out",
                                        "parameterId": "gain", "change": "lower",
                                        "expectedValue": 0.3}]},
            "sharedImpact": [{"nodeId": "metal-out", "effect": "modifies",
                              "affectsLayerIds": ["impact-transient",
                                                  "metal-low", "metal-high"],
                              "reason": "共享输出增益影响全部声层"}],
        }
        result = scope(plan, set_param("metal-out", "gain", 0.3))
        self.assertTrue(result["passed"], result["violations"])
        impacts = {item["nodeId"]: item for item in result["sharedImpact"]}
        self.assertEqual(impacts["metal-out"]["effect"], "modifies")
        self.assertTrue(impacts["metal-out"]["declared"])
        self.assertEqual(sorted(impacts["metal-out"]["affectsLayerIds"]),
                         ["impact-transient", "metal-high", "metal-low"])
        self.assertEqual(sorted(result["summary"]["affectedPlanLayers"]),
                         ["impact-transient", "metal-high", "metal-low"])

    def test_adding_a_layer_into_the_shared_mixer_preserves_existing_sound(self) -> None:
        result = scope(support.low_mech_edit_plan(),
                       _mutate_low_mech())
        self.assertTrue(result["passed"], result["violations"])
        counts = result["diff"]["counts"]
        self.assertEqual(counts["addedNodes"], 1)
        self.assertEqual(counts["addedConnections"], 2)
        self.assertEqual(counts["changedParameters"], 1)
        preserved = {item["id"]: item["ok"] for item in result["preserve"]}
        self.assertEqual(preserved,
                         {"impact-transient": True, "metal-low": True,
                          "metal-high": True})
        impacts = {item["nodeId"]: item for item in result["sharedImpact"]}
        self.assertEqual(impacts["metal-mix"]["effect"], "additive")
        self.assertTrue(impacts["metal-mix"]["additive"])
        # existing nodes are untouched: only the new node and mixer capacity differ
        changed_nodes = {n["nodeId"] for n in result["diff"]["nodes"]["changed"]}
        self.assertEqual(changed_nodes, {"metal-mix"})

    def test_low_mech_without_shared_declaration_is_rejected(self) -> None:
        raw = support.low_mech_edit_plan()
        raw["sharedImpact"] = []
        result = scope(raw, _mutate_low_mech())
        self.assertFalse(result["passed"])
        self.assertIn("EDIT_SHARED_IMPACT_UNDECLARED", codes(result))
        # claiming "additive" while changing a non-capacity parameter is not honoured
        raw = support.low_mech_edit_plan()
        raw["sharedImpact"][0]["effect"] = "modifies"
        # With `modifies` declared the plan is valid, but the user asked to keep
        # all three existing layers, so the shared change must still be refused.
        result = scope(raw, _mutate_low_mech())
        self.assertFalse(result["passed"])
        self.assertTrue({"EDIT_PRESERVE_VIOLATION",
                         "EDIT_SHARED_IMPACT_ON_PRESERVED"} & set(codes(result)))

    def test_adding_a_connection_to_an_unlisted_existing_node_is_unauthorised(self) -> None:
        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "把新层直接接进高频模态", "editType": "structure"},
            "targets": {
                "newNodes": [{"nodeId": "mech-low",
                              "moduleId": "anae.modal-resonator",
                              "moduleVersion": "0.1.0"}],
                "newConnections": [{
                    "connectionId": "wire-mech-high",
                    "from": {"nodeId": "mech-low", "portId": "audioOut"},
                    "to": {"nodeId": "metal-high", "portId": "audioIn"}}],
            },
            "preserve": {"layers": [{"layerId": "metal-high"}]},
        }

        def mutate(graph: dict) -> None:
            graph["nodes"].append({
                "id": "mech-low", "moduleId": "anae.modal-resonator",
                "moduleVersion": "0.1.0", "layerId": "main",
                "parameters": {"frequency": 130, "decay": 0.7, "gain": 0.4}})
            graph["connections"].append({
                "id": "wire-mech-high",
                "from": {"nodeId": "mech-low", "portId": "audioOut"},
                "to": {"nodeId": "metal-high", "portId": "audioIn"}})
        result = scope(plan, mutate)
        self.assertFalse(result["passed"])
        self.assertIn("EDIT_CONNECTION_ENDPOINT_UNAUTHORIZED", codes(result))
        self.assertIn("EDIT_PRESERVE_VIOLATION", codes(result))

    def test_envelope_edit_passes_only_when_declared(self) -> None:
        def mutate(graph: dict) -> None:
            support.node_of(graph, "metal-out")["envelopes"]["gain"] = [
                {"timeSeconds": 0.0, "value": 0.9},
                {"timeSeconds": 0.08, "value": 0.6},
                {"timeSeconds": 1.8, "value": 0.0}]
        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "延长总输出包络", "editType": "envelope"},
            "targets": {"envelopes": [{
                "nodeId": "metal-out", "parameterId": "gain",
                "expectedPoints": [
                    {"timeSeconds": 0.0, "value": 0.9},
                    {"timeSeconds": 0.08, "value": 0.6},
                    {"timeSeconds": 1.8, "value": 0.0}]}]},
            "sharedImpact": [{"nodeId": "metal-out", "effect": "modifies",
                              "affectsLayerIds": ["impact-transient",
                                                  "metal-low", "metal-high"]}],
        }
        result = scope(plan, mutate)
        self.assertTrue(result["passed"], result["violations"])
        self.assertEqual(result["diff"]["counts"]["changedEnvelopes"], 1)
        # undeclared envelope edit is refused
        undeclared = support.metal_edit_plan()
        outcome = editplan.check_edit_scope(
            BASE, support.candidate(BASE, mutate), validate(undeclared),
            applied_plan=PLAN)
        self.assertIn("EDIT_ENVELOPE_CHANGE_UNAUTHORIZED", codes(outcome))

    def test_output_change_requires_declaration(self) -> None:
        def mutate(graph: dict) -> None:
            graph["output"] = {"nodeId": "metal-mix", "portId": "audioOut"}
        result = scope(support.metal_edit_plan(), mutate)
        self.assertFalse(result["passed"])
        self.assertIn("EDIT_OUTPUT_CHANGE_UNAUTHORIZED", codes(result))

    def test_timeline_change_is_not_supported_in_local_edit(self) -> None:
        def mutate(graph: dict) -> None:
            graph["timeline"] = [{"id": "ev-1", "type": "trigger",
                                  "timeSeconds": 0.0,
                                  "target": {"nodeId": "impact-burst",
                                             "portId": "trigger"}}]
        result = scope(support.metal_edit_plan(), mutate)
        self.assertFalse(result["passed"])
        self.assertIn("EDIT_TIMELINE_CHANGE_NOT_ALLOWED", codes(result))

    def test_no_op_and_extra_changes_are_flagged(self) -> None:
        result = scope(support.metal_edit_plan(), lambda graph: None)
        self.assertFalse(result["passed"])
        self.assertIn("EDIT_NO_CHANGE", codes(result))

    def test_non_target_nodes_are_protected_by_default(self) -> None:
        def mutate(graph: dict) -> None:
            graph["nodes"].append({
                "id": "extra-gain", "moduleId": "anae.gain",
                "moduleVersion": "0.1.0", "layerId": "main",
                "parameters": {"gain": 0.3}})
        result = scope(support.metal_edit_plan(), mutate)
        self.assertFalse(result["passed"])
        self.assertIn("EDIT_NEW_NODE_UNDECLARED", codes(result))

    def test_locked_node_change_via_candidate_is_flagged(self) -> None:
        # The plan validator refuses locked targets; the scope check is the
        # second line of defence when a candidate somehow changes one.
        locked = copy.deepcopy(BASE)
        support.node_of(locked, "metal-high")["locked"] = True
        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "改锁定节点", "editType": "parameter"},
            "targets": {"parameters": [{"nodeId": "metal-high",
                                        "parameterId": "decay",
                                        "change": "higher"}]},
        }
        outcome = editplan.check_edit_scope(
            locked, support.candidate(locked, set_param("metal-high", "decay", 0.6)),
            validate(plan, plan=None), applied_plan=PLAN)
        self.assertIn("EDIT_LOCKED", codes(outcome))


class PreviewImpactTests(unittest.TestCase):
    def test_leaf_change_does_not_block_preserved_layers(self) -> None:
        preview = editplan.preview_impact(
            BASE, validate(support.metal_edit_plan()), applied_plan=PLAN)
        self.assertFalse(preview["blocked"], preview)
        self.assertEqual(preview["affectedPlanLayers"], ["metal-high"])
        self.assertEqual(preview["otherAffectedPlanLayers"], [])

    def test_shared_output_change_blocks_preserved_layer_before_generation(self) -> None:
        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "降总线", "editType": "parameter"},
            "targets": {"parameters": [{"nodeId": "metal-out",
                                        "parameterId": "gain", "change": "lower"}]},
            "preserve": {"layers": [{"layerId": "impact-transient"}]},
        }
        preview = editplan.preview_impact(BASE, validate(plan),
                                          applied_plan=PLAN)
        self.assertTrue(preview["blocked"])
        self.assertIn("EDIT_SHARED_IMPACT_ON_PRESERVED",
                      [item["code"] for item in preview["blockers"]])

    def test_undeclared_shared_impact_is_blocked(self) -> None:
        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "降低混音增益", "editType": "parameter"},
            "targets": {"parameters": [{"nodeId": "metal-mix",
                                        "parameterId": "inputs", "change": "set",
                                        "expectedValue": 2}]},
            "preserve": {},
        }
        # changing mixer capacity alone does not declare additive impact on
        # existing layers; it must be declared explicitly.
        preview = editplan.preview_impact(BASE, validate(plan),
                                          applied_plan=PLAN)
        self.assertTrue(preview["blocked"])
        self.assertIn("EDIT_SHARED_IMPACT_UNDECLARED",
                      [item["code"] for item in preview["blockers"]])

    def test_additive_mixer_layer_is_not_blocked(self) -> None:
        preview = editplan.preview_impact(
            BASE, validate(support.low_mech_edit_plan()), applied_plan=PLAN)
        self.assertFalse(preview["blocked"], preview)
        self.assertEqual(preview["affectedPlanLayers"], [])
        self.assertEqual(preview["additiveSharedNodes"], ["metal-mix"])


def _mutate_low_mech():
    def mutate(graph: dict) -> None:
        graph["nodes"].append({
            "id": "mech-low", "moduleId": "anae.modal-resonator",
            "moduleVersion": "0.1.0", "layerId": "main",
            "parameters": {"frequency": 130, "decay": 0.7, "gain": 0.4}})
        support.node_of(graph, "metal-mix")["parameters"]["inputs"] = 3
        graph["connections"].append({
            "id": "wire-burst-mech",
            "from": {"nodeId": "impact-burst", "portId": "audioOut"},
            "to": {"nodeId": "mech-low", "portId": "audioIn"}})
        graph["connections"].append({
            "id": "wire-mech-mix",
            "from": {"nodeId": "mech-low", "portId": "audioOut"},
            "to": {"nodeId": "metal-mix", "portId": "in3"}})
    return mutate


if __name__ == "__main__":
    unittest.main()
