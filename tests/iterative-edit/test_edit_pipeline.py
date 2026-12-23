"""M3-05: real HTTP + isolated build + native render for iterative editing.

The model is the controllable fake provider; everything else is real: the edit
plan validator, the host scope/preserve check, the restricted-operation
whitelist with node.remove/connection.remove, the isolated AppContainer build,
the native render path, project transactions and the project history.

What these tests do **not** claim: that a real model understands a real user's
edit wish. That is unverified without an authorised real provider.
"""

from __future__ import annotations

import copy
import json
import math
import struct
import sys
import unittest
from pathlib import Path

import edit_support as support
from anae_agent import editplan
from support import FakeModelServer, LiveAgentService

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACTS = REPO_ROOT / "docs" / "contracts"

PROJECTS = "/api/anae/v1/projects"
PLAN_URN = "urn:anae:contract:sound-plan:v1"
EDIT_PLAN_URN = "urn:anae:contract:sound-edit-plan:v1"

try:
    import jsonschema
    from referencing import Registry, Resource
    from referencing.jsonschema import DRAFT202012
except Exception:  # pragma: no cover - optional dependency
    jsonschema = None

HISTORY_SCHEMA = json.loads(
    (CONTRACTS / "schemas" / "agent-project-history.v1.schema.json").read_text(encoding="utf-8"))
EDIT_PLAN_SCHEMA = json.loads(
    (CONTRACTS / "sound-edit-plan.v1.schema.json").read_text(encoding="utf-8"))
PLAN_SCHEMA = json.loads(
    (CONTRACTS / "sound-plan.v1.schema.json").read_text(encoding="utf-8"))


def event_of(events: list, kind: str) -> dict:
    return next(event for event in events if event["type"] == kind)


def kinds(events: list) -> list:
    return [event["type"] for event in events]


def wav_segment(wav: bytes) -> tuple:
    """(samples, sample_rate, channels) from a 16-bit PCM WAV."""

    if len(wav) < 44 or wav[:4] != b"RIFF":
        return [], 0, 0
    channels = struct.unpack("<H", wav[22:24])[0]
    sample_rate = struct.unpack("<I", wav[24:28])[0]
    data = wav[44:]
    samples = struct.unpack(f"<{len(data) // 2}h", data[:len(data) - len(data) % 2])
    return list(samples), sample_rate, channels


def rms(samples: list, start: float = 0.0, end: float = 1.0) -> float:
    if not samples:
        return 0.0
    low = int(len(samples) * start)
    high = max(low + 1, int(len(samples) * end))
    segment = samples[low:high]
    return math.sqrt(sum(value * value for value in segment) / len(segment)) / 32768.0


def peak(samples: list) -> int:
    return max((abs(value) for value in samples), default=0)


class EditPipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fake = FakeModelServer().start()
        cls.service = LiveAgentService().start()
        cls.service.configure_profile(cls.fake.base_url, model="fake-chat")
        cls.client = cls.service.client
        # Warm the isolation capability probe once so per-test timing is stable.
        cls.fake.plans = [support.plan_reply(support.metal_plan())]
        cls.fake.contents = [json.dumps({"summary": "预热",
                                         "operations": support.metal_operations()})]
        warm = cls.client.post(PROJECTS, {"graphId": "warm-edit", "seed": 2})
        session = warm.json["value"]["sessionId"]
        started = cls.client.post(f"{PROJECTS}/{session}/agent/draft/tasks",
                                  {"instruction": "预热多轮编辑管线"})
        cls.client.stream(
            f"{PROJECTS}/{session}/agent/draft/tasks/"
            f"{started.json['value']['taskId']}/events")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.service.stop()
        cls.fake.stop()

    def setUp(self) -> None:
        self.fake.delay_seconds = 0.0
        self.fake.contents = []
        self.fake.plans = []
        self.fake.plan_content = None
        self.fake.edit_plans = []
        self.fake.edit_plan_content = None
        self.fake.edit_contents = []
        self.fake.edit_content = None
        response = self.client.post(
            PROJECTS, {"graphId": f"edit-{self._testMethodName}", "seed": 11})
        self.assertEqual(response.status_code, 200, response.text)
        self.session = response.json["value"]["sessionId"]
        self.base_revision = response.json["value"]["revision"]["graphRevision"]

    # -- helpers --------------------------------------------------------

    def start_task(self, instruction: str, *, mode=None, expected=None) -> list:
        body = {"instruction": instruction}
        if mode is not None:
            body["mode"] = mode
        if expected is not None:
            body["expectedGraphRevision"] = expected
        started = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks", body)
        self.assertEqual(started.status_code, 200, started.text)
        self.assertTrue(started.json.get("ok"), started.text)
        self.last_started = started.json["value"]
        return self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/"
            f"{started.json['value']['taskId']}/events")

    def graph(self) -> dict:
        return self.client.get(
            f"{PROJECTS}/{self.session}/graph").json["value"]["graph"]

    def revision(self) -> int:
        return self.client.get(
            f"{PROJECTS}/{self.session}").json["value"]["revision"]["graphRevision"]

    def create_metal(self) -> dict:
        self.fake.plans = [support.plan_reply(support.metal_plan())]
        self.fake.contents = [json.dumps({"summary": "金属碰撞",
                                          "operations": support.metal_operations()})]
        events = self.start_task("帮我制作一声清脆的金属碰撞音效",
                                 expected=self.base_revision)
        draft = event_of(events, "draft.created")["payload"]["draft"]
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.base_revision = applied.json["value"]["revision"]["graphRevision"]
        self.plan_id = applied.json["value"]["plan"]["planId"]
        return draft

    def run_edit(self, instruction: str, edit_plan: dict, operations,
                 *, expected=None, mode="edit", edit_reply=None,
                 op_replies=None, edit_replies=None) -> list:
        if edit_replies is not None:
            self.fake.edit_plans = list(edit_replies)
        else:
            self.fake.edit_plans = [edit_reply if edit_reply is not None
                                    else support.edit_plan_reply(edit_plan)]
        if op_replies is not None:
            self.fake.edit_contents = list(op_replies)
        elif operations:
            self.fake.edit_contents = [support.edit_ops_reply(operations)]
        else:
            self.fake.edit_contents = []
        return self.start_task(instruction, mode=mode,
                               expected=expected if expected is not None
                               else self.base_revision)

    def edit_draft(self, events: list) -> dict:
        return event_of(events, "draft.created")["payload"]["draft"]

    def preview(self, draft_id: str, side: str = "candidate", **extra):
        body = {"durationSeconds": 1.0, "sampleRate": 48000, "channels": 1,
                "side": side, **extra}
        return self.client.request(
            "POST",
            f"{PROJECTS}/{self.session}/agent/drafts/{draft_id}/preview", body)

    def commands(self, operations: list, command_id: str = "cmd") -> dict:
        response = self.client.post(
            f"{PROJECTS}/{self.session}/commands",
            {"commandId": command_id, "operations": operations})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json.get("ok"), response.text)
        self.base_revision = response.json["value"]["revision"]["graphRevision"]
        return response.json["value"]

    def edit_plan_requests(self, after: int = 0) -> list:
        found = []
        for request in self.fake.requests[after:]:
            text = json.dumps(request.get("body"), ensure_ascii=False)
            if "ANAE-TASK:sound-edit-plan" in text:
                found.append(request)
        return found

    def edit_program_requests(self, after: int = 0) -> list:
        found = []
        for request in self.fake.requests[after:]:
            text = json.dumps(request.get("body"), ensure_ascii=False)
            if "ANAE-TASK:sound-edit-program" in text:
                found.append(request)
        return found

    @staticmethod
    def prompt_text(request: dict) -> str:
        body = request.get("body") or {}
        return "\n".join(str(message.get("content") or "")
                         for message in body.get("messages") or [])

    # -- scenario A: multi-round metal collision ------------------------

    def test_round_two_extends_only_the_target_layer_and_keeps_the_rest(self) -> None:
        self.create_metal()
        before_graph = self.graph()
        before_revision = self.revision()
        events = self.run_edit(
            "保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。",
            support.metal_edit_plan(),
            [{"type": "parameter.set", "nodeId": "metal-high",
              "parameterId": "decay", "value": 0.6}])
        listing = kinds(events)
        for expected in ("edit.started", "edit.targets.located",
                         "edit.constraints.checked", "edit.plan.created",
                         "edit.diff.computed", "draft.created"):
            self.assertIn(expected, listing, listing)
        self.assertLess(listing.index("edit.started"),
                        listing.index("edit.plan.created"))
        self.assertLess(listing.index("edit.plan.created"),
                        listing.index("execution.started"))
        self.assertLess(listing.index("execution.completed"),
                        listing.index("edit.diff.computed"))
        # A preview/apply never happened yet, so nothing is written.
        self.assertEqual(self.revision(), before_revision)

        plan_event = event_of(events, "edit.plan.created")["payload"]
        self.assertEqual(plan_event["editType"], "parameter")
        self.assertEqual(plan_event["editPlan"]["intent"]["editType"], "parameter")
        self.assertEqual(plan_event["targets"]["parameters"][0]["parameterId"], "decay")
        self.assertEqual(plan_event["preserve"]["layers"][0]["layerId"],
                         "impact-transient")
        self.assertEqual(plan_event["editPlan"]["appliedPlanId"],
                         self.plan_id)

        diff_event = event_of(events, "edit.diff.computed")["payload"]
        self.assertEqual(diff_event["summary"]["changedParameters"], 1)
        self.assertEqual(diff_event["summary"]["addedNodes"], 0)
        self.assertEqual(diff_event["summary"]["removedNodes"], 0)
        self.assertEqual(diff_event["summary"]["changedEnvelopes"], 0)
        self.assertEqual(diff_event["changedParameters"], [{
            "nodeId": "metal-high", "parameterId": "decay",
            "before": 0.18, "after": 0.6}])
        self.assertEqual(diff_event["addedConnections"], [])
        self.assertEqual(diff_event["removedConnections"], [])

        checked = event_of(events, "edit.constraints.checked")["payload"]
        self.assertTrue(checked["passed"], checked)
        self.assertEqual(checked["violations"], [])
        self.assertEqual({item["id"]: item["ok"] for item in checked["preserve"]},
                         {"impact-transient": True, "metal-low": True})

        draft = self.edit_draft(events)
        self.assertEqual(draft["mode"], "edit")
        self.assertEqual(draft["editId"], plan_event["editId"])
        self.assertTrue(draft["editScope"]["passed"])
        self.assertEqual(draft["editPlan"]["intent"]["summary"],
                         "延长高频金属共鸣的衰减")
        self.assertEqual(draft["editScope"]["sharedImpact"], [])
        self.assertEqual(draft["execution"]["repair"]["stopReason"], "completed")
        self.assertEqual(draft["execution"]["planning"]["calls"], 1)
        self.assertEqual(draft["execution"]["planning"]["source"], "edit-plan")
        # The original plan was not replaced: the draft references it and the
        # original layer parameters are untouched.
        self.assertEqual(draft["plan"]["planId"], self.plan_id)
        high_node = next(node for node in draft["plan"]["layers"]
                         if node["layerId"] == "metal-high")
        self.assertEqual(high_node["nodes"][0]["parameters"]["decay"], 0.18)
        self.assertEqual(draft["plan"]["appliedRevision"], self.base_revision)
        # The re-evaluated mapping describes the *edit candidate* and marks the
        # intentionally changed layer as different, instead of pretending.
        mapping = draft["mapping"]
        self.assertEqual(mapping["graphRevision"], self.base_revision + 1)
        high_mapping = next(layer for layer in mapping["layers"]
                            if layer["layerId"] == "metal-high")
        self.assertNotEqual(high_mapping["status"], "implemented")
        self.assertIn("decay", high_mapping["reason"])

        # Before/after previews: same format, from the real engine, no writes.
        base_preview = self.preview(draft["draftId"], "base")
        candidate_preview = self.preview(draft["draftId"], "candidate")
        self.assertEqual(base_preview.status_code, 200, base_preview.text[:300])
        self.assertEqual(candidate_preview.status_code, 200,
                         candidate_preview.text[:300])
        self.assertEqual(base_preview.headers.get("x-anae-preview-side"), "base")
        self.assertEqual(candidate_preview.headers.get("x-anae-preview-side"),
                         "candidate")
        for header in ("x-anae-preview-sample-rate", "x-anae-preview-channels",
                       "x-anae-preview-duration-seconds"):
            self.assertEqual(base_preview.headers.get(header),
                             candidate_preview.headers.get(header))
        self.assertEqual(self.revision(), before_revision)
        base_samples, rate, channels = wav_segment(base_preview.body)
        candidate_samples, _, _ = wav_segment(candidate_preview.body)
        self.assertEqual((rate, channels), (48000, 1))
        self.assertGreater(peak(base_samples), 100)
        # Extending the high resonance keeps more energy in the tail.
        self.assertGreater(rms(candidate_samples, 0.45, 0.95),
                           rms(base_samples, 0.45, 0.95) * 1.2)

        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json["value"]["revision"]["graphRevision"],
                         before_revision + 1)
        after_graph = self.graph()
        after_nodes = {node["id"]: node for node in after_graph["nodes"]}
        before_nodes = {node["id"]: node for node in before_graph["nodes"]}
        self.assertEqual(after_nodes["metal-high"]["parameters"]["decay"], 0.6)
        # Non-target nodes and non-target parameters are byte-identical.
        for node_id in before_nodes:
            if node_id == "metal-high":
                continue
            self.assertEqual(after_nodes[node_id], before_nodes[node_id], node_id)
        self.assertEqual(after_nodes["metal-high"]["parameters"]["gain"],
                         before_nodes["metal-high"]["parameters"]["gain"])
        self.assertEqual(after_nodes["metal-high"]["parameters"]["frequency"],
                         before_nodes["metal-high"]["parameters"]["frequency"])
        self.assertEqual(after_graph["connections"], before_graph["connections"])
        self.assertEqual(after_graph["output"], before_graph["output"])
        # Applying the candidate makes the project preview byte-identical to the
        # candidate preview that was auditioned (same seeds, same graph).
        project_preview = self.client.request(
            "POST", f"{PROJECTS}/{self.session}/preview",
            {"durationSeconds": 1.0, "sampleRate": 48000, "channels": 1})
        self.assertEqual(project_preview.status_code, 200, project_preview.text[:200])
        self.assertEqual(project_preview.body, candidate_preview.body)

        # The edit record advanced; the original plan record is still the plan
        # that was applied in round one (immutable design record).
        listed = self.client.get(f"{PROJECTS}/{self.session}/agent/edits")
        edits = listed.json["value"]["edits"]
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0]["editId"], draft["editId"])
        self.assertEqual(edits[0]["status"], "applied")
        self.assertEqual(edits[0]["appliedRevision"], before_revision + 1)
        self.assertEqual(edits[0]["baseGraphRevision"], before_revision)
        self.assertEqual(edits[0]["scopeCheck"]["passed"], True)
        original = self.client.get(
            f"{PROJECTS}/{self.session}/agent/plans/{self.plan_id}"
        ).json["value"]["plan"]
        self.assertEqual(original["appliedRevision"], self.base_revision)
        self.assertEqual(original["layers"][2]["nodes"][0]["parameters"]["decay"], 0.18)

        # One transaction: undo restores the pre-edit graph, redo re-applies it.
        undone = self.client.post(f"{PROJECTS}/{self.session}/undo", {})
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertEqual(self.revision(), before_revision + 2)
        self.assertEqual(
            {node["id"]: node for node in self.graph()["nodes"]}["metal-high"]
            ["parameters"]["decay"], 0.18)
        redone = self.client.post(f"{PROJECTS}/{self.session}/redo", {})
        self.assertEqual(redone.status_code, 200, redone.text)
        self.assertEqual(
            {node["id"]: node for node in self.graph()["nodes"]}["metal-high"]
            ["parameters"]["decay"], 0.6)

    def test_round_three_inherits_round_two_and_uses_the_latest_state(self) -> None:
        self.create_metal()
        first = self.edit_draft(
            self.run_edit(
                "保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。",
                support.metal_edit_plan(),
                [{"type": "parameter.set", "nodeId": "metal-high",
                  "parameterId": "decay", "value": 0.6}]))
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{first['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.base_revision = applied.json["value"]["revision"]["graphRevision"]

        before = len(self.fake.requests)
        events = self.run_edit(
            "把刚才那层的音量降低一点，其他设置保持刚才的结果。",
            support.gain_edit_plan(),
            [{"type": "parameter.set", "nodeId": "metal-high",
              "parameterId": "gain", "value": 0.25}])
        draft = self.edit_draft(events)
        self.assertTrue(draft["editScope"]["passed"])
        self.assertEqual(draft["editDiff"]["counts"]["changedParameters"], 1)
        self.assertEqual(draft["editDiff"]["nodes"]["changed"][0]["changes"][0]["after"],
                         0.25)

        # The edit-planning prompt carried the CURRENT graph (decay 0.6), the
        # applied plan and the previous edit record (so "刚才那层" is resolvable),
        # and it did not rely on any keyword-specific host logic.
        requests = self.edit_plan_requests(before)
        self.assertEqual(len(requests), 1)
        prompt = self.prompt_text(requests[0])
        self.assertIn('"decay":0.6', prompt)
        self.assertIn('"id":"metal-high"', prompt)
        self.assertIn("metal-high", prompt)
        self.assertIn("上一次编辑记录", prompt)
        self.assertIn("decay", prompt)

        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        nodes = {node["id"]: node for node in self.graph()["nodes"]}
        self.assertEqual(nodes["metal-high"]["parameters"]["decay"], 0.6)
        self.assertEqual(nodes["metal-high"]["parameters"]["gain"], 0.25)
        self.assertEqual(nodes["metal-low"]["parameters"]["decay"], 0.55)
        self.assertEqual(nodes["metal-low"]["parameters"]["gain"], 0.7)
        edits = self.client.get(
            f"{PROJECTS}/{self.session}/agent/edits").json["value"]["edits"]
        self.assertEqual([item["status"] for item in edits], ["applied", "applied"])

    def test_round_four_adds_a_low_resonance_layer_without_rebuilding(self) -> None:
        self.create_metal()
        before = self.graph()
        before_revision = self.revision()
        events = self.run_edit(
            "再加一点低频机械震动，让撞击更有重量。",
            support.low_mech_edit_plan(), support.low_mech_operations())
        draft = self.edit_draft(events)
        self.assertEqual(draft["mode"], "edit")
        self.assertTrue(draft["editScope"]["passed"], draft["editScope"]["violations"])
        self.assertEqual(draft["editDiff"]["counts"]["addedNodes"], 1)
        self.assertEqual(draft["editDiff"]["counts"]["addedConnections"], 2)
        self.assertEqual(draft["editDiff"]["counts"]["removedNodes"], 0)
        self.assertEqual(draft["editDiff"]["counts"]["removedConnections"], 0)
        self.assertEqual(draft["editDiff"]["counts"]["changedParameters"], 1)
        mix = next(item for item in draft["editScope"]["sharedImpact"]
                   if item["nodeId"] == "metal-mix")
        self.assertEqual(mix["effect"], "additive")
        self.assertTrue(mix["additive"])
        self.assertEqual(draft["operations"][0]["type"], "node.add")
        self.assertIn("mech-low", draft["code"])
        # The edit plan shows the expected shared impact, and the generated code
        # is readable without reading the whole plan.
        self.assertEqual(draft["editPlan"]["sharedImpact"][0]["nodeId"], "metal-mix")

        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json["value"]["revision"]["graphRevision"],
                         before_revision + 1)
        after = self.graph()
        before_nodes = {node["id"]: node for node in before["nodes"]}
        after_nodes = {node["id"]: node for node in after["nodes"]}
        self.assertIn("mech-low", after_nodes)
        self.assertEqual(after_nodes["mech-low"]["moduleId"], "anae.modal-resonator")
        self.assertEqual(after_nodes["metal-mix"]["parameters"]["inputs"], 3)
        for node_id, node in before_nodes.items():
            if node_id == "metal-mix":
                continue
            self.assertEqual(after_nodes[node_id], node, node_id)
        before_wires = {item["id"]: item for item in before["connections"]}
        after_wires = {item["id"]: item for item in after["connections"]}
        self.assertEqual(set(after_wires) - set(before_wires),
                         {"wire-burst-mech", "wire-mech-mix"})
        self.assertEqual(set(before_wires) - set(after_wires), set())
        for wire_id, wire in before_wires.items():
            self.assertEqual(after_wires[wire_id], wire)
        self.assertEqual(after["output"], before["output"])
        # One undo removes the added layer and restores the mixer capacity.
        self.client.post(f"{PROJECTS}/{self.session}/undo", {})
        reverted = {node["id"]: node for node in self.graph()["nodes"]}
        self.assertNotIn("mech-low", reverted)
        self.assertEqual(reverted["metal-mix"]["parameters"]["inputs"], 2)
        self.client.post(f"{PROJECTS}/{self.session}/redo", {})
        self.assertIn("mech-low",
                      {node["id"] for node in self.graph()["nodes"]})

    def test_existing_events_and_envelopes_are_preserved(self) -> None:
        # A plain project with a real timeline trigger event: a local edit must
        # leave the event and everything it points at untouched.
        seeded = self.commands([
            {"type": "node.add", "node": {
                "id": "tone", "moduleId": "anae.sine", "moduleVersion": "0.1.0",
                "layerId": "main", "parameters": {"frequency": 220}}},
            {"type": "node.add", "node": {
                "id": "gate", "moduleId": "anae.gate", "moduleVersion": "0.1.0",
                "layerId": "main", "parameters": {}}},
            {"type": "connection.add", "connection": {
                "id": "wire-tone-gate",
                "from": {"nodeId": "tone", "portId": "audioOut"},
                "to": {"nodeId": "gate", "portId": "audioIn"}}},
            {"type": "timeline.add", "event": {
                "id": "ev-pulse", "type": "trigger", "timeSeconds": 0.5,
                "target": {"nodeId": "gate", "portId": "open"}}},
            {"type": "output.set", "output": {"nodeId": "gate",
                                              "portId": "audioOut"}},
        ], "seed-event")
        self.assertEqual([item["id"] for item in self.graph()["timeline"]],
                         ["ev-pulse"])
        before = self.graph()
        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "把音高提高到 330Hz", "editType": "parameter"},
            "targets": {"parameters": [{"nodeId": "tone",
                                        "parameterId": "frequency",
                                        "change": "higher", "expectedValue": 330}]},
        }
        events = self.run_edit(
            "只把音高提高到 330Hz，其他不要动。", plan,
            [{"type": "parameter.set", "nodeId": "tone",
              "parameterId": "frequency", "value": 330}])
        draft = self.edit_draft(events)
        self.assertEqual(draft["editDiff"]["counts"]["changedTimelineEvents"], 0)
        self.assertEqual(draft["editDiff"]["counts"]["changedEnvelopes"], 0)
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        graph = self.graph()
        self.assertEqual([item["id"] for item in graph["timeline"]], ["ev-pulse"])
        self.assertEqual(graph["timeline"][0]["target"],
                         {"nodeId": "gate", "portId": "open"})
        after_nodes = {node["id"]: node for node in graph["nodes"]}
        before_nodes = {node["id"]: node for node in before["nodes"]}
        self.assertEqual(after_nodes["gate"], before_nodes["gate"])
        self.assertEqual(after_nodes["tone"]["parameters"]["frequency"], 330)
        self.assertEqual(after_nodes["tone"]["moduleId"], "anae.sine")
        self.assertEqual([item["id"] for item in graph["connections"]],
                         ["wire-tone-gate"])
        self.assertEqual(graph["output"], before["output"])

    # -- scenario B: manual edits between rounds -------------------------

    def test_unrenderable_structure_is_repaired_by_adding_its_excitation(self) -> None:
        # A resonant layer with a dangling audio input builds as a valid graph but
        # cannot be rendered. The host probes a throw-away render, reports
        # EDIT_CANDIDATE_UNRENDERABLE and uses the same repair budget.
        self.create_metal()
        broken = [
            {"type": "node.add", "node": {
                "id": "mech-low", "moduleId": "anae.modal-resonator",
                "moduleVersion": "0.1.0", "layerId": "main",
                "parameters": {"frequency": 130, "decay": 0.7, "gain": 0.4}}},
            {"type": "parameter.set", "nodeId": "metal-mix",
             "parameterId": "inputs", "value": 3},
            {"type": "connection.add", "connection": {
                "id": "wire-mech-mix",
                "from": {"nodeId": "mech-low", "portId": "audioOut"},
                "to": {"nodeId": "metal-mix", "portId": "in3"}}},
        ]
        events = self.run_edit(
            "再加一点低频机械震动，让撞击更有重量。",
            support.low_mech_edit_plan(), None,
            op_replies=[support.edit_ops_reply(broken),
                        support.edit_ops_reply(support.low_mech_operations())])
        listing = kinds(events)
        checked = [event["payload"] for event in events
                   if event["type"] == "edit.render.checked"]
        self.assertEqual([item["passed"] for item in checked], [False, True])
        self.assertEqual(checked[0]["error"]["code"], "EDIT_RENDER_FAILED")
        self.assertIn("mech-low", checked[0]["error"]["message"])
        repairs = [event["payload"] for event in events
                   if event["type"] == "repair.started"]
        self.assertEqual(repairs[0]["reason"], "edit_render")
        draft = self.edit_draft(events)
        self.assertTrue(draft["editScope"]["passed"], draft["editScope"]["violations"])
        self.assertEqual(draft["execution"]["repair"]["used"], 1)
        self.assertEqual(draft["execution"]["generation"]["calls"], 2)
        preview = self.preview(draft["draftId"], "candidate")
        self.assertEqual(preview.status_code, 200, preview.text[:300])
        samples, _, _ = wav_segment(preview.body)
        self.assertGreater(peak(samples), 100)
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        wires = {item["id"] for item in self.graph()["connections"]}
        self.assertTrue({"wire-burst-mech", "wire-mech-mix"} <= wires)

    def test_unrenderable_candidate_is_never_offered_as_a_draft(self) -> None:
        self.create_metal()
        before = self.graph()
        broken = [
            {"type": "node.add", "node": {
                "id": "mech-low", "moduleId": "anae.modal-resonator",
                "moduleVersion": "0.1.0", "layerId": "main",
                "parameters": {"frequency": 130, "decay": 0.7, "gain": 0.4}}},
            {"type": "parameter.set", "nodeId": "metal-mix",
             "parameterId": "inputs", "value": 3},
            {"type": "connection.add", "connection": {
                "id": "wire-mech-mix",
                "from": {"nodeId": "mech-low", "portId": "audioOut"},
                "to": {"nodeId": "metal-mix", "portId": "in3"}}},
        ]
        events = self.run_edit(
            "再加一点低频机械震动，让撞击更有重量。",
            support.low_mech_edit_plan(), None,
            op_replies=[support.edit_ops_reply(broken),
                        support.edit_ops_reply(broken)])
        listing = kinds(events)
        self.assertNotIn("draft.created", listing)
        failed = event_of(events, "draft.failed")["payload"]
        self.assertEqual(failed["error"]["code"], "EDIT_CANDIDATE_UNRENDERABLE")
        self.assertIn("EDIT_CANDIDATE_UNRENDERABLE",
                      {item["code"] for item in failed["diagnostics"]})
        self.assertEqual(self.graph(), before)
        self.assertEqual(self.revision(), self.base_revision)
        self.assertEqual(
            self.client.get(f"{PROJECTS}/{self.session}/agent/edits")
            .json["value"]["edits"], [])

    # -- scenario B: manual edits between rounds -------------------------

    def test_manual_edit_between_rounds_is_preserved_and_plan_is_stale(self) -> None:
        self.create_metal()
        self.run_edit(
            "保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。",
            support.metal_edit_plan(),
            [{"type": "parameter.set", "nodeId": "metal-high",
              "parameterId": "decay", "value": 0.6}])
        draft = self.edit_draft(
            self.run_edit(
                "保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。",
                support.metal_edit_plan(),
                [{"type": "parameter.set", "nodeId": "metal-high",
                  "parameterId": "decay", "value": 0.6}]))
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.base_revision = applied.json["value"]["revision"]["graphRevision"]
        # The user edits a *non-target* node by hand between rounds.
        self.commands([{"type": "parameter.set", "nodeId": "metal-low",
                        "parameterId": "frequency", "value": 500}], "manual-edit")
        before = len(self.fake.requests)
        events = self.run_edit(
            "把刚才那层的音量降低一点，其他设置保持刚才的结果。",
            support.gain_edit_plan(),
            [{"type": "parameter.set", "nodeId": "metal-high",
              "parameterId": "gain", "value": 0.25}])
        draft = self.edit_draft(events)
        self.assertTrue(draft["editScope"]["passed"], draft["editScope"]["violations"])
        started = event_of(events, "edit.started")["payload"]
        self.assertTrue(started["planStale"], started)
        prompt = self.prompt_text(self.edit_plan_requests(before)[0])
        self.assertIn('"stale":true', prompt)
        self.assertIn('"frequency":500', prompt)
        self.assertIn('"decay":0.6', prompt)
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        nodes = {node["id"]: node for node in self.graph()["nodes"]}
        self.assertEqual(nodes["metal-low"]["parameters"]["frequency"], 500)
        self.assertEqual(nodes["metal-high"]["parameters"]["decay"], 0.6)
        self.assertEqual(nodes["metal-high"]["parameters"]["gain"], 0.25)
        # Undo restores the state after the manual edit (decay 0.6, freq 500).
        self.client.post(f"{PROJECTS}/{self.session}/undo", {})
        nodes = {node["id"]: node for node in self.graph()["nodes"]}
        self.assertEqual(nodes["metal-low"]["parameters"]["frequency"], 500)
        self.assertEqual(nodes["metal-high"]["parameters"]["decay"], 0.6)
        self.assertEqual(nodes["metal-high"]["parameters"]["gain"], 0.45)

    # -- scenario C: locks and shared paths ------------------------------

    def test_locked_target_is_refused_before_any_generation_or_write(self) -> None:
        self.create_metal()
        self.commands([{"type": "node.lock.set", "nodeId": "metal-high",
                        "locked": True}], "lock-high")
        before_graph = self.graph()
        before_revision = self.revision()
        before_calls = len(self.fake.requests)
        events = self.run_edit(
            "把高频层的衰减延长一点。",
            support.metal_edit_plan(),
            [{"type": "parameter.set", "nodeId": "metal-high",
              "parameterId": "decay", "value": 0.6}])
        failed = event_of(events, "draft.failed")["payload"]
        self.assertEqual(failed["error"]["code"], "EDIT_LOCKED")
        self.assertIn("锁定", json.dumps(failed["diagnostics"], ensure_ascii=False))
        self.assertNotIn("execution.started", kinds(events))
        self.assertNotIn("draft.created", kinds(events))
        self.assertEqual(self.edit_program_requests(before_calls), [])
        self.assertEqual(self.revision(), before_revision)
        self.assertEqual(self.graph(), before_graph)
        self.assertEqual(
            self.client.get(f"{PROJECTS}/{self.session}/agent/edits")
            .json["value"]["edits"], [])

    def test_shared_path_change_for_a_preserved_layer_is_blocked_before_generation(self) -> None:
        self.create_metal()
        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "把总线增益降一点", "editType": "parameter"},
            "targets": {"parameters": [{"nodeId": "metal-out",
                                        "parameterId": "gain", "change": "lower",
                                        "expectedValue": 0.3}]},
            "preserve": {"layers": [{"layerId": "impact-transient",
                                     "reason": "保留撞击瞬态"}]},
            "sharedImpact": [{"nodeId": "metal-out", "effect": "modifies",
                              "affectsLayerIds": ["impact-transient",
                                                  "metal-low", "metal-high"]}],
        }
        before_graph = self.graph()
        before_calls = len(self.fake.requests)
        events = self.run_edit(
            "把总输出音量降低一点，但保留撞击瞬态。", plan,
            [{"type": "parameter.set", "nodeId": "metal-out",
              "parameterId": "gain", "value": 0.3}])
        checked = event_of(events, "edit.dependencies.checked")["payload"]
        self.assertTrue(checked["blocked"])
        self.assertIn("EDIT_SHARED_IMPACT_ON_PRESERVED",
                      [item["code"] for item in checked["blockers"]])
        failed = event_of(events, "draft.failed")["payload"]
        self.assertEqual(failed["error"]["code"], "EDIT_SHARED_IMPACT_ON_PRESERVED")
        self.assertEqual(self.edit_program_requests(before_calls), [])
        self.assertNotIn("execution.started", kinds(events))
        self.assertEqual(self.graph(), before_graph)
        self.assertEqual(self.revision(), self.base_revision)

    def test_declared_shared_output_change_is_reported_and_allowed(self) -> None:
        self.create_metal()
        lowered = [{"timeSeconds": 0.0, "value": 0.45},
                   {"timeSeconds": 0.08, "value": 0.3},
                   {"timeSeconds": 1.3, "value": 0.0}]
        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "整体降低输出增益包络", "editType": "envelope"},
            "targets": {"envelopes": [{"nodeId": "metal-out",
                                       "parameterId": "gain",
                                       "expectedPoints": lowered,
                                       "reason": "整体压低输出电平"}]},
            "sharedImpact": [{"nodeId": "metal-out", "effect": "modifies",
                              "affectsLayerIds": ["impact-transient",
                                                  "metal-low", "metal-high"],
                              "reason": "共享输出增益影响全部声层"}],
        }
        events = self.run_edit("把总输出音量整体压低一半。", plan,
                               [{"type": "envelope.set", "nodeId": "metal-out",
                                 "parameterId": "gain", "points": lowered}])
        draft = self.edit_draft(events)
        self.assertTrue(draft["editScope"]["passed"], draft["editScope"]["violations"])
        impacts = {item["nodeId"]: item for item in draft["editScope"]["sharedImpact"]}
        self.assertEqual(impacts["metal-out"]["effect"], "modifies")
        self.assertTrue(impacts["metal-out"]["declared"])
        self.assertEqual(sorted(draft["editScope"]["summary"]["affectedPlanLayers"]),
                         ["impact-transient", "metal-high", "metal-low"])
        self.assertEqual(draft["editScope"]["violations"], [])
        base_preview = self.preview(draft["draftId"], "base")
        candidate_preview = self.preview(draft["draftId"], "candidate")
        base_samples, _, _ = wav_segment(base_preview.body)
        candidate_samples, _, _ = wav_segment(candidate_preview.body)
        # A shared output package really changes the audible result; the plan
        # declared that impact so the user can see it before applying.
        self.assertLess(rms(candidate_samples), rms(base_samples) * 0.65)
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        nodes = {node["id"]: node for node in self.graph()["nodes"]}
        self.assertEqual(nodes["metal-out"]["envelopes"]["gain"], lowered)
        self.assertEqual(nodes["metal-high"]["parameters"]["decay"], 0.18)

    def test_static_parameter_under_an_envelope_is_flagged_not_faked(self) -> None:
        # metal-out.gain is automated by an envelope; changing only its static
        # value does not change the audible result. The host must say so instead
        # of pretending the audio changed.
        self.create_metal()
        from anae_agent import editplan as edit_contract

        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "把输出静态增益改成 0.3", "editType": "parameter"},
            "targets": {"parameters": [{"nodeId": "metal-out",
                                        "parameterId": "gain", "change": "lower",
                                        "expectedValue": 0.3}]},
            "sharedImpact": [{"nodeId": "metal-out", "effect": "modifies",
                              "affectsLayerIds": ["impact-transient",
                                                  "metal-low", "metal-high"]}],
        }
        events = self.run_edit("把输出增益的静态值改成 0.3。", plan,
                               [{"type": "parameter.set", "nodeId": "metal-out",
                                 "parameterId": "gain", "value": 0.3}])
        created = event_of(events, "edit.plan.created")["payload"]
        self.assertIn("EDIT_PARAMETER_UNDER_ENVELOPE",
                      [note["code"] for note in created["notes"]])
        draft = self.edit_draft(events)
        self.assertEqual(draft["editNotes"][0]["code"],
                         "EDIT_PARAMETER_UNDER_ENVELOPE")
        self.assertEqual(draft["editDiff"]["counts"]["changedEnvelopes"], 0)
        base_samples, _, _ = wav_segment(self.preview(draft["draftId"], "base").body)
        candidate_samples, _, _ = wav_segment(
            self.preview(draft["draftId"], "candidate").body)
        # The static value changed, the envelope still dominates the level, so the
        # audible level barely moves; the warning is what keeps this honest.
        self.assertAlmostEqual(rms(candidate_samples), rms(base_samples), delta=0.02)
        self.assertTrue(edit_contract.semantic_diff(
            self.graph(), self.graph())["empty"])
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        node = next(node for node in self.graph()["nodes"]
                    if node["id"] == "metal-out")
        self.assertEqual(node["parameters"]["gain"], 0.3)
        self.assertEqual(len(node["envelopes"]["gain"]), 3)

    # -- scenario E: a project without any Agent history -----------------

    def test_plain_project_edit_by_explicit_node_without_history(self) -> None:
        self.commands([
            {"type": "node.add", "node": {
                "id": "tone", "moduleId": "anae.sine", "moduleVersion": "0.1.0",
                "layerId": "main", "parameters": {"frequency": 220}}},
            {"type": "output.set", "output": {"nodeId": "tone",
                                              "portId": "audioOut"}},
        ], "seed-tone")
        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "把正弦音高提高到 330Hz", "editType": "parameter"},
            "targets": {"parameters": [{"nodeId": "tone",
                                        "parameterId": "frequency",
                                        "change": "higher", "expectedValue": 330}]},
            "constraints": {"hard": ["只改音高"]},
        }
        events = self.run_edit("把 tone 的频率改成 330Hz。", plan,
                               [{"type": "parameter.set", "nodeId": "tone",
                                 "parameterId": "frequency", "value": 330}])
        started = event_of(events, "edit.started")["payload"]
        self.assertFalse(started["hasAppliedPlan"])
        plan_event = event_of(events, "edit.plan.created")["payload"]
        self.assertIsNone(plan_event["editPlan"]["appliedPlanId"])
        draft = self.edit_draft(events)
        self.assertEqual(draft["mode"], "edit")
        self.assertIsNone(draft["plan"])
        self.assertIsNone(draft["mapping"])
        self.assertEqual(draft["editScope"]["summary"]["affectedPlanLayers"], [])
        self.assertTrue(draft["editScope"]["passed"], draft["editScope"]["violations"])
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        node = next(node for node in self.graph()["nodes"] if node["id"] == "tone")
        self.assertEqual(node["parameters"]["frequency"], 330)
        self.assertEqual(node["parameters"]["frequency"], 330)
        edit = self.client.get(f"{PROJECTS}/{self.session}/agent/edits"
                               ).json["value"]["edits"][0]
        self.assertIsNone(edit["planId"])

    # -- clarification ---------------------------------------------------

    def test_ambiguous_request_asks_for_clarification_and_writes_nothing(self) -> None:
        self.create_metal()
        before_graph = self.graph()
        before_revision = self.revision()
        before_calls = len(self.fake.requests)
        ambiguous = {
            "schemaVersion": "1.0",
            "intent": {"summary": "不确定调哪一层", "editType": "clarify"},
            "clarification": {
                "needed": True,
                "question": "你要调低的是「低频金属模态」还是「高频金属模态」？",
                "candidates": [
                    {"kind": "layer", "id": "metal-low", "label": "低频金属模态",
                     "reason": "较慢的低频共鸣"},
                    {"kind": "layer", "id": "metal-high", "label": "高频金属模态",
                     "reason": "明亮的高频细节"},
                ]},
        }
        events = self.run_edit("把那个声音调低一点。", ambiguous, [])
        asked = event_of(events, "edit.clarification")["payload"]
        self.assertIn("低频金属模态", asked["question"])
        self.assertEqual([item["id"] for item in asked["candidates"]],
                         ["metal-low", "metal-high"])
        self.assertFalse(asked["written"])
        failed = event_of(events, "draft.failed")["payload"]
        self.assertEqual(failed["error"]["code"], "EDIT_CLARIFICATION")
        self.assertEqual(failed["error"]["message"], asked["question"])
        self.assertNotIn("draft.created", kinds(events))
        self.assertNotIn("execution.started", kinds(events))
        self.assertEqual(self.edit_program_requests(before_calls), [])
        self.assertEqual(self.graph(), before_graph)
        self.assertEqual(self.revision(), before_revision)
        self.assertEqual(
            self.client.get(f"{PROJECTS}/{self.session}/agent/edits")
            .json["value"]["edits"], [])

    # -- failure cases: nothing is written -------------------------------

    def test_full_graph_replacement_is_rejected_after_the_repair_budget(self) -> None:
        self.create_metal()
        before_graph = self.graph()
        before_revision = self.revision()
        replacement = [
            {"type": "connection.remove", "connectionId": wire}
            for wire in ("wire-burst-low", "wire-burst-high", "wire-low-mix",
                         "wire-high-mix", "wire-mix-out")
        ] + [
            {"type": "node.remove", "nodeId": node}
            for node in ("impact-burst", "metal-low", "metal-high",
                         "metal-mix", "metal-out")
        ] + [
            {"type": "node.add", "node": {
                "id": "new-burst", "moduleId": "anae.noise-burst",
                "moduleVersion": "0.1.0", "layerId": "main",
                "parameters": {"duration": 0.012}}},
            {"type": "node.add", "node": {
                "id": "new-low", "moduleId": "anae.modal-resonator",
                "moduleVersion": "0.1.0", "layerId": "main",
                "parameters": {"frequency": 420, "decay": 0.55, "gain": 0.7}}},
            {"type": "node.add", "node": {
                "id": "new-high", "moduleId": "anae.modal-resonator",
                "moduleVersion": "0.1.0", "layerId": "main",
                "parameters": {"frequency": 1900, "decay": 0.6, "gain": 0.45}}},
            {"type": "node.add", "node": {
                "id": "new-mix", "moduleId": "anae.mixer",
                "moduleVersion": "0.1.0", "layerId": "main",
                "parameters": {"inputs": 2}}},
            {"type": "node.add", "node": {
                "id": "new-out", "moduleId": "anae.gain",
                "moduleVersion": "0.1.0", "layerId": "main",
                "parameters": {"gain": 0.6}}},
            {"type": "connection.add", "connection": {
                "id": "new-wire-1",
                "from": {"nodeId": "new-burst", "portId": "audioOut"},
                "to": {"nodeId": "new-low", "portId": "audioIn"}}},
            {"type": "connection.add", "connection": {
                "id": "new-wire-2",
                "from": {"nodeId": "new-burst", "portId": "audioOut"},
                "to": {"nodeId": "new-high", "portId": "audioIn"}}},
            {"type": "connection.add", "connection": {
                "id": "new-wire-3",
                "from": {"nodeId": "new-low", "portId": "audioOut"},
                "to": {"nodeId": "new-mix", "portId": "in1"}}},
            {"type": "connection.add", "connection": {
                "id": "new-wire-4",
                "from": {"nodeId": "new-high", "portId": "audioOut"},
                "to": {"nodeId": "new-mix", "portId": "in2"}}},
            {"type": "connection.add", "connection": {
                "id": "new-wire-5",
                "from": {"nodeId": "new-mix", "portId": "audioOut"},
                "to": {"nodeId": "new-out", "portId": "audioIn"}}},
            {"type": "output.set",
             "output": {"nodeId": "new-out", "portId": "audioOut"}},
        ]
        self.fake.edit_plans = [support.edit_plan_reply(support.metal_edit_plan())]
        self.fake.edit_contents = [support.edit_ops_reply(replacement),
                                   support.edit_ops_reply(replacement)]
        events = self.start_task(
            "保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。",
            mode="edit", expected=self.base_revision)
        listing = kinds(events)
        self.assertNotIn("draft.created", listing)
        self.assertIn("edit.diff.computed", listing)
        self.assertIn("repair.started", listing)
        failed = event_of(events, "draft.failed")["payload"]
        self.assertEqual(failed["error"]["code"], "EDIT_SCOPE_VIOLATION")
        codes = {item["code"] for item in failed["diagnostics"]}
        self.assertTrue({"EDIT_NODE_REMOVAL_UNAUTHORIZED",
                         "EDIT_NEW_NODE_UNDECLARED"} & codes, codes)
        repair = [event for event in events if event["type"] == "repair.started"]
        self.assertTrue(any(event["payload"].get("reason") == "edit_scope"
                            for event in repair), repair)
        self.assertEqual(self.graph(), before_graph)
        self.assertEqual(self.revision(), before_revision)
        self.assertEqual(
            self.client.get(f"{PROJECTS}/{self.session}/agent/edits")
            .json["value"]["edits"], [])

    def test_scope_violation_is_repaired_into_a_local_edit(self) -> None:
        self.create_metal()
        before = self.graph()
        bad = [
            {"type": "parameter.set", "nodeId": "metal-high",
             "parameterId": "decay", "value": 0.6},
            {"type": "parameter.set", "nodeId": "metal-low",
             "parameterId": "gain", "value": 0.1},
        ]
        good = [{"type": "parameter.set", "nodeId": "metal-high",
                 "parameterId": "decay", "value": 0.6}]
        events = self.run_edit(
            "保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。",
            support.metal_edit_plan(), None,
            op_replies=[support.edit_ops_reply(bad), support.edit_ops_reply(good)])
        listing = kinds(events)
        self.assertIn("repair.started", listing)
        self.assertIn("repair.completed", listing)
        repairs = [event for event in events if event["type"] == "repair.started"]
        self.assertEqual(repairs[0]["payload"]["reason"], "edit_scope")
        draft = self.edit_draft(events)
        self.assertTrue(draft["editScope"]["passed"])
        self.assertEqual(draft["editScope"]["violations"], [])
        self.assertEqual(draft["execution"]["repair"]["used"], 1)
        self.assertEqual(draft["execution"]["generation"]["calls"], 2)
        self.assertEqual(draft["execution"]["repair"]["stopReason"], "completed")
        self.assertEqual(draft["editDiff"]["counts"]["changedParameters"], 1)
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        nodes = {node["id"]: node for node in self.graph()["nodes"]}
        self.assertEqual(nodes["metal-high"]["parameters"]["decay"], 0.6)
        self.assertEqual(nodes["metal-low"]["parameters"]["gain"], 0.7)
        before_nodes = {node["id"]: node for node in before["nodes"]}
        self.assertEqual(nodes["metal-low"], before_nodes["metal-low"])

    def test_unauthorized_extra_change_with_exhausted_budget_writes_nothing(self) -> None:
        self.create_metal()
        before_graph = self.graph()
        bad = [
            {"type": "parameter.set", "nodeId": "metal-high",
             "parameterId": "decay", "value": 0.6},
            {"type": "parameter.set", "nodeId": "metal-low",
             "parameterId": "gain", "value": 0.1},
        ]
        events = self.run_edit(
            "保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。",
            support.metal_edit_plan(), None,
            op_replies=[support.edit_ops_reply(bad), support.edit_ops_reply(bad)])
        failed = event_of(events, "draft.failed")["payload"]
        self.assertEqual(failed["error"]["code"], "EDIT_SCOPE_VIOLATION")
        self.assertIn("EDIT_PARAMETER_CHANGE_UNAUTHORIZED",
                      {item["code"] for item in failed["diagnostics"]})
        self.assertNotIn("draft.created", kinds(events))
        self.assertEqual(self.graph(), before_graph)
        self.assertEqual(self.revision(), self.base_revision)
        self.assertEqual(
            self.client.get(f"{PROJECTS}/{self.session}/agent/edits")
            .json["value"]["edits"], [])

    def test_edit_operations_cannot_rebuild_or_touch_a_locked_node(self) -> None:
        self.create_metal()
        # A locked node: the host whitelist rejects node.remove with LOCKED_SCOPE
        # before any isolated build, even when the plan tried to declare it.
        self.commands([{"type": "node.lock.set", "nodeId": "impact-burst",
                        "locked": True}], "lock-burst")
        before_graph = self.graph()
        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "删掉冲击层", "editType": "structure"},
            "targets": {"removeNodes": [{"nodeId": "impact-burst"}],
                        "removeConnections": [
                            {"connectionId": "wire-burst-low"},
                            {"connectionId": "wire-burst-high"}]},
        }
        events = self.run_edit(
            "把冲击瞬态层删掉。", plan,
            [{"type": "connection.remove", "connectionId": "wire-burst-low"},
             {"type": "connection.remove", "connectionId": "wire-burst-high"},
             {"type": "node.remove", "nodeId": "impact-burst"}])
        failed = event_of(events, "draft.failed")["payload"]
        self.assertEqual(failed["error"]["code"], "EDIT_LOCKED")
        self.assertNotIn("execution.started", kinds(events))
        self.assertEqual(self.graph(), before_graph)

    def test_invalid_model_replies_fail_cleanly(self) -> None:
        self.create_metal()
        before_graph = self.graph()
        before_calls = len(self.fake.requests)
        # M3-05b: one edit-plan repair attempt; both replies are unusable, so
        # the plan is still rejected and nothing is generated.
        events = self.run_edit(
            "把高频衰减延长。", support.metal_edit_plan(), [],
            edit_replies=["这不是 JSON，只是一段解释。",
                          "这仍然不是 JSON。"])
        failed = event_of(events, "draft.failed")["payload"]
        self.assertEqual(failed["error"]["code"], "EDIT_PLAN_JSON_MISSING")
        self.assertIn("edit.plan.repair.started", kinds(events))
        self.assertNotIn("draft.created", kinds(events))
        self.assertEqual(self.edit_program_requests(before_calls), [])
        self.assertEqual(self.graph(), before_graph)
        # A full SoundPlan answered at the edit stage is named, not accepted.
        wrong = json.dumps({"summary": "x", "plan": support.metal_plan()})
        events = self.run_edit("把高频衰减延长。", support.metal_edit_plan(), [],
                               edit_replies=[wrong, wrong])
        failed = event_of(events, "draft.failed")["payload"]
        self.assertEqual(failed["error"]["code"], "EDIT_PLAN_INVALID")
        self.assertIn("局部编辑计划", failed["error"]["message"])
        self.assertEqual(self.graph(), before_graph)

    def test_edit_plan_repair_recovers_from_a_schema_diagnostic(self) -> None:
        self.create_metal()
        before_graph = self.graph()
        before_calls = len(self.fake.requests)
        bad = support.metal_edit_plan()
        # Shape the real failure: valid JSON, but expectedChanges is a string
        # array and assumptions[].value is numeric. The host rejects both.
        bad["expectedChanges"] = ["metal-high.decay 0.18 -> 0.6"]
        bad["assumptions"] = [{"field": "decay", "value": 0.6, "reason": "数值"}]
        good = support.metal_edit_plan()
        events = self.run_edit(
            "保留撞击瞬态，只把高频金属共鸣的衰减延长。", good,
            [{"type": "parameter.set", "nodeId": "metal-high",
              "parameterId": "decay", "value": 0.6}],
            edit_replies=[support.edit_plan_reply(bad),
                          support.edit_plan_reply(good)])
        names = kinds(events)
        self.assertIn("edit.plan.repair.started", names)
        self.assertIn("edit.plan.repaired", names)
        self.assertIn("edit.plan.created", names)
        self.assertIn("draft.created", names)
        repair = event_of(events, "edit.plan.repair.started")["payload"]
        self.assertEqual(repair["attempt"], 2)
        paths = {item.get("path") for item in repair.get("diagnostics") or []}
        self.assertIn("$.expectedChanges[0]", paths)
        self.assertIn("$.assumptions[0].value", paths)
        # Two edit-plan calls + one generation call; the repaired plan still went
        # through full host validation and range/preserve checks before applying.
        requests = self.fake.requests[before_calls:]
        prompts = []
        for request in requests:
            body = request.get("body")
            if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
                continue
            text = "\n".join(str(message.get("content") or "")
                             for message in body["messages"])
            if "ANAE-TASK:sound-edit-plan" in text:
                prompts.append(text)
        self.assertEqual(len(prompts), 2)
        self.assertNotIn("你上一次输出的局部编辑计划无法被宿主接受", prompts[0])
        self.assertIn("你上一次输出的局部编辑计划无法被宿主接受", prompts[1])
        self.assertIn("expectedChanges 必须是对象数组", prompts[1])
        self.assertIn("$.expectedChanges[0]", prompts[1])
        self.assertIn("$.assumptions[0].value", prompts[1])
        self.assertIn("SoundEditPlan 允许字段", prompts[1])
        draft = self.edit_draft(events)
        self.assertEqual(draft["mode"], "edit")
        self.assertEqual(draft["editPlan"]["intent"]["editType"], "parameter")
        self.assertTrue(draft["editScope"]["passed"])
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.base_revision = applied.json["value"]["revision"]["graphRevision"]
        after = self.graph()
        nodes = {node["id"]: node for node in after["nodes"]}
        self.assertEqual(nodes["metal-high"]["parameters"]["decay"], 0.6)
        before_nodes = {node["id"]: node for node in before_graph["nodes"]}
        self.assertEqual(nodes["metal-low"], before_nodes["metal-low"])

    def test_edit_plan_repair_adds_host_required_shared_impact(self) -> None:
        self.create_metal()
        before_graph = self.graph()
        before_calls = len(self.fake.requests)
        plan = {
            "schemaVersion": "1.0",
            "intent": {"summary": "延长高频金属共鸣衰减", "editType": "parameter"},
            "targets": {"parameters": [
                {"nodeId": "metal-high", "parameterId": "decay",
                 "change": "higher", "expectedValue": 0.6,
                 "reason": "延长高频共鸣"},
                {"nodeId": "metal-low", "parameterId": "decay",
                 "change": "higher", "expectedValue": 0.5,
                 "reason": "延长低频共鸣"}]},
            "preserve": {"layers": [], "nodes": [], "parameters": [], "connections": []},
            "sharedImpact": [],
            "expectedChanges": [
                {"target": "metal-high.decay", "before": 0.18, "after": 0.6},
                {"target": "metal-low.decay", "before": 0.55, "after": 0.5}],
        }
        repaired = json.loads(json.dumps(plan))
        repaired["sharedImpact"] = [
            {"nodeId": "metal-high", "effect": "modifies",
             "affectsLayerIds": ["impact-transient", "metal-high"],
             "reason": "该共鸣器位于撞击瞬态层的输出路径上"},
            {"nodeId": "metal-low", "effect": "modifies",
             "affectsLayerIds": ["impact-transient", "metal-low"],
             "reason": "该共鸣器位于撞击瞬态层的输出路径上"}]
        events = self.run_edit(
            "只延长高频金属共鸣衰减，其他保持。", plan,
            [{"type": "parameter.set", "nodeId": "metal-high",
              "parameterId": "decay", "value": 0.6},
             {"type": "parameter.set", "nodeId": "metal-low",
              "parameterId": "decay", "value": 0.5}],
            edit_replies=[support.edit_plan_reply(plan),
                          support.edit_plan_reply(repaired)])
        names = kinds(events)
        self.assertIn("edit.plan.repair.started", names)
        self.assertIn("edit.plan.repaired", names)
        self.assertIn("draft.created", names)
        repair = event_of(events, "edit.plan.repair.started")["payload"]
        self.assertEqual(repair["attempt"], 2)
        diagnostic = next(item for item in repair.get("diagnostics") or []
                          if item.get("code") == "EDIT_SHARED_IMPACT_UNDECLARED")
        self.assertEqual(diagnostic["path"], "$.sharedImpact")
        self.assertIn('"nodeId": "metal-high"', diagnostic["suggestion"])
        self.assertIn('"nodeId": "metal-low"', diagnostic["suggestion"])
        self.assertIn('"affectsLayerIds": ["impact-transient", "metal-high"]',
                      diagnostic["suggestion"])
        self.assertIn('"affectsLayerIds": ["impact-transient", "metal-low"]',
                      diagnostic["suggestion"])
        prompts = []
        for request in self.fake.requests[before_calls:]:
            body = request.get("body")
            if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
                continue
            text = "\n".join(str(message.get("content") or "")
                             for message in body["messages"])
            if "ANAE-TASK:sound-edit-plan" in text:
                prompts.append(text)
        self.assertEqual(len(prompts), 2)
        self.assertIn("在 sharedImpact 中逐条补上这些对象", prompts[1])
        self.assertIn('"nodeId": "metal-high"', prompts[1])
        self.assertIn("共享影响提示", prompts[1])
        self.assertIn("preserve.layers 只能写**逻辑声层**", prompts[1])
        draft = self.edit_draft(events)
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        after = self.graph()
        nodes = {node["id"]: node for node in after["nodes"]}
        self.assertEqual(nodes["metal-high"]["parameters"]["decay"], 0.6)
        self.assertEqual(nodes["metal-low"]["parameters"]["decay"], 0.5)
        self.assertEqual(nodes["metal-high"]["parameters"]["gain"], 0.45)

    def test_empty_edit_plan_provider_reply_is_a_structured_failure(self) -> None:
        self.create_metal()
        before_graph = self.graph()
        before_edits = len(self.client.get(
            f"{PROJECTS}/{self.session}/agent/edits").json["value"]["edits"])
        events = self.run_edit("把高频衰减延长。", support.metal_edit_plan(), [],
                               edit_reply="")
        failed = event_of(events, "draft.failed")["payload"]
        self.assertIn(failed["error"]["code"],
                      ("INVALID_RESPONSE", "EDIT_PLAN_EMPTY_CONTENT",
                       "EMPTY_CONTENT"))
        plan_failed = event_of(events, "edit.plan.failed")["payload"]
        self.assertEqual(plan_failed["error"]["code"], failed["error"]["code"])
        self.assertNotIn("draft.created", kinds(events))
        self.assertNotIn("execution.started", kinds(events))
        self.assertEqual(self.graph(), before_graph)
        self.assertEqual(len(self.client.get(
            f"{PROJECTS}/{self.session}/agent/edits").json["value"]["edits"]),
            before_edits)

    def test_unknown_parameter_in_generated_ops_is_repaired_or_reported(self) -> None:
        self.create_metal()
        bad = [{"type": "parameter.set", "nodeId": "metal-high",
                "parameterId": "no-such-param", "value": 1}]
        good = [{"type": "parameter.set", "nodeId": "metal-high",
                 "parameterId": "decay", "value": 0.6}]
        events = self.run_edit(
            "保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。",
            support.metal_edit_plan(), None,
            op_replies=[support.edit_ops_reply(bad), support.edit_ops_reply(good)])
        draft = self.edit_draft(events)
        self.assertTrue(draft["editScope"]["passed"])
        self.assertEqual(draft["execution"]["repair"]["used"], 1)
        repair_events = [event for event in events
                         if event["type"] == "validation.failed"]
        self.assertTrue(any("UNKNOWN_PARAMETER" in json.dumps(event["payload"])
                            for event in repair_events))

    # -- stale revisions, double apply, cancel, cross-project ------------

    def test_stale_edit_draft_preview_and_apply_return_409(self) -> None:
        self.create_metal()
        events = self.run_edit(
            "保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。",
            support.metal_edit_plan(),
            [{"type": "parameter.set", "nodeId": "metal-high",
              "parameterId": "decay", "value": 0.6}])
        draft = self.edit_draft(events)
        self.assertEqual(self.preview(draft["draftId"], "candidate").status_code, 200)
        self.commands([{"type": "parameter.set", "nodeId": "metal-low",
                        "parameterId": "gain", "value": 0.65}], "manual-change")
        stale_revision = self.revision()
        preview = self.preview(draft["draftId"], "candidate")
        self.assertEqual(preview.status_code, 409, preview.text[:300])
        self.assertEqual(preview.json["error"]["code"], "REVISION_CONFLICT")
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 409, applied.text)
        self.assertEqual(applied.json["error"]["code"], "REVISION_CONFLICT")
        self.assertEqual(self.revision(), stale_revision)
        nodes = {node["id"]: node for node in self.graph()["nodes"]}
        self.assertEqual(nodes["metal-low"]["parameters"]["gain"], 0.65)
        self.assertEqual(nodes["metal-high"]["parameters"]["decay"], 0.18)
        edit = self.client.get(f"{PROJECTS}/{self.session}/agent/edits"
                               ).json["value"]["edits"][0]
        self.assertEqual(edit["status"], "expired")
        # Any further use of the expired draft is refused as "not pending".
        gone = self.preview(draft["draftId"], "candidate")
        self.assertEqual(gone.status_code, 422, gone.text[:300])
        self.assertEqual(gone.json["error"]["code"], "DRAFT_NOT_PENDING")

    def test_double_apply_is_refused_and_undo_redo_are_single_transactions(self) -> None:
        self.create_metal()
        events = self.run_edit(
            "保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。",
            support.metal_edit_plan(),
            [{"type": "parameter.set", "nodeId": "metal-high",
              "parameterId": "decay", "value": 0.6}])
        draft = self.edit_draft(events)
        before = self.revision()
        first = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json["value"]["revision"]["graphRevision"], before + 1)
        second = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(second.status_code, 422, second.text)
        self.assertEqual(second.json["error"]["code"], "DRAFT_NOT_PENDING")
        self.assertEqual(self.revision(), before + 1)
        # Discard after apply is a no-op on the project.
        discarded = self.client.delete(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}")
        self.assertEqual(discarded.status_code, 200, discarded.text)
        self.assertEqual(discarded.json["value"]["status"], "applied")
        self.assertEqual(self.revision(), before + 1)

    def test_cancel_during_edit_planning_does_not_write(self) -> None:
        self.create_metal()
        before_graph = self.graph()
        before_revision = self.revision()
        self.fake.delay_seconds = 0.8
        self.fake.edit_plans = [support.edit_plan_reply(support.metal_edit_plan())]
        self.fake.edit_contents = [support.edit_ops_reply([
            {"type": "parameter.set", "nodeId": "metal-high",
             "parameterId": "decay", "value": 0.6}])]
        started = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks",
            {"instruction": "保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。",
             "mode": "edit", "expectedGraphRevision": self.base_revision})
        self.assertEqual(started.status_code, 200, started.text)
        task_id = started.json["value"]["taskId"]
        self.assertEqual(started.json["value"]["mode"], "edit")
        cancel = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/{task_id}/cancel")
        self.assertEqual(cancel.status_code, 200, cancel.text)
        events = self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/{task_id}/events")
        self.assertTrue({"draft.cancelled", "draft.failed"} & set(kinds(events)),
                        kinds(events))
        self.assertNotIn("draft.created", kinds(events))
        self.assertNotIn("execution.started", kinds(events))
        self.assertEqual(self.graph(), before_graph)
        self.assertEqual(self.revision(), before_revision)
        self.assertEqual(
            self.client.get(f"{PROJECTS}/{self.session}/agent/edits")
            .json["value"]["edits"], [])

    def test_route_classifies_edit_and_late_response_never_leaks(self) -> None:
        self.create_metal()
        instruction = "把高频层的衰减延长一点。"
        self.fake.contents = [json.dumps({
            "action": "draft", "mode": "edit", "instruction": instruction,
            "reason": "在已有金属碰撞上做局部修改"}, ensure_ascii=False)]
        routed = self.client.post(f"{PROJECTS}/{self.session}/agent/route",
                                  {"text": instruction})
        self.assertEqual(routed.status_code, 200, routed.text)
        self.assertEqual(routed.json["value"]["action"], "draft")
        self.assertEqual(routed.json["value"]["mode"], "edit")
        # No mode is sent by the frozen frontend: the remembered route decision
        # classifies the task as an edit.
        self.fake.edit_plans = [support.edit_plan_reply(support.metal_edit_plan())]
        self.fake.edit_contents = [support.edit_ops_reply([
            {"type": "parameter.set", "nodeId": "metal-high",
             "parameterId": "decay", "value": 0.6}])]
        other = self.client.post(PROJECTS, {"graphId": "other-project", "seed": 3})
        other_session = other.json["value"]["sessionId"]
        self.fake.delay_seconds = 0.4
        started = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks",
            {"instruction": instruction,
             "expectedGraphRevision": self.base_revision})
        self.assertEqual(started.json["value"]["mode"], "edit")
        task_id = started.json["value"]["taskId"]
        events = self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/{task_id}/events")
        draft = event_of(events, "draft.created")["payload"]["draft"]
        self.assertEqual(draft["mode"], "edit")
        # Meanwhile another project was opened; the late response belongs to the
        # project that asked for it and cannot be applied through the other one.
        foreign = self.client.post(
            f"{PROJECTS}/{other_session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(foreign.status_code, 404, foreign.text)
        self.assertEqual(
            self.client.get(f"{PROJECTS}/{other_session}/agent/edits")
            .json["value"]["edits"], [])
        self.assertEqual(
            self.client.get(f"{PROJECTS}/{other_session}/graph")
            .json["value"]["graph"]["nodes"], [])
        # And the draft is still pending, untampered, in its own project.
        self.assertEqual(
            self.client.get(f"{PROJECTS}/{self.session}/agent/edits")
            .json["value"]["edits"][0]["status"], "validated")

    # -- history and privacy ---------------------------------------------

    def test_edit_record_is_persisted_reopened_and_schema_valid(self) -> None:
        self.create_metal()
        draft = self.edit_draft(
            self.run_edit(
                "保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。",
                support.metal_edit_plan(),
                [{"type": "parameter.set", "nodeId": "metal-high",
                  "parameterId": "decay", "value": 0.6}]))
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        target = self.service.sessions_dir / "iterative-edit.soundgraph"
        saved = self.client.post(f"{PROJECTS}/{self.session}/save",
                                 {"path": str(target)})
        self.assertEqual(saved.status_code, 200, saved.text)
        bundle = self.client.get(
            f"{PROJECTS}/{self.session}/project-history").json["value"]["bundle"]
        plan = self.client.get(
            f"{PROJECTS}/{self.session}/agent/plans").json["value"]["plans"][0]
        # What the frozen M3-04 frontend sends: plans, no edits.
        bundle["plans"] = [{
            "planId": plan["planId"], "plan": plan,
            "mapping": plan.get("mapping"), "draftId": plan.get("draftId"),
            "status": plan.get("status"), "createdAt": plan["createdAt"],
            "updatedAt": plan["createdAt"],
            "appliedRevision": plan.get("appliedRevision"),
            "appliedAt": plan.get("appliedAt"),
            "conversationId": plan.get("conversationId"),
        }]
        bundle.pop("edits", None)
        written = self.client.request(
            "PUT", f"{PROJECTS}/{self.session}/project-history",
            {"bundle": bundle})
        self.assertEqual(written.status_code, 200, written.text)
        self.assertEqual(written.json["value"]["edits"], 1)

        stored = self.client.get(
            f"{PROJECTS}/{self.session}/project-history"
        ).json["value"]["bundle"]
        self.assertEqual(len(stored["edits"]), 1)
        record = stored["edits"][0]
        self.assertEqual(record["editId"], draft["editId"])
        self.assertEqual(record["status"], "applied")
        self.assertEqual(record["editType"], "parameter")
        self.assertEqual(record["planId"], self.plan_id)
        self.assertTrue(record["scopeCheck"]["passed"])
        self.assertEqual(record["scopeCheck"]["summary"]["changedParameters"], 1)
        self.assertEqual(record["editPlan"]["intent"]["editType"], "parameter")
        self.assertEqual(record["editPlan"]["baseGraphRevision"], self.base_revision)
        self.assertEqual(record["editPlan"]["appliedRevision"],
                         self.base_revision + 1)
        self.assertEqual(record["editPlan"]["planMapping"]["graphRevision"],
                         self.base_revision + 1)
        # The edit draft carries the link back; the original plan is still there.
        edit_draft = next(item for item in stored["drafts"]
                          if item["draftId"] == draft["draftId"])
        self.assertEqual(edit_draft["mode"], "edit")
        self.assertEqual(edit_draft["editId"], draft["editId"])
        self.assertEqual(edit_draft["operationCount"], 1)
        self.assertEqual(stored["plans"][0]["plan"]["layers"][2]["nodes"][0]
                         ["parameters"]["decay"], 0.18)
        # The saved file is schema-valid, including the embedded edit plan.
        if jsonschema is not None:
            registry = Registry().with_resource(
                PLAN_URN, Resource.from_contents(PLAN_SCHEMA,
                                                 default_specification=DRAFT202012))
            registry = registry.with_resource(
                EDIT_PLAN_URN, Resource.from_contents(
                    EDIT_PLAN_SCHEMA, default_specification=DRAFT202012))
            errors = list(jsonschema.Draft202012Validator(
                HISTORY_SCHEMA, registry=registry).iter_errors(stored))
            self.assertEqual([f"{list(e.absolute_path)}: {e.message}" for e in errors], [])
            plan_errors = list(jsonschema.Draft202012Validator(
                EDIT_PLAN_SCHEMA, registry=registry).iter_errors(record["editPlan"]))
            self.assertEqual([f"{list(e.absolute_path)}: {e.message}"
                              for e in plan_errors], [])
        # Reopen: the graph, original plan and edit record all come back without
        # a model call; the object is read-only history.
        calls = len(self.fake.requests)
        closed = self.client.post(f"{PROJECTS}/{self.session}/close", {})
        self.assertEqual(closed.status_code, 200, closed.text)
        reopened = self.client.post(f"{PROJECTS}/open", {"path": str(target)})
        self.assertEqual(reopened.status_code, 200, reopened.text)
        new_session = reopened.json["value"]["sessionId"]
        self.assertNotEqual(new_session, self.session)
        nodes = {node["id"]: node
                 for node in self.client.get(
                     f"{PROJECTS}/{new_session}/graph").json["value"]["graph"]["nodes"]}
        self.assertEqual(nodes["metal-high"]["parameters"]["decay"], 0.6)
        edits = self.client.get(
            f"{PROJECTS}/{new_session}/agent/edits").json["value"]["edits"]
        self.assertEqual([item["editId"] for item in edits], [draft["editId"]])
        plans = self.client.get(
            f"{PROJECTS}/{new_session}/agent/plans").json["value"]["plans"]
        self.assertEqual([item["planId"] for item in plans],
                         [self.plan_id])
        self.assertEqual(plans[0]["appliedRevision"], self.base_revision)
        self.assertEqual(len(self.fake.requests), calls)

    def test_history_rejects_edit_records_with_private_fields(self) -> None:
        target = self.service.sessions_dir / "edit-history-neg.soundgraph"
        saved = self.client.post(f"{PROJECTS}/{self.session}/save",
                                 {"path": str(target)})
        self.assertEqual(saved.status_code, 200, saved.text)
        base = self.client.get(
            f"{PROJECTS}/{self.session}/project-history").json["value"]["bundle"]
        leaky = copy.deepcopy(base)
        leaky["edits"] = [{
            "editId": "edit-0123456789abcdef",
            "editPlan": {"schemaVersion": "1.0", "intent": {"summary": "x"},
                         "targets": {}, "reasoning": "hidden chain of thought"},
            "status": "validated",
            "createdAt": "2026-12-14T00:00:00Z",
            "updatedAt": "2026-12-14T00:00:00Z",
        }]
        response = self.client.request(
            "PUT", f"{PROJECTS}/{self.session}/project-history",
            {"bundle": leaky})
        self.assertEqual(response.status_code, 422, response.text)


if __name__ == "__main__":
    unittest.main()
