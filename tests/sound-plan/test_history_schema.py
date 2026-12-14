"""I-020 · the published history schema accepts what the service really saves.

The Tech Leader validated two Studio-saved history files against
`docs/contracts/schemas/agent-project-history.v1.schema.json` and both failed:
`plans`, `project.fileSha256`, `message.draft`, the full draft record and the
plan's `model.usage` had all outgrown the schema.

These tests build history through the *real* writer (`anae_agent.history`), read
it back from disk, and validate the on-disk JSON — so the schema and the
serialisation cannot drift again. They also validate the embedded SoundPlan and
its mapping against the versioned SoundPlan contract, and prove the privacy
allow-list still rejects reasoning and credentials.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import jsonschema
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVICE_DIR = REPO_ROOT / "services" / "anae-api"
CORE_PYTHON = REPO_ROOT / "packages" / "anae-core" / "python"
for entry in (str(SERVICE_DIR), str(CORE_PYTHON)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from anae_agent import history as project_history  # noqa: E402
from anae_agent import soundplan  # noqa: E402

CONTRACTS = REPO_ROOT / "docs" / "contracts"
HISTORY_SCHEMA_PATH = CONTRACTS / "schemas" / "agent-project-history.v1.schema.json"
PLAN_SCHEMA_PATH = CONTRACTS / "sound-plan.v1.schema.json"
EDIT_PLAN_SCHEMA_PATH = CONTRACTS / "sound-edit-plan.v1.schema.json"
PLAN_URN = "urn:anae:contract:sound-plan:v1"
EDIT_PLAN_URN = "urn:anae:contract:sound-edit-plan:v1"

PLAN_SCHEMA = json.loads(PLAN_SCHEMA_PATH.read_text(encoding="utf-8"))
EDIT_PLAN_SCHEMA = json.loads(EDIT_PLAN_SCHEMA_PATH.read_text(encoding="utf-8"))
HISTORY_SCHEMA = json.loads(HISTORY_SCHEMA_PATH.read_text(encoding="utf-8"))
REGISTRY = Registry().with_resource(
    PLAN_URN, Resource.from_contents(PLAN_SCHEMA, default_specification=DRAFT202012))
REGISTRY = REGISTRY.with_resource(
    EDIT_PLAN_URN,
    Resource.from_contents(EDIT_PLAN_SCHEMA, default_specification=DRAFT202012))
HISTORY_VALIDATOR = jsonschema.Draft202012Validator(HISTORY_SCHEMA, registry=REGISTRY)
PLAN_VALIDATOR = jsonschema.Draft202012Validator(PLAN_SCHEMA)
MAPPING_VALIDATOR = jsonschema.Draft202012Validator(
    {"$ref": f"{PLAN_URN}#/$defs/mapping"}, registry=REGISTRY)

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


def model_plan() -> dict:
    return {
        "schemaVersion": "1.0",
        "intent": {"summary": "清脆的金属碰撞", "designType": "oneshot",
                   "durationSeconds": 1.4, "sources": ["metal"]},
        "layers": [
            {"layerId": "impact", "name": "冲击瞬态", "role": "短促宽频能量",
             "nodes": [{"nodeId": "impact-burst", "moduleId": "anae.noise-burst",
                        "moduleVersion": "0.1.0",
                        "parameters": {"duration": 0.012}}]},
            {"layerId": "ring", "name": "金属共振", "role": "非谐波模态共振",
             "nodes": [{"nodeId": "metal-low", "moduleId": "anae.modal-resonator",
                        "moduleVersion": "0.1.0",
                        "parameters": {"frequency": 420, "decay": 0.55,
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
    }


def candidate_graph(plan: dict) -> dict:
    nodes = []
    for node in [item for layer in plan["layers"] for item in layer.get("nodes") or []] \
            + list(plan.get("sharedNodes") or []):
        nodes.append({"id": node["nodeId"], "moduleId": node["moduleId"],
                      "moduleVersion": node["moduleVersion"],
                      "parameters": dict(node.get("parameters") or {}),
                      "envelopes": {key: [dict(point) for point in points]
                                    for key, points in (node.get("envelopes") or {}).items()}})
    connections = [{"id": item["connectionId"], "from": dict(item["from"]),
                    "to": dict(item["to"])} for item in plan.get("connections") or []]
    return {"graphId": "g", "revision": 4, "nodes": nodes,
            "connections": connections, "output": dict(plan["output"])}


def hosted_plan() -> dict:
    """A plan shaped exactly like the one the service persists."""

    canonical = soundplan.validate_plan(model_plan(), catalog=CATALOG)
    bound = soundplan.bind_host_identity(
        canonical,
        identity={"planId": "plan-0123456789abcdef", "createdAt":
                  "2026-12-14T09:00:00.000Z", "status": "validated",
                  "sessionId": "session-1", "graphId": "g", "fileName": "a.soundgraph",
                  "conversationId": "conv-1", "requestId": "req-1",
                  "taskId": "draft-task-1", "runId": None,
                  "baseGraphRevision": 3, "baseDefinitionRevision": 0,
                  "draftId": "draft-1", "appliedRevision": 4,
                  "appliedAt": "2026-12-14T09:00:05.000Z"},
        model={"model": "fake-chat", "provider": "local", "route": "plan",
               "latencyMs": 31, "synthetic": False,
               "usage": {"input_tokens": 320, "output_tokens": 260,
                         "total_tokens": 580, "reported": True,
                         "synthetic": False}})
    bound["intent"]["requestText"] = "帮我制作一声清脆的金属碰撞"
    bound = soundplan.apply_support_to_layers(bound)
    bound["status"] = "applied"
    bound["mapping"] = soundplan.map_plan_to_graph(
        bound, candidate_graph(bound), catalog=CATALOG,
        checked_at="2026-12-14T09:00:04.000Z", draft_id="draft-1")
    return bound


def history_bundle(plan: dict) -> dict:
    """A bundle mirroring a real Studio save: conversation + draft + plan."""

    draft_record = {
        "draftId": "draft-1",
        "conversationId": "conv-1",
        "baseGraphRevision": 3,
        "status": "applied",
        "createdAt": "2026-12-14T09:00:03.000Z",
        "summary": "金属碰撞：噪声瞬态 + 两个模态共振",
        "operationCount": 7,
        "instruction": "帮我制作一声清脆的金属碰撞",
        "operations": [
            {"type": "node.add", "node": {"id": "impact-burst",
                                          "moduleId": "anae.noise-burst",
                                          "moduleVersion": "0.1.0",
                                          "layerId": "main",
                                          "parameters": {"duration": 0.012}}},
            {"type": "connection.add", "connection": {
                "id": "burst-low",
                "from": {"nodeId": "impact-burst", "portId": "audioOut"},
                "to": {"nodeId": "metal-low", "portId": "audioIn"}}},
            {"type": "envelope.set", "nodeId": "metal-out", "parameterId": "gain",
             "points": [{"timeSeconds": 0.0, "value": 0.9},
                        {"timeSeconds": 1.2, "value": 0.0}]},
            {"type": "output.set",
             "output": {"nodeId": "metal-out", "portId": "audioOut"}},
        ],
        "draftGraphRevision": 4,
        "model": "fake-chat",
        "provider": "local",
        "usage": {"inputTokens": 320, "outputTokens": 260, "totalTokens": 580},
        "latencyMs": 31,
        "execution": {
            "status": "ok", "taskId": "draft-task-1", "mode": "appcontainer",
            "isolation": {"mode": "appcontainer", "verified": True, "warnings": []},
            "hostVerified": True, "graphId": "g", "baseGraphRevision": 3,
            "baseDefinitionRevision": 0,
            "attempts": [{"attempt": 1, "repair": False, "outcome": "accepted",
                          "stage": "execution",
                          "mapping": {"summary": {"implemented": 2},
                                      "shared": "implemented", "differences": []}}],
            "repair": {"budget": 1, "used": 0, "stopReason": "completed",
                       "differences": []},
            "modelCalls": 2,
            "planning": {"calls": 1, "source": "model", "planId": plan["planId"],
                         "budget": 1},
            "generation": {"calls": 1, "budget": 2, "repairCalls": 0},
            "defaultsApplied": [{"nodeId": "metal-low", "parameters": ["gain"]}],
            "usage": {"inputTokens": 320, "outputTokens": 260, "totalTokens": 580},
            "startedAt": "2026-12-14T09:00:00.000Z",
            "finishedAt": "2026-12-14T09:00:03.000Z",
            "durationMs": 3000, "stopReason": "completed",
            "codeSha256": "0" * 64, "graphSha256": "1" * 64,
        },
        "planId": plan["planId"],
    }
    return {
        "format": "anae-project-history",
        "version": 1,
        "conversations": [{
            "id": "conv-1",
            "title": "金属碰撞",
            "createdAt": "2026-12-14T08:59:00.000Z",
            "updatedAt": "2026-12-14T09:00:03.000Z",
            "messages": [
                {"id": "msg-1", "role": "user", "text": "帮我制作一声清脆的金属碰撞",
                 "createdAt": "2026-12-14T08:59:00.000Z", "status": "sent",
                 "attachments": []},
                {"id": "msg-2", "role": "assistant",
                 "text": "金属碰撞：噪声瞬态 + 两个模态共振",
                 "createdAt": "2026-12-14T09:00:03.000Z", "status": "completed",
                 "attachments": [], "model": "fake-chat", "provider": "local",
                 "usage": {"inputTokens": 320, "outputTokens": 260,
                           "totalTokens": 580},
                 "draft": {"draftId": "draft-1",
                           "summary": "金属碰撞：噪声瞬态 + 两个模态共振",
                           "operationCount": 7, "baseGraphRevision": 3,
                           "status": "created"}},
            ],
        }],
        "runs": [{
            "runId": "run-1", "conversationId": "conv-1", "status": "completed",
            "providerId": "local", "model": "fake-chat",
            "startedAt": "2026-12-14T08:59:00.000Z",
            "finishedAt": "2026-12-14T08:59:02.000Z",
            "latencyMs": 1200, "firstTokenMs": 300,
            "usage": {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15},
        }],
        "drafts": [draft_record],
        "plans": [{
            "planId": plan["planId"],
            "plan": plan,
            "mapping": plan["mapping"],
            "draftId": "draft-1",
            "status": "applied",
            "createdAt": plan["createdAt"],
            "updatedAt": "2026-12-14T09:00:05.000Z",
            "appliedRevision": 4,
            "appliedAt": "2026-12-14T09:00:05.000Z",
            "conversationId": "conv-1",
        }],
        "checkpoints": [],
    }


class RealHistorySchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="anae-history-schema-")
        self.project = Path(self.temp.name) / "metal.soundgraph"
        self.project.write_text(json.dumps({"name": "metal"}), encoding="utf-8")
        self.plan = hosted_plan()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write_bundle(self, bundle: dict) -> dict:
        # The Studio round-trips the binding it read from GET; a fresh bundle has
        # to carry the same `project` object or the writer rejects it.
        canonical = project_history.canonical_project_path(str(self.project))
        bound = dict(bundle)
        bound["project"] = {
            "key": project_history.project_key(canonical),
            "path": canonical,
            "fileName": Path(canonical).name,
            "graphId": "g",
            "createdAt": "2026-12-14T08:00:00.000Z",
            "fileSha256": None,
        }
        project_history.write_history(str(self.project), "g", bound)
        raw = project_history.history_file(str(self.project)).read_bytes()
        return json.loads(raw.decode("utf-8"))

    def assert_schema_valid(self, document: dict) -> None:
        errors = sorted(HISTORY_VALIDATOR.iter_errors(document),
                        key=lambda error: list(error.absolute_path))
        self.assertEqual(errors, [], [f"{list(e.absolute_path)}: {e.message}"
                                      for e in errors[:6]])

    def test_saved_history_matches_the_published_schema(self) -> None:
        stored = self.write_bundle(history_bundle(self.plan))
        self.assert_schema_valid(stored)
        # The additive members the schema used to miss are really there.
        self.assertIn("plans", stored)
        self.assertIsNotNone(stored["project"]["fileSha256"])
        self.assertIn("draft", stored["conversations"][0]["messages"][1])
        self.assertIn("operations", stored["drafts"][0])
        self.assertIn("execution", stored["drafts"][0])
        self.assertIn("synthetic", stored["plans"][0]["plan"]["model"])

    def test_embedded_plan_and_mapping_match_the_sound_plan_schema(self) -> None:
        stored = self.write_bundle(history_bundle(self.plan))
        record = stored["plans"][0]
        plan_errors = list(PLAN_VALIDATOR.iter_errors(record["plan"]))
        self.assertEqual(plan_errors, [], [f"{list(e.absolute_path)}: {e.message}"
                                           for e in plan_errors[:6]])
        mapping_errors = list(MAPPING_VALIDATOR.iter_errors(record["mapping"]))
        self.assertEqual(mapping_errors, [],
                         [f"{list(e.absolute_path)}: {e.message}"
                          for e in mapping_errors[:6]])

    def test_plan_usage_is_normalised_to_canonical_counters(self) -> None:
        stored = self.write_bundle(history_bundle(self.plan))
        usage = stored["plans"][0]["plan"]["model"]["usage"]
        self.assertEqual(sorted(usage), ["inputTokens", "outputTokens",
                                        "totalTokens"])
        self.assertEqual(usage["totalTokens"], 580)
        self.assertFalse(stored["plans"][0]["plan"]["model"]["synthetic"])

    def test_checked_in_examples_are_valid_and_schema_conformant(self) -> None:
        for name in ("metal", "engine"):
            with self.subTest(sample=name):
                document = json.loads(
                    (CONTRACTS / "examples" / f"sound-plan-{name}.v1.json")
                    .read_text(encoding="utf-8"))
                plan_errors = list(PLAN_VALIDATOR.iter_errors(document))
                self.assertEqual(plan_errors, [], [f"{list(e.absolute_path)}: {e.message}"
                                                   for e in plan_errors[:6]])
                record = {"planId": document["planId"], "plan": document,
                          "mapping": document.get("mapping"),
                          "status": document["status"],
                          "createdAt": document["createdAt"],
                          "updatedAt": document["createdAt"]}
                bundle = history_bundle(self.plan)
                bundle["plans"] = [record]
                stored = self.write_bundle(bundle)
                self.assert_schema_valid(stored)

    def test_reopened_and_saved_again_stays_valid(self) -> None:
        self.write_bundle(history_bundle(self.plan))
        loaded, status = project_history.load_history(str(self.project), "g")
        self.assertEqual(status["state"], "ok")
        stored = self.write_bundle(loaded)
        self.assert_schema_valid(stored)
        self.assertEqual(stored["plans"][0]["planId"], self.plan["planId"])

    def test_save_as_keeps_plans_valid_under_a_new_identity(self) -> None:
        self.write_bundle(history_bundle(self.plan))
        copy = Path(self.temp.name) / "metal-copy.soundgraph"
        copy.write_text(json.dumps({"name": "metal-copy"}), encoding="utf-8")
        copied = project_history.copy_history(str(self.project), str(copy), "g")
        self.assertTrue(copied.get("copied"), copied)
        raw = project_history.history_file(str(copy)).read_bytes()
        stored = json.loads(raw.decode("utf-8"))
        self.assert_schema_valid(stored)
        self.assertEqual(len(stored["plans"]), 1)
        self.assertNotEqual(stored["project"]["key"],
                            project_history.project_key(
                                project_history.canonical_project_path(self.project)))


class HistorySchemaNegativeTests(unittest.TestCase):
    def _write(self, bundle: dict) -> dict:
        canonical = project_history.canonical_project_path(str(self.project))
        bound = dict(bundle)
        bound["project"] = {
            "key": project_history.project_key(canonical),
            "path": canonical,
            "fileName": Path(canonical).name,
            "graphId": "g",
            "createdAt": "2026-12-14T08:00:00.000Z",
            "fileSha256": None,
        }
        project_history.write_history(str(self.project), "g", bound)
        raw = project_history.history_file(str(self.project)).read_bytes()
        return json.loads(raw.decode("utf-8"))

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="anae-history-negative-")
        self.project = Path(self.temp.name) / "negative.soundgraph"
        self.project.write_text("{}", encoding="utf-8")
        self.plan = hosted_plan()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_private_fields_are_rejected_by_the_writer(self) -> None:
        bundle = history_bundle(self.plan)
        bundle["plans"][0]["plan"]["reasoning"] = "hidden chain of thought"
        with self.assertRaises(project_history.HistoryError):
            project_history.write_history(str(self.project), "g", bundle)
        bundle = history_bundle(self.plan)
        bundle["plans"][0]["plan"]["model"]["apiKey"] = "sk-private"
        with self.assertRaises(project_history.HistoryError):
            project_history.write_history(str(self.project), "g", bundle)

    def test_unknown_plan_fields_are_rejected(self) -> None:
        bundle = history_bundle(self.plan)
        bundle["plans"][0]["unexpected"] = True
        with self.assertRaises(project_history.HistoryError):
            project_history.write_history(str(self.project), "g", bundle)

    def test_unknown_operation_type_is_rejected(self) -> None:
        bundle = history_bundle(self.plan)
        bundle["drafts"][0]["operations"].append({"type": "python.exec"})
        with self.assertRaises(project_history.HistoryError):
            project_history.write_history(str(self.project), "g", bundle)

    def test_unknown_plan_version_is_stored_read_only(self) -> None:
        bundle = history_bundle(self.plan)
        bundle["plans"][0]["plan"] = {"planId": self.plan["planId"],
                                      "schemaVersion": "2.0", "layers": []}
        bundle["plans"][0]["status"] = "unsupported-version"
        # The writer accepts the record; reading it back keeps it verbatim so an
        # unknown plan version degrades to read-only instead of disappearing.
        saved = self._write(bundle)
        self.assertEqual(saved["plans"][0]["plan"]["schemaVersion"], "2.0")
        self.assertEqual(saved["plans"][0]["status"], "unsupported-version")
        loaded, status = project_history.load_history(str(self.project), "g")
        self.assertEqual(status["state"], "ok")
        self.assertEqual(loaded["plans"][0]["plan"]["schemaVersion"], "2.0")

    def test_oversized_plan_record_is_rejected(self) -> None:
        bundle = history_bundle(self.plan)
        bundle["plans"][0]["plan"]["intent"]["summary"] = "x" * 400
        bundle["plans"][0]["plan"]["diagnostics"] = [
            {"severity": "error", "code": "PLAN_INVALID",
             "message": "y" * 4000} for _ in range(40)]
        with self.assertRaises(project_history.HistoryError):
            project_history.write_history(str(self.project), "g", bundle)


if __name__ == "__main__":
    unittest.main()
