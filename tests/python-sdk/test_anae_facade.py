"""Tests for the bpy-style ``anae`` script facade (M2.5-11).

The facade is additive: editing runs on the accepted Core/SDK and needs no
native DLL; render/analyze/export assertions skip cleanly when the DLL is not
built. One test rebuilds the same graph through the lower-level ``anae_sdk``
commands and requires byte-identical WAV output, proving the facade is only a
front-end and not a second audio path.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import support

import anae
from anae import (
    AneDeveloperError,
    EditContextError,
    InvalidGraph,
    InvalidSchema,
    Project,
    UnknownModule,
    UnknownParameter,
    UnsupportedCapability,
)
from anae_sdk import unwrap

FACADE_RENDER = {"duration": 0.05, "sample_rate": 48000,
                 "sample_rate_alias": 48000, "channels": 1}


def _reference_edit(project: Project):
    """The reference graph from the card (short names, aliases, modulation)."""

    with project.edit() as graph:
        noise = graph.add("noise.white")
        lowpass = graph.add("filter.lowpass", cutoff=1200)
        gain = graph.add("gain", value=0.5)
        lfo = graph.add("lfo", rate=0.9)
        graph.connect(noise, lowpass)
        graph.connect(lowpass, gain)
        graph.connect(lfo, gain.modulation)
        graph.output(gain)
        return noise, lowpass, gain, lfo


def _low_level_reference(sdk) -> object:
    """The same graph through the accepted low-level command API."""

    session = unwrap(sdk.create_project("reference", seed=42))
    defaults = {definition["id"]: definition for definition in support.MODULE_CATALOG}

    def parameters(module_id: str, provided: dict) -> dict:
        definition = defaults[module_id]
        values = {parameter["id"]: parameter.get("default")
                  for parameter in definition.get("parameters") or []}
        values.update(provided)
        return values

    unwrap(session.apply_operations([
        {"type": "node.add", "node": {
            "id": "white-noise", "moduleId": "anae.white-noise",
            "moduleVersion": "0.1.0", "layerId": "main", "parameters": {}}},
        {"type": "node.add", "node": {
            "id": "lowpass", "moduleId": "anae.lowpass", "moduleVersion": "0.1.0",
            "layerId": "main", "parameters": parameters(
                "anae.lowpass", {"frequency": 1200, "resonance": 0})}},
        {"type": "node.add", "node": {
            "id": "gain", "moduleId": "anae.gain", "moduleVersion": "0.1.0",
            "layerId": "main", "parameters": parameters("anae.gain", {"gain": 0.5})}},
        {"type": "node.add", "node": {
            "id": "lfo", "moduleId": "anae.lfo", "moduleVersion": "0.1.0",
            "layerId": "main", "parameters": parameters(
                "anae.lfo", {"rate": 0.9, "depth": 0.5})}},
        {"type": "connection.add", "connection": {
            "id": "white-noise-lowpass",
            "from": {"nodeId": "white-noise", "portId": "audioOut"},
            "to": {"nodeId": "lowpass", "portId": "audioIn"}}},
        {"type": "connection.add", "connection": {
            "id": "lowpass-gain",
            "from": {"nodeId": "lowpass", "portId": "audioOut"},
            "to": {"nodeId": "gain", "portId": "audioIn"}}},
        {"type": "connection.add", "connection": {
            "id": "lfo-gain",
            "from": {"nodeId": "lfo", "portId": "controlOut"},
            "to": {"nodeId": "gain", "portId": "modulationIn"}}},
        {"type": "output.set", "output": {"nodeId": "gain", "portId": "audioOut"}},
    ], command_id="reference"))
    return session


class EditingTests(unittest.TestCase):
    def test_reference_example_edits_one_revision(self):
        project = Project()
        self.addCleanup(project.close)
        noise, lowpass, gain, lfo = _reference_edit(project)
        self.assertEqual(project.graph_revision, 1)
        self.assertEqual(len(project.graph), 4)
        self.assertEqual(project.graph["white-noise"].module, "anae.white-noise@0.1.0")
        self.assertEqual(gain.parameters["gain"], 0.5)
        self.assertEqual(lowpass.parameters["frequency"], 1200)
        self.assertEqual(lfo.parameters["depth"], 0.5)
        self.assertEqual(project.graph["gain"].parameters["gain"], 0.5)
        self.assertEqual(len(project.graph.connections), 3)
        self.assertEqual(project.graph.output,
                         {"nodeId": "gain", "portId": "audioOut"})
        self.assertEqual(noise.id, "white-noise")

    def test_edit_is_atomic_and_one_revision(self):
        project = Project()
        self.addCleanup(project.close)
        before = project.revision
        with project.edit() as graph:
            graph.add("gain")
            graph.add("gain")
            graph.add("gain")
        self.assertEqual(project.graph_revision, before.graph_revision + 1)
        self.assertEqual(len(project.graph), 3)

    def test_exception_discards_the_whole_edit(self):
        project = Project()
        self.addCleanup(project.close)
        before = project.revision
        with self.assertRaises(RuntimeError):
            with project.edit() as graph:
                graph.add("sine", frequency=220)
                raise RuntimeError("user code failed")
        self.assertEqual(project.revision, before)
        self.assertEqual(len(project.graph), 0)

    def test_graph_is_closed_after_the_block(self):
        project = Project()
        self.addCleanup(project.close)
        with project.edit() as graph:
            graph.add("gain")
        with self.assertRaises(EditContextError):
            graph.add("gain")

    def test_nested_edit_is_rejected(self):
        project = Project()
        self.addCleanup(project.close)
        with project.edit():
            with self.assertRaises(EditContextError):
                with project.edit():
                    pass

    def test_remove_existing_nodes_and_connections_by_id(self):
        project = Project()
        self.addCleanup(project.close)
        with project.edit() as graph:
            source = graph.add("sine", id="source")
            gain = graph.add("gain", id="amplifier")
            connection = graph.connect(source, gain, id="source-amplifier")
            other = graph.add("gain", id="other")
            graph.connect(source, other, id="source-other")
            graph.output(gain)
        with project.edit() as graph:
            graph.remove("source-amplifier")
        self.assertEqual(len(project.graph.connections), 1)
        self.assertEqual(len(project.graph), 3)
        with project.edit() as graph:
            graph.remove("source")
        self.assertEqual([node.id for node in project.graph], ["amplifier", "other"])
        self.assertEqual(len(project.graph.connections), 0)
        self.assertEqual(project.graph.output, {"nodeId": "amplifier", "portId": "audioOut"})

    def test_parameter_handles_inside_edit(self):
        project = Project()
        self.addCleanup(project.close)
        with project.edit() as graph:
            gain = graph.add("gain")
            gain.set_parameter("gain", 0.25)
            gain.params["gain"] = 0.3
            gain["gain"] = 0.4
            graph.set_parameter(gain, "gain", 0.45)
            sine = graph.add("sine")
            sine.params.frequency = 330
        stored = project.graph["gain"].parameters["gain"]
        self.assertEqual(stored, 0.45)
        self.assertEqual(project.graph["sine"].parameters["frequency"], 330)

    def test_two_projects_are_isolated(self):
        first, second = Project(), Project()
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        with first.edit() as graph:
            graph.add("sine", frequency=220)
        with second.edit() as graph:
            graph.add("sine", frequency=440)
        self.assertEqual(len(first.graph), 1)
        self.assertEqual(len(second.graph), 1)
        self.assertEqual(first.graph["sine"].parameters["frequency"], 220)
        self.assertEqual(second.graph["sine"].parameters["frequency"], 440)


class CatalogAndAliasTests(unittest.TestCase):
    def test_short_names_and_versions(self):
        catalog = anae.default_catalog()
        self.assertEqual(len(catalog), 28)
        self.assertEqual(catalog.resolve("noise.white").key, "anae.white-noise@0.1.0")
        self.assertEqual(catalog.resolve("filter.lowpass").key, "anae.lowpass@0.1.0")
        self.assertEqual(catalog.resolve("gain").key, "anae.gain@0.1.0")
        self.assertEqual(catalog.resolve("lfo").key, "anae.lfo@0.1.0")
        self.assertEqual(catalog.resolve("sample.player").version, "0.2.0")
        self.assertEqual(catalog.resolve("anae.sample-player@0.1.0").version, "0.1.0")
        self.assertEqual(catalog.resolve("anae.sine").key, "anae.sine@0.1.0")
        self.assertGreaterEqual(len(catalog.find(kind="control")), 1)
        self.assertTrue(catalog.find("filter"))

    def test_unknown_module_is_clear(self):
        project = Project()
        self.addCleanup(project.close)
        with self.assertRaises(UnknownModule):
            with project.edit() as graph:
                graph.add("noise.purple")
        self.assertEqual(project.graph_revision, 0)

    def test_parameter_aliases_and_camel_case(self):
        project = Project()
        self.addCleanup(project.close)
        with project.edit() as graph:
            lowpass = graph.add("filter.lowpass", cutoff=900)
            delay = graph.add("delay", time_ms=25, feedback=0.2, wet=0.4)
        self.assertEqual(lowpass.parameters["frequency"], 900)
        self.assertEqual(delay.parameters["timeMs"], 25)
        self.assertEqual(delay.parameters["feedback"], 0.2)

    def test_parameter_validation_before_commit(self):
        project = Project()
        self.addCleanup(project.close)
        with self.assertRaises(UnknownParameter):
            with project.edit() as graph:
                graph.add("gain", nope=1)
        with self.assertRaises(InvalidGraph):
            with project.edit() as graph:
                graph.add("filter.lowpass", cutoff=999999)
        with self.assertRaises(InvalidGraph):
            with project.edit() as graph:
                graph.add("sine", frequency="high")
        self.assertEqual(project.graph_revision, 0)


class PortInferenceTests(unittest.TestCase):
    def test_audio_control_and_event_inference(self):
        project = Project()
        self.addCleanup(project.close)
        with project.edit() as graph:
            noise = graph.add("noise.white")
            lowpass = graph.add("filter.lowpass")
            gain = graph.add("gain")
            lfo = graph.add("lfo")
            event = graph.add("event.source")
            gate = graph.add("gate")
            graph.connect(noise, lowpass)
            graph.connect(lowpass, gain)
            graph.connect(lfo, gain)
            graph.connect(event, gate)
            graph.connect(event, gate.close)
        connections = {item["id"]: item for item in project.graph.connections}
        audio = connections["white-noise-lowpass"]
        self.assertEqual(audio["to"]["portId"], "audioIn")
        modulation = connections["lfo-gain"]
        self.assertEqual(modulation["from"]["portId"], "controlOut")
        self.assertEqual(modulation["to"]["portId"], "modulationIn")
        trigger = connections["event-source-gate"]
        self.assertEqual(trigger["from"]["portId"], "eventOut")
        self.assertEqual(trigger["to"]["portId"], "open")
        close = connections["event-source-gate-2"]
        self.assertEqual(close["to"]["portId"], "close")

    def test_invalid_connection_kind_is_rejected(self):
        project = Project()
        self.addCleanup(project.close)
        with self.assertRaises(InvalidGraph):
            with project.edit() as graph:
                lfo = graph.add("lfo")
                lowpass = graph.add("filter.lowpass")
                graph.connect(lfo, lowpass)


class ExecutionTests(unittest.TestCase):
    def test_render_analysis_and_export(self):
        if not support.HAS_LIBRARY:
            self.skipTest("native engine library is not built")
        project = Project()
        self.addCleanup(project.close)
        _reference_edit(project)
        audio = project.render(duration=FACADE_RENDER["duration"],
                               sample_rate=FACADE_RENDER["sample_rate"])
        self.assertEqual(audio.frames,
                         int(FACADE_RENDER["duration"] * FACADE_RENDER["sample_rate"]))
        self.assertEqual(audio.channels, 1)
        self.assertEqual(audio.render_allocations, 0)
        self.assertEqual(audio.revision.graph_revision, 1)
        self.assertGreater(len(audio.to_wav()), 44)
        self.assertTrue(audio.to_wav().startswith(b"RIFF"))
        analysis = audio.analyze()
        self.assertGreater(analysis.peak, 0.0)
        self.assertGreater(analysis.rms, 0.0)
        self.assertEqual(analysis.frame_count, audio.frames)
        self.assertEqual(audio.to_wav(), project.render(
            duration=FACADE_RENDER["duration"], sample_rate=FACADE_RENDER["sample_rate"]).to_wav())

    def test_render_matches_low_level_sdk_wav(self):
        if not support.HAS_LIBRARY:
            self.skipTest("native engine library is not built")
        facade = Project(catalog=anae.Catalog(support.MODULE_CATALOG))
        self.addCleanup(facade.close)
        _reference_edit(facade)
        facade_audio = facade.render(duration=FACADE_RENDER["duration"],
                                     sample_rate=FACADE_RENDER["sample_rate"])
        sdk = support.new_sdk()
        self.addCleanup(sdk.close)
        session = _low_level_reference(sdk)
        low_level = unwrap(session.render(
            duration_seconds=FACADE_RENDER["duration"],
            sample_rate=FACADE_RENDER["sample_rate"], block_frames=128,
            channels=1, seed=42))
        self.assertEqual(facade_audio.to_wav(), low_level["wav"])
        self.assertEqual(facade_audio.wav_sha256, low_level["wavSha256"])

    def test_save_open_anae_roundtrip(self):
        project = Project()
        self.addCleanup(project.close)
        _reference_edit(project)
        target = Path(support.REPO_ROOT) / "work" / "m2-5-sdk-facade" / "roundtrip.anae"
        target.parent.mkdir(parents=True, exist_ok=True)
        info = project.save(target)
        self.assertTrue(info.path.exists())
        self.assertEqual(info.revision.graph_revision, 1)

        reopened = anae.open(target)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.graph_revision, 1)
        self.assertEqual([node.id for node in reopened.graph],
                         [node.id for node in project.graph])
        self.assertEqual(reopened.graph.output, project.graph.output)
        if support.HAS_LIBRARY:
            first = project.render(duration=0.02, sample_rate=48000)
            second = reopened.render(duration=0.02, sample_rate=48000)
            self.assertEqual(first.to_wav(), second.to_wav())

    def test_undo_returns_to_the_previous_graph(self):
        project = Project()
        self.addCleanup(project.close)
        with project.edit() as graph:
            graph.add("gain")
        before_undo = project.revision
        revision = project.undo()
        self.assertEqual(revision.graph_revision, before_undo.graph_revision + 1)
        self.assertEqual(len(project.graph), 0)

    def test_events_page_and_cursor(self):
        project = Project()
        self.addCleanup(project.close)
        with project.edit() as graph:
            graph.add("gain")
        events = project.events.read(0)
        self.assertTrue(events)
        types = [event.type for event in events]
        self.assertIn("graph.committed", types)
        self.assertTrue(all(event.sequence > 0 for event in events))
        cursor = project.events.last_sequence
        self.assertEqual(project.events.read(cursor), [])
        with project.edit() as graph:
            graph.add("sine")
        resumed = project.events.read(cursor)
        self.assertEqual(len(resumed), 1)
        self.assertEqual(resumed[0].type, "graph.committed")


class ExtendedFacadeTests(unittest.TestCase):
    def test_trigger_and_export(self):
        project = Project()
        self.addCleanup(project.close)
        with project.edit() as graph:
            source = graph.add("sine", frequency=220)
            gain = graph.add("gain")
            gate = graph.add("gate")
            graph.connect(source, gate)
            graph.connect(gate, gain)
            graph.output(gain)
            graph.trigger(gate.open, 0.05, id="open")
            graph.trigger(gate.close, 0.25, id="close")
        timeline = project.graph.timeline
        self.assertEqual([event["id"] for event in timeline], ["open", "close"])
        self.assertEqual(timeline[0]["target"], {"nodeId": "gate", "portId": "open"})
        if not support.HAS_LIBRARY:
            return
        target = Path(support.REPO_ROOT) / "work" / "m2-5-sdk-facade" / "trigger.wav"
        info = project.export(target, duration=0.3)
        self.assertTrue(info.path.exists())
        self.assertGreater(info.bytes, 44)
        self.assertEqual(len(info.sha256), 64)

    def test_expected_revision_conflict_is_a_domain_error(self):
        project = Project()
        self.addCleanup(project.close)
        before = project.revision
        stale = before.graph_revision + 5
        with self.assertRaises(anae.RevisionConflict):
            with project.edit(expected_revision=stale) as graph:
                graph.add("gain")
        self.assertEqual(project.revision, before)

    def test_missing_native_library_is_actionable(self):
        project = Project(library_path=str(
            Path(support.REPO_ROOT) / "work" / "definitely-missing" / "anae-native.dll"))
        self.addCleanup(project.close)
        with project.edit() as graph:
            sine = graph.add("sine")
            gain = graph.add("gain")
            graph.connect(sine, gain)
            graph.output(gain)
        with self.assertRaises(anae.NativeUnavailable) as caught:
            project.render(duration=0.01)
        self.assertIn("build.ps1", str(caught.exception))


class CodeViewTests(unittest.TestCase):
    def _reference(self) -> Project:
        project = Project()
        with project.edit() as graph:
            noise = graph.add("noise.white")
            lowpass = graph.add("filter.lowpass", cutoff=1200)
            gain = graph.add("gain", value=0.5)
            lfo = graph.add("lfo", rate=0.9)
            gate = graph.add("gate")
            graph.connect(noise, lowpass)
            graph.connect(lowpass, gain)
            graph.connect(lfo, gain.modulation)
            graph.connect(gate, gain) if False else None
            graph.connect(noise, gate)
            graph.output(gain)
            graph.trigger(gate.open, 0.05, id="open")
            graph.trigger(gate.close, 0.25, id="close")
        return project

    def test_generated_code_is_readable(self):
        project = self._reference()
        self.addCleanup(project.close)
        code = project.to_code()
        self.assertIn("import anae", code)
        self.assertIn("project = anae.Project(", code)
        self.assertIn("with project.edit() as graph:", code)
        self.assertIn("graph.add('noise.white'", code)
        self.assertIn("graph.add('filter.lowpass', id='lowpass', frequency=1200)", code)
        self.assertIn("graph.add('gain', id='gain', gain=0.5)", code)
        self.assertIn("graph.connect(", code)
        self.assertIn("graph.output(gain)", code)
        self.assertIn("graph.trigger(gate.open, 0.05, id='open')", code)

    def test_graph_code_roundtrip(self):
        project = self._reference()
        self.addCleanup(project.close)
        rebuilt = anae.from_code(project.to_code())
        self.addCleanup(rebuilt.close)
        self.assertEqual(project.session.read_graph(), rebuilt.session.read_graph())
        self.assertEqual(rebuilt.graph_revision, project.graph_revision)

    def test_roundtrip_wav_is_identical(self):
        if not support.HAS_LIBRARY:
            self.skipTest("native engine library is not built")
        project = self._reference()
        self.addCleanup(project.close)
        rebuilt = anae.from_code(project.code)
        self.addCleanup(rebuilt.close)
        first = project.render(duration=0.05, sample_rate=48000)
        second = rebuilt.render(duration=0.05, sample_rate=48000)
        self.assertEqual(first.to_wav(), second.to_wav())
        self.assertEqual(first.wav_sha256, second.wav_sha256)

    def test_loop_code_expands_into_nodes(self):
        source = """import anae
project = anae.Project(graph_id="loop-demo")
with project.edit() as graph:
    mixer = graph.add("mixer", id="mix", inputs=3)
    gain = graph.add("gain", id="out", gain=0.5)
    graph.connect(mixer, gain)
    graph.output(gain)
    for index in range(3):
        osc = graph.add("sine", id=f"osc{index}", frequency=110 * (index + 1))
        graph.connect(osc, mixer, target_port=f"in{index + 1}")
"""
        project = anae.from_code(source)
        self.addCleanup(project.close)
        ids = [node.id for node in project.graph]
        self.assertEqual(ids, ["mix", "out", "osc0", "osc1", "osc2"])
        generated = project.to_code()
        self.assertNotIn("for ", generated)
        self.assertEqual(generated.count("graph.add('sine'"), 3)

    def test_parameter_assignment_inside_code(self):
        source = """import anae
project = anae.Project(graph_id="param-edit")
with project.edit() as graph:
    gain = graph.add("gain", id="gain", gain=0.2)
    gain.params.gain = 0.45
    graph.output(gain)
"""
        project = anae.from_code(source)
        self.addCleanup(project.close)
        self.assertEqual(project.graph["gain"].parameters["gain"], 0.45)

    def test_unsafe_code_is_rejected(self):
        unsafe = [
            "import os\n",
            "open('x')\n",
            "while True:\n    pass\n",
            "project.save('x')\n",
            "value = ().__class__\n",
            "eval('1 + 1')\n",
            "from anae import Session\n",
        ]
        for source in unsafe:
            with self.assertRaises(InvalidSchema, msg=source):
                anae.validate_code(source)

    def test_v4_fixture_roundtrips_through_extracted_code(self):
        fixture = Path(support.REPO_ROOT) / "tests/fixtures/handoff/v4-pilot.soundgraph.json"
        project = anae.open(fixture)
        self.addCleanup(project.close)
        directory = Path(tempfile.mkdtemp(prefix="anae-v4-code-"))
        script = project.save_code(directory / "project.py")
        rebuilt = anae.from_code(script.read_text(encoding="utf-8"), base_dir=directory)
        self.addCleanup(rebuilt.close)
        original_graph = project.session.read_graph()
        rebuilt_graph = rebuilt.session.read_graph()
        original_graph.pop("revision", None)
        rebuilt_graph.pop("revision", None)
        self.assertEqual(original_graph, rebuilt_graph)
        self.assertEqual(rebuilt.subgraph_definitions, project.subgraph_definitions)
        self.assertEqual([sample.name for sample in rebuilt.samples],
                         [sample.name for sample in project.samples])
        original_document = project.session.read_document()
        rebuilt_document = rebuilt.session.read_document()
        self.assertEqual(rebuilt_document.get("layout"), original_document.get("layout"))
        self.assertEqual(rebuilt_document.get("nodeNames"),
                         original_document.get("nodeNames"))
        self.assertEqual(rebuilt_document.get("sampleBindings"),
                         original_document.get("sampleBindings"))
        if support.HAS_LIBRARY:
            self.assertEqual(project.render(duration=0.05).to_wav(),
                             rebuilt.render(duration=0.05).to_wav())

    def test_save_code_file(self):
        project = self._reference()
        self.addCleanup(project.close)
        target = Path(support.temp_dir(self, prefix="anae-save-code-")) / "roundtrip.py"
        project.save_code(target)
        rebuilt = anae.from_code(target.read_text(encoding="utf-8"))
        self.addCleanup(rebuilt.close)
        self.assertEqual(project.session.read_graph(), rebuilt.session.read_graph())


class SoundDesignExpressivenessTests(unittest.TestCase):
    def test_layers_envelopes_and_code_roundtrip(self):
        project = Project()
        self.addCleanup(project.close)
        with project.edit() as graph:
            tone = graph.add_layer("Tone", id="tone")
            source = graph.add("sine", layer=tone)
            gain = graph.add("gain", layer=tone)
            graph.connect(source, gain)
            graph.output(gain)
            source.envelope("frequency", [(0.0, 220.0), (0.5, 440.0)])
        layers = [layer["id"] for layer in project.session.read_graph()["layers"]]
        self.assertEqual(layers, ["main", "tone"])
        self.assertEqual(project.graph["sine"].envelopes,
                         {"frequency": [{"timeSeconds": 0.0, "value": 220.0},
                                        {"timeSeconds": 0.5, "value": 440.0}]})
        rebuilt = anae.from_code(project.code)
        self.addCleanup(rebuilt.close)
        self.assertEqual(rebuilt.session.read_graph(), project.session.read_graph())
        if support.HAS_LIBRARY:
            self.assertEqual(project.render(duration=0.05).to_wav(),
                             rebuilt.render(duration=0.05).to_wav())

    def test_sample_import_binding_and_code_roundtrip(self):
        directory = Path(support.temp_dir(self, prefix="anae-sample-code-"))
        wav = support.write_test_wav(directory / "tone.wav", seconds=0.1)
        project = Project()
        self.addCleanup(project.close)
        sample = project.add_sample(wav, name="tone.wav")
        self.assertEqual(sample.channels, 1)
        self.assertEqual(project.samples[0].asset_id, sample.asset_id)
        with project.edit() as graph:
            player = graph.add("sample.player", sample=sample)
            gain = graph.add("gain", id="sample-gain")
            graph.connect(player, gain)
            graph.output(gain)
        bindings = project.session.read_document()["sampleBindings"]
        self.assertEqual(bindings["sample-player"]["assetId"], sample.asset_id)
        script = project.save_code(directory / "project.py")
        rebuilt = anae.from_code(script.read_text(encoding="utf-8"), base_dir=directory)
        self.addCleanup(rebuilt.close)
        self.assertEqual(rebuilt.session.read_graph(), project.session.read_graph())
        self.assertEqual(rebuilt.session.read_document()["sampleBindings"],
                         project.session.read_document()["sampleBindings"])
        if support.HAS_LIBRARY:
            self.assertEqual(project.render(duration=0.1).wav_sha256,
                             rebuilt.render(duration=0.1).wav_sha256)

    def test_subgraph_builder_call_and_code_roundtrip(self):
        project = Project()
        self.addCleanup(project.close)
        pulse = project.subgraph("energy-pulse")
        with pulse.edit() as subgraph:
            osc = subgraph.add("sine")
            amp = subgraph.add("gain", gain=0.8)
            subgraph.connect(osc, amp)
            subgraph.output(amp)
            subgraph.expose(osc, "frequency", name="pitchHz", minimum=40,
                            maximum=2000, default=440)
            subgraph.expose(amp, "gain", name="intensity", minimum=0,
                            maximum=1, default=0.8)
        self.assertEqual(pulse.key, "anae.subgraph.energy-pulse@0.1.0")
        self.assertEqual(len(project.subgraph_definitions), 1)
        with project.edit() as graph:
            call = graph.add(pulse, id="pulse-a", pitchHz=660, intensity=0.4)
            pan = graph.add("pan", pan=-1)
            graph.connect(call, pan)
            graph.output(pan)
        self.assertEqual(project.graph["pulse-a"].parameters["pitchHz"], 660)
        rebuilt = anae.from_code(project.code)
        self.addCleanup(rebuilt.close)
        self.assertEqual(rebuilt.subgraph_definitions, project.subgraph_definitions)
        self.assertEqual(rebuilt.session.read_graph(), project.session.read_graph())
        if support.HAS_LIBRARY:
            self.assertEqual(project.render(duration=0.05).to_wav(),
                             rebuilt.render(duration=0.05).to_wav())

    def test_nested_subgraph_calls_and_public_parameters(self):
        project = Project()
        self.addCleanup(project.close)
        trim = project.subgraph("trim")
        with trim.edit() as subgraph:
            source = subgraph.add("sine")
            gain = subgraph.add("gain", gain=0.5)
            subgraph.connect(source, gain)
            subgraph.output(gain)
        wrapper = project.subgraph("wrapper")
        with wrapper.edit() as subgraph:
            call = subgraph.add(trim)
            gain = subgraph.add("gain", gain=0.9)
            subgraph.connect(call, gain)
            subgraph.output(gain)
        with project.edit() as graph:
            graph.output(graph.add(wrapper))
        rebuilt = anae.from_code(project.code)
        self.addCleanup(rebuilt.close)
        self.assertEqual(len(rebuilt.subgraph_definitions), 2)
        self.assertEqual(rebuilt.session.read_graph(), project.session.read_graph())


class CodeViewCapabilityGuardTests(unittest.TestCase):
    """The documented rejections must be explicit, never silent data loss."""

    def _project_with_document_patch(self, mutate):
        project = Project()
        self.addCleanup(project.close)
        with project.edit() as graph:
            osc = graph.add("sine")
            graph.output(osc)
        original = project.session.read_document

        def patched():
            document = original()
            mutate(document)
            return document

        project.session.read_document = patched
        return project

    def test_definition_schema_0_3_0_is_rejected_with_a_message(self):
        def mutate(document):
            document["subgraphDefinitions"] = [{
                "schemaVersion": "0.3.0",
                "id": "anae.subgraph.slot-demo",
                "version": "0.1.0",
                "nodes": [],
                "connections": [],
            }]

        project = self._project_with_document_patch(mutate)
        with self.assertRaises(UnsupportedCapability) as raised:
            project.to_code()
        self.assertIn("0.3.0", str(raised.exception))
        self.assertIn("sample slots", str(raised.exception))

    def test_locked_node_is_rejected_with_a_message(self):
        def mutate(document):
            document["graph"]["nodes"][0]["locked"] = True

        project = self._project_with_document_patch(mutate)
        with self.assertRaises(UnsupportedCapability) as raised:
            project.to_code()
        self.assertIn("locked", str(raised.exception))

    def test_locked_layer_is_rejected_with_a_message(self):
        def mutate(document):
            document["graph"]["layers"][0]["locked"] = True

        project = self._project_with_document_patch(mutate)
        with self.assertRaises(UnsupportedCapability) as raised:
            project.to_code()
        self.assertIn("locked", str(raised.exception))

    def test_non_main_first_layer_is_rejected_with_a_message(self):
        def mutate(document):
            document["graph"]["layers"][0]["id"] = "body"

        project = self._project_with_document_patch(mutate)
        with self.assertRaises(UnsupportedCapability) as raised:
            project.to_code()
        self.assertIn("main", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
