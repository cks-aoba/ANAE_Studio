"""M3-05b explicit real-model acceptance using the user's configured Provider.

This test is **off by default** and never touches the user's active settings
file. It runs only when the operator explicitly enables it and points at a
*copy* of the ANAE settings file (DPAPI-protected keys are user-bound, so the
copy decrypts for the same Windows user):

    $env:ANAE_REAL_MODEL_ACCEPTANCE = "1"
    $env:ANAE_REAL_MODEL_SETTINGS = "$PWD\\work\\m3-05b\\settings-real.json"
    # optional: ANAE_REAL_MODEL_SCENES = "create,edit,nonpreset"
    .venv\\Scripts\\python.exe -B -m unittest tests.real-model.test_configured_provider -v

The service runs on an isolated port and temp session directory. Evidence
(plan, operations/code, graph, WAV, metrics, sanitized call records) is written
to `work/m3-05b/real-model-test/<timestamp>/`; API keys, request headers and
hidden reasoning are never written or printed.
"""

from __future__ import annotations

import io
import json
import math
import os
import struct
import sys
import time
import unittest
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
for _entry in (str(REPO / "tests" / "agent-provider"),
               str(REPO / "tests" / "iterative-edit"),
               str(REPO / "services" / "anae-api"),
               str(REPO / "packages" / "anae-core" / "python")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from support import LiveAgentService  # noqa: E402

PROJECTS = "/api/anae/v1/projects"
ENABLED = os.environ.get("ANAE_REAL_MODEL_ACCEPTANCE") == "1"
SETTINGS = os.environ.get("ANAE_REAL_MODEL_SETTINGS", "")
SCENES = [item.strip() for item in
          os.environ.get("ANAE_REAL_MODEL_SCENES", "create,edit,nonpreset").split(",")
          if item.strip()]
EVIDENCE_ROOT = REPO / "work" / "m3-05b" / "real-model-test"


def wav_metrics(raw: bytes) -> dict:
    with wave.open(io.BytesIO(raw), "rb") as handle:
        frames = handle.getnframes()
        width = handle.getsampwidth()
        channels = handle.getnchannels()
        rate = handle.getframerate()
        data = handle.readframes(frames)
    if width != 2:
        raise AssertionError(f"expected 16-bit WAV, got {width * 8}-bit")
    values = struct.unpack("<" + "h" * (len(data) // 2), data)
    if channels == 2:
        values = values[0::2]
    peak = max(abs(value) for value in values) if values else 0
    rms = math.sqrt(sum(value * value for value in values) / max(1, len(values)))
    early = values[int(len(values) * 0.05):int(len(values) * 0.25)]
    tail = values[int(len(values) * 0.5):]
    return {
        "frames": frames, "sample_rate": rate, "channels": channels,
        "sample_width_bits": width * 8, "duration_seconds": round(frames / rate, 4),
        "peak": int(peak), "rms": round(rms, 2),
        "early_rms": round(math.sqrt(sum(v * v for v in early) / max(1, len(early))), 2),
        "tail_rms": round(math.sqrt(sum(v * v for v in tail) / max(1, len(tail))), 2),
        "silent": peak < 32, "clipped": peak >= 32767,
    }


@unittest.skipUnless(
    ENABLED and SETTINGS and Path(SETTINGS).is_file(),
    "set ANAE_REAL_MODEL_ACCEPTANCE=1 and ANAE_REAL_MODEL_SETTINGS=<settings copy> to run",
)
class ConfiguredRealModelAcceptanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.service = LiveAgentService()
        cls.service.settings_file = Path(SETTINGS)
        cls.service.start(**{
            "ANAE_AGENT_SETTINGS_FILE": str(Path(SETTINGS)),
            "ANAE_AGENT_DISABLE_CREDENTIAL_PROTECTION": "0",
        })
        cls.client = cls.service.client
        cls.run_dir = EVIDENCE_ROOT / time.strftime("%Y%m%d-%H%M%S")
        cls.run_dir.mkdir(parents=True, exist_ok=True)
        status = cls.client.get("/api/anae/v1/agent/settings").json["value"]
        active = next((profile for profile in status["profiles"]
                       if profile["id"] == status["activeProfileId"]), None)
        if active is None or active["kind"] == "mock":
            cls.service.stop()
            raise unittest.SkipTest("no active real (non-mock) Provider is configured")
        if str(active.get("preset") or "").startswith("qwen"):
            # The user reported Qwen quota exhausted and asked to stop using it;
            # keep this explicit gate so a stale active profile cannot spend it.
            cls.service.stop()
            raise unittest.SkipTest("active profile is Qwen (quota exhausted); configure DeepSeek first")
        cls.profile = {
            "preset": active.get("preset"), "model": active.get("modelId"),
            "kind": active.get("kind"),
            "host": str(active.get("baseUrl") or "").split("://", 1)[-1].split("/", 1)[0],
            "options": active.get("options"),
            "hasApiKey": bool(active.get("hasApiKey")),
        }
        cls.record: dict = {"profile": cls.profile, "scenes": SCENES,
                            "startedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        cls.calls = 0
        cls.usage = {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0}

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "service", None) is not None and cls.service.process is not None:
            cls.service.stop()

    # -- helpers --------------------------------------------------------

    def _task(self, session: str, instruction: str, *, mode: str | None = None,
              conversation_id: str | None = None) -> tuple[list[dict], dict]:
        project = self.client.get(f"{PROJECTS}/{session}").json["value"]
        revision = project["revision"]["graphRevision"]
        if conversation_id is None:
            conversation = self.client.post("/api/anae/v1/agent/conversations",
                                            {}).json["value"]
            conversation_id = conversation["id"]
        route = self.client.post(f"{PROJECTS}/{session}/agent/route",
                                 {"text": instruction,
                                  "conversationId": conversation_id}).json["value"]
        task_mode = mode or route.get("mode") or "create"
        started = self.client.post(f"{PROJECTS}/{session}/agent/draft/tasks", {
            "instruction": instruction, "expectedGraphRevision": revision,
            "mode": task_mode, "conversationId": conversation_id,
        })
        self.assertEqual(started.status_code, 200, started.text)
        events = self.client.stream(
            f"{PROJECTS}/{session}/agent/draft/tasks/"
            f"{started.json['value']['taskId']}/events", timeout=900.0)
        for event in events:
            if event.get("type") == "model.completed":
                self.calls += 1
                usage = (event.get("payload") or {}).get("usage") or {}
                for key in self.usage:
                    snake = {"inputTokens": "input_tokens",
                             "outputTokens": "output_tokens",
                             "totalTokens": "total_tokens"}[key]
                    value = usage.get(key, usage.get(snake))
                    if isinstance(value, int):
                        self.usage[key] += value
        return events, {"route": route, "conversationId": conversation_id}

    @staticmethod
    def _event(events: list[dict], kind: str) -> dict:
        return next(event for event in events if event.get("type") == kind)

    def _save_events(self, name: str, events: list[dict], meta: dict) -> None:
        keep = ("stage", "phase", "label", "model", "provider", "latencyMs", "usage",
                "durationMs", "attempt", "mode", "reason", "detail", "diagnostics",
                "layerCount", "designType", "source", "editId",
                "finishReason", "reasoningChars")
        summary = [{"type": event.get("type"),
                    "payload": {key: (event.get("payload") or {}).get(key)
                                for key in keep
                                if (event.get("payload") or {}).get(key) not in (None, [], {})}}
                   for event in events]
        (self.run_dir / f"{name}-events.json").write_text(
            json.dumps({"meta": meta, "events": summary}, ensure_ascii=False, indent=2),
            encoding="utf-8")

    def _render(self, session: str) -> bytes:
        response = self.client.post(f"{PROJECTS}/{session}/preview",
                                    {"durationSeconds": 1.2, "sampleRate": 48000,
                                     "channels": 1})
        self.assertEqual(response.status_code, 200, response.text[:300])
        return response.body

    # -- acceptance -----------------------------------------------------

    def test_real_model_end_to_end(self) -> None:
        metal_instruction = ("帮我制作一声清脆的金属碰撞音效，具有明显的瞬态和逐渐衰减的金属共鸣。")
        created = self.client.post(PROJECTS, {"graphId": "real-metal", "seed": 11}).json["value"]
        session = created["sessionId"]
        record = self.record
        if "create" in SCENES:
            events, meta = self._task(session, metal_instruction)
            self._save_events("sceneA", events, meta)
            self.assertIn("draft.created", [event["type"] for event in events],
                          json.dumps(events[-1], ensure_ascii=False)[:600])
            plan = self._event(events, "plan.created")["payload"]["plan"]
            draft = self._event(events, "draft.created")["payload"]["draft"]
            (self.run_dir / "sceneA-plan.json").write_text(
                json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
            (self.run_dir / "sceneA-code.py").write_text(
                str(draft.get("code") or ""), encoding="utf-8")
            self.assertTrue(draft.get("code"), "the draft carries readable Python")
            self.assertTrue(draft.get("operations"), "the draft carries real operations")
            revision_before = self.client.get(
                f"{PROJECTS}/{session}").json["value"]["revision"]["graphRevision"]
            candidate = self.client.post(
                f"{PROJECTS}/{session}/agent/drafts/{draft['draftId']}/preview",
                {"durationSeconds": 1.2, "sampleRate": 48000, "channels": 1,
                 "side": "candidate"})
            self.assertEqual(candidate.status_code, 200, candidate.text[:300])
            (self.run_dir / "sceneA-candidate.wav").write_bytes(candidate.body)
            applied = self.client.post(
                f"{PROJECTS}/{session}/agent/drafts/{draft['draftId']}/apply", {})
            self.assertEqual(applied.status_code, 200, applied.text[:500])
            graph = self.client.get(f"{PROJECTS}/{session}/graph").json["value"]["graph"]
            (self.run_dir / "sceneA-graph.json").write_text(
                json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8")
            rendered = self._render(session)
            (self.run_dir / "sceneA-render.wav").write_bytes(rendered)
            metrics = wav_metrics(rendered)
            self.assertFalse(metrics["silent"], "the rendered project must not be silent")
            self.assertFalse(metrics["clipped"], "the rendered project must not clip")
            self.assertEqual(metrics["early_rms"] > metrics["tail_rms"], True,
                             "a percussive collision should decay")
            project_file = self.service.sessions_dir / "m3-05b-real.soundgraph"
            saved = self.client.post(f"{PROJECTS}/{session}/save",
                                     {"path": str(project_file)})
            self.assertEqual(saved.status_code, 200, saved.text[:500])
            plan_record = self.client.get(
                f"{PROJECTS}/{session}/agent/plans").json["value"]["plans"][0]
            bundle = self.client.get(
                f"{PROJECTS}/{session}/project-history").json["value"]["bundle"]
            bundle["plans"] = [{
                "planId": plan_record["planId"], "plan": plan_record,
                "mapping": plan_record.get("mapping"),
                "draftId": plan_record.get("draftId"),
                "status": plan_record.get("status"),
                "createdAt": plan_record["createdAt"],
                "updatedAt": plan_record["createdAt"],
                "appliedRevision": plan_record.get("appliedRevision"),
                "appliedAt": plan_record.get("appliedAt"),
                "conversationId": plan_record.get("conversationId")}]
            written = self.client.request(
                "PUT", f"{PROJECTS}/{session}/project-history", {"bundle": bundle})
            self.assertEqual(written.status_code, 200, written.text[:500])
            self.assertEqual(revision_before + 1,
                             self.client.get(f"{PROJECTS}/{session}")
                             .json["value"]["revision"]["graphRevision"])
            self.client.post(f"{PROJECTS}/{session}/close", {})
            reopened = self.client.post(f"{PROJECTS}/open",
                                        {"path": str(project_file)})
            self.assertEqual(reopened.status_code, 200, reopened.text[:500])
            session = reopened.json["value"]["sessionId"]
            reopened_graph = self.client.get(
                f"{PROJECTS}/{session}/graph").json["value"]["graph"]
            self.assertEqual(reopened_graph, graph)
            plans = self.client.get(
                f"{PROJECTS}/{session}/agent/plans").json["value"]["plans"]
            self.assertEqual([item["planId"] for item in plans],
                             [plan_record["planId"]])
            record["sceneA"] = {
                "model": plan.get("model"), "layers": [layer.get("layerId") for layer in plan.get("layers") or []],
                "nodes": [[node.get("nodeId"), node.get("moduleId")]
                          for layer in plan.get("layers") or []
                          for node in layer.get("nodes") or []],
                "operationCount": draft.get("operationCount"),
                "codeChars": len(str(draft.get("code") or "")),
                "graphNodes": [(node["id"], node["moduleId"]) for node in graph["nodes"]],
                "graphConnections": [conn["id"] for conn in graph["connections"]],
                "output": graph.get("output"), "audio": metrics,
                "candidate": wav_metrics(candidate.body),
                "reopenedSameGraph": True,
            }
            # Persist the conversation/project id for the edit scene.
            record["_session"] = session
            record["_conversation"] = meta["conversationId"]
            record["_graph"] = graph
        if "edit" in SCENES:
            session = record.get("_session", session)
            conversation_id = record.get("_conversation")
            before_graph = self.client.get(
                f"{PROJECTS}/{session}/graph").json["value"]["graph"]
            before_wav = self._render(session)
            edit_instruction = "保留撞击瞬态，把后面的金属共鸣延长一些。"
            events, meta = self._task(session, edit_instruction, mode="edit",
                                      conversation_id=conversation_id)
            self._save_events("sceneB", events, meta)
            self.assertIn("draft.created", [event["type"] for event in events],
                          json.dumps(events[-1], ensure_ascii=False)[:600])
            edit_draft = self._event(events, "draft.created")["payload"]["draft"]
            self.assertEqual(edit_draft.get("mode"), "edit")
            self.assertTrue(edit_draft.get("editPlan"))
            self.assertTrue((edit_draft.get("editDiff") or {}).get("counts"))
            applied = self.client.post(
                f"{PROJECTS}/{session}/agent/drafts/{edit_draft['draftId']}/apply", {})
            self.assertEqual(applied.status_code, 200, applied.text[:500])
            after_graph = self.client.get(
                f"{PROJECTS}/{session}/graph").json["value"]["graph"]
            after_wav = self._render(session)
            (self.run_dir / "sceneB-before.wav").write_bytes(before_wav)
            (self.run_dir / "sceneB-after.wav").write_bytes(after_wav)
            (self.run_dir / "sceneB-draft.json").write_text(
                json.dumps(edit_draft, ensure_ascii=False, indent=2), encoding="utf-8")
            before_nodes = {node["id"]: node for node in before_graph["nodes"]}
            changed = [node["id"] for node in after_graph["nodes"]
                       if json.dumps(before_nodes.get(node["id"]), sort_keys=True)
                       != json.dumps(node, sort_keys=True)]
            record["sceneB"] = {
                "instruction": edit_instruction,
                "editPlan": edit_draft.get("editPlan"),
                "editScope": edit_draft.get("editScope"),
                "editDiff": edit_draft.get("editDiff"),
                "changedNodes": changed,
                "nodeCountBefore": len(before_graph["nodes"]),
                "nodeCountAfter": len(after_graph["nodes"]),
                "connectionsSame": before_graph["connections"] == after_graph["connections"],
                "audioBefore": wav_metrics(before_wav),
                "audioAfter": wav_metrics(after_wav),
            }
        if "nonpreset" in SCENES:
            sci_instruction = ("制作一个短促、柔和、有轻微上扬音高的科幻界面确认音，避免尖锐刺耳。")
            new_project = self.client.post(
                PROJECTS, {"graphId": "real-scifi", "seed": 23}).json["value"]
            session_c = new_project["sessionId"]
            events, meta = self._task(session_c, sci_instruction)
            self._save_events("sceneC", events, meta)
            self.assertIn("draft.created", [event["type"] for event in events],
                          json.dumps(events[-1], ensure_ascii=False)[:600])
            plan_c = self._event(events, "plan.created")["payload"]["plan"]
            draft_c = self._event(events, "draft.created")["payload"]["draft"]
            applied = self.client.post(
                f"{PROJECTS}/{session_c}/agent/drafts/{draft_c['draftId']}/apply", {})
            self.assertEqual(applied.status_code, 200, applied.text[:500])
            graph_c = self.client.get(
                f"{PROJECTS}/{session_c}/graph").json["value"]["graph"]
            rendered_c = self._render(session_c)
            (self.run_dir / "sceneC-render.wav").write_bytes(rendered_c)
            (self.run_dir / "sceneC-plan.json").write_text(
                json.dumps(plan_c, ensure_ascii=False, indent=2), encoding="utf-8")
            (self.run_dir / "sceneC-graph.json").write_text(
                json.dumps(graph_c, ensure_ascii=False, indent=2), encoding="utf-8")
            record["sceneC"] = {
                "instruction": sci_instruction,
                "summary": draft_c.get("summary"),
                "layers": [layer.get("layerId") for layer in plan_c.get("layers") or []],
                "nodes": [(node["id"], node["moduleId"]) for node in graph_c["nodes"]],
                "operationCount": draft_c.get("operationCount"),
                "audio": wav_metrics(rendered_c),
            }
        record["calls"] = self.calls
        record["usage"] = self.usage
        record["finishedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        (self.run_dir / "run.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
