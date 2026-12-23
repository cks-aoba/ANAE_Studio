"""M3-03 host revalidation: untrusted child output never becomes a draft as-is."""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CORE = REPO_ROOT / "packages" / "anae-core" / "python"
SERVICE = REPO_ROOT / "services" / "anae-api"
for entry in (str(SERVICE), str(CORE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from anae_agent.execution import ExecutionService  # noqa: E402
from anae_agent.sandbox import (  # noqa: E402
    MODE_APPCONTAINER,
    ExecutionLimits,
    IsolatedRunResult,
    IsolationInfo,
)
from anae_sdk import create_sdk  # noqa: E402
from anae_sdk.module_catalog import load_module_catalog  # noqa: E402

OPERATIONS = [
    {"type": "node.add", "node": {
        "id": "metal-1", "moduleId": "anae.modal-resonator", "moduleVersion": "0.1.0",
        "layerId": "main", "parameters": {"frequency": 1800, "decay": 0.4}}},
    {"type": "output.set", "output": {"nodeId": "metal-1", "portId": "audioOut"}},
]


class HostRevalidationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog_path = CORE / "anae_sdk" / "module-catalog.json"
        cls.catalog = load_module_catalog(cls.catalog_path)
        cls.sdk = create_sdk(cls.catalog, allow_node_lock=True, allow_layer_lock=True)
        created = cls.sdk.create_project("revalidate", seed=3)
        project = created["value"]
        cls.document = project.read_document()
        cls.revision = project.revision()

    def make_service(self) -> ExecutionService:
        return ExecutionService(
            workspace_root=REPO_ROOT,
            core_python=CORE,
            catalog_path=self.catalog_path,
            runner_path=SERVICE / "anae_agent" / "execution_runner.py",
            catalog=self.catalog,
            sdk=self.sdk,
            work_root=Path(tempfile.mkdtemp(prefix="anae-revalidate-")),
            limits=ExecutionLimits(wall_seconds=5.0),
        )

    @staticmethod
    def honest_child_result(service: ExecutionService) -> dict:
        created = service.sdk.create_session(
            service._task(base_document=HostRevalidationTest.document,
                          base_revision=HostRevalidationTest.revision,
                          operations=OPERATIONS, task_id="t")["baseDocument"])
        session = created["value"]
        try:
            session.apply_operations(OPERATIONS)
            graph = session.read_graph()
            document = session.read_document()
            revision = session.revision()
        finally:
            service.sdk.close_session(session.session_id)
        return {
            "schema": "anae-execution/1",
            "taskId": "ignored",
            "status": "ok",
            "revision": revision,
            "graph": graph,
            "document": document,
            "code": None,
            "diagnostics": [],
            "resources": {"wallMs": 10},
        }

    def fake_child(self, service: ExecutionService, parsed: dict):
        result = IsolatedRunResult(
            ok=True, mode=MODE_APPCONTAINER,
            isolation=IsolationInfo(MODE_APPCONTAINER, True),
            exit_code=0, wall_ms=12, cpu_ms=3, peak_memory_bytes=1024)

        def run_task(task, *, cancel_event=None):
            payload = copy.deepcopy(parsed)
            payload["taskId"] = task["taskId"]
            return result, payload

        service.sandbox.run_task = run_task  # type: ignore[union-attr]

    def test_failed_runner_does_not_get_host_success(self) -> None:
        service = self.make_service()
        try:
            parsed = self.honest_child_result(service)
            parsed["status"] = "failed"
            self.fake_child(service, parsed)
            outcome = service.run_build(base_document=self.document,
                                        base_revision=self.revision, operations=OPERATIONS)
            self.assertFalse(outcome.ok)
            self.assertFalse(outcome.host_verified)
            self.assertIsNone(outcome.graph)
        finally:
            service.close()

    def test_tampered_graph_is_rejected_by_host_rebuild(self) -> None:
        service = self.make_service()
        try:
            parsed = self.honest_child_result(service)
            parsed["graph"]["nodes"][0]["parameters"]["frequency"] = 999
            self.fake_child(service, parsed)
            outcome = service.run_build(base_document=self.document,
                                        base_revision=self.revision,
                                        operations=OPERATIONS)
        finally:
            service.close()
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.status, "failed")
        self.assertEqual(outcome.diagnostics[0]["code"], "EXECUTION_RESULT_MISMATCH")
        self.assertIsNone(outcome.graph)
        self.assertFalse(outcome.host_verified)

    def test_result_for_another_task_is_rejected(self) -> None:
        service = self.make_service()
        try:
            parsed = self.honest_child_result(service)
            parsed["taskId"] = "other-task"

            def run_task(task, *, cancel_event=None):
                result = IsolatedRunResult(
                    ok=True, mode=MODE_APPCONTAINER,
                    isolation=IsolationInfo(MODE_APPCONTAINER, True), exit_code=0)
                return result, parsed

            service.sandbox.run_task = run_task  # type: ignore[union-attr]
            outcome = service.run_build(base_document=self.document,
                                        base_revision=self.revision,
                                        operations=OPERATIONS)
        finally:
            service.close()
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.diagnostics[0]["code"], "EXECUTION_RESULT_INVALID")

    def test_tampered_python_is_rejected(self) -> None:
        service = self.make_service()
        try:
            parsed = self.honest_child_result(service)
            parsed["code"] = "project = anae.Project()\n# tampered\n"
            self.fake_child(service, parsed)
            outcome = service.run_build(base_document=self.document,
                                        base_revision=self.revision,
                                        operations=OPERATIONS)
        finally:
            service.close()
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.diagnostics[0]["code"], "EXECUTION_RESULT_MISMATCH")

    def test_honest_child_result_passes_and_is_labelled_host_verified(self) -> None:
        service = self.make_service()
        try:
            parsed = self.honest_child_result(service)
            self.fake_child(service, parsed)
            outcome = service.run_build(base_document=self.document,
                                        base_revision=self.revision,
                                        operations=OPERATIONS)
        finally:
            service.close()
        self.assertTrue(outcome.ok)
        self.assertTrue(outcome.host_verified)
        self.assertEqual(outcome.mode, MODE_APPCONTAINER)
        self.assertIn("frequency=1800", outcome.code or "")
        self.assertEqual(outcome.stop_reason, "completed")


if __name__ == "__main__":
    unittest.main()
