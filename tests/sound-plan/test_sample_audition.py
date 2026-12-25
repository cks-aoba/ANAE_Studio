"""Bounded, host-only recording substitutions and rendered mix selection."""
import sys
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/anae-api"))
from anae_agent import sample_audition as audition
from anae_agent.sample_search import Slice, alternatives
from test_acoustic_review import audio


def reading(peak=-12, rise=30, **extra):
    return dict(dict(peak_db=peak, rise_ms=rise, energy=100, full_scale=False,
                     windows=[(0, .2), (.6, .8)], phases=[]), **extra)


class MixSelection(unittest.TestCase):
    def test_change_one_source_at_a_time(self):
        def clip(key, attack):
            return Slice(key, 0, 4800, attack, .1, .2)
        a, b, c, d = clip("a", .1), clip("b", .9), clip("c", .12), clip("d", .92)
        variants = list(alternatives([a,b,c,c,d], [a,b], [(.1,.1,.2),(.9,.1,.2)], [1,1]))
        self.assertCountEqual([v for v,_ in variants], [[c,b],[a,d]])
        self.assertFalse(list(alternatives([a,b], [a], [(.1,.1,.2)], [1])))

    def test_measure_leading_silence(self):
        _, info = audition.acoustic_review.measure(audio([0]*100+[100]*480+[1000]))
        self.assertEqual(info["rise_ms"], 10)
        self.assertIsNone(audition.acoustic_review.measure(audio([0]*10))[1]["rise_ms"])

    def run_mixes(self, readings, seconds=1, cancel=None, bundles=("a","b","c","d")):
        sdk = Mock()
        temp = sdk.temp
        temp.read_graph.return_value = {}
        sdk.create_session.return_value = dict(ok=True, value=temp)
        plan = dict(intent=dict(durationSeconds=seconds), targets=dict(attackMs=2, peakDbfs=-6))
        with patch.object(audition.recordings, "candidates",
                          return_value=iter((b,0) for b in bundles)), patch.object(
                audition.recordings, "commit", return_value=dict(ok=True)), patch.object(
                audition.acoustic_review, "review", side_effect=readings) as review:
            try:
                return audition.select(sdk, {}, [], {}, plan, None, {}, cancel)
            finally:
                self.assertEqual(review.call_count, sdk.close_session.call_count)
                self.assertLessEqual(review.call_count, 3)

    def test_improved_attack_despite_lower_peak(self):
        chosen, _, note = self.run_mixes([reading(), reading(-14, 3), reading(-6, 500)])
        self.assertEqual(chosen, "b")
        self.assertIn("-14", note)

    def test_one_continuous_window_cannot_replace_two_bursts(self):
        # Even an otherwise ideal mix must preserve the gap.
        merged = reading(-6, 2, windows=[(0, .8)])
        self.assertEqual(self.run_mixes([reading(), merged], bundles=("a", "b"))[0], "a")

    def test_ordered_matching_allows_extra_windows_and_jitter(self):
        shifted = reading(windows=[(.01, .19), (.3, .4), (.62, .83)])
        self.assertFalse(audition.acoustic_review.loses_activity(reading(), shifted))
        touching = reading(windows=[(.2, .3), (.6, .8)])
        self.assertTrue(audition.acoustic_review.loses_activity(reading(), touching))

    def test_missing_action_or_clipping_never_wins(self):
        winner, _, _ = self.run_mixes([reading(), reading(-6,2,windows=[(0,.2)]),
                                       reading(-6,2,full_scale=True)])
        self.assertEqual(winner, "a")

    def test_no_reward_for_tiny_change_or_failed_render(self):
        self.assertEqual(self.run_mixes([reading(), None, reading(-11.9)])[0], "a")

    def test_unobserved_tail_blocks_replacement(self):
        self.assertEqual(self.run_mixes([reading()], seconds=12)[0], "a")

    def test_unavailable_recording_and_silence(self):
        self.assertEqual(self.run_mixes([reading(energy=0), reading()], bundles=(None,"b","c"))[0], "c")
        with self.assertRaises(audition.ProgrammingError):
            self.run_mixes([None, reading(energy=0), reading(full_scale=True)])

    def test_cancel_before_build(self):
        cancel = Event()
        cancel.set()
        with self.assertRaises(audition.ProgrammingError) as error:
            self.run_mixes([], cancel=cancel)
        self.assertEqual(error.exception.code, "CANCELLED")
