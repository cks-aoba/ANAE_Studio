"""Regression tests for generated variable names in the Python code view.

M2.5-12a: ``_Names.unique`` counted only the seed it was given, so it neither
remembered the ``_2``/``_3`` suffixes it had already handed out nor reserved the
names the generated script binds for itself. Three valid projects therefore
generated code that could not rebuild the graph:

* a node with id ``graph`` overwrote the editing context (``AttributeError``);
* a node with id ``project`` overwrote the project handle (``InvalidSchema``);
* the ids ``a-b``, ``a_b`` and ``a_b_2`` received ``a_b``, ``a_b_2`` and
  ``a_b_2``, so one name was bound twice and the last connection became a
  self-connection (``InvalidGraph``).

Every case here starts from a project the public contract accepts (node ids match
``^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$``), generates the code view, executes it
again, and requires the SoundGraph, the output and the rendered WAV to come back
unchanged. Seeds that no valid document id can produce (whitespace, symbols,
Unicode, empty) are covered at the allocator level instead, because rejecting
them belongs to the document validator, not to this generator.

Acceptance: ``python -B -m unittest discover -s tests/python-sdk -v``.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

import support

import anae
from anae import InvalidSchema
from anae.code import _Names, _safe_identifier

#: Names the generated script binds itself; a node/layer/sample/subgraph
#: variable that reuses one of them breaks a later statement.
RESERVED_SCRIPT_NAMES = {
    "anae", "project", "graph", "subgraph",
    "__builtins__", "__import__", "eval", "exec", "open", "compile",
    "globals", "locals", "vars", "getattr", "setattr", "delattr", "input",
    "breakpoint", "help", "memoryview", "object", "type", "super",
}

#: Valid document ids grouped so that each group exercises one collision class.
NAME_FAMILIES = (
    ("script handles", ("graph", "project", "anae", "subgraph")),
    ("validator blocklist", ("input", "type", "open", "object")),
    ("python keywords", ("class", "import", "return", "None", "True")),
    ("leading digits", ("1osc", "2", "3d", "0")),
    ("normalized collisions", ("a-b", "a_b", "a.b")),
    ("suffix collision", ("a-b", "a_b", "a_b_2")),
    ("suffix collision twice", ("a_b", "a_b_2", "a_b_2_2", "a-b")),
    ("long names", ("x" * 128, "x" * 127, "x" * 126)),
    ("dotted and dashed", ("noise.main", "noise-main", "noise_main")),
    ("mixed", ("gain", "gain_2", "gain-2", "gain.2", "class", "graph")),
)


#: Calls whose result is bound to a generated document variable.
OBJECT_FACTORY_CALLS = {"add", "add_layer", "add_sample", "subgraph"}


def assignment_names(source: str) -> list[str]:
    """Names bound to a node, layer, sample or subgraph object in the script."""

    names: list[str] = []
    for statement in ast.walk(ast.parse(source)):
        if not isinstance(statement, ast.Assign) or not isinstance(statement.value, ast.Call):
            continue
        call = statement.value.func
        if isinstance(call, ast.Attribute) and call.attr in OBJECT_FACTORY_CALLS:
            names.extend(target.id for target in statement.targets
                         if isinstance(target, ast.Name))
    return names


class ProjectCodeViewCase(unittest.TestCase):
    """Shared helpers: build a chain project, then require an exact roundtrip."""

    def chain_project(self, ids: tuple[str, ...]) -> anae.Project:
        project = anae.Project(graph_id="code-view-names")
        self.addCleanup(project.close)
        with project.edit() as graph:
            previous = graph.add("noise.white", id=ids[0])
            for node_id in ids[1:]:
                node = graph.add("gain", id=node_id, gain=0.3)
                graph.connect(previous, node)
                previous = node
            graph.output(previous)
        return project

    def assert_roundtrip(self, project: anae.Project, *, duration: float = 0.05) -> None:
        source = project.code
        self.assertEqual(source, project.code,
                         "the code view must be deterministic for one document")
        anae.validate_code(source)
        rebuilt = anae.from_code(source)
        self.addCleanup(rebuilt.close)

        self.assertEqual(rebuilt.session.read_graph(), project.session.read_graph(),
                         "the rebuilt graph must equal the original SoundGraph")
        self.assertEqual(rebuilt.graph_revision, project.graph_revision)
        self.assertEqual(rebuilt.code, source,
                         "regenerating from the rebuilt project must give the same code")

        names = assignment_names(source)
        self.assertTrue(names, "the generated script binds no document objects")
        self.assertEqual(len(names), len(set(names)),
                         f"generated names are not unique: {names}")
        for name in names:
            self.assertNotIn(name, RESERVED_SCRIPT_NAMES,
                             f"generated name {name!r} shadows a script name")
            self.assertFalse(name.startswith("_"),
                             f"generated name {name!r} starts with an underscore")
        self.assertTrue(set(names).isdisjoint({"anae", "project", "graph", "subgraph"}))

        if not support.HAS_LIBRARY:
            return
        original = project.render(duration=duration, sample_rate=48000)
        copy = rebuilt.render(duration=duration, sample_rate=48000)
        self.assertEqual(original.to_wav(), copy.to_wav(),
                         "the rebuilt project must render the same WAV bytes")
        self.assertEqual(original.wav_sha256, copy.wav_sha256)


class ReportedCollisionTests(ProjectCodeViewCase):
    """The three failures recorded in docs/PROGRESS.md."""

    def test_node_named_graph_keeps_the_edit_context(self):
        project = self.chain_project(("graph", "g"))
        self.assertIn("graph_2 = graph.add('noise.white', id='graph')", project.code)
        self.assert_roundtrip(project)

    def test_node_named_project_keeps_the_project_handle(self):
        project = self.chain_project(("project", "g"))
        self.assertIn("project_2 = graph.add('noise.white', id='project')", project.code)
        self.assert_roundtrip(project)

    def test_suffix_of_converted_id_is_not_reissued(self):
        project = self.chain_project(("a-b", "a_b", "a_b_2"))
        source = project.code
        self.assertIn("a_b = graph.add('noise.white', id='a-b')", source)
        self.assertIn("a_b_2 = graph.add('gain', id='a_b'", source)
        self.assertIn("a_b_2_2 = graph.add('gain', id='a_b_2'", source)
        self.assertIn("graph.connect(a_b_2, a_b_2_2)", source)
        self.assert_roundtrip(project)


class DocumentIdAuditTests(ProjectCodeViewCase):
    """Valid document ids that stress the identifier rules."""

    def test_every_name_family_roundtrips(self):
        for label, ids in NAME_FAMILIES:
            with self.subTest(family=label):
                self.assert_roundtrip(self.chain_project(ids))

    def test_all_families_in_one_project(self):
        ids: list[str] = []
        for _, family in NAME_FAMILIES:
            for node_id in family:
                if node_id not in ids:
                    ids.append(node_id)
        self.assert_roundtrip(self.chain_project(tuple(ids)))

    def test_long_names_stay_readable_and_unique(self):
        project = self.chain_project(("x" * 128, "x" * 127, "x" * 126))
        names = assignment_names(project.code)
        self.assertEqual(len(names), 3)
        self.assertEqual(len(set(names)), 3)
        for name in names:
            self.assertLessEqual(len(name), 40, f"{name!r} was not shortened")

    def test_repeated_export_and_import_stays_stable(self):
        project = self.chain_project(("graph", "project", "a-b", "a_b", "a_b_2"))
        first = project.code
        second = anae.from_code(first)
        self.addCleanup(second.close)
        self.assertEqual(second.code, first)
        third = anae.from_code(second.code)
        self.addCleanup(third.close)
        self.assertEqual(third.code, first)
        self.assertEqual(third.session.read_graph(), project.session.read_graph())


class GeneratedObjectCollisionTests(ProjectCodeViewCase):
    """Node names that collide with layer, sample and subgraph variables."""

    def test_node_name_collides_with_layer_variable(self):
        project = anae.Project(graph_id="layer-name-clash")
        self.addCleanup(project.close)
        with project.edit() as graph:
            pad = graph.add_layer("Pad", id="pad")
            pad_layer_node = graph.add("noise.white", id="layer_pad")
            tone = graph.add("sine", id="tone", layer=pad)
            mixer = graph.add("mixer", id="mix")
            graph.connect(pad_layer_node, mixer, target_port="in1")
            graph.connect(tone, mixer, target_port="in2")
            graph.output(mixer)
        self.assertIn("layer_pad = graph.add_layer('Pad', id='pad')", project.code)
        self.assert_roundtrip(project)

    def test_node_name_collides_with_sample_variable(self):
        sample_path = Path(support.V4_REFERENCE_PATH)
        if not sample_path.exists():
            self.skipTest("the accepted v4 reference WAV fixture is missing")
        project = anae.Project(graph_id="sample-name-clash")
        self.addCleanup(project.close)
        sample = project.add_sample(sample_path, name="tone.wav")
        with project.edit() as graph:
            player = graph.add("sample.player", id="sample_tone", sample=sample)
            gain = graph.add("gain", id="gain")
            graph.connect(player, gain)
            graph.output(gain)
        directory = Path(support.temp_dir(self, prefix="anae-name-sample-"))
        script = project.save_code(directory / "project.py")
        rebuilt = anae.from_code(script.read_text(encoding="utf-8"), base_dir=directory)
        self.addCleanup(rebuilt.close)
        self.assertEqual(rebuilt.session.read_graph(), project.session.read_graph())
        self.assertEqual(rebuilt.session.read_document()["sampleBindings"],
                         project.session.read_document()["sampleBindings"])
        if support.HAS_LIBRARY:
            self.assertEqual(project.render(duration=0.1).wav_sha256,
                             rebuilt.render(duration=0.1).wav_sha256)

    def test_node_name_collides_with_subgraph_variable(self):
        project = anae.Project(graph_id="subgraph-name-clash")
        self.addCleanup(project.close)
        pulse = project.subgraph("pulse")
        with pulse.edit() as subgraph:
            osc = subgraph.add("sine")
            amp = subgraph.add("gain", gain=0.8)
            subgraph.connect(osc, amp)
            subgraph.output(amp)
        with project.edit() as graph:
            instance = graph.add(pulse, id="sub_pulse")
            gain = graph.add("gain", id="gain")
            graph.connect(instance, gain)
            graph.output(gain)
        self.assertIn("sub_pulse = project.subgraph('pulse'", project.code)
        self.assert_roundtrip(project)

    def test_definition_node_ids_collide_with_main_graph_ids(self):
        project = anae.Project(graph_id="definition-name-clash")
        self.addCleanup(project.close)
        inner = project.subgraph("inner")
        with inner.edit() as subgraph:
            osc = subgraph.add("sine", id="graph")
            amp = subgraph.add("gain", id="project", gain=0.5)
            subgraph.connect(osc, amp)
            subgraph.output(amp)
        with project.edit() as graph:
            instance = graph.add(inner, id="graph")
            gain = graph.add("gain", id="project")
            graph.connect(instance, gain)
            graph.output(gain)
        self.assert_roundtrip(project)


class SeedNormalizationTests(unittest.TestCase):
    """Allocator-level coverage for seeds no valid document id can produce."""

    def test_hostile_seeds_become_unique_identifiers(self):
        seeds = [
            "", " ", "   ", "-", "_", "-_-", "a b", "a/b", "a:b", "###",
            "鼓组", "нота", "é", "🎵", "a🎵b", "a" * 300,
            "class", "import", "None", "graph", "project", "anae", "input",
            "1osc", "0", "n_1osc", "a-b", "a_b", "a_b_2",
        ]
        names = _Names()
        allocated = [names.unique(seed) for seed in seeds]
        self.assertEqual(len(allocated), len(set(allocated)),
                         f"allocator handed out duplicates: {allocated}")
        for name in allocated:
            self.assertTrue(name.isidentifier(), f"{name!r} is not a Python identifier")
            self.assertFalse(name.startswith("_"), f"{name!r} starts with an underscore")
            self.assertNotIn(name, RESERVED_SCRIPT_NAMES)
            self.assertLessEqual(len(name), 40, f"{name!r} was not shortened")

    def test_allocator_is_deterministic(self):
        seeds = ["a-b", "a_b", "a_b_2", "graph", "project", "x" * 200]
        first = _Names()
        second = _Names()
        self.assertEqual([first.unique(seed) for seed in seeds],
                         [second.unique(seed) for seed in seeds])

    def test_suffix_search_skips_names_taken_later(self):
        names = _Names()
        self.assertEqual(names.unique("pad"), "pad")
        self.assertEqual(names.unique("pad"), "pad_2")
        self.assertEqual(names.unique("pad_2"), "pad_2_2")
        self.assertEqual(names.unique("pad_2_2"), "pad_2_2_2")

    def test_safe_identifier_keeps_letters_digits_and_underscores(self):
        self.assertEqual(_safe_identifier("noise.main"), "noise_main")
        self.assertEqual(_safe_identifier("a-b"), "a_b")
        self.assertEqual(_safe_identifier("1osc"), "n_1osc")
        self.assertEqual(_safe_identifier("class"), "class_")
        self.assertEqual(_safe_identifier("鼓组"), "鼓组")
        self.assertEqual(_safe_identifier("a b"), "a_b")
        self.assertEqual(_safe_identifier("  "), "node")

    def test_unicode_seeds_keep_readable_names(self):
        names = _Names()
        self.assertEqual(names.unique("鼓组"), "鼓组")
        self.assertEqual(names.unique("鼓组"), "鼓组_2")


class GeneratedKeywordAndPortTests(ProjectCodeViewCase):
    """Parameter and port names that cannot become Python keywords/attributes."""

    def test_reserved_parameter_names_travel_as_a_mapping(self):
        project = anae.Project(graph_id="reserved-parameters")
        self.addCleanup(project.close)
        pulse = project.subgraph("pulse")
        with pulse.edit() as subgraph:
            osc = subgraph.add("sine")
            amp = subgraph.add("gain", gain=0.5)
            subgraph.connect(osc, amp)
            subgraph.output(amp)
            subgraph.expose(osc, "frequency", name="id", minimum=40,
                            maximum=2000, default=440)
            subgraph.expose(amp, "gain", name="class", minimum=0, maximum=1,
                            default=0.5)
        with project.edit() as graph:
            instance = graph.add(pulse, id="pulse1",
                                 parameters={"id": 330, "class": 0.4})
            gain = graph.add("gain", id="out")
            graph.connect(instance, gain)
            graph.output(gain)
        self.assertIn("parameters={'id': 330, 'class': 0.4}", project.code)
        self.assert_roundtrip(project)

    def test_subgraph_event_port_supports_a_timeline_trigger(self):
        project = anae.Project(graph_id="event-port")
        self.addCleanup(project.close)
        pulse = project.subgraph("pulse")
        with pulse.edit() as subgraph:
            osc = subgraph.add("sine")
            gate = subgraph.add("gate")
            subgraph.connect(osc, gate)
            subgraph.output(gate)
            subgraph.input("evtIn", kind="event", targets=[(gate, "open")])
        with project.edit() as graph:
            instance = graph.add(pulse, id="pulse1")
            gain = graph.add("gain", id="out")
            graph.connect(instance, gain)
            graph.output(gain)
            graph.trigger(instance.evtIn, 0.05)
        self.assertIn("graph.trigger(pulse1.evtIn, 0.05", project.code)
        self.assert_roundtrip(project)

    def test_subgraph_control_port_roundtrips(self):
        project = anae.Project(graph_id="control-port")
        self.addCleanup(project.close)
        pulse = project.subgraph("pulse")
        with pulse.edit() as subgraph:
            osc = subgraph.add("sine")
            amp = subgraph.add("gain", gain=0.5)
            subgraph.connect(osc, amp)
            subgraph.output(amp)
            subgraph.input("depth", kind="control", targets=[(amp, "modulationIn")])
        with project.edit() as graph:
            instance = graph.add(pulse, id="pulse1")
            lfo = graph.add("lfo", id="lfo", rate=2)
            gain = graph.add("gain", id="out")
            graph.connect(instance, gain)
            graph.connect(lfo, instance.depth)
            graph.output(gain)
        self.assert_roundtrip(project)

    def test_node_attributes_stay_restricted_to_ports(self):
        for source in (
            'import anae\nproject = anae.Project()\n'
            'with project.edit() as graph:\n'
            '    node = graph.add("sine")\n    node.session\n',
            'import anae\nproject = anae.Project()\n'
            'with project.edit() as graph:\n'
            '    node = graph.add("sine")\n    node._graph\n',
            'import anae\nproject = anae.Project()\n'
            'with project.edit() as graph:\n'
            '    node = graph.add("sine")\n    node.save()\n',
        ):
            with self.assertRaises(InvalidSchema, msg=source):
                anae.validate_code(source)


if __name__ == "__main__":
    unittest.main()
