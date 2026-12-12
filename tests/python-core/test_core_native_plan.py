"""Prepared native plans (M2.5-05).

``anae_core.native_plan`` turns a real project into the ``anae-native-plan/1``
document the C++ engine consumes. These tests pin the contract in
``packages/native-engine/NATIVE_PLAN.md``: field shape, expanded graph, embedded
asset handles and the number reading shared with the rest of the Core.
"""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

import support

from anae_core import native_plan

SAMPLE_RATE = 48000
FRAMES = 24000


def minimal_project() -> dict:
    """A v4-shaped project with one sine through one gain."""

    graph = support.initial_graph()
    graph["nodes"] = [
        {"id": "tone", "moduleId": "anae.sine", "moduleVersion": "0.1.0",
         "layerId": support.LAYER, "parameters": {support.FREQUENCY: 220}},
        {"id": "level", "moduleId": "anae.gain", "moduleVersion": "0.1.0",
         "layerId": support.LAYER, "parameters": {support.GAIN: 0.5}},
    ]
    graph["connections"] = [
        {"id": "tone-level", "from": {"nodeId": "tone", "portId": "audioOut"},
         "to": {"nodeId": "level", "portId": "audioIn"}},
    ]
    graph["output"] = {"nodeId": "level", "portId": "audioOut"}
    return {
        "format": "anae-project",
        "fileVersion": 4,
        "graph": graph,
        "layout": {},
        "nodeNames": {},
        "sampleBindings": {},
        "assets": [],
        "subgraphDefinitions": [],
    }


def build(project: dict | None = None, **options) -> dict:
    settings = {"sampleRate": SAMPLE_RATE, "blockFrames": 128,
                "channels": 1, "durationSeconds": 0.5,
                "modules": support.module_catalog()}
    settings.update(options)
    return native_plan.build_native_plan(
        copy.deepcopy(project if project is not None else minimal_project()),
        settings,
    )


class PlanShapeTests(unittest.TestCase):
    def test_a_minimal_project_becomes_a_prepared_plan(self):
        result = build()
        self.assertTrue(result["ok"], result.get("error"))
        plan = result["value"]
        self.assertEqual(plan["schemaVersion"], "anae-native-plan/1")
        self.assertEqual(plan["sampleRate"], SAMPLE_RATE)
        self.assertEqual(plan["blockFrames"], 128)
        self.assertEqual(plan["channels"], 1)
        self.assertEqual(plan["frames"], 24000)
        self.assertEqual(plan["assets"], [])
        self.assertEqual([node["id"] for node in plan["graph"]["nodes"]], ["tone", "level"])

    def test_the_frame_count_rounds_the_duration(self):
        result = build(durationSeconds=0.25)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(result["value"]["frames"], round(0.25 * SAMPLE_RATE))

    def test_a_subgraph_call_is_expanded_before_the_plan_is_written(self):
        definition = {
            "schemaVersion": "0.2.0",
            "id": "anae.subgraph.m05-tone",
            "version": "0.1.0",
            "description": "Sine through a gain",
            "inputs": [],
            "outputs": [{"id": "audioOut", "kind": "audio",
                         "source": {"nodeId": "level", "portId": "audioOut"}}],
            "parameters": [],
            "nodes": [
                {"id": "osc", "moduleId": "anae.sine", "moduleVersion": "0.1.0",
                 "parameters": {"frequency": 330}},
                {"id": "level", "moduleId": "anae.gain", "moduleVersion": "0.1.0",
                 "parameters": {"gain": 0.4}},
            ],
            "connections": [{"id": "osc-level",
                             "from": {"nodeId": "osc", "portId": "audioOut"},
                             "to": {"nodeId": "level", "portId": "audioIn"}}],
        }
        project = minimal_project()
        project["subgraphDefinitions"] = [definition]
        project["graph"]["nodes"] = [{"id": "call", "moduleId": definition["id"],
                                      "moduleVersion": definition["version"],
                                      "layerId": support.LAYER, "parameters": {}}]
        project["graph"]["connections"] = []
        project["graph"]["output"] = {"nodeId": "call", "portId": "audioOut"}

        result = build(project)

        self.assertTrue(result["ok"], result.get("error"))
        nodes = result["value"]["graph"]["nodes"]
        self.assertEqual(len(nodes), 2)
        for node in nodes:
            self.assertFalse(node["moduleId"].startswith("anae.subgraph."))

    def test_an_invalid_project_is_rejected(self):
        project = minimal_project()
        project["graph"]["output"] = {"nodeId": "ghost", "portId": "audioOut"}
        result = build(project)
        self.assertFalse(result["ok"])


class PlanNumberTests(unittest.TestCase):
    def test_values_are_read_as_doubles(self):
        project = minimal_project()
        project["graph"]["nodes"][0]["parameters"][support.FREQUENCY] = 9007199254740993
        modules = support.module_catalog()
        for definition in modules:
            if definition["id"] == "anae.sine":
                definition["parameters"][0]["maximum"] = 1e20
        result = build(project, modules=modules)
        self.assertTrue(result["ok"], result.get("error"))
        frequencies = [node["parameters"]["frequency"]
                       for node in result["value"]["graph"]["nodes"]
                       if node["moduleId"] == "anae.sine"]
        self.assertEqual(frequencies, [9007199254740992])


class PlanFileTests(unittest.TestCase):
    def test_write_and_read_round_trip(self):
        result = build()
        self.assertTrue(result["ok"], result.get("error"))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            written = native_plan.write_native_plan(result["value"], path)
            self.assertTrue(written["ok"], written.get("error"))
            self.assertTrue(path.exists())
            reread = native_plan.read_native_plan(path)
            self.assertTrue(reread["ok"], reread.get("error"))
            self.assertEqual(reread["value"], result["value"])
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                             result["value"])

    def test_the_accepted_plan_fixtures_validate(self):
        fixtures = Path(__file__).resolve().parents[1] / "fixtures" / "native-plans"
        plans = sorted(fixtures.glob("*.json"))
        self.assertEqual([path.stem for path in plans],
                         ["events", "minimal", "sample-two-instances", "shared-modulation"])
        for path in plans:
            plan = json.loads(path.read_text(encoding="utf-8"))
            result = native_plan.validate_native_plan(plan, support.module_catalog())
            self.assertTrue(result["ok"], f"{path.name}: {result.get('error')}")


if __name__ == "__main__":
    unittest.main()
