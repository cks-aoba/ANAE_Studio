"""Public import, module catalog and native-DLL loading (M2.5-07).

Covers the documented import recipe, the version/export surface, the module
catalog queries, extension visibility, and all four native-library discovery
paths. The missing-library cases use a subprocess with a bogus
``ANAE_NATIVE_LIBRARY`` so editing/project IO is proven to work on a machine
without a C++ build; render-dependent assertions skip cleanly when the real DLL
is absent.
"""

from __future__ import annotations

import json
import unittest

import support

from anae_sdk import Sdk, create_sdk, unwrap


class PublicImportTests(unittest.TestCase):
    def test_public_import_and_version(self):
        import anae
        import anae_sdk

        # The distribution version is owned by pyproject.toml; the two facade
        # packages ship in the same wheel, so both report it. Pinning the
        # distribution instead of a literal catches a version that was bumped in
        # one place only (M2.5-15a found anae_sdk stuck on 0.1.0).
        self.assertEqual(anae_sdk.__version__, support.distribution_version())
        self.assertEqual(anae.__version__, support.distribution_version())
        self.assertRegex(anae_sdk.__version__, r"^[0-9]+\.[0-9]+\.[0-9]+$")
        for name in ("create_sdk", "Sdk", "ProjectSession", "EventLog", "unwrap",
                     "failure", "ok", "ERROR_CODES", "sdk_failure", "default_document",
                     "serialize_document", "parse_pcm16_wav", "analyze_samples"):
            self.assertIn(name, anae_sdk.__all__, f"{name} is not part of the public __all__")
            self.assertTrue(hasattr(anae_sdk, name), f"{name} is missing from the package")
        self.assertTrue(issubclass(Sdk, object))
        self.assertTrue(hasattr(Sdk, "create_project"))
        self.assertTrue(hasattr(Sdk, "register_modules"))
        self.assertTrue(hasattr(Sdk, "library"))

    def test_create_sdk_returns_an_sdk_instance(self):
        sdk = support.new_sdk()
        self.addCleanup(sdk.close)
        self.assertIsInstance(sdk, Sdk)
        session = unwrap(sdk.create_project("import-check"))
        self.assertIsInstance(session, support.ProjectSession)
        self.assertEqual(session.revision(),
                         {"graphId": "import-check", "graphRevision": 0,
                          "definitionRevision": 0})
        self.assertEqual(session.graph_query()["ok"], True)

    def test_list_modules_returns_the_accepted_catalog_detached(self):
        sdk = support.new_sdk()
        self.addCleanup(sdk.close)
        listed = support.assert_ok(self, sdk.list_modules(), "list_modules")
        self.assertEqual(len(listed), 28, "the accepted catalog has 28 id@version entries")
        keys = {(entry["id"], entry["version"]) for entry in listed}
        self.assertIn(("anae.sine", "0.1.0"), keys)
        self.assertIn(("anae.gate", "0.1.0"), keys)
        self.assertIn(("anae.sample-player", "0.2.0"), keys)
        # A caller must never be able to corrupt the process catalog.
        listed[0]["description"] = "mutated"
        self.assertEqual(sdk.base_modules()[0], support.MODULE_CATALOG[0])
        self.assertIsNot(sdk.base_modules(), sdk.base_modules())

    def test_describe_module_known_and_unknown(self):
        sdk = support.new_sdk()
        self.addCleanup(sdk.close)
        described = support.assert_ok(self, sdk.describe_module("anae.sine", "0.1.0"),
                                      "describe_module")
        expected = next(item for item in support.MODULE_CATALOG
                        if item["id"] == "anae.sine" and item["version"] == "0.1.0")
        self.assertEqual(described, expected)
        missing = sdk.describe_module("anae.not-a-module", "0.1.0")
        support.assert_public_error(self, missing, "NOT_FOUND")

    def test_register_modules_is_validated_and_detached(self):
        sdk = support.new_sdk()
        self.addCleanup(sdk.close)
        definition = support.define_module("anae.test.registered-module")
        registered = support.assert_ok(self, sdk.register_modules([definition]),
                                       "register_modules")
        self.assertEqual(registered["registered"], 1)
        self.assertEqual(len(registered["modules"]), 29)
        self.assertEqual(len(support.assert_ok(self, sdk.list_modules(), "list_modules")), 29)
        self.assertTrue(support.assert_ok(
            self, sdk.describe_module("anae.test.registered-module", "0.1.0"),
            "describe registered")["id"], "anae.test.registered-module")
        # Submitting the very same definition again changes nothing.
        again = support.assert_ok(self, sdk.register_modules([definition]), "re-register")
        self.assertEqual(again["registered"], 0)
        # Same id@version with different content is refused.
        changed = dict(definition, description="different content")
        conflict = sdk.register_modules([changed])
        support.assert_public_error(self, conflict, "INVALID_GRAPH")
        # Bad inputs are refused by the strict schema boundary.
        support.assert_public_error(self, sdk.register_modules([]), "INVALID_SCHEMA")
        support.assert_public_error(self, sdk.register_modules([{"id": 1}]), "INVALID_SCHEMA")


@unittest.skipUnless(support.HAS_LIBRARY, f"native library not built at {support.LIBRARY}")
class NativeLibraryPathTests(unittest.TestCase):
    def test_default_library_loads_lazily_and_matches_the_current_build(self):
        sdk = support.new_sdk()
        self.addCleanup(sdk.close)
        library = support.assert_ok(self, sdk.library(), "library")
        self.assertTrue(hasattr(library, "path"))
        self.assertEqual(str(library.path), str(support.LIBRARY))
        # One library instance per Sdk: a second call is the same cached object.
        self.assertIs(sdk.library()["value"], library)
        fingerprint = support.library_fingerprint(sdk)
        self.assertTrue(fingerprint["buildJsonExists"],
                        f"missing build fingerprint at {support.BUILD_JSON}")
        self.assertEqual(fingerprint["loadedPath"], str(support.LIBRARY))
        self.assertTrue(fingerprint["matchesBuildFingerprint"],
                        f"loaded DLL {fingerprint['actualSha256']} does not match the "
                        f"current build/build.json {fingerprint['buildSha256']}")
        self.assertEqual(fingerprint["sdkReportedSha256"], fingerprint["actualSha256"])
        self.assertEqual(fingerprint["actualBytes"], fingerprint["buildBytes"])

    def test_explicit_library_path_is_used(self):
        sdk = support.new_sdk(library_path=str(support.LIBRARY))
        self.addCleanup(sdk.close)
        described = support.assert_ok(self, sdk.native_library(), "native_library")
        self.assertEqual(described["path"], str(support.LIBRARY))
        self.assertEqual(described["sha256"],
                         support.sha256_bytes(support.LIBRARY.read_bytes()))

    def test_anae_native_library_environment_variable_is_used(self):
        script = f"""
import os
from anae_sdk import create_sdk
sdk = create_sdk(json.loads(open({str(support.MODULE_CATALOG_PATH)!r}, encoding="utf-8").read()))
library = sdk.library()
print(json.dumps({{
    "ok": library["ok"],
    "calledWith": os.environ.get("ANAE_NATIVE_LIBRARY"),
    "path": str(library["value"].path) if library["ok"] else None,
    "sha256": sdk.native_library()["value"]["sha256"] if library["ok"] else None,
}}))
sdk.close()
"""
        completed = support.run_python(
            script, env={"ANAE_NATIVE_LIBRARY": str(support.LIBRARY)})
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = support.parse_stdout_json(completed)
        self.assertTrue(payload["ok"], payload)
        self.assertEqual(payload["path"], str(support.LIBRARY))
        self.assertEqual(payload["sha256"],
                         support.sha256_bytes(support.LIBRARY.read_bytes()))


class MissingLibraryTests(unittest.TestCase):
    def test_missing_library_is_an_actionable_internal_failure(self):
        missing = support.temp_dir(self) / "not-a-library.dll"
        sdk = support.new_sdk(library_path=str(missing))
        self.addCleanup(sdk.close)
        library = sdk.library()
        error = support.assert_public_error(self, library, "INTERNAL")
        self.assertIn("build", error["message"].lower())
        self.assertTrue(
            "ANAE_NATIVE_LIBRARY" in error["message"]
            or "build.ps1" in error["message"]
            or "native-engine" in error["message"],
            f"the INTERNAL message is not actionable: {error['message']!r}")

    def test_editing_and_project_io_work_without_the_library(self):
        missing = support.temp_dir(self) / "not-a-library.dll"
        sdk = support.new_sdk(library_path=str(missing))
        self.addCleanup(sdk.close)
        session = support.plain_session(self, sdk, "no-dll-plain")
        self.assertEqual(session.revision()["graphRevision"], 1)
        saved_path = support.temp_dir(self) / "no-dll.soundgraph.json"
        saved = support.assert_ok(self, session.save(saved_path), "save without DLL")
        self.assertTrue(saved_path.exists())
        reopened_sdk = support.new_sdk(library_path=str(missing))
        self.addCleanup(reopened_sdk.close)
        reopened = support.assert_ok(self, reopened_sdk.open_project(saved_path),
                                     "reopen without DLL")
        self.assertEqual(reopened.revision(), session.revision())
        self.assertEqual(reopened.read_graph(), session.read_graph())
        self.assertEqual(reopened.definitions(), session.definitions())
        # Rendering is the only operation that needs the engine.
        rendered = reopened.render(duration_seconds=0.05)
        error = support.assert_public_error(self, rendered, "INTERNAL")
        self.assertIn("native", error["message"].lower())

    def test_clean_process_without_the_library_still_edits_and_saves(self):
        """A fresh interpreter with a bogus ANAE_NATIVE_LIBRARY stays fully usable."""

        bogus = support.temp_dir(self) / "missing-engine.dll"
        workspace = support.temp_dir(self)
        project_path = workspace / "clean.soundgraph.json"
        script = f"""
from anae_sdk import create_sdk, unwrap
from anae_core import project_v4
modules = json.loads(open({str(support.MODULE_CATALOG_PATH)!r}, encoding="utf-8").read())
sdk = create_sdk(modules)  # no library_path: the environment variable decides
session = unwrap(sdk.create_project("clean-no-dll"))
applied = session.apply_operations([
    {{"type": "node.add", "node": {{"id": "osc", "moduleId": "anae.sine",
      "moduleVersion": "0.1.0", "layerId": "main", "parameters": {{"frequency": 220}}}}}},
    {{"type": "node.add", "node": {{"id": "amp", "moduleId": "anae.gain",
      "moduleVersion": "0.1.0", "layerId": "main", "parameters": {{"gain": 0.5}}}}}},
    {{"type": "connection.add", "connection": {{"id": "osc-amp",
      "from": {{"nodeId": "osc", "portId": "audioOut"}},
      "to": {{"nodeId": "amp", "portId": "audioIn"}}}}}},
    {{"type": "output.set", "output": {{"nodeId": "amp", "portId": "audioOut"}}}},
], command_id="clean-build")
saved = session.save({str(project_path)!r})
reopened = unwrap(sdk.open_project({str(project_path)!r}))
library = sdk.library()
render = session.render(duration_seconds=0.05)
print(json.dumps({{
    "libraryOk": library["ok"],
    "libraryCode": library.get("error", {{}}).get("code"),
    "libraryMessage": library.get("error", {{}}).get("message"),
    "applied": applied["ok"],
    "saved": saved["ok"],
    "reopenedRevision": reopened.revision(),
    "renderOk": render["ok"],
    "renderCode": render.get("error", {{}}).get("code"),
    "graphNodes": len(reopened.read_graph()["nodes"]),
}}))
sdk.close()
"""
        completed = support.run_python(script, env={
            "ANAE_NATIVE_LIBRARY": str(bogus),
            "ANAE_NATIVE_LIBRARY_TEST": "missing",
        })
        self.assertEqual(completed.returncode, 0,
                         f"the clean no-DLL process failed:\n{completed.stderr}")
        payload = support.parse_stdout_json(completed)
        self.assertFalse(payload["libraryOk"], payload)
        self.assertEqual(payload["libraryCode"], "INTERNAL")
        self.assertIn("build", (payload["libraryMessage"] or "").lower())
        self.assertTrue(payload["applied"])
        self.assertTrue(payload["saved"])
        self.assertEqual(payload["reopenedRevision"]["graphRevision"], 1)
        self.assertEqual(payload["graphNodes"], 2)
        self.assertFalse(payload["renderOk"])
        self.assertEqual(payload["renderCode"], "INTERNAL")


if __name__ == "__main__":
    unittest.main()
