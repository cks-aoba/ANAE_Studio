"""Provider protocol tests P01-P14, P18, P19, P21 against a local fake server.

Each test starts a real HTTP service on loopback; the provider adapter is the
production one. Nothing here mocks provider internals.
"""

from __future__ import annotations

import json
import sys
import unittest

import support  # noqa: F401  (path setup)
from support import FakeModelServer, TEST_KEY, closed_port

from anae_agent.contracts import ChatMessage, ModelRequest
from anae_agent.errors import AgentError
from anae_agent.providers.openai_compatible import OpenAICompatibleProvider
from anae_agent.urls import canonical_base_url, validate_target


class ProviderProtocolTest(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeModelServer().start()

    def tearDown(self) -> None:
        self.server.stop()

    def _request(self, *, model: str = "fake-chat", messages=None, stream: bool = False,
                 **kwargs) -> ModelRequest:
        return ModelRequest(
            model=model,
            messages=messages or [ChatMessage("user", "hi")],
            stream=stream,
            **kwargs,
        )

    # P01 ---------------------------------------------------------------

    def test_p01_non_streaming_completion(self) -> None:
        provider = self.server.provider()
        response = provider.generate(self._request())
        self.assertEqual(response.content, self.server.content)
        self.assertEqual(response.model, "fake-chat")
        self.assertGreaterEqual(response.latency_ms, 0)
        self.assertEqual(response.provider, "openai-compatible")
        request = self.server.last_request()
        self.assertEqual(request["path"], "/v1/chat/completions")
        self.assertIs(request["body"]["stream"], False)
        self.assertEqual(request["headers"]["authorization"], f"Bearer {TEST_KEY}")
        self.assertEqual(request["body"]["messages"], [{"role": "user", "content": "hi"}])

    # P02 ---------------------------------------------------------------

    def test_p02_streaming_deltas_and_events(self) -> None:
        self.server.scenario = "stream"
        provider = self.server.provider()
        collected = []
        response = provider.stream(self._request(stream=True), collected.append)
        self.assertEqual("".join(event.text for event in collected if event.type == "delta"),
                         "".join(self.server.stream_pieces))
        self.assertEqual([event.type for event in collected][0], "start")
        self.assertEqual([event.type for event in collected][-1], "end")
        self.assertEqual(response.content, "".join(self.server.stream_pieces))
        self.assertIsNotNone(response.first_token_ms)
        request = self.server.last_request()
        self.assertIs(request["body"]["stream"], True)

    # P03 ---------------------------------------------------------------

    def test_p03_multi_turn_messages_keep_order(self) -> None:
        self.server.scenario = "echo"
        provider = self.server.provider()
        messages = [
            ChatMessage("user", "first question"),
            ChatMessage("assistant", "first answer"),
            ChatMessage("user", "second question"),
        ]
        response = provider.generate(self._request(messages=messages,
                                                   system="be helpful"))
        sent = json.loads(response.content)
        self.assertEqual(sent[0], {"role": "system", "content": "be helpful"})
        self.assertEqual([item["role"] for item in sent[1:]],
                         ["user", "assistant", "user"])
        self.assertEqual([item["content"] for item in sent[1:]],
                         ["first question", "first answer", "second question"])

    # P04 ---------------------------------------------------------------

    def test_p04_model_listing(self) -> None:
        self.server.scenario = "models"
        models = self.server.provider().list_models()
        self.assertEqual([model.id for model in models], ["fake-chat", "fake-mini"])
        self.assertEqual(self.server.last_request()["path"], "/v1/models")

    def test_p04b_model_listing_reports_unsupported(self) -> None:
        self.server.scenario = "models_unsupported"
        with self.assertRaises(AgentError) as caught:
            self.server.provider().list_models()
        self.assertEqual(caught.exception.code, "UNSUPPORTED_CAPABILITY")

    def test_p04c_model_listing_requires_sent_key(self) -> None:
        self.server.scenario = "models_auth"
        models = self.server.provider(api_key=TEST_KEY).list_models()
        self.assertEqual(len(models), 2)
        request = self.server.last_request()
        self.assertEqual(request["headers"]["authorization"], f"Bearer {TEST_KEY}")

    # P05 ---------------------------------------------------------------

    def test_p05_manual_model_id_is_sent_verbatim(self) -> None:
        provider = self.server.provider(model="my-custom/model:v2")
        response = provider.generate(self._request(model="my-custom/model:v2"))
        self.assertEqual(self.server.last_request()["body"]["model"], "my-custom/model:v2")
        self.assertEqual(response.model, "my-custom/model:v2")

    # P06 ---------------------------------------------------------------

    def test_p06_local_provider_without_key(self) -> None:
        provider = self.server.provider(api_key="", kind="local")
        response = provider.generate(self._request())
        self.assertEqual(response.content, self.server.content)
        self.assertNotIn("authorization", self.server.last_request()["headers"])

    # P10 ---------------------------------------------------------------

    def test_p10_invalid_api_key_maps_to_api_key_invalid(self) -> None:
        self.server.scenario = "invalid_key"
        with self.assertRaises(AgentError) as caught:
            self.server.provider().generate(self._request())
        error = caught.exception
        self.assertEqual(error.code, "API_KEY_INVALID")
        self.assertEqual(error.status, 401)
        self.assertNotIn(TEST_KEY, error.message)
        self.assertNotIn(TEST_KEY, error.detail or "")

    # P11 ---------------------------------------------------------------

    def test_p11_missing_model_maps_to_model_not_found(self) -> None:
        self.server.scenario = "model_not_found"
        with self.assertRaises(AgentError) as caught:
            self.server.provider().generate(self._request())
        self.assertEqual(caught.exception.code, "MODEL_NOT_FOUND")
        self.assertEqual(caught.exception.status, 404)

    # P12 ---------------------------------------------------------------

    def test_p12a_connection_failure(self) -> None:
        provider = OpenAICompatibleProvider(
            base_url=f"http://127.0.0.1:{closed_port()}/v1",
            api_key=TEST_KEY, kind="local", model="fake-chat", timeout_ms=2000)
        with self.assertRaises(AgentError) as caught:
            provider.generate(self._request())
        # A closed port surfaces as "refused" on most systems and as a short
        # timeout on some sandboxed Windows stacks; both mean "service is down".
        self.assertIn(caught.exception.code, ("PROVIDER_UNREACHABLE", "CONNECT_TIMEOUT"))
        self.assertIn(caught.exception.status, (502, 504))

    def test_p12b_connect_timeout(self) -> None:
        self.server.delay_seconds = 3.0
        provider = self.server.provider(timeout_ms=300)
        with self.assertRaises(AgentError) as caught:
            provider.generate(self._request())
        self.assertIn(caught.exception.code, ("CONNECT_TIMEOUT", "READ_TIMEOUT"))
        self.assertIn(caught.exception.status, (504, 502))

    # P13 ---------------------------------------------------------------

    def test_p13a_rate_limit(self) -> None:
        self.server.scenario = "rate_limit"
        with self.assertRaises(AgentError) as caught:
            self.server.provider().generate(self._request())
        self.assertEqual(caught.exception.code, "RATE_LIMITED")
        self.assertEqual(caught.exception.status, 429)
        self.assertTrue(caught.exception.retryable)

    def test_p13b_server_error(self) -> None:
        self.server.scenario = "server_error"
        with self.assertRaises(AgentError) as caught:
            self.server.provider().generate(self._request())
        self.assertEqual(caught.exception.code, "PROVIDER_ERROR")
        self.assertEqual(caught.exception.status, 502)

    def test_p13d_method_not_allowed_explains_the_endpoint(self) -> None:
        self.server.scenario = "method_not_allowed"
        with self.assertRaises(AgentError) as caught:
            self.server.provider().generate(self._request())
        error = caught.exception
        self.assertEqual(error.code, "UNSUPPORTED_CAPABILITY")
        self.assertIn("POST /chat/completions", error.detail or "")
        self.assertIn("HTTP 405", error.detail or "")

    def test_p13c_context_length_exceeded(self) -> None:
        self.server.scenario = "context_exceeded"
        with self.assertRaises(AgentError) as caught:
            self.server.provider().generate(self._request())
        self.assertEqual(caught.exception.code, "CONTEXT_LENGTH_EXCEEDED")
        self.assertEqual(caught.exception.status, 422)

    # P14 ---------------------------------------------------------------

    def test_p14_stream_interruption_is_not_retried(self) -> None:
        self.server.scenario = "stream_interrupt"
        provider = self.server.provider()
        with self.assertRaises(AgentError) as caught:
            provider.stream(self._request(stream=True), lambda event: None)
        self.assertEqual(caught.exception.code, "STREAM_INTERRUPTED")
        self.assertEqual(caught.exception.status, 502)
        with self.server.lock:
            self.assertEqual(len(self.server.requests), 1,
                             "an interrupted stream must not be retried automatically")

    # P18 ---------------------------------------------------------------

    def test_p18_tools_are_not_claimed(self) -> None:
        provider = self.server.provider()
        self.assertFalse(provider.get_capabilities().tools)
        from anae_agent.contracts import ToolDefinition
        request = self._request(tools=[ToolDefinition(name="forbidden")])
        with self.assertRaises(AgentError) as caught:
            provider.generate(request)
        self.assertEqual(caught.exception.code, "UNSUPPORTED_CAPABILITY")
        with self.server.lock:
            self.assertEqual(self.server.requests, [],
                             "an unsupported capability must not reach the network")

    # P19 ---------------------------------------------------------------

    def test_p19a_stream_usage_is_parsed(self) -> None:
        self.server.scenario = "stream"
        provider = self.server.provider()
        response = provider.stream(self._request(stream=True), lambda event: None)
        self.assertIsNotNone(response.usage)
        assert response.usage is not None
        self.assertTrue(response.usage.reported)
        self.assertFalse(response.usage.synthetic)
        self.assertEqual(response.usage.input_tokens, 10)
        self.assertEqual(response.usage.output_tokens, 5)
        self.assertEqual(response.usage.total_tokens, 15)

    def test_p19b_missing_usage_stays_unknown(self) -> None:
        self.server.scenario = "stream_no_usage"
        response = self.server.provider().stream(self._request(stream=True),
                                                 lambda event: None)
        self.assertIsNone(response.usage)

    # P21 ---------------------------------------------------------------

    def test_p21a_non_json_body(self) -> None:
        self.server.scenario = "invalid_json"
        with self.assertRaises(AgentError) as caught:
            self.server.provider().generate(self._request())
        self.assertEqual(caught.exception.code, "INVALID_RESPONSE")

    def test_p21b_missing_choices(self) -> None:
        self.server.scenario = "no_choices"
        with self.assertRaises(AgentError) as caught:
            self.server.provider().generate(self._request())
        self.assertEqual(caught.exception.code, "INVALID_RESPONSE")

    # Redirect / credential scope ---------------------------------------

    def test_redirects_are_refused_and_no_key_is_forwarded(self) -> None:
        target = FakeModelServer().start()
        try:
            target.scenario = "ok"
            self.server.scenario = "redirect"
            self.server.redirect_target = target.base_url + "/chat/completions"
            with self.assertRaises(AgentError) as caught:
                self.server.provider().generate(self._request())
            self.assertEqual(caught.exception.code, "URL_NOT_ALLOWED")
            with target.lock:
                self.assertEqual(target.requests, [],
                                 "a credential must never follow a redirect")
        finally:
            target.stop()

    def test_parameters_are_sent_only_when_set(self) -> None:
        provider = self.server.provider()
        provider.generate(self._request())
        body = self.server.last_request()["body"]
        self.assertNotIn("temperature", body)
        self.assertNotIn("top_p", body)
        self.assertNotIn("max_tokens", body)
        provider.generate(self._request(temperature=0.4, top_p=0.9, max_tokens=64))
        body = self.server.last_request()["body"]
        self.assertEqual(body["temperature"], 0.4)
        self.assertEqual(body["top_p"], 0.9)
        self.assertEqual(body["max_tokens"], 64)

    # Reasoning (deep thinking) ----------------------------------------

    def test_reasoning_is_streamed_separately_from_the_answer(self) -> None:
        self.server.scenario = "stream_reasoning"
        provider = self.server.provider()
        events = []
        response = provider.stream(self._request(stream=True), events.append)
        reasoning = "".join(event.text for event in events if event.type == "reasoning")
        answer = "".join(event.text for event in events if event.type == "delta")
        self.assertEqual(reasoning, "想一想。再想一想。")
        self.assertEqual(answer, "答案如下。")
        self.assertEqual(response.reasoning, reasoning)
        self.assertEqual(response.content, answer)
        self.assertNotIn("想一想", response.content)

    def test_qwen_beijing_request_hints(self) -> None:
        provider = self.server.provider(model="qwen3.8-omni-flash", preset="qwen-beijing",
                                        thinking=True)
        provider.stream(self._request(model="qwen3.8-omni-flash", stream=True),
                        lambda event: None)
        body = self.server.last_request()["body"]
        self.assertEqual(body["modalities"], ["text"])
        self.assertEqual(body["stream_options"], {"include_usage": True})
        self.assertIs(body["enable_thinking"], True)

    def test_thinking_switch_is_mapped_per_preset(self) -> None:
        cases = [
            ("qwen", {"enable_thinking": True}),
            ("deepseek", {"thinking": {"type": "enabled"}}),
            ("openrouter", {"reasoning": {"enabled": True}}),
        ]
        for preset, expected in cases:
            provider = self.server.provider(preset=preset, thinking=True)
            provider.stream(self._request(stream=True), lambda event: None)
            body = self.server.last_request()["body"]
            for key, value in expected.items():
                self.assertEqual(body.get(key), value, f"{preset}: {key}")

    def test_unknown_preset_does_not_send_thinking_fields(self) -> None:
        provider = self.server.provider(preset="custom", thinking=True)
        provider.stream(self._request(stream=True), lambda event: None)
        body = self.server.last_request()["body"]
        for key in ("enable_thinking", "thinking", "reasoning", "modalities"):
            self.assertNotIn(key, body)

    def test_connection_probe_omits_max_tokens_and_temperature_for_reasoning_models(self) -> None:
        self.server.scenario = "thinking_length_cutoff"
        result = self.server.provider(model="gemini-reasoning").test_connection()
        self.assertTrue(result.ok, result.message)
        body = self.server.last_request()["body"]
        self.assertNotIn("max_tokens", body)
        self.assertNotIn("temperature", body)

    def test_length_cutoff_without_visible_content_reports_clear_reason(self) -> None:
        self.server.scenario = "thinking_length_cutoff"
        with self.assertRaises(AgentError) as caught:
            self.server.provider().generate(self._request(max_tokens=8))
        # M3-05b: an empty reply before content is a distinct, retryable
        # structured failure; the message names the cause without reasoning text.
        self.assertEqual(caught.exception.code, "EMPTY_CONTENT")
        self.assertTrue(caught.exception.retryable)
        self.assertIn("finish_reason=length", caught.exception.message)
        self.assertIn("finish_reason=length", caught.exception.detail or "")
        self.assertIn("思考", caught.exception.message)


class UrlScopeTest(unittest.TestCase):
    def test_normalizes_trailing_slash_and_v1(self) -> None:
        self.assertEqual(canonical_base_url("https://api.openai.com/v1/"),
                         "https://api.openai.com/v1")
        self.assertEqual(canonical_base_url("https://api.openai.com"),
                         "https://api.openai.com/v1")
        self.assertEqual(canonical_base_url("https://api.openai.com/v1/chat/completions"),
                         "https://api.openai.com/v1")
        self.assertEqual(canonical_base_url("https://openrouter.ai/api/v1"),
                         "https://openrouter.ai/api/v1")
        self.assertEqual(canonical_base_url("http://127.0.0.1:11434/v1//"),
                         "http://127.0.0.1:11434/v1")
        self.assertEqual(canonical_base_url(
            "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/models"),
            "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1")

    def test_rejects_bad_urls(self) -> None:
        for value in ("", "ftp://example.com", "https://user:pass@example.com/v1",
                      "https://example.com/v1?x=1", "https://example.com/v1#frag"):
            with self.assertRaises(AgentError, msg=value):
                canonical_base_url(value)

    def test_target_scope(self) -> None:
        validate_target("local", "http://127.0.0.1:11434/v1")
        validate_target("local", "http://192.168.1.20:1234/v1")
        validate_target("local", "http://10.0.0.5:8000/v1")
        validate_target("cloud", "http://127.0.0.1:8080/v1")
        validate_target("cloud", "https://api.deepseek.com/v1")
        with self.assertRaises(AgentError) as caught:
            validate_target("local", "https://api.openai.com/v1")
        self.assertEqual(caught.exception.code, "URL_NOT_ALLOWED")
        with self.assertRaises(AgentError):
            validate_target("cloud", "http://api.example.com/v1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
