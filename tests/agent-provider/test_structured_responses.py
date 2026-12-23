"""M3-05b: real-model response-shape compatibility (deterministic fake server).

Covers the shapes a real OpenAI-compatible provider may return, independent of
the hidden-reasoning content itself: reasoning-only payloads, null/empty
content, length cutoffs before content, content arrays, and JSON-mode routing.
"""

from __future__ import annotations

import json
import sys
import unittest

from support import FakeModelServer, TEST_KEY

from anae_agent.contracts import ChatMessage, ModelRequest
from anae_agent.errors import AgentError


class StructuredResponseShapeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeModelServer().start()
        self.server.scenario = "raw_payload"

    def tearDown(self) -> None:
        self.server.stop()

    def _request(self, **kwargs) -> ModelRequest:
        return ModelRequest(
            model="fake-chat",
            messages=[ChatMessage("user", "只输出 JSON")],
            stream=False,
            max_tokens=64,
            thinking=kwargs.pop("thinking", None),
            **kwargs,
        )

    def test_reasoning_only_reply_is_empty_content_not_an_answer(self) -> None:
        self.server.response_payload = {
            "model": "fake-chat",
            "choices": [{
                "message": {"role": "assistant", "content": None,
                            "reasoning_content": "hidden chain of thought"},
                "finish_reason": "stop",
            }],
        }
        with self.assertRaises(AgentError) as caught:
            self.server.provider().generate(self._request())
        error = caught.exception
        self.assertEqual(error.code, "EMPTY_CONTENT")
        self.assertTrue(error.retryable)
        self.assertIn("思考过程", error.message)
        self.assertIn("reasoning_chars=", error.detail or "")
        self.assertNotIn("hidden chain of thought", error.message)
        self.assertNotIn("hidden chain of thought", error.detail or "")

    def test_length_cutoff_before_content_is_empty_content(self) -> None:
        self.server.response_payload = {
            "model": "fake-chat",
            "choices": [{"message": {"role": "assistant", "content": ""},
                         "finish_reason": "length"}],
        }
        with self.assertRaises(AgentError) as caught:
            self.server.provider().generate(self._request())
        error = caught.exception
        self.assertEqual(error.code, "EMPTY_CONTENT")
        self.assertIn("finish_reason=length", error.detail or "")

    def test_null_content_without_reasoning_is_invalid_response(self) -> None:
        self.server.response_payload = {
            "model": "fake-chat",
            "choices": [{"message": {"role": "assistant", "content": None},
                         "finish_reason": "stop"}],
        }
        with self.assertRaises(AgentError) as caught:
            self.server.provider().generate(self._request())
        self.assertEqual(caught.exception.code, "INVALID_RESPONSE")
        self.assertIn("finish_reason=stop", caught.exception.detail or "")

    def test_content_parts_are_joined(self) -> None:
        self.server.response_payload = {
            "model": "fake-chat",
            "choices": [{
                "message": {"role": "assistant", "content": [
                    {"type": "text", "text": '{"summary":'},
                    {"type": "text", "text": '"x"}'},
                ]},
                "finish_reason": "stop",
            }],
        }
        response = self.server.provider().generate(self._request())
        self.assertEqual(response.content, '{"summary":"x"}')

    def test_json_mode_is_sent_only_for_documented_presets(self) -> None:
        self.server.response_payload = {
            "model": "fake-chat",
            "choices": [{"message": {"role": "assistant", "content": "{}"},
                         "finish_reason": "stop"}],
        }
        # qwen-beijing documents response_format; a custom local endpoint does
        # not get a guessed parameter.
        qwen = self.server.provider(preset="qwen-beijing")
        qwen.generate(self._request(response_format={"type": "json_object"}))
        body = self.server.last_request()["body"]
        self.assertEqual(body.get("response_format"), {"type": "json_object"})
        custom = self.server.provider(preset="custom-local")
        custom.generate(self._request(response_format={"type": "json_object"}))
        body = self.server.last_request()["body"]
        self.assertNotIn("response_format", body)

    def test_thinking_disable_reaches_qwen_payload(self) -> None:
        self.server.response_payload = {
            "model": "fake-chat",
            "choices": [{"message": {"role": "assistant", "content": "{}"},
                         "finish_reason": "stop"}],
        }
        provider = self.server.provider(preset="qwen-beijing")
        provider.generate(self._request(thinking=False))
        body = self.server.last_request()["body"]
        self.assertIs(body.get("enable_thinking"), False)
        provider.generate(self._request(thinking=True))
        body = self.server.last_request()["body"]
        self.assertIs(body.get("enable_thinking"), True)


if __name__ == "__main__":
    unittest.main()
