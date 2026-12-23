"""M3-04: the host-validated SoundPlan really drives the draft build.

The model is the controllable fake HTTP provider; everything else is real: the
plan validator, the restricted-operation whitelist, the isolated AppContainer
build, the native render path, the plan↔graph mapping and the project history.

What these tests are *not*: they say nothing about whether a real model designs a
good sound. They prove the pipeline contract — a plan is validated by the host
before any graph work, the build consumes that plan, and the mapping reports what
the candidate graph really contains.
"""

from __future__ import annotations

import json
import os
import struct
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tests" / "agent-provider"))
from support import FakeModelServer, LiveAgentService  # noqa: E402

PROJECTS = "/api/anae/v1/projects"
AGENT = "/api/anae/v1/agent"


def metal_plan() -> dict:
    """A crisp metal impact: transient excitation into two inharmonic modes."""

    return {
        "schemaVersion": "1.0",
        "intent": {
            "summary": "清脆金属碰撞：噪声瞬态激励两个非谐波模态",
            "requestText": "帮我制作一声清脆的金属碰撞音效",
            "designType": "oneshot",
            "durationSeconds": 1.4,
            "sources": ["metal"],
            "material": "steel",
            "physicalBehavior": "硬物短促敲击后自由衰减",
            "useCase": "游戏交互反馈",
            "style": "清脆、明亮",
            "constraints": [
                {"kind": "hard", "text": "必须有明显的瞬态起音", "source": "user"},
                {"kind": "soft", "text": "更清脆一些", "source": "user"},
            ],
            "assumptions": [
                {"field": "material", "value": "steel",
                 "reason": "用户只说了金属，未指定具体材质"},
            ],
        },
        "targets": {
            "fundamentalHz": 1200,
            "pitchMotion": "falling",
            "spectrum": {"lowHz": 200, "highHz": 12000},
            "attackMs": 2,
            "decayMs": 700,
            "peakDbfs": -6,
            "randomness": {"kind": "seeded", "seed": 7, "levelJitterDb": 1.5},
        },
        "layers": [
            {
                "layerId": "impact-transient",
                "name": "冲击瞬态",
                "role": "碰撞瞬间的短促宽频能量",
                "designNote": "用一段极短的噪声脉冲充当激励源。",
                "sourceType": "noise burst",
                "spectrumHz": {"lowHz": 1500, "highHz": 12000},
                "transientMs": {"attackMs": 1, "decayMs": 12},
                "candidateModules": ["anae.noise-burst@0.1.0"],
                "nodes": [{"nodeId": "impact-burst",
                           "moduleId": "anae.noise-burst",
                           "moduleVersion": "0.1.0",
                           "parameters": {"duration": 0.012}}],
                "relations": [{"layerId": "metal-low", "kind": "feeds"},
                              {"layerId": "metal-high", "kind": "feeds"}],
            },
            {
                "layerId": "metal-low",
                "name": "低频金属模态",
                "role": "厚重、较慢衰减的模态共振",
                "pitch": {"fundamentalHz": 420, "motion": "falling"},
                "candidateModules": ["anae.modal-resonator@0.1.0"],
                "nodes": [{"nodeId": "metal-low",
                           "moduleId": "anae.modal-resonator",
                           "moduleVersion": "0.1.0",
                           "parameters": {"frequency": 420, "decay": 0.55,
                                          "gain": 0.7}}],
                "sharedNodeIds": ["metal-mix", "metal-out"],
            },
            {
                "layerId": "metal-high",
                "name": "高频金属模态",
                "role": "明亮、清脆的接触细节",
                "pitch": {"fundamentalHz": 1900},
                "candidateModules": ["anae.modal-resonator@0.1.0"],
                "nodes": [{"nodeId": "metal-high",
                           "moduleId": "anae.modal-resonator",
                           "moduleVersion": "0.1.0",
                           "parameters": {"frequency": 1900, "decay": 0.18,
                                          "gain": 0.45}}],
                "sharedNodeIds": ["metal-mix", "metal-out"],
            },
        ],
        "sharedNodes": [
            {"nodeId": "metal-mix", "moduleId": "anae.mixer",
             "moduleVersion": "0.1.0", "parameters": {"inputs": 2}},
            {"nodeId": "metal-out", "moduleId": "anae.gain",
             "moduleVersion": "0.1.0", "parameters": {"gain": 0.6},
             "envelopes": {"gain": [
                 {"timeSeconds": 0.0, "value": 0.9},
                 {"timeSeconds": 0.08, "value": 0.6},
                 {"timeSeconds": 1.3, "value": 0.0}]}},
        ],
        "connections": [
            {"connectionId": "wire-burst-low",
             "from": {"nodeId": "impact-burst", "portId": "audioOut"},
             "to": {"nodeId": "metal-low", "portId": "audioIn"}},
            {"connectionId": "wire-burst-high",
             "from": {"nodeId": "impact-burst", "portId": "audioOut"},
             "to": {"nodeId": "metal-high", "portId": "audioIn"}},
            {"connectionId": "wire-low-mix",
             "from": {"nodeId": "metal-low", "portId": "audioOut"},
             "to": {"nodeId": "metal-mix", "portId": "in1"}},
            {"connectionId": "wire-high-mix",
             "from": {"nodeId": "metal-high", "portId": "audioOut"},
             "to": {"nodeId": "metal-mix", "portId": "in2"}},
            {"connectionId": "wire-mix-out",
             "from": {"nodeId": "metal-mix", "portId": "audioOut"},
             "to": {"nodeId": "metal-out", "portId": "audioIn"}},
        ],
        "output": {"nodeId": "metal-out", "portId": "audioOut"},
        "timeline": [
            {"stageId": "impact", "label": "撞击瞬态",
             "startSeconds": 0.0, "endSeconds": 0.05,
             "layerIds": ["impact-transient"]},
            {"stageId": "ring", "label": "金属余振",
             "startSeconds": 0.05, "endSeconds": 1.4,
             "layerIds": ["metal-low", "metal-high"]},
        ],
        "constraints": {"hard": ["必须有明显瞬态"], "soft": ["更清脆"]},
    }


def recording_plan():
    plan = metal_plan()
    layer = plan["layers"][0]
    layer["candidateModules"] = ["anae.sample-player@0.2.0"]
    layer["nodes"][0].update(moduleId="anae.sample-player", moduleVersion="0.2.0",
                             parameters=dict(sampleId=1, loop=0),
                             sampleTarget=dict(attack=.8, motion=.5, brightness=.3, speed=.8))
    return plan


def metal_operations() -> list:
    """The generation model's answer: the plan's sketch, port ids resolved."""

    return [
        {"type": "node.add", "node": {
            "id": "impact-burst", "moduleId": "anae.noise-burst",
            "moduleVersion": "0.1.0", "layerId": "main",
            "parameters": {"duration": 0.012}}},
        {"type": "node.add", "node": {
            "id": "metal-low", "moduleId": "anae.modal-resonator",
            "moduleVersion": "0.1.0", "layerId": "main",
            "parameters": {"frequency": 420, "decay": 0.55, "gain": 0.7}}},
        {"type": "node.add", "node": {
            "id": "metal-high", "moduleId": "anae.modal-resonator",
            "moduleVersion": "0.1.0", "layerId": "main",
            "parameters": {"frequency": 1900, "decay": 0.18, "gain": 0.45}}},
        {"type": "node.add", "node": {
            "id": "metal-mix", "moduleId": "anae.mixer", "moduleVersion": "0.1.0",
            "layerId": "main", "parameters": {"inputs": 2}}},
        {"type": "node.add", "node": {
            "id": "metal-out", "moduleId": "anae.gain", "moduleVersion": "0.1.0",
            "layerId": "main", "parameters": {"gain": 0.6}}},
        {"type": "connection.add", "connection": {
            "id": "wire-burst-low",
            "from": {"nodeId": "impact-burst", "portId": "audioOut"},
            "to": {"nodeId": "metal-low", "portId": "audioIn"}}},
        {"type": "connection.add", "connection": {
            "id": "wire-burst-high",
            "from": {"nodeId": "impact-burst", "portId": "audioOut"},
            "to": {"nodeId": "metal-high", "portId": "audioIn"}}},
        {"type": "connection.add", "connection": {
            "id": "wire-low-mix",
            "from": {"nodeId": "metal-low", "portId": "audioOut"},
            "to": {"nodeId": "metal-mix", "portId": "in1"}}},
        {"type": "connection.add", "connection": {
            "id": "wire-high-mix",
            "from": {"nodeId": "metal-high", "portId": "audioOut"},
            "to": {"nodeId": "metal-mix", "portId": "in2"}}},
        {"type": "connection.add", "connection": {
            "id": "wire-mix-out",
            "from": {"nodeId": "metal-mix", "portId": "audioOut"},
            "to": {"nodeId": "metal-out", "portId": "audioIn"}}},
        {"type": "envelope.set", "nodeId": "metal-out", "parameterId": "gain",
         "points": [{"timeSeconds": 0.0, "value": 0.9},
                    {"timeSeconds": 0.08, "value": 0.6},
                    {"timeSeconds": 1.3, "value": 0.0}]},
        {"type": "output.set", "output": {"nodeId": "metal-out",
                                          "portId": "audioOut"}},
    ]


def plan_reply(plan: dict, summary: str = "金属碰撞设计") -> str:
    return json.dumps({"summary": summary, "plan": plan}, ensure_ascii=False)


def wav_frames(payload: bytes) -> int:
    if len(payload) < 44 or payload[:4] != b"RIFF":
        return 0
    import io
    import wave
    with wave.open(io.BytesIO(payload)) as reader:
        return reader.getnframes()


def types_of(events: list) -> list:
    return [event["type"] for event in events]


class PlanDrivenPipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fake = FakeModelServer().start()
        cls.service = LiveAgentService()
        root = cls.service.temp_dir
        import hashlib
        raw = struct.pack("<hh", 2000, -2000)*4800
        digest = hashlib.sha256(raw).hexdigest()
        (root/(digest+".pcm")).write_bytes(raw)
        (root/"index.json").write_text(json.dumps(dict(
            version=2, sources={"fixture": dict(digest=digest, rate=16000, sha256=digest)},
            windows=[dict(source="fixture", start=0, length=9600,
                          attack=.8, motion=.5, brightness=.3, flatness=.1)])))
        cls.service.start(ANAE_SAMPLE_LIBRARY=os.getenv("ANAE_TEST_LIBRARY", str(root)))
        cls.service.configure_profile(cls.fake.base_url, model="fake-chat")
        cls.client = cls.service.client
        # Warm the isolation capability probe once so per-test timing is stable.
        cls.fake.plans = [plan_reply(metal_plan())]
        cls.fake.contents = [json.dumps({"summary": "预热", "operations": metal_operations()})]
        warm = cls.client.post(PROJECTS, {"graphId": "warm-plan", "seed": 1})
        session = warm.json["value"]["sessionId"]
        started = cls.client.post(f"{PROJECTS}/{session}/agent/draft/tasks",
                                  {"instruction": "预热声音计划管线"})
        task_id = started.json["value"]["taskId"]
        cls.client.stream(
            f"{PROJECTS}/{session}/agent/draft/tasks/{task_id}/events")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.service.stop()
        cls.fake.stop()

    def setUp(self) -> None:
        self.fake.delay_seconds = 0.0
        self.fake.contents = []
        self.fake.plans = []
        self.fake.plan_content = None
        response = self.client.post(PROJECTS, {"graphId": f"plan-{self._testMethodName}",
                                               "seed": 11})
        self.assertEqual(response.status_code, 200, response.text)
        self.session = response.json["value"]["sessionId"]
        self.base_revision = response.json["value"]["revision"]["graphRevision"]

    # -- helpers --------------------------------------------------------

    def script(self, plan: dict, *operations: dict) -> None:
        self.fake.plans = [plan_reply(plan)]
        self.fake.contents = [json.dumps({"summary": "按计划落实", "operations": list(op)})
                              for op in operations]

    def start_task(self, instruction: str = "帮我制作一声清脆的金属碰撞音效") -> list:
        started = self.client.post(f"{PROJECTS}/{self.session}/agent/draft/tasks",
                                   {"instruction": instruction,
                                    "expectedGraphRevision": self.base_revision})
        self.assertEqual(started.status_code, 200, started.text)
        self.assertTrue(started.json.get("ok"), started.text)
        task_id = started.json["value"]["taskId"]
        events = self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/{task_id}/events")
        return events

    def graph(self) -> dict:
        return self.client.get(f"{PROJECTS}/{self.session}/graph").json["value"]["graph"]

    def revision(self) -> int:
        return self.client.get(
            f"{PROJECTS}/{self.session}").json["value"]["revision"]["graphRevision"]

    # -- scenario A: plan, build, map, preview, apply --------------------

    def test_plan_is_created_before_graph_work_and_drives_the_draft(self) -> None:
        self.script(metal_plan(), metal_operations())
        events = self.start_task()
        kinds = types_of(events)
        self.assertIn("plan.started", kinds)
        self.assertIn("plan.validated", kinds)
        self.assertIn("plan.created", kinds)
        self.assertIn("plan.mapping", kinds)
        self.assertLess(kinds.index("plan.started"), kinds.index("plan.created"))
        # The plan is validated before the build starts, and the build really
        # started after it.
        self.assertLess(kinds.index("plan.created"), kinds.index("execution.started"))
        self.assertLess(kinds.index("execution.completed"), kinds.index("plan.mapping"))

        created = next(event for event in events if event["type"] == "plan.created")
        plan = created["payload"]["plan"]
        self.assertEqual(plan["schemaVersion"], "1.0")
        self.assertRegex(plan["planId"], r"^plan-[0-9a-f]{16}$")
        self.assertEqual(plan["planRevision"], 1)
        self.assertEqual(plan["status"], "validated")
        self.assertEqual(plan["project"]["sessionId"], self.session)
        self.assertEqual(plan["baseGraphRevision"], self.base_revision)
        self.assertEqual(plan["intent"]["designType"], "oneshot")
        self.assertEqual(len(plan["layers"]), 3)
        # The host, not the model, states support.
        self.assertEqual(plan["support"]["contract"], "anae-sound-plan/1")
        # A one-shot plan has no external controls, but the host still states
        # that external parameter binding is not available.
        features = plan["support"]["features"]
        self.assertEqual(features["externalContinuousControls"]["support"],
                         "unsupported")
        self.assertIn("deterministicSeed",
                      [item["feature"] for item in plan["support"]["unsupported"]])

        final = next(event for event in events if event["type"] == "draft.created")
        draft = final["payload"]["draft"]
        self.assertIn("plan", draft)
        self.assertEqual(draft["plan"]["planId"], plan["planId"])
        self.assertIsNotNone(draft["mapping"])
        # Every layer really landed in the candidate graph.
        summary = draft["mapping"]["summary"]
        self.assertEqual(summary["implemented"], 3, draft["mapping"])
        self.assertEqual(summary["missing"], 0)
        self.assertTrue(all(layer["outputPath"] for layer in draft["mapping"]["layers"]))
        self.assertEqual(draft["execution"]["planning"]["calls"], 1)
        self.assertNotIn("draft.failed", kinds)

    def test_draft_plan_is_persisted_in_session_plan_list(self) -> None:
        self.script(metal_plan(), metal_operations())
        events = self.start_task()
        draft = next(event for event in events
                     if event["type"] == "draft.created")["payload"]["draft"]
        listed = self.client.get(f"{PROJECTS}/{self.session}/agent/plans")
        self.assertEqual(listed.status_code, 200, listed.text)
        plans = listed.json["value"]["plans"]
        self.assertEqual([plan["planId"] for plan in plans], [draft["plan"]["planId"]])
        one = self.client.get(
            f"{PROJECTS}/{self.session}/agent/plans/{draft['plan']['planId']}")
        self.assertEqual(one.status_code, 200, one.text)
        self.assertEqual(one.json["value"]["plan"]["layers"][0]["layerId"],
                         "impact-transient")

    def test_expired_recording_cannot_replace_project(self):
        self.script(recording_plan())
        events = self.start_task()
        draft = next(e["payload"]["draft"] for e in events if e["type"] == "draft.created")
        project = f"{PROJECTS}/{self.session}"
        url = project+"/agent/drafts/"+draft["draftId"]
        self.assertEqual(self.client.post(project+"/commands", {
            "operations": metal_operations()}).status_code, 200)
        for action in ("preview", "apply"):
            result = self.client.post(url+"/"+action, {})
            self.assertEqual(result.json["error"]["code"], "REVISION_CONFLICT")
        self.assertFalse(self.client.get(project).json["value"]["samples"]["sampleBindings"])

    def test_recording(self):
        plan = recording_plan()
        self.script(plan)
        events = self.start_task("做一个带自然碎屑感的短促碰击，余音能调")
        drafts = [e["payload"]["draft"] for e in events if e["type"] == "draft.created"]
        self.assertTrue(drafts, str(events[-2:])[-1500:])
        self.assertNotIn("_samples", str(events))
        project = f"{PROJECTS}/{self.session}"
        url = project+"/agent/drafts/"+drafts[0]["draftId"]
        preview = self.client.request("POST", url+"/preview", {})
        self.assertEqual(preview.status_code, 200, preview.body[:300])
        self.assertTrue(any(preview.body[44:]))
        self.assertEqual(self.revision(), self.base_revision)
        applied = self.client.post(url+"/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text[:300])
        self.assertEqual(self.revision(), self.base_revision+1)
        for action in ("undo", "redo"):
            result = self.client.post(project+"/"+action, {})
            self.assertEqual(result.status_code, 200, result.text[:300])
            self.assertEqual(bool(self.graph()["nodes"]), action == "redo")
            bindings = self.client.get(project).json["value"]["samples"]["sampleBindings"]
            self.assertEqual(bool(bindings), action == "redo")
        saved = self.client.post(project+"/save", {"path": "sample.soundgraph"})
        self.assertEqual(saved.status_code, 200, saved.text[:300])
        doc = json.loads((self.service.sessions_dir/"sample.soundgraph").read_text(encoding="utf8"))
        self.assertEqual(doc["sampleBindings"]["impact-burst"]["assetId"], doc["assets"][0]["assetId"])

        self.client.post(project+"/close", {})
        reopened = self.client.post(PROJECTS+"/open", {"path": "sample.soundgraph"})
        sid = reopened.json["value"]["sessionId"]
        audio = self.client.request("POST", f"{PROJECTS}/{sid}/preview", {"durationSeconds": 1})
        self.assertTrue(audio.body == preview.body, "preview changed after reopen")

    def test_twelve_second_preview(self):
        plan = metal_plan()
        plan["intent"]["durationSeconds"] = 12
        self.script(plan, metal_operations())
        events = self.start_task()
        draft = next(e["payload"]["draft"] for e in events if e["type"] == "draft.created")
        url = f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/preview"
        preview = self.client.request("POST", url, {"durationSeconds": 12})
        self.assertEqual(preview.status_code, 200, preview.body[:300])
        self.assertEqual(wav_frames(preview.body), 12*48000)
        self.assertEqual(self.revision(), self.base_revision)

    def test_preview_leaves_project_untouched_and_renders_real_audio(self) -> None:
        self.script(metal_plan(), metal_operations())
        events = self.start_task()
        draft = next(event for event in events
                     if event["type"] == "draft.created")["payload"]["draft"]
        before = self.revision()
        preview = self.client.request(
            "POST",
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/preview", {})
        self.assertEqual(preview.status_code, 200, preview.text[:400])
        self.assertEqual(preview.content_type, "audio/wav")
        self.assertEqual(preview.headers.get("x-anae-draft-id"), draft["draftId"])
        self.assertGreater(wav_frames(preview.body), 0)
        self.assertEqual(self.revision(), before)
        still = self.client.get(
            f"{PROJECTS}/{self.session}/agent/plans/{draft['plan']['planId']}")
        self.assertEqual(still.json["value"]["plan"]["status"], "validated")

    def test_apply_writes_once_and_marks_the_plan_applied(self) -> None:
        self.script(metal_plan(), metal_operations())
        events = self.start_task()
        draft = next(event for event in events
                     if event["type"] == "draft.created")["payload"]["draft"]
        before = self.revision()
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json["value"]["status"], "applied")
        after = self.revision()
        self.assertEqual(after, before + 1)
        plan = applied.json["value"]["plan"]
        self.assertEqual(plan["status"], "applied")
        self.assertEqual(plan["appliedRevision"], after)
        # Undo restores the previous document in one step.
        undone = self.client.post(f"{PROJECTS}/{self.session}/undo", {})
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertEqual(self.revision(), after + 1)
        nodes = {node["id"] for node in self.graph()["nodes"]}
        self.assertNotIn("metal-mix", nodes)

    # -- failures never touch the project --------------------------------

    def test_invalid_plan_fails_before_any_graph_write(self) -> None:
        broken = metal_plan()
        broken["layers"][1]["nodes"][0]["parameters"]["frequency"] = 9000
        # M3-05b: one bounded repair attempt; both replies are invalid, so the
        # plan is still refused and nothing is generated or written.
        self.fake.plans = [plan_reply(broken), plan_reply(broken)]
        self.fake.contents = [json.dumps({"summary": "x",
                                         "operations": metal_operations()})]
        before = self.revision()
        events = self.start_task()
        kinds = types_of(events)
        self.assertIn("plan.repair.started", kinds)
        self.assertIn("plan.failed", kinds)
        self.assertNotIn("plan.created", kinds)
        self.assertNotIn("execution.started", kinds)
        failed = next(event for event in events if event["type"] == "plan.failed")
        codes = {item["code"] for item in failed["payload"]["diagnostics"]}
        self.assertTrue(codes, failed["payload"])
        self.assertEqual(self.revision(), before)
        self.assertEqual(self.graph()["nodes"], [])

    def test_unknown_plan_version_is_rejected(self) -> None:
        bad = plan_reply({"schemaVersion": "2.0", "intent": {}, "layers": []})
        self.fake.plans = [bad, bad]
        self.fake.contents = []
        events = self.start_task()
        kinds = types_of(events)
        self.assertIn("draft.failed", kinds)
        self.assertNotIn("plan.created", kinds)
        failed = next(event for event in events if event["type"] == "draft.failed")
        self.assertIn("PLAN_", failed["payload"]["error"]["code"])

    def test_malformed_json_reply_is_not_a_plan(self) -> None:
        self.fake.plans = ["这不是 JSON，只是一段解释文字。",
                           "这仍然不是 JSON。"]
        self.fake.contents = []
        events = self.start_task()
        self.assertNotIn("plan.created", types_of(events))
        self.assertIn("plan.repair.started", types_of(events))
        self.assertIn("plan.failed", types_of(events))

    def test_plan_needing_locked_content_is_refused(self) -> None:
        # A fresh project so the seeded lock cannot leak into another test.
        created = self.client.post(PROJECTS, {"graphId": "plan-locked", "seed": 5})
        self.assertEqual(created.status_code, 200, created.text)
        self.session = created.json["value"]["sessionId"]
        seed = self.client.post(f"{PROJECTS}/{self.session}/commands", {
            "commandId": "seed-lock",
            "operations": [
                {"type": "node.add", "node": {
                    "id": "impact-burst", "moduleId": "anae.noise-burst",
                    "moduleVersion": "0.1.0", "layerId": "main",
                    "parameters": {"duration": 0.01}}},
                {"type": "output.set",
                 "output": {"nodeId": "impact-burst", "portId": "audioOut"}},
                # Lock after the output is aimed, so the batch is legal.
                {"type": "node.lock.set", "nodeId": "impact-burst", "locked": True},
            ],
        })
        self.assertEqual(seed.status_code, 200, seed.text)
        self.base_revision = self.revision()
        self.fake.plans = [plan_reply(metal_plan())]
        self.fake.contents = [json.dumps({"summary": "x",
                                         "operations": metal_operations()})]
        events = self.start_task()
        failed = next(event for event in events if event["type"] == "plan.failed")
        codes = {item["code"] for item in failed["payload"]["diagnostics"]}
        self.assertIn("PLAN_LOCKED", codes)
        self.assertNotIn("plan.created", types_of(events))

    # -- conformance: the plan must actually be built ---------------------

    def test_operations_that_ignore_the_plan_are_rejected_and_repaired(self) -> None:
        # The model first answers with a single unrelated oscillator, which is
        # exactly the "prose plan + unrelated build" failure this round closes.
        lazy = [{"type": "node.add", "node": {
                    "id": "cheap-sine", "moduleId": "anae.sine",
                    "moduleVersion": "0.1.0", "layerId": "main",
                    "parameters": {"frequency": 440}}},
                {"type": "output.set",
                 "output": {"nodeId": "cheap-sine", "portId": "audioOut"}}]
        self.script(metal_plan(), lazy, metal_operations())
        events = self.start_task()
        kinds = types_of(events)
        failed_validation = [event for event in events
                             if event["type"] == "validation.failed"]
        self.assertTrue(failed_validation, kinds)
        codes = {item["code"] for item in failed_validation[0]["payload"]["diagnostics"]}
        self.assertTrue(any(code.startswith("PLAN_") for code in codes), codes)
        self.assertIn("repair.started", kinds)
        self.assertIn("plan.created", kinds)
        self.assertIn("draft.created", kinds)
        draft = next(event for event in events
                     if event["type"] == "draft.created")["payload"]["draft"]
        self.assertEqual(draft["mapping"]["summary"]["implemented"], 3)
        # The single repair budget was used and reported honestly.
        self.assertEqual(draft["execution"]["repair"]["used"], 1)

    def test_partial_implementation_is_reported_not_hidden(self) -> None:
        # The model drops the high-frequency layer entirely.
        partial_ops = [operation for operation in metal_operations()
                       if operation.get("node", {}).get("id") != "metal-high"
                       and operation.get("connection", {}).get("id") != "wire-burst-high"
                       and operation.get("connection", {}).get("id") != "wire-high-mix"]
        self.script(metal_plan(), partial_ops, partial_ops)
        events = self.start_task()
        kinds = types_of(events)
        self.assertIn("plan.partial", kinds)
        mapping_event = next(event for event in events
                             if event["type"] == "plan.mapping")
        summary = mapping_event["payload"]["summary"]
        self.assertGreaterEqual(summary["partial"] + summary["missing"], 1)
        statuses = {layer["layerId"]: layer["status"]
                    for layer in mapping_event["payload"]["layers"]}
        self.assertNotEqual(statuses["metal-high"], "implemented")
        partial = next(event for event in events if event["type"] == "plan.partial")
        self.assertTrue(partial["payload"]["incomplete"])

    # -- history --------------------------------------------------------

    def test_plan_survives_a_history_save_and_reload(self) -> None:
        self.script(metal_plan(), metal_operations())
        events = self.start_task()
        draft = next(event for event in events
                     if event["type"] == "draft.created")["payload"]["draft"]
        target = self.service.sessions_dir / "saved-metal.soundgraph"
        saved = self.client.post(f"{PROJECTS}/{self.session}/save", {"path": str(target)})
        self.assertEqual(saved.status_code, 200, saved.text)
        current = self.client.get(
            f"{PROJECTS}/{self.session}/project-history").json["value"]["bundle"]
        # The bundle is client-authored (M3-02), so the plan record rides along
        # exactly like a draft record does.
        current["drafts"] = [{
                "draftId": draft["draftId"],
                "conversationId": "conv-plan-1",
                "baseGraphRevision": draft["baseGraphRevision"],
                "status": "created",
                "createdAt": draft["createdAt"],
                "summary": draft["summary"],
                "operationCount": draft["operationCount"],
                "instruction": draft["instruction"],
                "operations": draft["operations"],
            }]
        current["plans"] = [{
                "planId": draft["plan"]["planId"],
                "plan": draft["plan"],
                "mapping": draft["mapping"],
                "draftId": draft["draftId"],
                "status": "validated",
                "createdAt": draft["plan"]["createdAt"],
                "conversationId": "conv-plan-1",
            }]
        written = self.client.request(
            "PUT", f"{PROJECTS}/{self.session}/project-history",
            {"bundle": current})
        self.assertEqual(written.status_code, 200, written.text)
        self.assertEqual(written.json["value"]["plans"], 1)

        loaded = self.client.get(f"{PROJECTS}/{self.session}/project-history")
        self.assertEqual(loaded.status_code, 200, loaded.text)
        stored = loaded.json["value"]["bundle"]["plans"][0]
        self.assertEqual(stored["plan"]["planId"], draft["plan"]["planId"])
        self.assertEqual(stored["plan"]["layers"][0]["layerId"], "impact-transient")
        self.assertEqual(stored["mapping"]["summary"]["implemented"], 3)
        # Reviewing a saved plan never calls the model and never touches the graph.
        before = self.revision()
        calls = len(self.fake.requests)
        again = self.client.get(
            f"{PROJECTS}/{self.session}/agent/plans/{draft['plan']['planId']}")
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(len(self.fake.requests), calls)
        self.assertEqual(self.revision(), before)

    def test_history_rejects_unknown_plan_versions_and_private_fields(self) -> None:
        target = self.service.sessions_dir / "history-neg.soundgraph"
        saved = self.client.post(f"{PROJECTS}/{self.session}/save", {"path": str(target)})
        self.assertEqual(saved.status_code, 200, saved.text)
        base = self.client.get(
            f"{PROJECTS}/{self.session}/project-history").json["value"]["bundle"]
        base = {key: value for key, value in base.items()
                if key in ("format", "version", "project", "conversations",
                           "runs", "drafts")}
        bad_version = dict(base)
        bad_version["plans"] = [{
            "planId": "plan-0123456789abcdef",
            "plan": {"planId": "plan-0123456789abcdef", "layers": []},
            "status": "validated"}]
        response = self.client.request(
            "PUT", f"{PROJECTS}/{self.session}/project-history",
            {"bundle": bad_version})
        self.assertEqual(response.status_code, 422, response.text)

        leaky = dict(base)
        leaky["plans"] = [{
            "planId": "plan-0123456789abcdef",
            "plan": {"planId": "plan-0123456789abcdef", "schemaVersion": "1.0",
                     "layers": [], "reasoning": "chain of thought"},
            "status": "validated"}]
        response = self.client.request(
            "PUT", f"{PROJECTS}/{self.session}/project-history", {"bundle": leaky})
        self.assertEqual(response.status_code, 422, response.text)

    # -- plan budget and reuse ------------------------------------------

    def test_one_planning_call_per_creation(self) -> None:
        self.script(metal_plan(), metal_operations())
        before = len(self.fake.requests)
        self.start_task()
        plan_calls = 0
        program_calls = 0
        for request in self.fake.requests[before:]:
            text = json.dumps(request.get("body"), ensure_ascii=False)
            if "ANAE-TASK:sound-plan" in text:
                plan_calls += 1
            elif "ANAE-TASK:sound-program" in text:
                program_calls += 1
        self.assertEqual(plan_calls, 1, self.fake.requests[before:])
        self.assertEqual(program_calls, 1)

    def test_candidate_plan_from_the_caller_is_reused_without_a_model_call(self) -> None:
        candidate = metal_plan()
        self.fake.contents = [json.dumps({"summary": "复用计划",
                                         "operations": metal_operations()})]
        before = len(self.fake.requests)
        started = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks",
            {"instruction": "帮我制作一声清脆的金属碰撞音效",
             "candidatePlan": candidate})
        self.assertEqual(started.status_code, 200, started.text)
        task_id = started.json["value"]["taskId"]
        events = self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/{task_id}/events")
        created = next(event for event in events if event["type"] == "plan.created")
        self.assertEqual(created["payload"]["source"], "reused")
        bodies = json.dumps([request.get("body") for request in
                             self.fake.requests[before:]], ensure_ascii=False)
        self.assertNotIn("ANAE-TASK:sound-plan", bodies)

    def test_cancel_during_planning_stops_before_any_build(self) -> None:
        self.fake.delay_seconds = 0.8
        self.fake.plans = [plan_reply(metal_plan())]
        self.fake.contents = [json.dumps({"summary": "x",
                                         "operations": metal_operations()})]
        before = self.revision()
        started = self.client.post(f"{PROJECTS}/{self.session}/agent/draft/tasks",
                                   {"instruction": "帮我制作一声金属碰撞音效"})
        task_id = started.json["value"]["taskId"]
        cancel = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/{task_id}/cancel")
        self.assertEqual(cancel.status_code, 200, cancel.text)
        events = self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/{task_id}/events")
        kinds = types_of(events)
        self.assertTrue({"draft.cancelled", "draft.failed"} & set(kinds), kinds)
        self.assertNotIn("execution.started", kinds)
        self.assertEqual(self.revision(), before)
        self.assertEqual(self.graph()["nodes"], [])

    def test_normal_chat_with_json_text_never_creates_a_plan(self) -> None:
        self.fake.contents = [json.dumps({
            "action": "chat", "instruction": "", "reason": "普通解释"})]
        response = self.client.post(f"{PROJECTS}/{self.session}/agent/route", {
            "text": '{"schemaVersion":"1.0","layers":[{"layerId":"x"}]} 这段 JSON 是什么？'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json["value"]["action"], "chat")
        before = self.revision()
        listed = self.client.get(f"{PROJECTS}/{self.session}/agent/plans")
        self.assertEqual(listed.json["value"]["plans"], [])
        self.assertEqual(self.revision(), before)

    # -- M3-04a: the built structure is verified, not the ids -------------

    def silence_operations(self) -> list:
        """Correct ids, but the shared output gain and every envelope is 0."""

        operations = metal_operations()
        for operation in operations:
            node = operation.get("node")
            if isinstance(node, dict) and node.get("id") == "metal-out":
                node["parameters"]["gain"] = 0
        for operation in operations:
            if operation.get("type") == "envelope.set":
                for point in operation["points"]:
                    point["value"] = 0
        return operations

    def routed_operations(self) -> list:
        """Connection ids kept, mixer target ports swapped."""

        operations = metal_operations()
        low = next(op for op in operations
                   if op.get("connection", {}).get("id") == "wire-low-mix")
        high = next(op for op in operations
                    if op.get("connection", {}).get("id") == "wire-high-mix")
        low["connection"]["to"], high["connection"]["to"] = (
            high["connection"]["to"], low["connection"]["to"])
        return operations

    def draft_event(self, events: list, kind: str = "draft.created") -> dict:
        return next(event for event in events if event["type"] == kind)

    def test_zeroed_shared_gain_is_reported_partial_after_the_repair_budget(self) -> None:
        broken = self.silence_operations()
        self.script(metal_plan(), broken, broken)
        events = self.start_task()
        kinds = types_of(events)
        self.assertIn("repair.started", kinds)
        self.assertIn("plan.partial", kinds)
        draft = self.draft_event(events)["payload"]["draft"]
        mapping = draft["mapping"]
        self.assertEqual(mapping["summary"]["implemented"], 0, mapping["summary"])
        self.assertEqual(mapping["shared"]["status"], "partial")
        self.assertIn("gain", mapping["shared"]["reason"])
        self.assertIn("0.6", mapping["shared"]["reason"])
        # Budget exhausted: the reason is honest, not a silent success.
        self.assertEqual(draft["execution"]["repair"]["used"], 1)
        self.assertEqual(draft["execution"]["repair"]["stopReason"],
                         "mapping_incomplete")
        self.assertTrue(draft["execution"]["repair"]["differences"])
        # The candidate really is silent, which is what the mapping claims.
        preview = self.client.request(
            "POST",
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/preview",
            {"durationSeconds": 1, "sampleRate": 48000, "channels": 1})
        self.assertEqual(preview.status_code, 200, preview.text[:200])
        samples = struct.unpack("<" + "h" * ((len(preview.body) - 44) // 2),
                                preview.body[44:])
        self.assertEqual(max(map(abs, samples)), 0)
        self.assertEqual(self.graph()["nodes"], [])

    def test_swapped_mixer_ports_are_reported_partial(self) -> None:
        routed = self.routed_operations()
        self.script(metal_plan(), routed, routed)
        events = self.start_task()
        self.assertIn("plan.partial", types_of(events))
        draft = self.draft_event(events)["payload"]["draft"]
        statuses = {layer["layerId"]: layer["status"]
                    for layer in draft["mapping"]["layers"]}
        self.assertEqual(statuses["metal-low"], "partial")
        self.assertEqual(statuses["metal-high"], "partial")
        reasons = " ".join(layer["reason"] for layer in draft["mapping"]["layers"])
        self.assertIn("wire-low-mix", reasons)
        self.assertIn("in1", reasons)
        self.assertEqual(draft["mapping"]["shared"]["status"], "implemented")

    def test_repair_after_a_broken_build_is_rechecked_and_passes(self) -> None:
        self.script(metal_plan(), self.silence_operations(), metal_operations())
        events = self.start_task()
        kinds = types_of(events)
        self.assertIn("repair.started", kinds)
        self.assertNotIn("plan.partial", kinds)
        draft = self.draft_event(events)["payload"]["draft"]
        self.assertEqual(draft["mapping"]["summary"]["implemented"], 3,
                         draft["mapping"]["summary"])
        self.assertEqual(draft["mapping"]["shared"]["status"], "implemented")
        self.assertEqual(draft["execution"]["repair"]["used"], 1)
        self.assertEqual(draft["execution"]["repair"]["stopReason"], "completed")
        self.assertEqual(draft["execution"]["repair"]["differences"], [])
        # The accepted attempt records the mapping it was judged by.
        accepted = [attempt for attempt in draft["execution"]["attempts"]
                    if attempt["outcome"] == "accepted"]
        self.assertTrue(accepted and accepted[-1]["mapping"]["summary"]["implemented"] == 3)

    def test_module_swap_is_partial_not_success(self) -> None:
        operations = metal_operations()
        for operation in operations:
            node = operation.get("node")
            if isinstance(node, dict) and node.get("id") == "metal-high":
                # Keeps the planned node id but builds a different module (with
                # compatible ports, so the graph itself is still valid).
                node["moduleId"] = "anae.bandpass"
                node["parameters"] = {"frequency": 1900, "q": 1.0}
        self.script(metal_plan(), operations, operations)
        events = self.start_task()
        draft = self.draft_event(events)["payload"]["draft"]
        high = next(layer for layer in draft["mapping"]["layers"]
                    if layer["layerId"] == "metal-high")
        self.assertEqual(high["status"], "partial")
        self.assertIn("模块计划", high["reason"])

    def test_plan_mapping_event_carries_the_shared_reason(self) -> None:
        broken = self.silence_operations()
        self.script(metal_plan(), broken, broken)
        events = self.start_task()
        mapping_events = [event for event in events if event["type"] == "plan.mapping"]
        self.assertTrue(mapping_events)
        payload = mapping_events[-1]["payload"]
        self.assertEqual(payload["shared"]["status"], "partial")
        self.assertTrue(payload["shared"]["reason"])
        self.assertTrue(payload["differences"])
        partial = self.draft_event(events, "plan.partial")["payload"]
        self.assertTrue(partial["incomplete"])
        self.assertEqual(partial["shared"]["status"], "partial")


if __name__ == "__main__":
    unittest.main()
