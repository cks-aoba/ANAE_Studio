"""M3-05b: bounded plan repair against the real HTTP draft-task pipeline.

The fake Provider is deterministic; the host validation, repair prompt,
events, budgets and SSE stream are the production ones.
"""

from __future__ import annotations

import json
import unittest

import edit_support as support
from support import FakeModelServer, LiveAgentService

PROJECTS = "/api/anae/v1/projects"


def event_of(events: list, kind: str) -> dict:
    return next(event for event in events if event["type"] == kind)


def kinds(events: list) -> list:
    return [event["type"] for event in events]


INVALID_PLAN = json.dumps({
    "summary": "缺字段的计划",
    "plan": {"schemaVersion": "1.0",
             "intent": {"summary": "缺字段", "designType": "oneshot"}},
}, ensure_ascii=False)


class ModelPlanDefaultsTest(unittest.TestCase):
    def test_seed_and_aliases_do_not_overwrite_or_invent_controls(self):
        from anae_agent.planning import prepare_model_plan
        body = {"targets": {"randomness": {"kind": "seeded"}},
                "procedural": {"transitions": [{"fromStateId": "idle", "toStateId": "spin"}],
                               "previewConditions": [{"label": "spin"}]}}
        plan = prepare_model_plan(body, {"seed": 18})
        self.assertEqual(plan["targets"]["randomness"]["seed"], 18)
        self.assertNotIn("seed", body["targets"]["randomness"])
        self.assertEqual(plan["procedural"]["transitions"], [{"from": "idle", "to": "spin"}])
        self.assertNotIn("value", plan["procedural"]["previewConditions"][0])
        self.assertEqual(prepare_model_plan(plan, {"seed": 99}), plan)


class PlanRepairTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fake = FakeModelServer().start()
        cls.service = LiveAgentService().start()
        cls.service.configure_profile(cls.fake.base_url, model="fake-chat")
        cls.client = cls.service.client
        cls.fake.plans = [support.plan_reply(support.metal_plan())]
        cls.fake.contents = [json.dumps({"summary": "预热",
                                         "operations": support.metal_operations()})]
        warm = cls.client.post(PROJECTS, {"graphId": "warm-plan-repair", "seed": 3})
        session = warm.json["value"]["sessionId"]
        started = cls.client.post(f"{PROJECTS}/{session}/agent/draft/tasks",
                                  {"instruction": "预热计划修复管线"})
        cls.client.stream(
            f"{PROJECTS}/{session}/agent/draft/tasks/"
            f"{started.json['value']['taskId']}/events")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.service.stop()
        cls.fake.stop()

    def setUp(self) -> None:
        self.fake.delay_seconds = 0.0
        self.fake.plans = []
        self.fake.contents = []
        self.fake.plan_content = None
        response = self.client.post(PROJECTS, {
            "graphId": f"plan-repair-{self._testMethodName}", "seed": 4})
        self.assertEqual(response.status_code, 200, response.text)
        self.session = response.json["value"]["sessionId"]
        self.revision = response.json["value"]["revision"]["graphRevision"]
        self.request_start = len(self.fake.requests)

    def run_task(self, instruction: str) -> list[dict]:
        started = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks",
            {"instruction": instruction, "expectedGraphRevision": self.revision,
             "mode": "create"})
        self.assertEqual(started.status_code, 200, started.text)
        return self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/"
            f"{started.json['value']['taskId']}/events")

    def plan_prompts(self) -> list[str]:
        prompts = []
        for request in self.fake.requests[self.request_start:]:
            body = request.get("body")
            if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
                continue
            text = "\n".join(str(message.get("content") or "")
                             for message in body["messages"])
            if "ANAE-TASK:sound-plan" in text:
                prompts.append(text)
        return prompts

    def test_invalid_plan_is_repaired_once_then_generates(self) -> None:
        self.fake.plans = [INVALID_PLAN, support.plan_reply(support.metal_plan())]
        self.fake.contents = [json.dumps({
            "summary": "修正后落实", "operations": support.metal_operations()})]
        events = self.run_task("帮我制作一声清脆的金属碰撞音效")
        names = kinds(events)
        self.assertIn("plan.repair.started", names)
        self.assertIn("plan.repaired", names)
        self.assertIn("plan.validated", names)
        self.assertIn("draft.created", names)
        repair = event_of(events, "plan.repair.started")["payload"]
        self.assertEqual(repair["attempt"], 2)
        self.assertIn("layers", str(repair.get("diagnostics")))
        # Three model calls: plan, repair, generation. No infinite retry.
        self.assertEqual(len([request for request in self.fake.requests[self.request_start:]
                              if isinstance(request.get("body"), dict)
                              and isinstance(request["body"].get("messages"), list)]), 3)
        prompts = self.plan_prompts()
        self.assertEqual(len(prompts), 2)
        self.assertNotIn("你上一次的输出无法被宿主接受", prompts[0])
        self.assertIn("你上一次的输出无法被宿主接受", prompts[1])
        self.assertIn("SoundPlan 最小字段表", prompts[1])
        self.assertIn("$.layers", prompts[1])
        draft = event_of(events, "draft.created")["payload"]["draft"]
        self.assertGreater(draft["operationCount"], 0)

    def test_empty_plan_content_gets_one_bounded_repair(self) -> None:
        self.fake.plans = ["", support.plan_reply(support.metal_plan())]
        self.fake.contents = [json.dumps({
            "summary": "空正文后修复", "operations": support.metal_operations()})]
        events = self.run_task("帮我制作一声清脆的金属碰撞音效")
        names = kinds(events)
        self.assertIn("plan.repair.started", names)
        self.assertIn("plan.repaired", names)
        self.assertIn("draft.created", names)
        repair = event_of(events, "plan.repair.started")["payload"]
        self.assertIn("正文", str(repair.get("reason")) + str(repair.get("detail")))
        self.assertEqual(len(self.plan_prompts()), 2)

    def test_repair_budget_exhausts_without_a_draft(self) -> None:
        self.fake.plans = [INVALID_PLAN, INVALID_PLAN]
        self.fake.contents = []
        events = self.run_task("帮我制作一声清脆的金属碰撞音效")
        names = kinds(events)
        self.assertIn("plan.repair.started", names)
        self.assertIn("plan.failed", names)
        self.assertNotIn("plan.created", names)
        self.assertNotIn("draft.created", names)
        failed = event_of(events, "draft.failed")["payload"]
        self.assertIn(failed["error"]["code"], ("PLAN_INVALID", "PLAN_REPAIR_BUDGET_EXHAUSTED"))
        self.assertEqual(len(self.plan_prompts()), 2)
        self.assertEqual(
            self.client.get(f"{PROJECTS}/{self.session}").json["value"]["revision"]
            ["graphRevision"], self.revision)


if __name__ == "__main__":
    unittest.main()
