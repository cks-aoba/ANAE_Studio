"""Python code-editor backend over HTTP (M2.5-14 candidate).

Covers the editor endpoints the Studio code view will consume:

* ``GET /projects/{sid}/code`` returns the generated Python + module metadata;
* ``POST /code/validate`` returns syntax/static diagnostics with positions;
* ``POST /code/complete`` returns context-aware completions;
* ``POST /code/preview`` converts a candidate script into a graph payload
  without changing the session;
* ``POST /code/apply`` diffs the candidate graph and commits one atomic graph
  command, with ``expectedRevision`` conflict handling.

Acceptance: ``python -B -m unittest discover -s tests/anae-api -v`` from the
migration worktree root (see ``support.py``).
"""

from __future__ import annotations

import unittest

import support


SOURCE_TEMPLATE = """import anae

project = anae.Project(graph_id="editor-http")
with project.edit() as graph:
    sine = graph.add("sine", id="sine", frequency=220)
    gain = graph.add("gain", id="gain", gain=0.2)
    graph.connect(sine, gain)
    graph.output(gain)
"""

SOURCE_WITH_EXTRA = """import anae

project = anae.Project(graph_id="editor-http")
with project.edit() as graph:
    sine = graph.add("sine", id="sine", frequency=220)
    gain = graph.add("gain", id="gain", gain=0.2)
    extra = graph.add("sine", id="extra", frequency=330)
    graph.connect(sine, gain)
    graph.output(extra)
"""


class CodeEditorTests(support.ApiTestCase):
    def setUp(self) -> None:
        created = self.create_project("editor-http")
        self.session_id = created["sessionId"]
        self.assertEqual(created["revision"]["graphRevision"], 0)
        applied = support.assert_ok(
            self,
            self.command(self.session_id, [
                {"type": "node.add", "node": {
                    "id": "sine", "moduleId": "anae.sine",
                    "moduleVersion": "0.1.0", "layerId": "main",
                    "parameters": {"frequency": 220}}},
                {"type": "node.add", "node": {
                    "id": "gain", "moduleId": "anae.gain",
                    "moduleVersion": "0.1.0", "layerId": "main",
                    "parameters": {"gain": 0.2}}},
                {"type": "connection.add", "connection": {
                    "id": "sine-gain",
                    "from": {"nodeId": "sine", "portId": "audioOut"},
                    "to": {"nodeId": "gain", "portId": "audioIn"}}},
                {"type": "output.set",
                 "output": {"nodeId": "gain", "portId": "audioOut"}},
            ], command_id="editor-build"),
            context="editor build")
        self.assertEqual(applied["revision"]["graphRevision"], 1)
        self.revision = applied["revision"]

    # -- helpers ----------------------------------------------------------
    def code_response(self) -> dict:
        return support.assert_ok(
            self, self.client.get(f"/projects/{self.session_id}/code"),
            context="get code view")

    # -- tests ------------------------------------------------------------
    def test_generated_code_and_module_metadata(self):
        payload = self.code_response()
        self.assertEqual(payload["language"], "python")
        self.assertEqual(payload["dialect"], "anae-python/1")
        self.assertIn("with project.edit() as graph:", payload["source"])
        self.assertIn("graph.add('sine', id='sine', frequency=220)", payload["source"])
        self.assertIn("graph.connect(sine, gain)", payload["source"])
        self.assertEqual(payload["revision"], self.revision)
        self.assertEqual(len(payload["modules"]), 28)
        names = {name for module in payload["modules"] for name in module["names"]}
        self.assertIn("noise.white", names)
        self.assertIn("lfo", names)
        lowpass = next(module for module in payload["modules"]
                       if module["id"] == "anae.lowpass")
        self.assertIn("frequency", [item["id"] for item in lowpass["parameters"]])
        self.assertIn("audioIn", [port["id"] for port in lowpass["inputs"]])

    def test_validate_syntax_and_static_diagnostics(self):
        response = support.assert_ok(self, self.client.post(
            f"/projects/{self.session_id}/code/validate",
            {"source": "import os\n"}))
        self.assertFalse(response["valid"])
        self.assertEqual(response["diagnostics"][0]["line"], 1)
        self.assertIn("import", response["diagnostics"][0]["message"])

        response = support.assert_ok(self, self.client.post(
            f"/projects/{self.session_id}/code/validate",
            {"source": "x = \n"}))
        self.assertFalse(response["valid"])
        self.assertEqual(response["diagnostics"][0]["code"], "INVALID_SCHEMA")
        self.assertGreaterEqual(response["diagnostics"][0]["column"], 1)

        unknown = SOURCE_TEMPLATE.replace('"sine"', '"noise.purple"', 1)
        response = support.assert_ok(self, self.client.post(
            f"/projects/{self.session_id}/code/validate", {"source": unknown}))
        self.assertFalse(response["valid"])
        module_diagnostic = response["diagnostics"][0]
        self.assertEqual(module_diagnostic["code"], "UNKNOWN_MODULE")
        self.assertEqual(module_diagnostic["line"], 5)

        response = support.assert_ok(self, self.client.post(
            f"/projects/{self.session_id}/code/validate",
            {"source": SOURCE_TEMPLATE}))
        self.assertTrue(response["valid"])
        self.assertEqual(response["diagnostics"], [])

    def test_completion_module_after_add_string(self):
        source = 'with project.edit() as graph:\n    node = graph.add("'
        response = support.assert_ok(self, self.client.post(
            f"/projects/{self.session_id}/code/complete",
            {"source": source, "offset": len(source)}))
        self.assertEqual(response["context"]["kind"], "module")
        labels = [item["label"] for item in response["items"]]
        self.assertIn("noise.white", labels)
        self.assertIn("filter.lowpass", labels)
        self.assertEqual(response["replaceStart"], len(source))
        self.assertEqual(response["replaceEnd"], len(source))

    def test_completion_project_and_node_members(self):
        source = "project."
        response = support.assert_ok(self, self.client.post(
            f"/projects/{self.session_id}/code/complete",
            {"source": source, "offset": len(source)}))
        labels = [item["label"] for item in response["items"]]
        self.assertIn("edit", labels)
        self.assertIn("add_sample", labels)

        source = SOURCE_TEMPLATE + "    gain."
        response = support.assert_ok(self, self.client.post(
            f"/projects/{self.session_id}/code/complete",
            {"source": source, "offset": len(source)}))
        self.assertEqual(response["context"]["kind"], "node")
        labels = [item["label"] for item in response["items"]]
        self.assertIn("gain", labels)
        self.assertIn("modulationIn", labels)
        self.assertIn("set_parameter", labels)

    def test_preview_does_not_mutate_the_session(self):
        response = support.assert_ok(self, self.client.post(
            f"/projects/{self.session_id}/code/preview",
            {"source": SOURCE_WITH_EXTRA}))
        self.assertTrue(response["valid"])
        self.assertEqual(response["stats"]["nodes"], 3)
        node_ids = [node["id"] for node in response["graph"]["nodes"]]
        self.assertEqual(node_ids, ["sine", "gain", "extra"])
        self.assertEqual(response["graph"]["output"]["nodeId"], "extra")
        current = self.graph(self.session_id)
        self.assertEqual(current["revision"], self.revision)
        self.assertEqual([node["id"] for node in current["graph"]["nodes"]],
                         ["sine", "gain"])

    def test_apply_commits_one_graph_revision_and_updates_visual_nodes(self):
        response = support.assert_ok(self, self.client.post(
            f"/projects/{self.session_id}/code/apply",
            {"source": SOURCE_WITH_EXTRA, "expectedRevision": 1}),
            context="apply code")
        self.assertEqual(response["revision"]["graphRevision"], 2)
        graph = response["graph"]
        self.assertEqual([node["id"] for node in graph["nodes"]],
                         ["sine", "gain", "extra"])
        self.assertEqual(graph["output"]["nodeId"], "extra")
        self.assertEqual(response["applied"]["operations"], 2)
        current = self.graph(self.session_id)
        self.assertEqual(current["revision"], response["revision"])
        self.assertEqual([node["id"] for node in current["graph"]["nodes"]],
                         ["sine", "gain", "extra"])
        events = self.events(self.session_id, after=0)
        self.assertIn("graph.committed", [event["type"] for event in events["events"]])

    def test_apply_conflict_and_noop(self):
        conflict = self.client.post(
            f"/projects/{self.session_id}/code/apply",
            {"source": SOURCE_WITH_EXTRA, "expectedRevision": 0})
        support.assert_error(self, conflict, "REVISION_CONFLICT")
        self.assertEqual(self.graph(self.session_id)["revision"], self.revision)

        response = support.assert_ok(self, self.client.post(
            f"/projects/{self.session_id}/code/apply",
            {"source": SOURCE_TEMPLATE, "expectedRevision": 1}))
        self.assertEqual(response["applied"]["operations"], 0)
        self.assertEqual(response["revision"], self.revision)

    def test_preview_rejects_arbitrary_sample_paths(self):
        source = SOURCE_TEMPLATE.replace(
            'project = anae.Project(graph_id="editor-http")',
            'project = anae.Project(graph_id="editor-http")\n'
            'project.add_sample("../../secret.wav")')
        response = support.assert_ok(self, self.client.post(
            f"/projects/{self.session_id}/code/preview", {"source": source}))
        self.assertFalse(response["valid"])
        self.assertIn("arbitrary files", response["diagnostics"][0]["message"])

    def test_apply_rejects_document_section_changes(self):
        definition = {
            "schemaVersion": "0.2.0",
            "id": "anae.subgraph.editor-test",
            "version": "0.1.0",
            "description": "editor rejection test",
            "inputs": [],
            "outputs": [{"id": "audioOut", "kind": "audio",
                          "source": {"nodeId": "osc", "portId": "audioOut"}}],
            "parameters": [],
            "nodes": [{"id": "osc", "moduleId": "anae.sine",
                        "moduleVersion": "0.1.0", "layerId": "local",
                        "parameters": {"frequency": 440}}],
            "connections": [],
        }
        edited = self.client.post(
            f"/projects/{self.session_id}/edits",
            {"operations": [{"type": "definition.put", "definition": definition}],
             "editId": "editor-definition"})
        self.assertTrue(edited.status_code < 400, edited.body)
        response = self.client.post(
            f"/projects/{self.session_id}/code/apply",
            {"source": SOURCE_TEMPLATE, "expectedRevision": 1})
        support.assert_error(self, response, "UNSUPPORTED_CAPABILITY")

    def test_validate_rejects_forbidden_execution(self):
        response = support.assert_ok(self, self.client.post(
            f"/projects/{self.session_id}/code/validate",
            {"source": "import anae\nproject = anae.Project()\n"
                       "project.render(duration=1)\n"}))
        self.assertFalse(response["valid"])
        self.assertIn("render", response["diagnostics"][0]["message"])


class CodeViewNameCollisionTests(support.ApiTestCase):
    """M2.5-12a: generated names for awkward but valid node ids, over HTTP."""

    def build_project(self, graph_id: str, ids: list[str],
                      command_id: str) -> dict:
        created = self.create_project(graph_id)
        session_id = created["sessionId"]
        operations = [{"type": "node.add", "node": {
            "id": ids[0], "moduleId": "anae.white-noise",
            "moduleVersion": "0.1.0", "layerId": "main", "parameters": {}}}]
        for node_id in ids[1:]:
            operations.append({"type": "node.add", "node": {
                "id": node_id, "moduleId": "anae.gain",
                "moduleVersion": "0.1.0", "layerId": "main",
                "parameters": {"gain": 0.4}}})
        for source, target in zip(ids, ids[1:]):
            operations.append({"type": "connection.add", "connection": {
                "id": f"{source}-{target}",
                "from": {"nodeId": source, "portId": "audioOut"},
                "to": {"nodeId": target, "portId": "audioIn"}}})
        operations.append({"type": "output.set", "output": {
            "nodeId": ids[-1], "portId": "audioOut"}})
        applied = support.assert_ok(
            self, self.command(session_id, operations, command_id=command_id),
            context="build project")
        self.assertEqual(applied["revision"]["graphRevision"], 1)
        return {"sessionId": session_id, "revision": applied["revision"]}

    def generated_source(self, session_id: str) -> dict:
        return support.assert_ok(
            self, self.client.get(f"/projects/{session_id}/code"),
            context="get code view")

    def test_reserved_node_ids_validate_preview_and_apply(self):
        project = self.build_project("code-view-handles", ["graph", "project"],
                                    "handles-build")
        session_id = project["sessionId"]
        source = self.generated_source(session_id)["source"]
        self.assertIn("graph_2 = graph.add('noise.white', id='graph')", source)
        self.assertIn("project_2 = graph.add('gain', id='project'", source)

        validated = support.assert_ok(self, self.client.post(
            f"/projects/{session_id}/code/validate", {"source": source}))
        self.assertTrue(validated["valid"], validated["diagnostics"])
        self.assertEqual(validated["diagnostics"], [])

        preview = support.assert_ok(self, self.client.post(
            f"/projects/{session_id}/code/preview", {"source": source}),
            context="preview generated code")
        self.assertTrue(preview["valid"], preview.get("diagnostics"))
        self.assertEqual([node["id"] for node in preview["graph"]["nodes"]],
                         ["graph", "project"])
        self.assertEqual(preview["graph"]["output"]["nodeId"], "project")

        applied = support.assert_ok(self, self.client.post(
            f"/projects/{session_id}/code/apply",
            {"source": source, "expectedRevision": 1}), context="apply generated code")
        self.assertEqual(applied["applied"]["operations"], 0)
        self.assertEqual(applied["revision"], project["revision"])

    def test_suffix_collision_ids_preview_and_apply(self):
        ids = ["a-b", "a_b", "a_b_2"]
        project = self.build_project("code-view-suffix", ids, "suffix-build")
        session_id = project["sessionId"]
        source = self.generated_source(session_id)["source"]
        self.assertIn("a_b_2_2 = graph.add('gain', id='a_b_2'", source)

        preview = support.assert_ok(self, self.client.post(
            f"/projects/{session_id}/code/preview", {"source": source}))
        self.assertTrue(preview["valid"], preview.get("diagnostics"))
        self.assertEqual([node["id"] for node in preview["graph"]["nodes"]], ids)

        edited = source.replace("gain=0.4", "gain=0.25", 1)
        applied = support.assert_ok(self, self.client.post(
            f"/projects/{session_id}/code/apply",
            {"source": edited, "expectedRevision": 1}), context="apply edited code")
        self.assertEqual(applied["revision"]["graphRevision"], 2)
        self.assertEqual(applied["applied"]["operations"], 1)
        graph = self.graph(session_id)["graph"]
        self.assertEqual({node["id"]: node.get("parameters", {}).get("gain")
                          for node in graph["nodes"]},
                         {"a-b": None, "a_b": 0.25, "a_b_2": 0.4})


if __name__ == "__main__":
    unittest.main()
