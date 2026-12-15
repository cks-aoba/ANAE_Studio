"""M3-05a: history isolation (I-027) and reference-edit isolation (I-028).

Real HTTP service + real filesystem + deterministic fake provider. The provider
records every request body, so these tests assert what the *model* would have
seen after a clear / discard, not only what an API returned.
"""

from __future__ import annotations

import json
import sys
import time
import unittest
from pathlib import Path

import edit_support as support
from support import FakeModelServer, LiveAgentService

PROJECTS = "/api/anae/v1/projects"


def support_gain_plan(gain: float) -> str:
    """A node-targeted local edit plan (no logical-layer ids needed)."""

    return json.dumps({
        "schemaVersion": "1.0",
        "intent": {"summary": "局部降低该层音量", "editType": "parameter"},
        "targets": {"parameters": [{
            "nodeId": "metal-high", "parameterId": "gain",
            "change": "lower", "expectedValue": gain,
            "reason": "降低高频层音量"}]},
        "preserve": {"nodes": [{"nodeId": "metal-low", "reason": "保留低频层"}],
                     "layers": [], "parameters": [], "connections": []},
        "sharedImpact": [], "expectedChanges": [],
    }, ensure_ascii=False)


def event_of(events: list, kind: str) -> dict:
    return next(event for event in events if event["type"] == kind)


def kinds(events: list) -> list:
    return [event["type"] for event in events]


class HistoryIsolationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fake = FakeModelServer().start()
        cls.service = LiveAgentService().start()
        cls.service.configure_profile(cls.fake.base_url, model="fake-chat")
        cls.client = cls.service.client
        # Warm the isolation probe and the mock module cache once.
        cls.fake.plans = [support.plan_reply(support.metal_plan())]
        cls.fake.contents = [json.dumps({"summary": "预热",
                                         "operations": support.metal_operations()})]
        warm = cls.client.post(PROJECTS, {"graphId": "warm-iso", "seed": 31})
        session = warm.json["value"]["sessionId"]
        started = cls.client.post(f"{PROJECTS}/{session}/agent/draft/tasks",
                                  {"instruction": "预热历史隔离"})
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
        self.fake.edit_plans = []
        self.fake.edit_plan_content = None
        self.fake.edit_contents = []
        self.fake.edit_content = None
        created = self.client.post(PROJECTS,
                                   {"graphId": f"iso-{self._testMethodName}", "seed": 41})
        self.assertEqual(created.status_code, 200, created.text)
        self.session = created.json["value"]["sessionId"]
        self.revision = created.json["value"]["revision"]["graphRevision"]

    # -- helpers --------------------------------------------------------

    def graph(self) -> dict:
        return self.client.get(
            f"{PROJECTS}/{self.session}/graph").json["value"]["graph"]

    def revision_now(self) -> int:
        return self.client.get(
            f"{PROJECTS}/{self.session}").json["value"]["revision"]["graphRevision"]

    def create_metal(self) -> dict:
        self.fake.plans = [support.plan_reply(support.metal_plan())]
        self.fake.contents = [json.dumps({"summary": "金属碰撞",
                                          "operations": support.metal_operations()})]
        started = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks",
            {"instruction": "帮我制作一声清脆的金属碰撞音效", "mode": "create",
             "expectedGraphRevision": self.revision})
        events = self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/"
            f"{started.json['value']['taskId']}/events")
        draft = event_of(events, "draft.created")["payload"]["draft"]
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.revision = applied.json["value"]["revision"]["graphRevision"]
        # The conversation that owns this creation turn.
        return applied.json["value"]

    def run_edit(self, *, conversation_id=None, plan=None, ops=None,
                 instruction="保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。",
                 task_generation=None, gain=None):
        plan = plan or support.metal_edit_plan()
        if gain is not None:
            plan = json.loads(support_gain_plan(gain))
            ops = [{"type": "parameter.set", "nodeId": "metal-high",
                    "parameterId": "gain", "value": gain}]
        ops = ops if ops is not None else [
            {"type": "parameter.set", "nodeId": "metal-high",
             "parameterId": "decay", "value": 0.6}]
        self.fake.edit_plans = [support.edit_plan_reply(plan)]
        self.fake.edit_contents = [support.edit_ops_reply(ops)]
        body = {"instruction": instruction, "mode": "edit",
                "expectedGraphRevision": self.revision}
        if conversation_id is not None:
            body["conversationId"] = conversation_id
        started = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks", body)
        self.assertEqual(started.status_code, 200, started.text)
        return self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/"
            f"{started.json['value']['taskId']}/events")

    def save_and_history(self, name: str):
        target = self.service.sessions_dir / name
        saved = self.client.post(f"{PROJECTS}/{self.session}/save",
                                 {"path": str(target)})
        self.assertEqual(saved.status_code, 200, saved.text)
        snapshot = self.client.get(
            f"{PROJECTS}/{self.session}/project-history").json["value"]
        bundle = snapshot["bundle"]
        if snapshot["status"]["state"] != "ok":
            written = self.client.request(
                "PUT", f"{PROJECTS}/{self.session}/project-history",
                {"bundle": bundle})
            self.assertEqual(written.status_code, 200, written.text)
        return target, self.client.get(
            f"{PROJECTS}/{self.session}/project-history").json["value"]["bundle"]

    def agent_edits(self) -> list:
        response = self.client.get(f"{PROJECTS}/{self.session}/agent/edits")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json["value"]["edits"]

    def prompt_text(self, requests) -> str:
        return "\n".join(
            str(message.get("content") or "")
            for request in requests
            for message in (request.get("body") or {}).get("messages") or [])

    def edit_plan_requests(self, after: int) -> list:
        return [request for request in self.fake.requests[after:]
                if any("ANAE-TASK:sound-edit-plan" in str(message.get("content") or "")
                       for message in (request.get("body") or {}).get("messages") or [])]

    def create_and_apply_edit(self, *, conversation_id=None) -> dict:
        events = self.run_edit(conversation_id=conversation_id)
        draft = event_of(events, "draft.created")["payload"]["draft"]
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.revision = applied.json["value"]["revision"]["graphRevision"]
        return draft

    # -- I-027 -----------------------------------------------------------

    def test_clear_removes_records_from_queries_disk_and_history(self) -> None:
        self.create_metal()
        draft = self.create_and_apply_edit()
        target, bundle = self.save_and_history("iso-clear.soundgraph")
        self.assertEqual(len(bundle.get("edits") or []), 1)
        self.assertEqual(len(self.agent_edits()), 1)
        cleared = self.client.delete(
            f"{PROJECTS}/{self.session}/project-history")
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertTrue(cleared.json["value"]["removed"])
        self.assertGreaterEqual(cleared.json["value"]["historyGeneration"], 1)
        # Disk + API are empty.
        stored = self.client.get(
            f"{PROJECTS}/{self.session}/project-history").json["value"]
        self.assertEqual(stored["status"]["state"], "missing")
        self.assertEqual(stored["bundle"].get("edits"), [])
        self.assertEqual(self.agent_edits(), [])
        one = self.client.get(
            f"{PROJECTS}/{self.session}/agent/edits/{draft['editId']}")
        self.assertEqual(one.status_code, 404, one.text)
        # A fresh save writes no edit records back.
        reread = self.client.get(
            f"{PROJECTS}/{self.session}/project-history").json["value"]["bundle"]
        written = self.client.request(
            "PUT", f"{PROJECTS}/{self.session}/project-history",
            {"bundle": reread})
        self.assertEqual(written.status_code, 200, written.text)
        after = self.client.get(
            f"{PROJECTS}/{self.session}/project-history").json["value"]["bundle"]
        self.assertEqual(after.get("edits"), [])
        self.assertEqual(self.agent_edits(), [])

    def test_stale_bundle_cannot_restore_cleared_records(self) -> None:
        self.create_metal()
        draft = self.create_and_apply_edit()
        _target, stale_bundle = self.save_and_history("iso-stale-bundle.soundgraph")
        self.assertEqual(len(stale_bundle.get("edits") or []), 1)
        self.client.delete(f"{PROJECTS}/{self.session}/project-history")
        # A second window that still holds the old bundle saves it again.
        written = self.client.request(
            "PUT", f"{PROJECTS}/{self.session}/project-history",
            {"bundle": stale_bundle})
        self.assertEqual(written.status_code, 200, written.text)
        stored = self.client.get(
            f"{PROJECTS}/{self.session}/project-history").json["value"]["bundle"]
        self.assertEqual(stored.get("edits"), [])
        self.assertEqual(self.agent_edits(), [])
        self.assertNotIn(draft["editId"], json.dumps(stored, ensure_ascii=False))
        # The original SoundPlan is cleared as well and cannot be revived.
        self.assertEqual(stored.get("plans") or [], [])
        plans = self.client.get(f"{PROJECTS}/{self.session}/agent/plans").json["value"]["plans"]
        self.assertEqual(plans, [])

    def test_cleared_ids_never_reach_the_model_prompt(self) -> None:
        self.create_metal()
        draft = self.create_and_apply_edit()
        self.client.delete(f"{PROJECTS}/{self.session}/project-history")
        self.assertEqual(self.agent_edits(), [])
        before = len(self.fake.requests)
        events = self.run_edit(gain=0.2)
        self.assertIn("draft.created", kinds(events))
        prompt = self.prompt_text(self.edit_plan_requests(before))
        self.assertNotIn(draft["editId"], prompt)
        self.assertNotIn(draft["draftId"], prompt)
        started = event_of(events, "edit.started")["payload"]
        self.assertFalse(started["hasPreviousEdit"])
        self.assertIsNone(started["referenceEdit"])
        self.assertFalse(started["hasAppliedPlan"])
        self.assertEqual(started["editHistoryCount"], 0)

    def test_clear_during_an_inflight_task_does_not_reinject(self) -> None:
        self.create_metal()
        self.fake.delay_seconds = 1.2
        self.fake.edit_plans = [support.edit_plan_reply(support.metal_edit_plan())]
        self.fake.edit_contents = [support.edit_ops_reply([
            {"type": "parameter.set", "nodeId": "metal-high",
             "parameterId": "decay", "value": 0.6}])]
        started = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks",
            {"instruction": "保留原来的撞击瞬态，只把高频金属共鸣的衰减时间延长。",
             "mode": "edit", "expectedGraphRevision": self.revision})
        task_id = started.json["value"]["taskId"]
        time.sleep(0.3)
        cleared = self.client.delete(f"{PROJECTS}/{self.session}/project-history")
        self.assertEqual(cleared.status_code, 200, cleared.text)
        events = self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/{task_id}/events")
        # The task itself may finish (or was cancelled), but it must not write
        # history: no edit record survives the clear.
        self.assertEqual(self.agent_edits(), [])
        stored = self.client.get(
            f"{PROJECTS}/{self.session}/project-history").json["value"]
        self.assertEqual(stored["bundle"].get("edits"), [])
        if "draft.created" in kinds(events):
            _target, bundle = self.save_and_history("iso-inflight.soundgraph")
            self.assertEqual(bundle.get("edits"), [])
            self.assertEqual(self.agent_edits(), [])

    def test_edit_after_clear_is_saved_and_model_context_is_clean(self) -> None:
        self.create_metal()
        first = self.create_and_apply_edit()
        self.client.delete(f"{PROJECTS}/{self.session}/project-history")
        self.assertEqual(self.agent_edits(), [])
        before = len(self.fake.requests)
        events = self.run_edit(gain=0.2)
        self.assertIn("draft.created", kinds(events))
        second = event_of(events, "draft.created")["payload"]["draft"]
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{second['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.revision = applied.json["value"]["revision"]["graphRevision"]
        self.assertNotEqual(first["editId"], second["editId"])
        prompt = self.prompt_text(self.edit_plan_requests(before))
        self.assertNotIn(first["editId"], prompt)
        self.assertNotIn(first["draftId"], prompt)

        _target, bundle = self.save_and_history("iso-after-clear.soundgraph")
        self.assertEqual([item["editId"] for item in bundle.get("edits") or []],
                         [second["editId"]])

    def test_clear_is_scoped_to_one_project(self) -> None:
        self.create_metal()
        edit = self.create_and_apply_edit()
        other = self.client.post(PROJECTS, {"graphId": "iso-other", "seed": 42})
        other_session = other.json["value"]["sessionId"]
        other_revision = other.json["value"]["revision"]["graphRevision"]
        self.fake.plans = [support.plan_reply(support.metal_plan())]
        self.fake.contents = [json.dumps({"summary": "金属碰撞",
                                          "operations": support.metal_operations()})]
        started = self.client.post(
            f"{PROJECTS}/{other_session}/agent/draft/tasks",
            {"instruction": "另一个工程的金属碰撞", "mode": "create",
             "expectedGraphRevision": other_revision})
        events = self.client.stream(
            f"{PROJECTS}/{other_session}/agent/draft/tasks/"
            f"{started.json['value']['taskId']}/events")
        other_draft = event_of(events, "draft.created")["payload"]["draft"]
        applied = self.client.post(
            f"{PROJECTS}/{other_session}/agent/drafts/{other_draft['draftId']}/apply",
            {})
        self.assertEqual(applied.status_code, 200, applied.text)
        # Clear only the first project.
        self.client.delete(f"{PROJECTS}/{self.session}/project-history")
        self.assertEqual(self.agent_edits(), [])
        other_edits = self.client.get(
            f"{PROJECTS}/{other_session}/agent/edits").json["value"]["edits"]
        self.assertEqual(other_edits, [])  # that project never had an edit
        other_plans = self.client.get(
            f"{PROJECTS}/{other_session}/agent/plans").json["value"]["plans"]
        self.assertEqual(len(other_plans), 1)
        self.assertNotIn(edit["editId"], json.dumps(other_plans, ensure_ascii=False))

    def test_reopen_after_clear_has_no_history(self) -> None:
        self.create_metal()
        self.create_and_apply_edit()
        target, bundle = self.save_and_history("iso-reopen-clear.soundgraph")
        self.assertEqual(len(bundle.get("edits") or []), 1)
        self.client.delete(f"{PROJECTS}/{self.session}/project-history")
        self.client.post(f"{PROJECTS}/{self.session}/close", {})
        reopened = self.client.post(f"{PROJECTS}/open", {"path": str(target)})
        self.assertEqual(reopened.status_code, 200, reopened.text)
        new_session = reopened.json["value"]["sessionId"]
        self.assertNotEqual(new_session, self.session)
        edits = self.client.get(
            f"{PROJECTS}/{new_session}/agent/edits").json["value"]["edits"]
        self.assertEqual(edits, [])
        history = self.client.get(
            f"{PROJECTS}/{new_session}/project-history").json["value"]
        self.assertEqual(history["status"]["state"], "missing")
        self.assertEqual(history["bundle"].get("edits"), [])
        self.session = new_session


class ServiceRestartIsolationTest(unittest.TestCase):
    def test_restart_does_not_resurrect_cleared_history(self) -> None:
        fake = FakeModelServer().start()
        service = LiveAgentService().start()
        try:
            service.configure_profile(fake.base_url, model="fake-chat")
            client = service.client
            fake.plans = [support.plan_reply(support.metal_plan())]
            fake.contents = [json.dumps({"summary": "金属碰撞",
                                         "operations": support.metal_operations()})]
            created = client.post(PROJECTS, {"graphId": "iso-restart", "seed": 43})
            session = created.json["value"]["sessionId"]
            started = client.post(f"{PROJECTS}/{session}/agent/draft/tasks",
                                  {"instruction": "帮我制作一声清脆的金属碰撞音效"})
            events = client.stream(
                f"{PROJECTS}/{session}/agent/draft/tasks/"
                f"{started.json['value']['taskId']}/events")
            draft = event_of(events, "draft.created")["payload"]["draft"]
            client.post(f"{PROJECTS}/{session}/agent/drafts/{draft['draftId']}/apply", {})
            revision = client.get(
                f"{PROJECTS}/{session}").json["value"]["revision"]["graphRevision"]
            fake.edit_plans = [support.edit_plan_reply(json.loads(support_gain_plan(0.2)))]
            fake.edit_contents = [support.edit_ops_reply([
                {"type": "parameter.set", "nodeId": "metal-high",
                 "parameterId": "gain", "value": 0.2}])]
            started = client.post(
                f"{PROJECTS}/{session}/agent/draft/tasks",
                {"instruction": "降低该层音量", "mode": "edit",
                 "expectedGraphRevision": revision})
            events = client.stream(
                f"{PROJECTS}/{session}/agent/draft/tasks/"
                f"{started.json['value']['taskId']}/events")
            edit_draft = event_of(events, "draft.created")["payload"]["draft"]
            client.post(
                f"{PROJECTS}/{session}/agent/drafts/{edit_draft['draftId']}/apply", {})
            target = service.sessions_dir / "iso-restart.soundgraph"
            client.post(f"{PROJECTS}/{session}/save", {"path": str(target)})
            client.request("PUT", f"{PROJECTS}/{session}/project-history",
                           {"bundle": client.get(
                               f"{PROJECTS}/{session}/project-history").json["value"]["bundle"]})
            self.assertEqual(
                len(client.get(f"{PROJECTS}/{session}/agent/edits")
                    .json["value"]["edits"]), 1)
            client.delete(f"{PROJECTS}/{session}/project-history")
            self.assertEqual(
                client.get(f"{PROJECTS}/{session}/agent/edits").json["value"]["edits"], [])
            service.stop()
            # Same sessions directory, fresh process: no memory can resurrect.
            restarted = LiveAgentService()
            restarted.sessions_dir = service.sessions_dir
            restarted.settings_file = service.settings_file
            restarted.start()
            try:
                reopened = restarted.client.post(f"{PROJECTS}/open",
                                                 {"path": str(target)})
                self.assertEqual(reopened.status_code, 200, reopened.text)
                new_session = reopened.json["value"]["sessionId"]
                edits = restarted.client.get(
                    f"{PROJECTS}/{new_session}/agent/edits").json["value"]["edits"]
                self.assertEqual(edits, [])
                history = restarted.client.get(
                    f"{PROJECTS}/{new_session}/project-history").json["value"]
                self.assertEqual(history["status"]["state"], "missing")
            finally:
                restarted.stop()
        finally:
            service.stop()
            fake.stop()


class ReferenceEditIsolationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fake = FakeModelServer().start()
        cls.service = LiveAgentService().start()
        cls.service.configure_profile(cls.fake.base_url, model="fake-chat")
        cls.client = cls.service.client
        cls.fake.plans = [support.plan_reply(support.metal_plan())]
        cls.fake.contents = [json.dumps({"summary": "预热",
                                         "operations": support.metal_operations()})]
        warm = cls.client.post(PROJECTS, {"graphId": "warm-ref", "seed": 51})
        session = warm.json["value"]["sessionId"]
        started = cls.client.post(f"{PROJECTS}/{session}/agent/draft/tasks",
                                  {"instruction": "预热指代解析"})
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
        self.fake.edit_plans = []
        self.fake.edit_contents = []
        created = self.client.post(PROJECTS,
                                   {"graphId": f"ref-{self._testMethodName}", "seed": 52})
        self.session = created.json["value"]["sessionId"]
        self.revision = created.json["value"]["revision"]["graphRevision"]
        self.conversation_id = None

    def create_metal(self) -> None:
        self.fake.plans = [support.plan_reply(support.metal_plan())]
        self.fake.contents = [json.dumps({"summary": "金属碰撞",
                                          "operations": support.metal_operations()})]
        conversation = self.client.post("/api/anae/v1/agent/conversations",
                                        {}).json["value"]
        self.conversation_id = conversation["id"]
        started = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks",
            {"instruction": "帮我制作一声清脆的金属碰撞音效", "mode": "create",
             "conversationId": self.conversation_id,
             "expectedGraphRevision": self.revision})
        events = self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/"
            f"{started.json['value']['taskId']}/events")
        draft = event_of(events, "draft.created")["payload"]["draft"]
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.revision = applied.json["value"]["revision"]["graphRevision"]
        conversation = event_of(events, "draft.created")["payload"].get("conversation")
        if isinstance(conversation, dict) and isinstance(conversation.get("id"), str):
            self.conversation_id = conversation["id"]

    def run_edit(self, *, conversation_id=None,
                 instruction="把刚才那层的音量降低一点。",
                 ops=None, apply=False, discard=False, gain=0.15,
                 allow_failure=False):
        plan = json.loads(support_gain_plan(gain))
        ops = ops or [{"type": "parameter.set", "nodeId": "metal-high",
                       "parameterId": "gain", "value": gain}]
        self.fake.edit_plans = [support.edit_plan_reply(plan)]
        self.fake.edit_contents = [support.edit_ops_reply(ops)]
        body = {"instruction": instruction, "mode": "edit",
                "expectedGraphRevision": self.revision}
        if conversation_id is not None:
            body["conversationId"] = conversation_id
        started = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks", body)
        events = self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/"
            f"{started.json['value']['taskId']}/events")
        try:
            draft = event_of(events, "draft.created")["payload"]["draft"]
        except StopIteration:
            if allow_failure:
                return None, events
            raise AssertionError("edit task produced no draft: "
                                 + json.dumps(events, ensure_ascii=False)[-1500:])
        if apply:
            applied = self.client.post(
                f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
            self.assertEqual(applied.status_code, 200, applied.text)
            self.revision = applied.json["value"]["revision"]["graphRevision"]
        elif discard:
            discarded = self.client.delete(
                f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}")
            self.assertEqual(discarded.status_code, 200, discarded.text)
        return draft, events

    def reference_of(self, events: list) -> dict:
        return event_of(events, "edit.started")["payload"]["referenceEdit"]

    def last_prompt(self, before: int) -> str:
        requests = [request for request in self.fake.requests[before:]
                    if any("ANAE-TASK:sound-edit-plan" in str(message.get("content") or "")
                           for message in (request.get("body") or {}).get("messages") or [])]
        return "\n".join(
            str(message.get("content") or "")
            for request in requests
            for message in (request.get("body") or {}).get("messages") or [])

    def apply_edit(self, gain: float = 0.2) -> dict:
        draft, _ = self.run_edit(conversation_id=self.conversation_id,
                                 apply=True, gain=gain)
        return draft

    # -- I-028 -----------------------------------------------------------

    def test_same_conversation_applied_edit_is_the_reference(self) -> None:
        self.create_metal()
        draft = self.apply_edit()
        before = len(self.fake.requests)
        _next, events = self.run_edit(conversation_id=self.conversation_id,
                                     allow_failure=True)
        reference = self.reference_of(events)
        self.assertIsNotNone(reference)
        self.assertEqual(reference["editId"], draft["editId"])
        self.assertEqual(reference["state"], "applied")
        self.assertEqual(reference["targetNodes"], ["metal-high"])
        prompt = self.last_prompt(before)
        self.assertIn(draft["editId"], prompt)
        self.assertIn('"state":"applied"', prompt.replace(" ", ""))

    def test_discarded_candidate_is_never_the_reference(self) -> None:
        self.create_metal()
        discarded, _ = self.run_edit(conversation_id=self.conversation_id,
                                     discard=True)
        before = len(self.fake.requests)
        _next, events = self.run_edit(conversation_id=self.conversation_id)
        self.assertIsNone(self.reference_of(events))
        prompt = self.last_prompt(before)
        self.assertNotIn(discarded["editId"], prompt)
        # The *state* must not leak; the graph id in these tests happens to
        # contain the method name, so look for the JSON status field instead.
        self.assertNotIn('"status":"discarded"', prompt.replace(" ", ""))
        self.assertIn("没有之前的编辑记录", prompt)
        # No applied reference at all: the prompt must say so.
        self.assertIn("没有之前的编辑记录", prompt)

    def test_applied_reference_survives_a_later_discarded_candidate(self) -> None:
        self.create_metal()
        applied = self.apply_edit()
        self.run_edit(conversation_id=self.conversation_id, discard=True)
        before = len(self.fake.requests)
        _next, events = self.run_edit(conversation_id=self.conversation_id)
        reference = self.reference_of(events)
        self.assertEqual(reference["editId"], applied["editId"])
        prompt = self.last_prompt(before)
        self.assertIn(applied["editId"], prompt)

    def test_new_conversation_has_no_reference(self) -> None:
        self.create_metal()
        applied = self.apply_edit()
        other = self.client.post("/api/anae/v1/agent/conversations",
                                 {"title": "新对话"}).json["value"]
        before = len(self.fake.requests)
        _draft, events = self.run_edit(conversation_id=other["id"])
        self.assertIsNone(self.reference_of(events))
        prompt = self.last_prompt(before)
        self.assertNotIn(applied["editId"], prompt)
        # Same request without any conversation id: still no reference.
        before = len(self.fake.requests)
        _draft, events = self.run_edit(conversation_id=None)
        self.assertIsNone(self.reference_of(events))
        self.assertNotIn(applied["editId"], self.last_prompt(before))

    def test_reference_does_not_cross_projects_with_the_same_node_ids(self) -> None:
        self.create_metal()
        applied = self.apply_edit()
        other = self.client.post(PROJECTS, {"graphId": "ref-other", "seed": 53})
        other_session = other.json["value"]["sessionId"]
        other_revision = other.json["value"]["revision"]["graphRevision"]
        saved_session = self.session
        saved_revision = self.revision
        self.session = other_session
        self.revision = other_revision
        self.create_metal_in_session()
        before = len(self.fake.requests)
        _draft, events = self.run_edit(conversation_id=self.conversation_id,
                                       allow_failure=True)
        self.assertIsNone(self.reference_of(events))
        self.assertNotIn(applied["editId"], self.last_prompt(before))
        self.assertIn("edit.started", kinds(events))
        self.session = saved_session
        self.revision = saved_revision

    def create_metal_in_session(self) -> None:
        self.fake.plans = [support.plan_reply(support.metal_plan())]
        self.fake.contents = [json.dumps({"summary": "金属碰撞",
                                          "operations": support.metal_operations()})]
        started = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks",
            {"instruction": "帮我制作一声清脆的金属碰撞音效", "mode": "create",
             "conversationId": self.conversation_id,
             "expectedGraphRevision": self.revision})
        events = self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/"
            f"{started.json['value']['taskId']}/events")
        draft = event_of(events, "draft.created")["payload"]["draft"]
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.revision = applied.json["value"]["revision"]["graphRevision"]

    def test_undo_marks_the_reference_modified_and_redo_restores_it(self) -> None:
        self.create_metal()
        applied = self.apply_edit()
        undone = self.client.post(f"{PROJECTS}/{self.session}/undo", {})
        self.assertEqual(undone.status_code, 200, undone.text)
        self.revision = undone.json["value"]["revision"]["graphRevision"]
        _draft, events = self.run_edit(conversation_id=self.conversation_id)
        reference = self.reference_of(events)
        self.assertEqual(reference["editId"], applied["editId"])
        self.assertEqual(reference["state"], "modified")
        redone = self.client.post(f"{PROJECTS}/{self.session}/redo", {})
        self.assertEqual(redone.status_code, 200, redone.text)
        self.revision = redone.json["value"]["revision"]["graphRevision"]
        _draft, events = self.run_edit(conversation_id=self.conversation_id,
                                       allow_failure=True)
        self.assertEqual(self.reference_of(events)["state"], "applied")

    def test_manual_parameter_change_marks_the_reference_modified(self) -> None:
        self.create_metal()
        self.apply_edit()
        # The user manually edits the *target* parameter of the reference edit.
        changed = self.client.post(
            f"{PROJECTS}/{self.session}/commands",
            {"commandId": "manual-gain",
             "operations": [{"type": "parameter.set", "nodeId": "metal-high",
                             "parameterId": "gain", "value": 0.4}]})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.revision = changed.json["value"]["revision"]["graphRevision"]
        _draft, events = self.run_edit(conversation_id=self.conversation_id,
                                       allow_failure=True)
        self.assertEqual(self.reference_of(events)["state"], "modified")

    def test_deleted_target_removes_the_reference(self) -> None:
        self.create_metal()
        applied = self.apply_edit()
        removed = self.client.post(
            f"{PROJECTS}/{self.session}/commands",
            {"commandId": "delete-target",
             "operations": [
                 {"type": "connection.remove", "connectionId": "wire-burst-high"},
                 {"type": "connection.remove", "connectionId": "wire-high-mix"},
                 {"type": "node.remove", "nodeId": "metal-high"},
             ]})
        self.assertEqual(removed.status_code, 200, removed.text)
        self.revision = removed.json["value"]["revision"]["graphRevision"]
        before = len(self.fake.requests)
        _draft, events = self.run_edit(conversation_id=self.conversation_id,
                                       allow_failure=True)
        self.assertIsNone(self.reference_of(events))
        self.assertNotIn(applied["editId"], self.last_prompt(before))

    def test_reopened_saved_conversation_keeps_the_reference(self) -> None:
        self.create_metal()
        applied = self.apply_edit()
        target = self.service.sessions_dir / "ref-reopen.soundgraph"
        saved = self.client.post(f"{PROJECTS}/{self.session}/save",
                                 {"path": str(target)})
        self.assertEqual(saved.status_code, 200, saved.text)
        snapshot = self.client.get(
            f"{PROJECTS}/{self.session}/project-history").json["value"]
        if snapshot["status"]["state"] != "ok":
            written = self.client.request(
                "PUT", f"{PROJECTS}/{self.session}/project-history",
                {"bundle": snapshot["bundle"]})
            self.assertEqual(written.status_code, 200, written.text)
        bundle = self.client.get(
            f"{PROJECTS}/{self.session}/project-history").json["value"]["bundle"]
        self.assertEqual(len(bundle.get("edits") or []), 1)
        self.client.post(f"{PROJECTS}/{self.session}/close", {})
        reopened = self.client.post(f"{PROJECTS}/open", {"path": str(target)})
        self.session = reopened.json["value"]["sessionId"]
        self.revision = reopened.json["value"]["revision"]["graphRevision"]
        before = len(self.fake.requests)
        _draft, events = self.run_edit(conversation_id=self.conversation_id,
                                       allow_failure=True)
        self.assertEqual(self.reference_of(events)["editId"], applied["editId"])
        self.assertIn(applied["editId"], self.last_prompt(before))

    def test_save_as_keeps_the_live_history(self) -> None:
        self.create_metal()
        self.apply_edit()
        first = self.service.sessions_dir / "ref-saveas-a.soundgraph"
        self.client.post(f"{PROJECTS}/{self.session}/save", {"path": str(first)})
        second_path = self.service.sessions_dir / "ref-saveas-b.soundgraph"
        saved = self.client.post(f"{PROJECTS}/{self.session}/save",
                                 {"path": str(second_path)})
        self.assertEqual(saved.status_code, 200, saved.text)
        edits = self.client.get(
            f"{PROJECTS}/{self.session}/agent/edits").json["value"]["edits"]
        self.assertEqual(len(edits), 1)


if __name__ == "__main__":
    unittest.main()