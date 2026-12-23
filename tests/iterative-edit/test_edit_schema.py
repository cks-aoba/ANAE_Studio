"""M3-05: the published SoundEditPlan schema matches real host output.

Validates the checked-in examples and a real host-bound plan produced by
``editplan.validate_edit_plan`` + ``bind_edit_identity`` against
``docs/contracts/sound-edit-plan.v1.schema.json``, plus negative cases that the
schema must reject (unknown version, whole-graph replacement type, missing
clarification question, extra fields).
"""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

import jsonschema
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

import edit_support as support
from anae_agent import editplan

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACTS = REPO_ROOT / "docs" / "contracts"
EDIT_SCHEMA_PATH = CONTRACTS / "sound-edit-plan.v1.schema.json"
PLAN_SCHEMA_PATH = CONTRACTS / "sound-plan.v1.schema.json"
EDIT_URN = "urn:anae:contract:sound-edit-plan:v1"
PLAN_URN = "urn:anae:contract:sound-plan:v1"

EDIT_SCHEMA = json.loads(EDIT_SCHEMA_PATH.read_text(encoding="utf-8"))
PLAN_SCHEMA = json.loads(PLAN_SCHEMA_PATH.read_text(encoding="utf-8"))
REGISTRY = Registry().with_resource(
    PLAN_URN, Resource.from_contents(PLAN_SCHEMA, default_specification=DRAFT202012))
REGISTRY = REGISTRY.with_resource(
    EDIT_URN, Resource.from_contents(EDIT_SCHEMA, default_specification=DRAFT202012))
VALIDATOR = jsonschema.Draft202012Validator(EDIT_SCHEMA, registry=REGISTRY)
MAPPING_VALIDATOR = jsonschema.Draft202012Validator(
    {"$ref": f"{PLAN_URN}#/$defs/mapping"}, registry=REGISTRY)


def errors_of(value: object) -> list:
    return [f"{list(error.absolute_path)}: {error.message}"
            for error in VALIDATOR.iter_errors(value)]


def example(name: str) -> dict:
    return json.loads(
        (CONTRACTS / "examples" / name).read_text(encoding="utf-8"))


class PublishedExamplesTests(unittest.TestCase):
    def test_examples_validate(self) -> None:
        for name in ("sound-edit-plan-metal.v1.json",
                     "sound-edit-plan-structure.v1.json",
                     "sound-edit-plan-clarify.v1.json"):
            with self.subTest(name=name):
                self.assertEqual(errors_of(example(name)), [], name)

    def test_examples_are_semantically_valid_edit_plans(self) -> None:
        for name in ("sound-edit-plan-metal.v1.json",
                     "sound-edit-plan-structure.v1.json",
                     "sound-edit-plan-clarify.v1.json"):
            with self.subTest(name=name):
                body = example(name)
                canonical = editplan.validate_edit_plan(
                    body, catalog=support.CATALOG, graph=support.metal_graph(),
                    applied_plan=support.applied_metal_plan())
                self.assertEqual(canonical["schemaVersion"], "1.0")
                if body["clarification"] is not None:
                    self.assertTrue(canonical["clarification"]["needed"])
                else:
                    self.assertTrue(body["intent"]["editType"] in
                                    ("parameter", "envelope", "structure"))

    def test_schema_version_and_id_patterns(self) -> None:
        base = example("sound-edit-plan-metal.v1.json")
        wrong = copy.deepcopy(base)
        wrong["schemaVersion"] = "2.0"
        self.assertTrue(errors_of(wrong))
        bad_id = copy.deepcopy(base)
        bad_id["editId"] = "plan-123"
        self.assertTrue(errors_of(bad_id))


class HostOutputSchemaTests(unittest.TestCase):
    def test_bound_human_plan_is_schema_valid(self) -> None:
        canonical = editplan.validate_edit_plan(
            support.low_mech_edit_plan(), catalog=support.CATALOG,
            graph=support.metal_graph(), applied_plan=support.applied_metal_plan())
        bound = editplan.bind_edit_identity(
            canonical,
            identity={
                "editId": "edit-0123456789abcdef",
                "createdAt": "2026-12-14T10:00:00Z", "status": "validated",
                "sessionId": "session-01", "graphId": "metal-graph",
                "fileName": "metal.soundgraph", "conversationId": "conv-01",
                "requestId": "req-0123456789abcdef",
                "taskId": "draft-task-0123456789abcdef", "runId": None,
                "baseGraphRevision": 2, "baseDefinitionRevision": 1,
                "draftId": None, "appliedRevision": None, "appliedAt": None},
            model={"model": "fake-chat", "provider": "fake-local",
                   "route": "edit-plan", "latencyMs": 320,
                   "usage": {"input_tokens": 1200, "output_tokens": 180},
                   "synthetic": True},
            applied_plan_id="plan-0123456789abcdef")
        self.assertEqual(errors_of(bound), [])
        self.assertEqual(bound["model"]["usage"]["inputTokens"], 1200)

    def test_scope_verdict_and_mapping_are_schema_valid(self) -> None:
        canonical = editplan.validate_edit_plan(
            support.metal_edit_plan(), catalog=support.CATALOG,
            graph=support.metal_graph(), applied_plan=support.applied_metal_plan())
        scope = editplan.check_edit_scope(
            support.metal_graph(),
            support.candidate(support.metal_graph(),
                              lambda graph: support.node_of(
                                  graph, "metal-high")["parameters"].__setitem__(
                                      "decay", 0.6)),
            canonical, applied_plan=support.applied_metal_plan())
        self.assertTrue(scope["passed"])
        from anae_agent import soundplan

        mapping = soundplan.map_plan_to_graph(
            support.applied_metal_plan(),
            support.candidate(support.metal_graph(),
                              lambda graph: support.node_of(
                                  graph, "metal-high")["parameters"].__setitem__(
                                      "decay", 0.6)),
            catalog=support.CATALOG)
        plan = {**canonical, "scopeCheck": {
            "passed": scope["passed"], "violations": scope["violations"],
            "preserve": scope["preserve"], "summary": scope["summary"]},
            "planMapping": mapping}
        self.assertEqual(errors_of(plan), [])
        self.assertEqual(list(MAPPING_VALIDATOR.iter_errors(mapping)), [])


class NegativeSchemaTests(unittest.TestCase):
    def test_unknown_fields_are_rejected(self) -> None:
        base = example("sound-edit-plan-metal.v1.json")
        extra = copy.deepcopy(base)
        extra["replaceGraph"] = True
        self.assertTrue(errors_of(extra))
        extra_shared = copy.deepcopy(base)
        extra_shared["sharedImpact"] = [{
            "nodeId": "metal-mix", "effect": "replace",
            "affectsLayerIds": [], "extra": 1}]
        self.assertTrue(errors_of(extra_shared))

    def test_clarification_requires_a_question_and_no_targets(self) -> None:
        bad = example("sound-edit-plan-clarify.v1.json")
        bad["clarification"]["question"] = ""
        self.assertTrue(errors_of(bad))
        with_target = example("sound-edit-plan-clarify.v1.json")
        with_target["targets"]["parameters"] = [{
            "nodeId": "metal-high", "parameterId": "gain",
            "change": "lower"}]
        # Schema allows the field shape; the host validator is what refuses a
        # clarification that also names targets.
        canonical_errors = None
        try:
            editplan.validate_edit_plan(
                {key: with_target[key] for key in
                 ("schemaVersion", "intent", "clarification", "targets",
                  "preserve", "sharedImpact", "expectedChanges", "constraints",
                  "assumptions")},
                catalog=support.CATALOG, graph=support.metal_graph(),
                applied_plan=support.applied_metal_plan())
        except editplan.EditPlanError as error:
            canonical_errors = error
        self.assertIsNotNone(canonical_errors)
        self.assertIn("EDIT_INVALID",
                      {item["code"] for item in canonical_errors.diagnostics})

    def test_replacement_is_not_an_edit_type(self) -> None:
        bad = example("sound-edit-plan-metal.v1.json")
        bad["intent"]["editType"] = "replace"
        self.assertTrue(errors_of(bad))

    def test_outcome_fields_have_bounded_types(self) -> None:
        base = example("sound-edit-plan-structure.v1.json")
        bad = copy.deepcopy(base)
        bad["sharedImpact"][0]["affectsLayerIds"] = "metal-mix"
        self.assertTrue(errors_of(bad))
        bad_model = copy.deepcopy(base)
        bad_model["model"]["usage"] = {"input_tokens": 10}
        self.assertTrue(errors_of(bad_model))
        bad_revision = copy.deepcopy(base)
        bad_revision["editRevision"] = 0
        self.assertTrue(errors_of(bad_revision))


if __name__ == "__main__":
    unittest.main()
