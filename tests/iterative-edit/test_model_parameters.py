"""M3-05a: model parameter precedence (user profile settings vs task defaults vs
server safety bounds).

Verifies both the pure resolver and the *actual provider request bodies* the
fake model server receives, so the Studio's model settings can never silently
stop applying to structured tasks (routing, planning, editing, generation).
"""

from __future__ import annotations

import json
import sys
import unittest

import edit_support as support
from anae_agent import model_params
from support import FakeModelServer, LiveAgentService

PROJECTS = "/api/anae/v1/projects"
STATUS = "/api/anae/v1/agent/settings"


def event_of(events: list, kind: str) -> dict:
    return next(event for event in events if event["type"] == kind)


class ResolverUnitTest(unittest.TestCase):
    def test_stage_defaults_when_profile_sets_nothing(self) -> None:
        class Options:
            temperature = None
            top_p = None
            max_output_tokens = None

        plan = model_params.resolve_model_parameters(Options(), "plan")
        self.assertEqual(plan["maxTokens"], 4096)
        self.assertEqual(plan["temperature"], 0.2)
        self.assertEqual(plan["maxTokensSource"], "default")
        self.assertEqual(plan["temperatureSource"], "default")
        self.assertEqual(plan["clamped"], [])

        router = model_params.resolve_model_parameters(Options(), "router")
        self.assertEqual((router["maxTokens"], router["temperature"]), (600, 0.0))
        edit_plan = model_params.resolve_model_parameters(Options(), "edit-plan")
        self.assertEqual((edit_plan["maxTokens"], edit_plan["temperature"]), (3000, 0.1))
        generate = model_params.resolve_model_parameters(Options(), "generate")
        self.assertEqual((generate["maxTokens"], generate["temperature"]), (6000, 0.2))
        # M3-05b: structured JSON tasks default to thinking off + JSON mode,
        # with a stage timeout; the user's explicit thinking setting wins.
        for resolved in (plan, router, edit_plan, generate):
            self.assertFalse(resolved["thinking"])
            self.assertEqual(resolved["thinkingSource"], "default")
            self.assertTrue(resolved["jsonMode"])
            self.assertGreaterEqual(resolved["timeoutMs"], 30_000)
            self.assertEqual(resolved["timeoutSource"], "default")

    def test_profile_settings_win_over_defaults(self) -> None:
        class Options:
            temperature = 0.9
            top_p = 0.4
            max_output_tokens = 1234

        plan = model_params.resolve_model_parameters(Options(), "plan")
        self.assertEqual(plan["maxTokens"], 1234)
        self.assertEqual(plan["temperature"], 0.9)
        self.assertEqual(plan["topP"], 0.4)
        self.assertEqual(plan["maxTokensSource"], "profile")
        self.assertEqual(plan["temperatureSource"], "profile")
        self.assertEqual(plan["clamped"], [])

    def test_server_safety_bounds_clamp_and_report(self) -> None:
        class Huge:
            temperature = 1.9
            top_p = None
            max_output_tokens = 32768

        plan = model_params.resolve_model_parameters(Huge(), "plan")
        self.assertEqual(plan["maxTokens"], 16384)
        self.assertIn("maxTokens", plan["clamped"])
        router = model_params.resolve_model_parameters(Huge(), "router")
        self.assertEqual(router["maxTokens"], 2048)
        self.assertIn("maxTokens", router["clamped"])

        class Tiny:
            temperature = -0.5
            top_p = None
            max_output_tokens = 1

        edit_plan = model_params.resolve_model_parameters(Tiny(), "edit-plan")
        self.assertEqual(edit_plan["maxTokens"], 256)
        self.assertEqual(edit_plan["temperature"], 0.0)
        self.assertIn("maxTokens", edit_plan["clamped"])
        self.assertIn("temperature", edit_plan["clamped"])

    def test_explicit_thinking_gets_a_larger_plan_budget_and_timeout(self) -> None:
        class Thinking:
            temperature = None
            top_p = None
            max_output_tokens = None
            thinking = True
            timeout_ms = None

        plan = model_params.resolve_model_parameters(Thinking(), "plan")
        self.assertTrue(plan["thinking"])
        self.assertEqual(plan["thinkingSource"], "profile")
        self.assertEqual(plan["maxTokens"], 8192)
        self.assertEqual(plan["timeoutMs"], 300_000)
        self.assertEqual(plan["maxTokensSource"], "default-thinking")

        class ProfileBudget:
            temperature = None
            top_p = None
            max_output_tokens = 2048
            thinking = True
            timeout_ms = 45_000

        capped = model_params.resolve_model_parameters(ProfileBudget(), "plan")
        self.assertEqual(capped["maxTokens"], 2048)
        self.assertEqual(capped["timeoutMs"], 45_000)
        self.assertEqual(capped["maxTokensSource"], "profile")
        self.assertEqual(capped["timeoutSource"], "profile")

    def test_explicit_thinking_false_is_honoured(self) -> None:
        class NoThinking:
            temperature = None
            top_p = None
            max_output_tokens = None
            thinking = False
            timeout_ms = None

        plan = model_params.resolve_model_parameters(NoThinking(), "plan")
        self.assertFalse(plan["thinking"])
        self.assertEqual(plan["thinkingSource"], "profile")
        self.assertEqual(plan["maxTokens"], 4096)

    def test_unknown_stage_falls_back_to_generate(self) -> None:
        resolved = model_params.resolve_model_parameters({}, "no-such-stage")
        self.assertEqual(resolved["stage"], "generate")


class LiveParameterPrecedenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fake = FakeModelServer().start()
        cls.service = LiveAgentService().start()
        cls.client = cls.service.client
        cls.service.configure_profile(
            cls.fake.base_url, model="fake-chat", preset="qwen-beijing",
            options={"temperature": 0.85, "maxOutputTokens": 1111, "topP": 0.35})

    @classmethod
    def tearDownClass(cls) -> None:
        cls.service.stop()
        cls.fake.stop()

    def setUp(self) -> None:
        self.fake.contents = []
        self.fake.plans = []
        self.fake.edit_plans = []
        self.fake.edit_contents = []
        created = self.client.post(PROJECTS,
                                   {"graphId": f"params-{self._testMethodName}",
                                    "seed": 61})
        self.assertIn(created.status_code, (200, 201), created.text)
        self.session = created.json["value"]["sessionId"]
        self.revision = created.json["value"]["revision"]["graphRevision"]
        self.profile_options = {"temperature": 0.85, "maxOutputTokens": 1111,
                                "topP": 0.35}

    # -- helpers --------------------------------------------------------

    def requests_since(self, index: int) -> list:
        return self.fake.requests[index:]

    @staticmethod
    def task_of(request: dict) -> str:
        text = "\n".join(str(message.get("content") or "")
                         for message in (request.get("body") or {}).get("messages") or [])
        for marker, name in (("ANAE-TASK:sound-edit-plan", "edit-plan"),
                             ("ANAE-TASK:sound-edit-program", "edit-program"),
                             ("ANAE-TASK:sound-plan", "plan"),
                             ("ANAE-TASK:sound-program", "program")):
            if marker in text:
                return name
        return "router" if "调度器" in text else ""

    def test_profile_settings_apply_to_every_structured_stage(self) -> None:
        self.fake.plans = [support.plan_reply(support.metal_plan())]
        self.fake.contents = [json.dumps({"summary": "金属碰撞",
                                          "operations": support.metal_operations()})]
        before = len(self.fake.requests)
        created = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks",
            {"instruction": "帮我制作一声清脆的金属碰撞音效", "mode": "create",
             "expectedGraphRevision": self.revision})
        events = self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/"
            f"{created.json['value']['taskId']}/events")
        draft = event_of(events, "draft.created")["payload"]["draft"]
        applied = self.client.post(
            f"{PROJECTS}/{self.session}/agent/drafts/{draft['draftId']}/apply", {})
        self.revision = applied.json["value"]["revision"]["graphRevision"]

        seen: dict = {}
        for request in self.requests_since(before):
            task = self.task_of(request)
            if task:
                seen[task] = request
        self.assertIn("plan", seen)
        self.assertIn("program", seen)
        for name in ("plan", "program"):
            body = seen[name]["body"]
            self.assertEqual(body["temperature"], self.profile_options["temperature"],
                             name)
            self.assertEqual(body["max_tokens"], self.profile_options["maxOutputTokens"],
                             name)
            self.assertEqual(body["top_p"], self.profile_options["topP"], name)
            # qwen-beijing supports JSON mode + the thinking switch; the user
            # did not enable thinking, so structured JSON tasks send it off.
            self.assertEqual(body["response_format"], {"type": "json_object"}, name)
            self.assertIs(body["enable_thinking"], False, name)
        # The plan reports the resolved parameters it was produced with.
        plan_event = event_of(events, "plan.created")["payload"]["plan"]
        self.assertEqual(plan_event["model"]["params"]["maxTokens"],
                         self.profile_options["maxOutputTokens"])
        self.assertEqual(plan_event["model"]["params"]["maxTokensSource"], "profile")
        self.assertEqual(plan_event["model"]["params"]["temperature"], 0.85)
        self.assertFalse(plan_event["model"]["params"]["thinking"])
        self.assertEqual(plan_event["model"]["params"]["timeoutMs"], 180_000)
        self.assertTrue(plan_event["model"]["params"]["jsonMode"])
        self.assertEqual(draft["execution"]["planning"]["params"]["maxTokens"],
                         self.profile_options["maxOutputTokens"])
        self.assertEqual(draft["execution"]["generation"]["params"]["temperature"], 0.85)

        # Edit planning and edit generation use the same precedence chain.
        self.fake.edit_plans = [support.edit_plan_reply(json.loads(
            support_edit_plan()))]
        self.fake.edit_contents = [support.edit_ops_reply([
            {"type": "parameter.set", "nodeId": "metal-high",
             "parameterId": "decay", "value": 0.7}])]
        before = len(self.fake.requests)
        started = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks",
            {"instruction": "把高频共鸣再延长一点", "mode": "edit",
             "expectedGraphRevision": self.revision})
        edit_events = self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/"
            f"{started.json['value']['taskId']}/events")
        edit_seen: dict = {}
        for request in self.requests_since(before):
            task = self.task_of(request)
            if task:
                edit_seen[task] = request
        self.assertIn("edit-plan", edit_seen)
        self.assertIn("edit-program", edit_seen)
        for name in ("edit-plan", "edit-program"):
            body = edit_seen[name]["body"]
            self.assertEqual(body["temperature"], 0.85, name)
            self.assertEqual(body["max_tokens"], 1111, name)
            self.assertEqual(body["response_format"], {"type": "json_object"}, name)
            self.assertIs(body["enable_thinking"], False, name)
        edit_plan_event = event_of(edit_events, "edit.plan.created")["payload"]
        self.assertEqual(edit_plan_event["editPlan"]["model"]["params"]["temperature"],
                         0.85)
        self.assertEqual(
            edit_plan_event["editPlan"]["model"]["params"]["maxTokensSource"], "profile")
        edit_draft = event_of(edit_events, "draft.created")["payload"]["draft"]
        self.assertEqual(edit_draft["execution"]["planning"]["params"]["maxTokens"], 1111)

    def test_router_uses_profile_settings_too(self) -> None:
        self.fake.contents = [json.dumps({"action": "chat", "reason": "闲聊"})]
        before = len(self.fake.requests)
        response = self.client.post(
            f"{PROJECTS}/{self.session}/agent/route", {"text": "你好"})
        self.assertEqual(response.status_code, 200, response.text)
        router = self.requests_since(before)[-1]["body"]
        self.assertEqual(router["temperature"], 0.85)
        self.assertEqual(router["max_tokens"], 1111)
        self.assertEqual(router["top_p"], 0.35)
        self.assertEqual(router["response_format"], {"type": "json_object"})
        self.assertIs(router["enable_thinking"], False)

    def test_chat_stream_keeps_profile_settings(self) -> None:
        conversation = self.client.post("/api/anae/v1/agent/conversations",
                                        {}).json["value"]
        before = len(self.fake.requests)
        started = self.client.post(
            f"/api/anae/v1/agent/conversations/{conversation['id']}/messages",
            {"text": "你好"})
        self.assertEqual(started.status_code, 200, started.text)
        stream = self.client.stream(
            f"/api/anae/v1/agent/runs/{started.json['value']['runId']}/events")
        self.assertIsInstance(stream, list)
        bodies = [request["body"] for request in self.requests_since(before)
                  if (request.get("body") or {}).get("stream") is True]
        self.assertTrue(bodies, "the chat run did not reach the provider")
        body = bodies[-1]
        self.assertEqual(body["temperature"], 0.85)
        self.assertEqual(body["max_tokens"], 1111)
        self.assertEqual(body["top_p"], 0.35)


def support_edit_plan() -> str:
    return json.dumps({
        "schemaVersion": "1.0",
        "intent": {"summary": "延长高频共鸣", "editType": "parameter"},
        "targets": {"parameters": [{
            "nodeId": "metal-high", "parameterId": "decay",
            "change": "higher", "expectedValue": 0.7}]},
        "preserve": {"nodes": [{"nodeId": "metal-low", "reason": "保留低频层"}],
                     "layers": [], "parameters": [], "connections": []},
        "sharedImpact": [], "expectedChanges": [],
    }, ensure_ascii=False)


class LiveClampReportingTest(unittest.TestCase):
    """A profile that exceeds a stage's safety bound is clamped *and reported*."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.fake = FakeModelServer().start()
        cls.service = LiveAgentService().start()
        cls.client = cls.service.client
        cls.service.configure_profile(
            cls.fake.base_url, model="fake-chat",
            options={"maxOutputTokens": 32768, "temperature": 1.5})

    @classmethod
    def tearDownClass(cls) -> None:
        cls.service.stop()
        cls.fake.stop()

    def test_plan_stage_reports_the_clamp(self) -> None:
        created = self.client.post(PROJECTS, {"graphId": "clamp", "seed": 62})
        session = created.json["value"]["sessionId"]
        revision = created.json["value"]["revision"]["graphRevision"]
        self.fake.plans = [support.plan_reply(support.metal_plan())]
        self.fake.contents = [json.dumps({"summary": "金属碰撞",
                                          "operations": support.metal_operations()})]
        before = len(self.fake.requests)
        started = self.client.post(
            f"{PROJECTS}/{session}/agent/draft/tasks",
            {"instruction": "帮我制作一声清脆的金属碰撞音效", "mode": "create",
             "expectedGraphRevision": revision})
        events = self.client.stream(
            f"{PROJECTS}/{session}/agent/draft/tasks/"
            f"{started.json['value']['taskId']}/events")
        plan = event_of(events, "plan.created")["payload"]["plan"]
        self.assertEqual(plan["model"]["params"]["maxTokens"], 16384)
        self.assertIn("maxTokens", plan["model"]["params"]["clamped"])
        self.assertEqual(plan["model"]["params"]["temperature"], 1.5)
        bodies = [request["body"] for request in self.fake.requests[before:]
                  if request["body"].get("stream") is False]
        plan_body = next(body for body in bodies
                         if "ANAE-TASK:sound-plan" in json.dumps(body, ensure_ascii=False))
        self.assertEqual(plan_body["max_tokens"], 16384)
        self.assertEqual(plan_body["temperature"], 1.5)


if __name__ == "__main__":
    unittest.main()
