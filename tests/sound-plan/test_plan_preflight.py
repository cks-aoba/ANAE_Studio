import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services/anae-api"))
sys.path.insert(0, str(ROOT / "packages/anae-core/python"))
from anae_agent import plan_preflight, soundplan

CATALOG = json.loads((ROOT / "packages/anae-core/python/anae_sdk/module-catalog.json").read_text("utf8"))


def pts(*pairs):
    return [{"timeSeconds": t, "value": v} for t, v in pairs]


def candidate(points):
    def node(key, kind, **parameters):
        return dict(nodeId=key, moduleId="anae." + kind, moduleVersion="0.1.0",
                    parameters=parameters)

    def edge(a, b, port):
        return {"connectionId": a + "-to-" + b, "from": dict(nodeId=a, portId="audioOut"),
                "to": dict(nodeId=b, portId=port)}

    gain = node("level", "gain", gain=0.4)
    gain["envelopes"] = dict(gain=points)
    return dict(schemaVersion="1.0", intent=dict(summary="Delayed entry", designType="oneshot",
                durationSeconds=1.0, sources=["tone"]),
                layers=[dict(layerId="voice", name="Voice", role="tone",
                             time=dict(startSeconds=0.5, durationSeconds=0.5, loop=False),
                             nodes=[node("osc", "sine", frequency=400), gain])],
                sharedNodes=[node("mix", "mixer", inputs=2)],
                connections=[edge("osc", "level", "audioIn"), edge("level", "mix", "in1")],
                output=dict(nodeId="mix", portId="audioOut"))


class Preflight(unittest.TestCase):
    def corrected(self, body):
        original = deepcopy(body)
        result = plan_preflight.validate_generated(body, catalog=CATALOG, graph={"nodes": []})
        self.assertEqual(body, original)
        operations = soundplan.plan_operations(result, CATALOG)
        return next(op["points"] for op in operations if op["type"] == "envelope.set")

    def test_static_leak_and_early_ramp(self):
        expected = pts((0, 0), (0.5, 0), (0.6, 0.3))
        for points in (expected, expected[1:], expected[::2]):
            self.assertEqual(self.corrected(candidate(points)), expected)

    def test_explicit_preroll(self):
        points = pts((0, 0), (0.2, 0.1), (0.6, 0.3))
        self.assertEqual(self.corrected(candidate(points)), points)

    def test_immediate_attack(self):
        points = pts((0, 0), (0.6, 0.3))
        body = candidate(points)
        body["layers"][0]["time"]["startSeconds"] = 0
        self.assertEqual(self.corrected(body), points)

    def test_branch_not_rewritten(self):
        body = candidate(pts((0, 0), (0.6, 0.3)))
        body["connections"].append({"connectionId": "direct",
            "from": {"nodeId": "osc", "portId": "audioOut"},
            "to": {"nodeId": "mix", "portId": "in2"}})
        self.assertIsNone(plan_preflight._terminal_gain(body["layers"][0]["nodes"],
                                                      body["connections"]))

    def test_no_silent_truncation(self):
        body = candidate(pts((0, 0), *((0.6 + i / 100, 0.2) for i in range(31))))
        soundplan.validate_plan(body, catalog=CATALOG, graph={"nodes": []})
        with self.assertRaises(soundplan.SoundPlanError):
            self.corrected(body)

    def test_capability_digest_uses_active_catalog(self):
        self.assertIn("anae.gain.modulationIn", plan_preflight.capabilities(CATALOG))
        self.assertNotIn("anae.gain.modulationIn", plan_preflight.capabilities([]))

class Routing(unittest.TestCase):
    def test_fanin(self):
        raw = candidate(pts((0, 0), (.5, 0), (.55, .4)))
        extra = deepcopy(raw["layers"][0]["nodes"][0])
        extra["nodeId"] = "another"
        raw["layers"][0]["nodes"].append(extra)
        edge = deepcopy(raw["connections"][0])
        edge["connectionId"] = "second"
        edge["from"]["nodeId"] = "another"
        raw["connections"].append(edge)
        with self.assertRaises(soundplan.SoundPlanError):
            soundplan.validate_plan(raw, catalog=CATALOG)
        plan = plan_preflight.validate_generated(raw, catalog=CATALOG, graph={})
        targets = [(e["to"]["nodeId"], e["to"]["portId"]) for e in plan["connections"]]
        self.assertEqual(len(targets), len(set(targets)))
        self.assertEqual(len(plan["sharedNodes"]), 2)
        self.assertEqual(raw["connections"][0]["to"]["nodeId"], "level")
        raw["connections"][-1]["from"]["nodeId"] = "osc"
        with self.assertRaises(soundplan.SoundPlanError):
            plan_preflight.validate_generated(raw, catalog=CATALOG, graph={})

    def test_scheduled_burst(self):
        raw = candidate(pts((0, 0), (.5, 0), (.55, .4)))
        nodes = raw["layers"][0]["nodes"]
        nodes[0].update(moduleId="anae.noise-burst", parameters={"duration": .02})
        nodes.append(dict(nodeId="clock", moduleId="anae.event-source", moduleVersion="0.1.0",
                          parameters=dict(atSeconds=.5, intervalSeconds=.2, count=2)))
        raw["connections"].append({"connectionId": "fire",
            "from": dict(nodeId="clock", portId="eventOut"),
            "to": dict(nodeId="osc", portId="trigger")})
        with self.assertRaises(soundplan.SoundPlanError):
            soundplan.validate_plan(raw, catalog=CATALOG)
        result = plan_preflight.validate_generated(raw, catalog=CATALOG, graph={})
        release = next(n for n in result["sharedNodes"] if n["moduleId"] == "anae.event-source")
        self.assertAlmostEqual(release["parameters"]["atSeconds"], .52)
        self.assertEqual(release["parameters"]["count"], 2)
        self.assertEqual(result["layers"][0]["nodes"][0]["moduleId"], "anae.white-noise")
        raw["connections"][-1]["to"]["portId"] = "invented"
        with self.assertRaises(soundplan.SoundPlanError):
            plan_preflight.validate_generated(raw, catalog=CATALOG, graph={})


    def test_delayed_excitation(self):
        raw = candidate(pts((.5, 0), (.51, .5), (.6, 0)))
        raw["layers"][0]["nodes"][0].update(moduleId="anae.noise-burst",
                                             parameters={"duration": .02})
        plan = plan_preflight.validate_generated(raw, catalog=CATALOG, graph={})
        clocks = [n["parameters"]["atSeconds"] for n in plan["sharedNodes"]
                  if n["moduleId"] == "anae.event-source"]
        self.assertEqual(clocks, [.5, .52])
        self.assertEqual(plan["layers"][0]["nodes"][1]["envelopes"]["gain"][0]["timeSeconds"], 0)
        self.assertEqual(raw["layers"][0]["nodes"][0]["moduleId"], "anae.noise-burst")
        raw["layers"][0]["nodes"][1]["envelopes"]["gain"] = pts((0, .5), (.1, 0))
        unchanged = plan_preflight.validate_generated(raw, catalog=CATALOG, graph={})
        self.assertEqual(unchanged["layers"][0]["nodes"][0]["moduleId"], "anae.noise-burst")


class UnbuiltLayerTests(unittest.TestCase):
    def test_empty_layer_can_be_marked_unsupported(self):
        plan = {"schemaVersion":"1.0", "intent":{"summary":"test",
                "designType":"oneshot", "durationSeconds":4},
                "layers":[{"layerId":"unbuilt", "name":"test", "role":"unresolved"}],
                "connections":[], "output":None}
        canonical = plan_preflight.validate_generated(plan, catalog=CATALOG, graph={})
        self.assertFalse(canonical["layers"][0].get("nodes"))
