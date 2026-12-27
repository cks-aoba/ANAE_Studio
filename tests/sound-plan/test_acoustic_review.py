import array
import io
import sys
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/anae-api"))
from anae_agent import acoustic_review as review, plan_preflight, soundplan


def audio(samples):
    data = io.BytesIO()
    with wave.open(data, "wb") as stream:
        stream.setparams((1, 2, 48000, 0, "NONE", ""))
        stream.writeframes(array.array("h", samples).tobytes())
    return data.getvalue()


class ReviewTests(unittest.TestCase):
    def test_texture(self):
        import math
        def two_tones(offset):
            return [int((1 + i//480)*200*math.sin(math.tau*200*i/48000)
                        + (20 - i//480 if offset else 1 + i//480)*200*math.sin(math.tau*9000*i/48000))
                    for i in range(20*480)]
        synced = review.texture(two_tones(False) + [0]*9600)
        self.assertGreater(synced["correlation"], .95)
        self.assertEqual(synced["active_pct"], 50)
        self.assertGreater(synced["contrast"], 10)
        self.assertLess(review.texture(two_tones(True))["correlation"], -.8)
        self.assertEqual(review.texture([0]*9600), {})
        self.assertNotIn("correlation", review.texture([100]*9600))

    def test_gap(self):
        _, info = review.measure(audio([120]*4800 + [0]*4800 + [200]*4800))
        self.assertEqual(info["windows"], [(0, .1), (.2, .3)])
        self.assertNotIn("LUFS", review.describe(info))

    def test_continuous_and_silence(self):
        self.assertEqual(review.measure(audio([0]*500))[1]["windows"], [])
        _, info = review.measure(audio([200]*1000 + [0]*500 + [80]*1000))
        self.assertEqual(len(info["windows"]), 1)

    def test_full_scale(self):
        self.assertTrue(review.measure(audio([-32768, 0]))[1]["full_scale"])

    def test_cancellation(self):
        event = threading.Event()
        event.set()
        with patch.object(review, "_render") as render:
            self.assertIsNone(review.review(None, {"graph": {}}, {}, event))
            render.assert_not_called()

    def test_closed_on_failure(self):
        from unittest.mock import Mock
        sdk = Mock()
        sdk.create_session.return_value = {"ok": True, "value": sdk.temp}
        sdk.temp.render.side_effect = ValueError("private")
        self.assertIsNone(review.review(sdk, {"graph": {}}, {}))
        sdk.close_session.assert_called_once_with(sdk.temp.session_id)

    def test_difference(self):
        doc = {"graph": {"nodes": [{"id": "a", "moduleId": "anae.gain"},
                                   {"id": "b", "moduleId": "anae.mixer"}],
                         "connections": [{"id": "a-wire", "from": {"nodeId": "a"},
                                          "to": {"nodeId": "b", "portId": "in1"}}]}}
        with patch.object(review, "_render", side_effect=[audio([100]*100), audio([50]*100)]):
            info = review.review(None, doc, {}, branches=True)
        self.assertEqual(info["differences"], {"a-wire": -6.0})
        self.assertNotIn("差分", review.describe(info))

    def test_non_gain_and_shared_mixer_inputs(self):
        graph = {"nodes": [{"id": "res", "moduleId": "anae.modal-resonator"},
                           {"id": "mix", "moduleId": "anae.mixer"}],
                 "connections": [{"id": key, "from": {"nodeId": "res"},
                                  "to": {"nodeId": "mix", "portId": key}}
                                 for key in ["in1", "in2"]]}
        self.assertEqual(list(review._branches(graph)), [("res","in1"), ("res","in2")])

    def test_revision_rejection_reasons(self):
        for candidate, reason in (
            (None, "未能完成"),
            ({"peak": 0}, "静音"),
            ({"peak": 1, "full_scale": True}, "削波风险"),
        ):
            with self.subTest(reason=reason):
                self.assertIn(reason, review.revision_rejection({}, candidate))

    def test_separate_bursts_in_one_stage(self):
        from anae_agent.phase_review import stages

        def measured(samples):
            pcm, info = review.measure(audio(samples))
            info["phases"] = stages(pcm, None)
            return info

        hit = [500, -500]*2400
        gap = [0]*9600
        original = measured(hit + gap + hit)
        merged = measured(hit*4)
        self.assertFalse(review.loses_stage(original, merged))
        self.assertTrue(review.loses_activity(original, merged))
        self.assertIn("分离", review.revision_rejection(original, merged))
        self.assertEqual("", review.revision_rejection(original, original))
        self.assertTrue(review.loses_activity(original, measured(hit + gap + [0]*4800)))
        self.assertFalse(review.loses_activity(original, measured(hit + gap[480:] + hit + [0]*480)))

    def test_stage_loss(self):
        from anae_agent.phase_review import stages
        a = {"phases": stages([2000]*96000, None)}
        b = {"phases": stages([2000]*48000+[0]*48000, None)}
        self.assertTrue(review.loses_stage(a, b))
        self.assertFalse(review.loses_stage(b, a))

    def test_expired_burst(self):
        nodes = [{"nodeId": "n", "moduleId": "anae.noise-burst", "parameters": {"duration": .01}},
                 {"nodeId": "g", "moduleId": "anae.gain", "envelopes": {"gain": [
                     {"timeSeconds": 0, "value": 0}, {"timeSeconds": .4, "value": 0},
                     {"timeSeconds": .42, "value": .5}]}}]
        edges = [{"from": {"nodeId": a}, "to": {"nodeId": b}} for a,b in [("n","g"),("g","m")]]
        with self.assertRaises(soundplan.SoundPlanError):
            plan_preflight._check_expired_burst({"nodes": nodes}, edges, 0)
        nodes[-1]["envelopes"]["gain"][1]["timeSeconds"] = .002
        plan_preflight._check_expired_burst({"nodes": nodes}, edges, 0)



class PhaseTests(unittest.TestCase):
    def test_stage_levels(self):
        from anae_agent.phase_review import stages
        stages_input = [{"stageId": str(i), "startSeconds": i, "endSeconds": i + 1}
                        for i in range(4)]
        measured = stages([1000]*48000 + [100]*48000 + [0]*24000, {"timeline": stages_input})
        self.assertEqual(len(measured), 3)
        self.assertAlmostEqual(measured[0]["rmsDbfs"] - measured[1]["rmsDbfs"], 20)
        self.assertEqual(measured[2]["seconds"], [2, 2.5])
        self.assertIsNone(measured[2]["crestDb"])
        self.assertEqual(len(stages([0]*144000, None)), 3)
