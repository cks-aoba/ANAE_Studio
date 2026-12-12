"""Version consistency across the repository (M2.5-15a).

``scripts/check-version-consistency.py`` reads each version from the file that
owns it and compares them, so a release bump cannot leave the wheel metadata,
the doc page or a contract constant behind. This test runs the same check inside
the test suite, which keeps it in every local and CI regression run.

Acceptance: ``python -B -m unittest discover -s tests/python-sdk -v``.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path

import support

SCRIPT = Path(support.REPO_ROOT) / "scripts" / "check-version-consistency.py"


def load_script():
    spec = importlib.util.spec_from_file_location("anae_version_check", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class VersionConsistencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.module = load_script()

    def test_repository_versions_agree(self):
        facts, problems = self.module.check()
        self.assertEqual(problems, [], f"version drift: {problems}")
        self.assertEqual(facts["release"], facts["pyproject"])
        self.assertEqual(facts["anae"], facts["release"])
        self.assertEqual(facts["anaeSdk"], facts["release"])
        self.assertEqual(facts["schema"], "0.2.0")
        self.assertEqual(facts["projectFormat"], "v4")
        self.assertEqual(facts["httpApi"], "v1")
        self.assertEqual(facts["subgraphDefinition"], "0.3.0")
        self.assertEqual(facts["moduleDefinitions"], 28)
        self.assertEqual(facts["moduleIds"], 27)

    def test_command_reports_the_versions(self):
        completed = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--json"],
            cwd=str(support.REPO_ROOT), capture_output=True, text=True, timeout=120)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["problems"], [])
        self.assertEqual(payload["facts"]["release"], payload["facts"]["anae"])

    def test_doc_page_follows_the_shared_version_module(self):
        app = (Path(support.REPO_ROOT) / "apps/anae-editor/src/docs/PythonSdkDocsApp.vue"
               ).read_text(encoding="utf-8")
        self.assertNotRegex(app, r'docs-version-pill">v[0-9]')
        self.assertNotRegex(app, r'hero-badge primary">anae [0-9]')
        self.assertIn("RELEASE_VERSION", app)

    def test_wheel_build_and_doc_names_match(self):
        facts = self.module.declared_versions()
        release = facts["release"]
        for name in ("docs/python-sdk.md",
                     "apps/anae-editor/src/docs/pythonSdkContent.ts"):
            text = (Path(support.REPO_ROOT) / name).read_text(encoding="utf-8")
            for wheel_version in set(
                    __import__("re").findall(r"anae_sdk-([0-9.]+)-py3-none-any\.whl", text)):
                self.assertEqual(wheel_version, release,
                                 f"{name} names anae_sdk-{wheel_version}")


if __name__ == "__main__":
    unittest.main()
