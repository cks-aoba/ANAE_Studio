"""Live-service tests P15, P16, P17, P22 and the agent HTTP contract.

Boots the real FastAPI service (one uvicorn subprocess), talks to it with the
standard library and drives a local fake OpenAI-compatible model service. No
real key or external network is involved.
"""

from __future__ import annotations

import json
import time
import unittest
import urllib.request

import support
from support import (
    AGENT_BASE,
    LiveAgentService,
    TERMINAL_EVENTS,
    TEST_KEY,
    FakeModelServer,
    assert_agent_error,
)

RUN_TYPES = ("agent.started", "model.requested", "model.delta", "model.usage",
             "model.completed", "agent.completed", "agent.cancelled", "agent.failed")


class AgentHttpTest(unittest.TestCase):
    server: LiveAgentService

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.server = LiveAgentService().start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.stop()
        super().tearDownClass()

    # -- helpers --------------------------------------------------------

    def start_fake(self, scenario: str = "stream") -> FakeModelServer:
        fake = FakeModelServer().start()
        fake.scenario = scenario
        self.addCleanup(fake.stop)
        return fake

    def configure(self, fake: FakeModelServer, **kwargs) -> str:
        return self.server.configure_profile(fake.base_url, **kwargs)

    def complete_run(self, conversation: str, text: str = "hello") -> tuple:
        started = self.server.send(conversation, text)
        events = self.server.events(started["runId"])
        return started, events

    # -- P22 ------------------------------------------------------------

    def test_p22_events_follow_the_frozen_order(self) -> None:
        fake = self.start_fake("stream")
        self.configure(fake, kind="local")
        conversation = self.server.conversation()
        started, events = self.complete_run(conversation, "讲一个短句")
        types = [event["type"] for event in events]
        self.assertEqual(types[0], "agent.started")
        self.assertEqual(types[1], "model.requested")
        self.assertIn("model.delta", types)
        self.assertEqual(types[-2:], ["model.completed", "agent.completed"])
        self.assertNotIn("model.delta", types[:2])
        for event in events:
            self.assertIn(event["type"], RUN_TYPES)
            self.assertEqual(event["runId"], started["runId"])
            self.assertEqual(event["conversationId"], conversation)
            self.assertEqual(event["eventId"], f"{started['runId']}:{event['sequence']}")
            self.assertIsInstance(event["timestamp"], str)
            self.assertTrue(event["payload"] is not None)
        sequences = [event["sequence"] for event in events]
        self.assertEqual(sequences, list(range(1, len(events) + 1)))
        deltas = "".join(event["payload"]["text"] for event in events
                         if event["type"] == "model.delta")
        snapshot = self.server.snapshot(started["runId"])
        self.assertEqual(snapshot["status"], "completed")
        self.assertTrue(snapshot["terminal"])
        self.assertEqual([event["type"] for event in snapshot["events"]], types)
        messages = self.server.client.get(
            AGENT_BASE + f"/conversations/{conversation}").json["value"]["messages"]
        self.assertEqual(messages[-1]["role"], "assistant")
        self.assertEqual(messages[-1]["text"], deltas)
        self.assertEqual(messages[-1]["status"], "completed")
        self.assertTrue(messages[-1]["usage"]["reported"])
        self.assertFalse(messages[-1]["usage"]["synthetic"])

    def test_p22_second_message_uses_history(self) -> None:
        fake = self.start_fake("stream_echo")
        self.configure(fake, kind="local")
        conversation = self.server.conversation()
        self.complete_run(conversation, "first")
        second, _events = self.complete_run(conversation, "second")
        messages = self.server.client.get(
            AGENT_BASE + f"/conversations/{conversation}").json["value"]["messages"]
        self.assertEqual([message["role"] for message in messages],
                         ["user", "assistant", "user", "assistant"])
        # The fake echoes the exact request messages; the second request must
        # contain the earlier user/assistant turn.
        sent = messages[-1]["text"]
        self.assertIn("first", sent)
        self.assertIn("second", sent)
        self.assertIn('"role": "system"', sent)

    def test_p22_attachments_reach_the_model_as_names_only(self) -> None:
        fake = self.start_fake("stream_echo")
        self.configure(fake, kind="local")
        conversation = self.server.conversation()
        started = self.server.send(conversation, "参考这个文件", attachments=[
            {"id": "att-1", "kind": "image", "name": "texture.png", "sizeBytes": 123},
            {"id": "att-2", "kind": "audio", "name": "impact.wav", "sizeBytes": 456},
        ])
        events = self.server.events(started["runId"])
        text = "".join(event["payload"]["text"] for event in events
                       if event["type"] == "model.delta")
        self.assertIn("texture.png", text)
        self.assertIn("impact.wav", text)
        self.assertNotIn("sizeBytes", text)
        self.assertNotIn("data:", text)

    # -- P15 cancellation ----------------------------------------------

    def read_until(self, run_id: str, predicate, timeout: float = 10.0):
        """Read SSE events until *predicate(events)* is true; return all read."""

        collected = []
        url = f"{self.server.base_url}{AGENT_BASE}/runs/{run_id}/events"
        deadline = time.monotonic() + timeout
        request = urllib.request.Request(url, headers={"Accept": "text/event-stream"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            for raw in response:
                line = raw.decode("utf-8", errors="replace").strip()
                if line.startswith("data:"):
                    collected.append(json.loads(line[5:]))
                    if predicate(collected):
                        return collected
                if time.monotonic() > deadline:
                    break
        return collected

    def drain(self, run_id: str, after: int = 0, timeout: float = 15.0):
        events = []
        deadline = time.monotonic() + timeout
        url = f"{self.server.base_url}{AGENT_BASE}/runs/{run_id}/events?after={after}"
        request = urllib.request.Request(url, headers={"Accept": "text/event-stream"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            for raw in response:
                line = raw.decode("utf-8", errors="replace").strip()
                if line.startswith("data:"):
                    events.append(json.loads(line[5:]))
                if time.monotonic() > deadline:
                    break
        return events

    def test_p15_cancel_stops_the_run_and_keeps_partial_text(self) -> None:
        fake = self.start_fake("stream_slow")
        self.configure(fake, kind="local")
        conversation = self.server.conversation()
        started = self.server.send(conversation, "请生成一段很长的回复")
        run_id = started["runId"]
        partial = self.read_until(
            run_id, lambda events: any(event["type"] == "model.delta" for event in events))
        self.assertTrue(any(event["type"] == "model.delta" for event in partial))
        response = self.server.client.post(AGENT_BASE + f"/runs/{run_id}/cancel", {})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json["value"]["cancelled"])
        rest = self.drain(run_id, after=len(partial))
        terminal = [event for event in partial + rest
                    if event["type"] in TERMINAL_EVENTS]
        self.assertEqual([event["type"] for event in terminal], ["agent.cancelled"])
        snapshot = self.server.snapshot(run_id)
        self.assertEqual(snapshot["status"], "cancelled")
        self.assertTrue(snapshot["terminal"])
        messages = self.server.client.get(
            AGENT_BASE + f"/conversations/{conversation}").json["value"]["messages"]
        assistant = messages[-1]
        self.assertEqual(assistant["role"], "assistant")
        self.assertEqual(assistant["status"], "cancelled")
        self.assertGreater(len(assistant["text"]), 0,
                           "the partial answer is preserved, not discarded")
        # A second cancel is idempotent and adds no event.
        again = self.server.client.post(AGENT_BASE + f"/runs/{run_id}/cancel", {})
        self.assertEqual(again.status_code, 200)
        self.assertFalse(again.json["value"]["requested"])
        after = self.server.snapshot(run_id)
        self.assertEqual(len(after["events"]), len(snapshot["events"]))
        # The run is not left busy: a new message is accepted at once.
        fake.scenario = "stream"
        second = self.server.send(conversation, "现在可以继续了")
        self.server.events(second["runId"])

    # -- P16 duplicate send --------------------------------------------

    def test_p16_duplicate_send_is_rejected_while_generating(self) -> None:
        fake = self.start_fake("stream_slow")
        self.configure(fake, kind="local")
        conversation = self.server.conversation()
        first = self.server.send(conversation, "第一条")
        response = self.server.client.post(
            AGENT_BASE + f"/conversations/{conversation}/messages", {"text": "第二条"})
        assert_agent_error(self, response, "RUN_ACTIVE")
        self.server.client.post(AGENT_BASE + f"/runs/{first['runId']}/cancel", {})
        self.drain(first["runId"])
        messages = self.server.client.get(
            AGENT_BASE + f"/conversations/{conversation}").json["value"]["messages"]
        self.assertEqual([message["role"] for message in messages], ["user", "assistant"])
        self.assertEqual(messages[0]["text"], "第一条",
                         "the rejected duplicate must not create a user message")

    # -- P17 stale response isolation ----------------------------------

    def test_p17_old_run_cannot_pollute_the_new_conversation(self) -> None:
        fake = self.start_fake("stream_slow")
        self.configure(fake, kind="local")
        conversation = self.server.conversation()
        first = self.server.send(conversation, "旧问题")
        self.read_until(first["runId"],
                        lambda events: any(event["type"] == "model.delta" for event in events))
        self.server.client.post(AGENT_BASE + f"/runs/{first['runId']}/cancel", {})
        self.drain(first["runId"])
        fake.scenario = "stream"
        second = self.server.send(conversation, "新问题")
        second_events = self.server.events(second["runId"])
        self.assertTrue(second_events)
        for event in second_events:
            self.assertEqual(event["runId"], second["runId"])
            self.assertEqual(event["conversationId"], conversation)
        text = "".join(event["payload"]["text"] for event in second_events
                       if event["type"] == "model.delta")
        self.assertEqual(text, "".join(fake.stream_pieces))
        self.assertNotIn("Hello from the fake model", text.replace(
            "".join(fake.stream_pieces), ""))
        old_snapshot = self.server.snapshot(first["runId"])
        self.assertEqual(old_snapshot["status"], "cancelled")
        for event in old_snapshot["events"]:
            self.assertEqual(event["runId"], first["runId"])
        messages = self.server.client.get(
            AGENT_BASE + f"/conversations/{conversation}").json["value"]["messages"]
        self.assertEqual([message["role"] for message in messages],
                         ["user", "assistant", "user", "assistant"])
        self.assertEqual(messages[1]["status"], "cancelled")
        self.assertEqual(messages[3]["status"], "completed")

    # -- P07 / P08 / P09 over HTTP --------------------------------------

    def test_p07_settings_are_redacted_over_http(self) -> None:
        fake = self.start_fake("ok")
        profile_id = self.server.configure_profile(
            fake.base_url, kind="cloud", api_key=TEST_KEY, name="Redacted")
        response = self.server.client.get(AGENT_BASE + "/settings")
        self.assertEqual(response.status_code, 200)
        text = response.text
        self.assertNotIn(TEST_KEY, text)
        value = response.json["value"]
        self.assertEqual(value["activeProfileId"], profile_id)
        profile = next(item for item in value["profiles"] if item["id"] == profile_id)
        self.assertTrue(profile["hasApiKey"])
        self.assertTrue(profile["maskedKey"].endswith("cdef"))
        self.assertEqual(value["keyStorage"], "session")

    def test_p08_profile_roundtrip_and_validation(self) -> None:
        fake = self.start_fake("ok")
        profile_id = self.server.configure_profile(fake.base_url, kind="local",
                                                   name="Roundtrip")
        value = self.server.client.get(AGENT_BASE + "/settings").json["value"]
        self.assertIn(profile_id, [item["id"] for item in value["profiles"]])
        bad = self.server.client.post(AGENT_BASE + "/settings/profiles", {
            "kind": "local", "baseUrl": "https://api.openai.com/v1", "modelId": "m"})
        self.assertEqual(bad.status_code, 422, bad.text)
        self.assertEqual(bad.json["error"]["code"], "URL_NOT_ALLOWED")

    def test_p09_activate_and_delete(self) -> None:
        fake = self.start_fake("ok")
        first = self.server.configure_profile(fake.base_url, kind="local", name="One")
        second = self.server.configure_profile(fake.base_url, kind="local", name="Two")
        self.assertNotEqual(first, second)
        activate = self.server.client.post(AGENT_BASE + "/settings/active",
                                            {"profileId": first})
        self.assertEqual(activate.status_code, 200)
        self.assertEqual(activate.json["value"]["activeProfileId"], first)
        delete = self.server.client.delete(AGENT_BASE + f"/settings/profiles/{second}")
        self.assertEqual(delete.status_code, 200)
        ids = [item["id"] for item in delete.json["value"]["profiles"]]
        self.assertNotIn(second, ids)
        missing = self.server.client.delete(AGENT_BASE + f"/settings/profiles/{second}")
        self.assertEqual(missing.status_code, 404)

    def test_p20_endpoint_change_over_http(self) -> None:
        server_a = self.start_fake("ok")
        server_b = self.start_fake("ok")
        profile_id = self.server.configure_profile(
            server_a.base_url, kind="cloud", api_key="test-first-key-0001", name="A")
        response = self.server.client.patch(
            AGENT_BASE + f"/settings/profiles/{profile_id}",
            {"baseUrl": server_b.base_url})
        self.assertEqual(response.status_code, 200, response.text)
        profile = next(item for item in response.json["value"]["profiles"]
                       if item["id"] == profile_id)
        self.assertFalse(profile["hasApiKey"],
                         "changing the endpoint must drop the old credential")
        test = self.server.client.post(AGENT_BASE + "/settings/test",
                                       {"profileId": profile_id})
        self.assertEqual(test.status_code, 422, test.text)
        self.assertEqual(test.json["error"]["code"], "API_KEY_MISSING")
        with server_a.lock:
            self.assertEqual(len(server_a.requests), 0)
        # Re-entering a key only for the new endpoint makes it usable again.
        patched = self.server.client.patch(
            AGENT_BASE + f"/settings/profiles/{profile_id}",
            {"baseUrl": server_b.base_url, "apiKey": "test-second-key-0002"})
        self.assertEqual(patched.status_code, 200, patched.text)
        conversation = self.server.conversation()
        started, events = self.complete_run(conversation, "hello")
        self.assertTrue(any(event["type"] == "agent.completed" for event in events))
        self.assertEqual(server_b.last_request()["headers"]["authorization"],
                         "Bearer test-second-key-0002")
        with server_a.lock:
            self.assertEqual(len(server_a.requests), 0)

    # -- models / capabilities / test connection -----------------------

    def test_models_and_capabilities(self) -> None:
        fake = self.start_fake("models")
        profile_id = self.server.configure_profile(fake.base_url, kind="local")
        models = self.server.client.get(AGENT_BASE + f"/models?profileId={profile_id}")
        self.assertEqual(models.status_code, 200, models.text)
        value = models.json["value"]
        self.assertTrue(value["supported"])
        self.assertEqual([item["id"] for item in value["models"]], ["fake-chat", "fake-mini"])
        capabilities = self.server.client.get(
            AGENT_BASE + f"/capabilities?profileId={profile_id}").json["value"]
        self.assertTrue(capabilities["streaming"])
        self.assertFalse(capabilities["tools"])
        fake.scenario = "models_unsupported"
        unsupported = self.server.client.get(
            AGENT_BASE + f"/models?profileId={profile_id}").json["value"]
        self.assertFalse(unsupported["supported"])
        self.assertEqual(unsupported["models"], [])

    def test_models_for_unsaved_candidate_fields(self) -> None:
        fake = self.start_fake("models")
        before = self.server.client.get(AGENT_BASE + "/settings").json["value"]["profiles"]
        response = self.server.client.post(AGENT_BASE + "/models", {
            "kind": "local", "baseUrl": fake.base_url, "modelId": "fake-chat"})
        self.assertEqual(response.status_code, 200, response.text)
        value = response.json["value"]
        self.assertTrue(value["supported"])
        self.assertEqual([item["id"] for item in value["models"]], ["fake-chat", "fake-mini"])
        # Listing models must also work before the user types a model ID.
        blank_model = self.server.client.post(AGENT_BASE + "/models", {
            "kind": "local", "baseUrl": fake.base_url, "modelId": ""})
        self.assertEqual(blank_model.status_code, 200, blank_model.text)
        self.assertTrue(blank_model.json["value"]["supported"])
        self.assertEqual([item["id"] for item in blank_model.json["value"]["models"]],
                         ["fake-chat", "fake-mini"])
        after = self.server.client.get(AGENT_BASE + "/settings").json["value"]["profiles"]
        self.assertEqual(len(after), len(before), "listing models must not save a profile")

    def test_reasoning_events_and_persistence(self) -> None:
        fake = self.start_fake("stream_reasoning")
        self.server.configure_profile(fake.base_url, kind="local",
                                      preset="qwen-beijing",
                                      model="qwen3.8-omni-flash",
                                      options={"thinking": True})
        conversation = self.server.conversation()
        started, events = self.complete_run(conversation, "深度思考测试")
        types = [event["type"] for event in events]
        self.assertIn("model.reasoning", types)
        self.assertIn("model.delta", types)
        reasoning = "".join(event["payload"]["text"] for event in events
                            if event["type"] == "model.reasoning")
        answer = "".join(event["payload"]["text"] for event in events
                         if event["type"] == "model.delta")
        self.assertEqual(reasoning, "想一想。再想一想。")
        self.assertEqual(answer, "答案如下。")
        messages = self.server.client.get(
            AGENT_BASE + f"/conversations/{conversation}").json["value"]["messages"]
        assistant = messages[-1]
        self.assertEqual(assistant["reasoning"], reasoning)
        self.assertEqual(assistant["text"], answer)
        body = fake.last_request()["body"]
        self.assertEqual(body.get("modalities"), ["text"])
        self.assertIs(body.get("enable_thinking"), True)
        self.assertEqual(body.get("stream_options"), {"include_usage": True})

    def test_per_message_thinking_override(self) -> None:
        fake = self.start_fake("stream")
        self.server.configure_profile(fake.base_url, kind="local",
                                      preset="qwen-beijing",
                                      model="qwen3.8-omni-flash",
                                      options={"thinking": False})
        conversation = self.server.conversation()
        response = self.server.client.post(
            AGENT_BASE + f"/conversations/{conversation}/messages",
            {"text": "开启思考", "thinking": True})
        self.assertEqual(response.status_code, 200, response.text)
        run_id = response.json["value"]["runId"]
        self.server.events(run_id)
        self.assertIs(fake.last_request()["body"].get("enable_thinking"), True)
        self.assertEqual(
            self.server.snapshot(run_id)["events"][1]["payload"]["parameters"]["thinking"], True)

        conversation2 = self.server.conversation()
        response = self.server.client.post(
            AGENT_BASE + f"/conversations/{conversation2}/messages",
            {"text": "关闭思考", "thinking": False})
        self.assertEqual(response.status_code, 200, response.text)
        self.server.events(response.json["value"]["runId"])
        self.assertIs(fake.last_request()["body"].get("enable_thinking"), False)

    def test_connection_test_is_explicit_and_returns_result(self) -> None:
        fake = self.start_fake("ok")
        profile_id = self.configure(fake, kind="local")
        response = self.server.client.post(AGENT_BASE + "/settings/test",
                                            {"profileId": profile_id})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json["value"]["ok"])
        self.assertEqual(response.json["value"]["model"], "fake-chat")
        self.assertGreaterEqual(len(fake.requests), 1)
        # Candidate fields can be tested before saving.
        candidate = self.server.client.post(AGENT_BASE + "/settings/test", {
            "kind": "local", "baseUrl": fake.base_url, "modelId": "fake-mini"})
        self.assertEqual(candidate.status_code, 200, candidate.text)
        self.assertTrue(candidate.json["value"]["ok"])
        self.assertEqual(fake.last_request()["body"]["model"], "fake-mini")
        # A cloud candidate without a key is refused before any request.
        rejected = self.server.client.post(AGENT_BASE + "/settings/test", {
            "kind": "cloud", "baseUrl": "http://127.0.0.1:9/v1", "modelId": "m"})
        assert_agent_error(self, rejected, "API_KEY_MISSING")

    def test_failed_connection_test_is_a_result_not_an_http_error(self) -> None:
        fake = self.start_fake("invalid_key")
        profile_id = self.configure(fake, kind="cloud", api_key="test-wrong-key-0001")
        response = self.server.client.post(AGENT_BASE + "/settings/test",
                                            {"profileId": profile_id})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json["value"]["ok"])
        self.assertIn("API Key", response.json["value"]["message"])

    # -- stats / errors / input validation -----------------------------

    def test_p19_usage_statistics(self) -> None:
        fake = self.start_fake("stream")
        self.configure(fake, kind="local")
        before = self.server.client.get(AGENT_BASE + "/stats").json["value"]
        before_entry = before["providers"].get("openai-compatible:local", {})
        conversation = self.server.conversation()
        self.complete_run(conversation, "usage")
        stats = self.server.client.get(AGENT_BASE + "/stats").json["value"]
        entry = stats["providers"]["openai-compatible:local"]
        self.assertEqual(entry["usageReported"] - before_entry.get("usageReported", 0), 1)
        self.assertEqual(entry["inputTokens"] - before_entry.get("inputTokens", 0), 10)
        self.assertEqual(entry["outputTokens"] - before_entry.get("outputTokens", 0), 5)
        self.assertEqual(entry["totalTokens"] - before_entry.get("totalTokens", 0), 15)
        self.assertGreaterEqual(entry["firstTokenSamples"], 1)
        # A provider that returns no usage is recorded as unknown, not zero.
        before_unknown = entry["usageUnknown"]
        fake.scenario = "stream_no_usage"
        conversation2 = self.server.conversation()
        self.complete_run(conversation2, "no usage")
        stats = self.server.client.get(AGENT_BASE + "/stats").json["value"]
        entry = stats["providers"]["openai-compatible:local"]
        self.assertGreaterEqual(entry["usageUnknown"] - before_unknown, 1)

    def test_provider_failure_is_terminal_and_recoverable(self) -> None:
        fake = self.start_fake("server_error")
        self.configure(fake, kind="local")
        conversation = self.server.conversation()
        started = self.server.send(conversation, "fail")
        events = self.server.events(started["runId"])
        types = [event["type"] for event in events]
        self.assertEqual(types[-1], "agent.failed")
        self.assertIn("PROVIDER_ERROR", [event["payload"].get("error", {}).get("code")
                                         for event in events if event["type"] == "agent.failed"])
        snapshot = self.server.snapshot(started["runId"])
        self.assertEqual(snapshot["status"], "failed")
        messages = self.server.client.get(
            AGENT_BASE + f"/conversations/{conversation}").json["value"]["messages"]
        self.assertEqual(messages[-1]["status"], "failed")
        self.assertEqual(messages[-1]["error"]["code"], "PROVIDER_ERROR")
        # The conversation is usable again after the failure.
        fake.scenario = "stream"
        second = self.server.send(conversation, "retry")
        events = self.server.events(second["runId"])
        self.assertEqual(events[-1]["type"], "agent.completed")

    def test_invalid_requests(self) -> None:
        conversation = self.server.conversation()
        empty = self.server.client.post(
            AGENT_BASE + f"/conversations/{conversation}/messages", {"text": "  "})
        assert_agent_error(self, empty, "INVALID_REQUEST")
        too_long = self.server.client.post(
            AGENT_BASE + f"/conversations/{conversation}/messages", {"text": "x" * 8001})
        assert_agent_error(self, too_long, "INVALID_REQUEST")
        unknown = self.server.client.post(
            AGENT_BASE + "/conversations/conv-missing/messages", {"text": "hi"})
        assert_agent_error(self, unknown, "CONVERSATION_NOT_FOUND")
        missing_run = self.server.client.get(AGENT_BASE + "/runs/run-missing")
        assert_agent_error(self, missing_run, "RUN_NOT_FOUND")
        missing_events = self.server.client.get(AGENT_BASE + "/runs/run-missing/events")
        self.assertEqual(missing_events.status_code, 404)

    def test_provider_catalog_marks_mock_and_unverified(self) -> None:
        value = self.server.client.get(AGENT_BASE + "/providers").json["value"]
        providers = {item["id"]: item for item in value["providers"]}
        self.assertEqual(providers["mock"]["kind"], "mock")
        self.assertTrue(providers["mock"]["verified"])
        self.assertFalse(providers["openai"]["verified"])
        self.assertEqual(providers["gemini"]["defaultBaseUrl"],
                         "https://generativelanguage.googleapis.com/v1beta/openai")
        self.assertFalse(providers["gemini"]["verified"])
        self.assertIn("未", providers["openai"]["note"])
        self.assertIn("本轮只接入", value["capabilityNote"])


class UnconfiguredServiceTest(unittest.TestCase):
    """P22: a fresh service must ask for configuration, never fall back to mock."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.server = LiveAgentService().start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.stop()
        super().tearDownClass()

    def test_p22_unconfigured_service_refuses_to_run(self) -> None:
        settings = self.server.client.get(AGENT_BASE + "/settings").json["value"]
        self.assertEqual(settings["profiles"], [])
        self.assertFalse(settings["configured"])
        self.assertIsNone(settings["activeProfileId"])
        conversation = self.server.conversation()
        response = self.server.client.post(
            AGENT_BASE + f"/conversations/{conversation}/messages", {"text": "hello"})
        assert_agent_error(self, response, "PROVIDER_NOT_CONFIGURED")
        self.assertIn("模型设置", response.json["error"]["message"])
        messages = self.server.client.get(
            AGENT_BASE + f"/conversations/{conversation}").json["value"]["messages"]
        self.assertEqual(messages, [], "a refused run must not add a user message")
        self.assertEqual(self.server.client.get(AGENT_BASE + "/stats").json["value"]["runs"]["total"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
