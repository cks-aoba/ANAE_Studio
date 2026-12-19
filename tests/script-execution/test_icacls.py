"""Windows ACL detection must not depend on the Python text codec."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/anae-api"))
from anae_agent.sandbox import ExecutionSandbox


class AclTests(unittest.TestCase):
    @patch("anae_agent.sandbox.subprocess.run")
    def test_native_output(self, run):
        sid = "S-1-15-2-123"
        for code, output, expected in [
            (0, b"dir s-1-15-2-123:(OI)(CI)(RX)\r\n\xd2\xd1", True),
            (0, b"dir S-1-15-2-1234:(RX)", False),
            (0, None, False), (0, b"", False),
            (1, b"S-1-15-2-123:(RX)", False),
        ]:
            run.return_value.returncode = code
            run.return_value.stdout = output
            self.assertEqual(ExecutionSandbox._acl_has_sid(Path("dir"), sid), expected)
            self.assertFalse(run.call_args.kwargs.get("text"))

    @patch("anae_agent.sandbox.subprocess.run")
    def test_grants_ignore_localized_messages(self, run):
        run.return_value.returncode = 0
        self.assertTrue(ExecutionSandbox._run_icacls(Path("dir"), grant="example"))
        self.assertFalse(run.call_args.kwargs.get("text"))
        run.return_value.returncode = 1
        self.assertFalse(ExecutionSandbox._run_icacls(Path("dir"), remove="example"))
