import base64
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/anae-api"))
from anae_agent import omni
from anae_agent.contracts import ProfileConfig, ResolvedProfile
from anae_agent.service import AgentService
from anae_agent.providers import preset
from anae_agent.providers.openai_compatible import OpenAICompatibleProvider


class ListeningTests(unittest.TestCase):
    def test_local_only(self):
        node = {"moduleId": "anae.sine"}
        doc = {"graph": {"nodes": [node]}}
        with patch.dict(os.environ, ANAE_QWEN_AUDIO_REVIEW="0"):
            self.assertFalse(omni.permitted(doc))
        with patch.dict(os.environ, ANAE_QWEN_AUDIO_REVIEW="1"):
            self.assertTrue(omni.permitted(doc))
            for key in ("sampleBindings", "assets", "subgraphDefinitions"):
                self.assertFalse(omni.permitted({**doc, key: ["private"]}))
            node["moduleId"] = "anae.sample-player"
            self.assertFalse(omni.permitted(doc))

    def test_failed_request_counts_and_releases_cancel_callback(self):
        from anae_agent.errors import AgentError
        settings = Mock()
        settings.resolve.return_value = ResolvedProfile(ProfileConfig(
            "p", "test", "cloud", "qwen-beijing", preset("qwen-beijing")["defaultBaseUrl"],
            omni.MODEL), "dummy")
        service = AgentService(settings=settings)
        ref = {"remaining": 1}
        def fail(request):
            ref["cancel"]()
            raise AgentError("READ_TIMEOUT", "timeout")
        with patch("anae_agent.service.create_provider") as factory:
            provider = factory.return_value
            provider.generate.side_effect = fail
            for expected in ("READ_TIMEOUT", "INVALID_REQUEST"):
                with self.assertRaises(AgentError) as error:
                    service.generate_once([{"role":"user", "content":"test"}],
                                          provider_ref=ref, stage="plan")
                self.assertEqual(error.exception.code, expected)
                self.assertEqual(ref, {"remaining": 0})
            provider.cancel.assert_called_once()
            provider.generate.assert_called_once()

    def test_transport(self):
        url = preset("qwen-beijing")["defaultBaseUrl"]
        messages = [{"role": "system", "content": "system"}, {"role": "user", "content": "edit"}]
        wav = b"RIFF1234WAVEprivate"
        encoded = base64.b64encode(wav).decode()
        for model, endpoint, stage, switch, expected in [
            (omni.MODEL, url, "edit-plan", "1", True),
            (omni.MODEL, url, "edit-plan", "0", False),
            (omni.MODEL, url, None, "1", False),
            ("qwen-plus", url, "edit-plan", "1", False),
            (omni.MODEL, url + "/other", "edit-plan", "1", False),
        ]:
            settings = Mock()
            settings.resolve.return_value = ResolvedProfile(ProfileConfig(
                "p", "test", "cloud", "qwen-beijing", endpoint, model), "dummy")
            service = AgentService(settings=settings)
            body = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}
            with patch.dict(os.environ, ANAE_QWEN_AUDIO_REVIEW=switch), patch.object(
                    OpenAICompatibleProvider, "_open", return_value=io.BytesIO(json.dumps(body).encode())) as call:
                result = service.generate_once(messages, stage=stage, preview_wav=wav)
                payload = json.loads(call.call_args.args[0].data)
                self.assertEqual(encoded in str(payload), expected)
                self.assertEqual(result.get("audioAttached", False), expected)
                self.assertNotIn(encoded, str(result))
                self.assertEqual(messages[-1]["content"], "edit")
                if expected:
                    self.assertEqual(payload["modalities"], ["text"])
                    self.assertEqual(payload["messages"][-1]["content"][0]["type"], "input_audio")

    def test_invalid_clip(self):
        for data in (b"invalid", b"RIFF1234WAVE" + bytes(1000000)):
            with self.assertRaises(ValueError):
                omni.attach({}, data)

    def test_audio_echo_hidden(self):
        provider = OpenAICompatibleProvider(base_url=preset("qwen")["defaultBaseUrl"])
        for marker in ("data:audio/wav;base64,", "UklGR"):
            self.assertNotIn("private", provider._sanitize("invalid " + marker + "private"))

    def test_auto_and_scope(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertTrue(omni.enabled())
            for name, expected in [(omni.MODEL, True), ("qwen-vl", False)]:
                cfg = ProfileConfig("p", "test", "cloud", "qwen-beijing",
                                    preset("qwen-beijing")["defaultBaseUrl"], name)
                self.assertEqual(omni.supports(cfg), expected)
        def change(node):
            op = {"type": "parameter.set", "nodeId": node, "parameterId": "gain", "value": .2}
            return omni.revision({"content": json.dumps({"operations": [op]})}, {"new"}, [])
        self.assertEqual(change("new")[0]["value"], .2)
        with self.assertRaises(ValueError):
            change("original")

    def test_match_whole_clip_without_flattening_or_amplifying(self):
        from test_acoustic_review import audio
        from anae_agent.acoustic_review import measure
        for x, y, expected in [(120, 240, (120, 120)), (240, 120, (120, 120)),
                               (0, 240, (0, 240)), (120, 800, (120, 800))]:
            pair, _ = omni.comparison(audio([x, -x//2]*2400), audio([y, -y//2]*2400),
                                      match_level=True)
            samples, _ = measure(pair)
            self.assertEqual((samples[0], samples[-2]), expected)
            self.assertEqual(samples[-1], -expected[1]//2)

    def test_late_action_survives_comparison(self):
        from test_acoustic_review import audio
        from anae_agent.acoustic_review import RATE, measure
        base = [0]*(6*RATE)
        changed = base.copy()
        changed[51*RATE//10] = 3000
        clip, seconds, start, covered = omni._pair(audio(base), audio(changed), match_level=True)
        self.assertTrue(covered)
        self.assertTrue(start <= 5.1 < start+seconds)
        self.assertEqual(max(measure(clip)[0]), 3000)
        changed[10] = 1000
        self.assertFalse(omni._pair(audio(base), audio(changed), match_level=True)[3])

    def test_compare_audio(self):
        from test_acoustic_review import audio
        from anae_agent.acoustic_review import measure
        joined, seconds = omni.comparison(audio([123]*240000), audio([321]*240000))
        samples, _ = measure(joined)
        self.assertEqual(seconds, 4.75)
        self.assertEqual(len(samples), 480000)
        self.assertEqual((samples[0], samples[240000], samples[-1]), (123, 0, 321))
