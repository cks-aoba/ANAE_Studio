"""Revision monotonicity, stale edits and concurrent commits."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import unittest

import support


class StaleRevisionTests(unittest.TestCase):
    def test_stale_edit_is_rejected_without_replacing_the_graph(self):
        core = support.create()
        saved = support.unwrap(core.apply(
            support.set_parameter(support.OSC, support.FREQUENCY, 880, 0, "first-save")))
        commit = core.last_commit()

        result = core.apply(support.set_parameter(support.OSC, support.FREQUENCY, 660, 0, "stale-save"))

        self.assertEqual(support.error_code(result), "REVISION_CONFLICT")
        self.assertEqual(support.unwrap(core.read_graph(support.GRAPH_ID)), saved)
        self.assertEqual(core.last_commit(), commit)

    def test_future_revision_is_rejected_too(self):
        core = support.create()
        result = core.apply(support.set_parameter(support.OSC, support.FREQUENCY, 880, 1, "future-save"))
        self.assertEqual(support.error_code(result), "REVISION_CONFLICT")

    def test_each_commit_advances_the_revision_by_exactly_one(self):
        core = support.create()
        for index, value in enumerate((550, 660, 770), start=0):
            saved = support.unwrap(core.apply(
                support.set_parameter(support.OSC, support.FREQUENCY, value, index, f"step-{index}")))
            self.assertEqual(saved["revision"], index + 1)
        self.assertEqual(support.unwrap(core.read_graph(support.GRAPH_ID))["revision"], 3)

    def test_a_failed_batch_does_not_advance_the_revision(self):
        core = support.create()
        support.unwrap(core.apply(support.set_parameter(support.OSC, support.FREQUENCY, 880, 0, "ok")))
        failed = core.apply(support.set_parameter(support.OSC, support.FREQUENCY, 9000, 1, "too-high"))
        self.assertEqual(support.error_code(failed), "INVALID_GRAPH")
        self.assertEqual(support.unwrap(core.read_graph(support.GRAPH_ID))["revision"], 1)


class ConcurrencyTests(unittest.TestCase):
    def test_two_competing_commits_on_one_revision_only_let_one_through(self):
        core = support.create()
        first = support.set_parameter(support.OSC, support.FREQUENCY, 660, 0, "racer-a")
        second = support.set_parameter(support.OSC, support.FREQUENCY, 770, 0, "racer-b")

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(core.apply, [first, second]))

        codes = sorted(support.error_code(outcome) or "OK" for outcome in outcomes)
        self.assertEqual(codes, ["OK", "REVISION_CONFLICT"])
        self.assertEqual(support.unwrap(core.read_graph(support.GRAPH_ID))["revision"], 1)

    def test_replaying_one_command_from_two_threads_commits_once(self):
        core = support.create()
        command = support.set_parameter(support.OSC, support.FREQUENCY, 880, 0, "shared-command")

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(core.apply, [command, command]))

        self.assertTrue(all(outcome["ok"] for outcome in outcomes), outcomes)
        self.assertEqual(outcomes[0]["value"]["revision"], 1)
        self.assertEqual(outcomes[1]["value"]["revision"], 1)
        self.assertEqual(support.unwrap(core.read_graph(support.GRAPH_ID))["revision"], 1)
        self.assertEqual(core.last_commit()["payload"]["revision"], 1)

    def test_many_threads_serialise_on_the_core_revision(self):
        core = support.create()
        start = Barrier(6, timeout=10)

        def commit(index):
            # Executor submission order does not guarantee lock acquisition order.
            revision = 0
            start.wait()
            for _ in range(6):
                command = support.set_parameter(support.OSC, support.FREQUENCY, 400 + index,
                                                revision, f"thread-{index}-r{revision}")
                outcome = core.apply(command)
                if support.error_code(outcome) != "REVISION_CONFLICT":
                    return support.unwrap(outcome)["revision"]
                current = support.unwrap(core.read_graph(support.GRAPH_ID))["revision"]
                self.assertGreater(current, revision)
                revision = current
            self.fail("More conflicts than competing writers")

        with ThreadPoolExecutor(max_workers=6) as executor:
            revisions = list(executor.map(commit, range(6)))

        self.assertEqual(sorted(revisions), list(range(1, 7)))
        self.assertEqual(support.unwrap(core.read_graph(support.GRAPH_ID))["revision"], 6)
        self.assertEqual(core.last_commit()["payload"]["revision"], 6)


if __name__ == "__main__":
    unittest.main()
