"""M3-02 repair: unified router, context injection and validation diagnostics."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tests" / "agent-provider"))
from support import FakeModelServer, LiveAgentService  # noqa: E402

AGENT = "/api/anae/v1/agent"
PROJECTS = "/api/anae/v1/projects"
GOOD_METAL = {
    "summary": "金属碰撞：噪声瞬态 + 三个模态共振",
    "operations": [
        {"type": "node.add", "node": {
            "id": "hit-burst", "moduleId": "anae.noise-burst", "moduleVersion": "0.1.0",
            "layerId": "main", "parameters": {"duration": 0.012}}},
        {"type": "node.add", "node": {
            "id": "metal-a", "moduleId": "anae.modal-resonator", "moduleVersion": "0.1.0",
            "layerId": "main", "parameters": {"frequency": 1800, "decay": 0.35,
                                              "gain": 0.8}}},
        {"type": "connection.add", "connection": {
            "id": "hit-a", "from": {"nodeId": "hit-burst", "portId": "audioOut"},
            "to": {"nodeId": "metal-a", "portId": "audioIn"}}},
        {"type": "output.set", "output": {"nodeId": "metal-a", "portId": "audioOut"}},
    ],
}


class RouteAndDiagnosticsApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fake = FakeModelServer().start()
        cls.service = LiveAgentService().start()
        cls.service.configure_profile(cls.fake.base_url, model="fake-chat")
        cls.client = cls.service.client

    @classmethod
    def tearDownClass(cls) -> None:
        cls.service.stop()
        cls.fake.stop()

    def setUp(self) -> None:
        self.fake.scenario = "ok"
        self.fake.content = "plain chat"
        self.fake.stream_pieces = ["AGENT ", "REAL ", "STREAM ", "OK"]
        response = self.client.post(f"{PROJECTS}", {"graphId": "repair", "seed": 42})
        self.session = response.json["value"]["sessionId"]

    def route(self, text: str = "做一声金属碰撞") -> dict:
        response = self.client.post(
            f"{PROJECTS}/{self.session}/agent/route", {"text": text})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json

    def test_router_uses_model_output_not_keywords(self) -> None:
        self.fake.content = json.dumps({
            "action": "draft", "instruction": "做一声金属碰撞", "reason": "要创作声音"})
        body = self.route("帮我处理一下那个")
        self.assertTrue(body["ok"])
        self.assertEqual(body["value"]["action"], "draft")
        self.assertEqual(body["value"]["context"], "")
        request = self.fake.last_request()
        self.assertEqual(request["method"], "POST")
        # M3-05a: every structured call goes through the shared stage resolver.
        # The router keeps a bounded output budget (server safety limit) and the
        # stage default when the profile sets nothing.
        self.assertEqual(request["body"]["max_tokens"], 600)
        self.assertEqual(request["body"]["temperature"], 0.0)
        self.assertLessEqual(request["body"]["max_tokens"], 2048)
        system = request["body"]["messages"][0]
        self.assertEqual(system["role"], "system")
        self.assertIn("不要依赖关键词", system["content"])

    def test_router_project_and_chat_context(self) -> None:
        self.fake.content = json.dumps({"action": "project", "reason": "问工程"})
        project = self.route("这个工程现在有哪些节点？")["value"]
        self.assertEqual(project["action"], "project")
        self.assertIn("modules", json.loads(project["context"]))
        self.fake.content = json.dumps({"action": "chat", "reason": "闲聊"})
        chat = self.route("你好")["value"]
        self.assertEqual(chat["action"], "chat")
        self.assertIn("nodeCount", json.loads(chat["context"]))
        self.assertNotIn("modules", json.loads(chat["context"]))

    def test_invalid_router_output_falls_back_to_chat(self) -> None:
        self.fake.content = "not-json-at-all"
        body = self.route("做点东西")
        self.assertEqual(body["value"]["action"], "chat")
        self.assertIn("fallback", body["value"]["reason"])

    def test_chat_gets_project_context_but_history_keeps_only_user_text(self) -> None:
        self.fake.content = json.dumps({"action": "chat", "reason": "闲聊"})
        route = self.route("这个工程大概是什么")["value"]
        conversation = self.client.post(f"{AGENT}/conversations", {})
        conversation_id = conversation.json["value"]["id"]
        self.fake.scenario = "stream"
        started = self.client.post(
            f"{AGENT}/conversations/{conversation_id}/messages",
            {"text": "这个工程大概是什么", "context": route["context"]})
        self.assertEqual(started.status_code, 200, started.text)
        run_id = started.json["value"]["runId"]
        self.client.stream(f"{AGENT}/runs/{run_id}/events")
        chat = self.fake.last_request()["body"]
        system = next(item for item in chat["messages"] if item["role"] == "system")
        self.assertIn("当前工程只读上下文", system["content"])
        saved = self.client.get(f"{AGENT}/conversations/{conversation_id}").json["value"]
        self.assertEqual(saved["messages"][0]["text"], "这个工程大概是什么")
        self.assertNotIn("当前工程只读上下文", json.dumps(saved, ensure_ascii=False))

    def test_validation_failure_reports_node_value_range_and_suggestion(self) -> None:
        self.fake.content = json.dumps({
            "summary": "坏参数",
            "operations": [
                {"type": "node.add", "node": {
                    "id": "bad-metal", "moduleId": "anae.modal-resonator",
                    "moduleVersion": "0.1.0", "layerId": "main",
                    "parameters": {"frequency": 9000}}},
                {"type": "output.set", "output": {"nodeId": "bad-metal",
                                                  "portId": "audioOut"}},
            ]})
        started = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks",
            {"instruction": "做一声金属碰撞"})
        self.assertEqual(started.status_code, 200, started.text)
        task_id = started.json["value"]["taskId"]
        events = self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/{task_id}/events")
        failed = next(event for event in events if event["type"] == "draft.failed")
        diagnostics = failed["payload"]["diagnostics"]
        self.assertTrue(diagnostics)
        item = diagnostics[0]
        self.assertEqual(item["code"], "OUT_OF_RANGE")
        self.assertEqual(item["nodeId"], "bad-metal")
        self.assertEqual(item["parameterId"], "frequency")
        self.assertEqual(item["value"], 9000)
        self.assertEqual(item["allowedRange"], {"minimum": 40, "maximum": 2000})
        self.assertEqual(item["unit"], "Hz")
        self.assertIn("40", item["suggestion"])
        graph = self.client.get(f"{PROJECTS}/{self.session}/graph").json["value"]
        self.assertEqual(graph["graph"]["nodes"], [])

    def test_repair_round_feeds_diagnostics_back_to_the_model(self) -> None:
        self.fake.content = json.dumps(GOOD_METAL)
        started = self.client.post(
            f"{PROJECTS}/{self.session}/agent/draft/tasks",
            {"instruction": "做一声金属碰撞",
             "repairDiagnostics": [{"code": "OUT_OF_RANGE", "nodeId": "metal-a",
                                    "parameterId": "frequency", "value": 9000,
                                    "allowedRange": {"minimum": 40, "maximum": 2000},
                                    "suggestion": "改为 1800"}],
             "repairOperations": [{"type": "node.add", "node": {"id": "metal-a"}}]})
        task_id = started.json["value"]["taskId"]
        events = self.client.stream(
            f"{PROJECTS}/{self.session}/agent/draft/tasks/{task_id}/events")
        self.assertTrue(any(event["type"] == "draft.created" for event in events))
        prompt = self.fake.last_request()["body"]["messages"][-1]["content"]
        self.assertIn("上一版草稿没有通过宿主校验", prompt)
        self.assertIn("OUT_OF_RANGE", prompt)
        self.assertIn("改为 1800", prompt)

    def test_cancelled_task_never_touches_the_project(self) -> None:
        self.fake.content = json.dumps(GOOD_METAL)
        self.fake.delay_seconds = 1.0
        try:
            started = self.client.post(
                f"{PROJECTS}/{self.session}/agent/draft/tasks",
                {"instruction": "做一声金属碰撞"})
            task_id = started.json["value"]["taskId"]
            self.client.post(
                f"{PROJECTS}/{self.session}/agent/draft/tasks/{task_id}/cancel")
            events = self.client.stream(
                f"{PROJECTS}/{self.session}/agent/draft/tasks/{task_id}/events")
            self.assertTrue(any(event["type"] == "draft.cancelled" for event in events))
            graph = self.client.get(f"{PROJECTS}/{self.session}/graph").json["value"]
            self.assertEqual(graph["graph"]["nodes"], [])
        finally:
            self.fake.delay_seconds = 0

    def test_two_non_metal_prompts_build_valid_drafts(self) -> None:
        wood = {
            "summary": "木头敲击：短噪声经带通",
            "operations": [
                {"type": "node.add", "node": {"id": "wood-burst",
                 "moduleId": "anae.noise-burst", "moduleVersion": "0.1.0",
                 "layerId": "main", "parameters": {"duration": 0.02}}},
                {"type": "node.add", "node": {"id": "wood-body",
                 "moduleId": "anae.bandpass", "moduleVersion": "0.1.0",
                 "layerId": "main", "parameters": {"frequency": 1200, "q": 2}}},
                {"type": "node.add", "node": {"id": "wood-gain",
                 "moduleId": "anae.gain", "moduleVersion": "0.1.0",
                 "layerId": "main", "parameters": {"gain": 0.6}}},
                {"type": "connection.add", "connection": {"id": "wb1",
                 "from": {"nodeId": "wood-burst", "portId": "audioOut"},
                 "to": {"nodeId": "wood-body", "portId": "audioIn"}}},
                {"type": "connection.add", "connection": {"id": "wb2",
                 "from": {"nodeId": "wood-body", "portId": "audioOut"},
                 "to": {"nodeId": "wood-gain", "portId": "audioIn"}}},
                {"type": "output.set", "output": {"nodeId": "wood-gain",
                                                  "portId": "audioOut"}},
            ]}
        water = {
            "summary": "水滴：正弦经短延迟与混响",
            "operations": [
                {"type": "node.add", "node": {"id": "drop-sine",
                 "moduleId": "anae.sine", "moduleVersion": "0.1.0",
                 "layerId": "main", "parameters": {"frequency": 600}}},
                {"type": "node.add", "node": {"id": "drop-delay",
                 "moduleId": "anae.delay", "moduleVersion": "0.1.0",
                 "layerId": "main", "parameters": {"timeMs": 60, "feedback": 0.5,
                                                   "wet": 0.4}}},
                {"type": "node.add", "node": {"id": "drop-reverb",
                 "moduleId": "anae.reverb", "moduleVersion": "0.1.0",
                 "layerId": "main", "parameters": {"tailSeconds": 1.0, "wet": 0.5}}},
                {"type": "connection.add", "connection": {"id": "wd1",
                 "from": {"nodeId": "drop-sine", "portId": "audioOut"},
                 "to": {"nodeId": "drop-delay", "portId": "audioIn"}}},
                {"type": "connection.add", "connection": {"id": "wd2",
                 "from": {"nodeId": "drop-delay", "portId": "audioOut"},
                 "to": {"nodeId": "drop-reverb", "portId": "audioIn"}}},
                {"type": "output.set", "output": {"nodeId": "drop-reverb",
                                                  "portId": "audioOut"}},
            ]}
        for instruction, payload, needle in (
                ("做一下木头敲击", wood, "frequency=1200"),
                ("再来一个水滴声", water, "frequency=600")):
            self.fake.content = json.dumps(payload)
            started = self.client.post(
                f"{PROJECTS}/{self.session}/agent/draft/tasks",
                {"instruction": instruction})
            task_id = started.json["value"]["taskId"]
            events = self.client.stream(
                f"{PROJECTS}/{self.session}/agent/draft/tasks/{task_id}/events")
            created = next(event for event in events if event["type"] == "draft.created")
            self.assertIn(needle, created["payload"]["draft"]["code"])
            self.assertEqual(len(created["payload"]["draft"]["operations"]),
                             len(payload["operations"]))
        graph = self.client.get(f"{PROJECTS}/{self.session}/graph").json["value"]
        self.assertEqual(graph["graph"]["nodes"], [])


if __name__ == "__main__":
    unittest.main()
