import unittest
if __package__:
    from .inspect_activity import inspect_pcm
else:
    from inspect_activity import inspect_pcm


class ActivityTests(unittest.TestCase):
    def test_silence(self):
        self.assertEqual(inspect_pcm([0]*1000, 1000, 1)["active_regions_s"], [])

    def test_gap_and_stereo_phase(self):
        wave = [500, -500]*100 + [0, 0]*100 + [300, -300]*50
        self.assertEqual(inspect_pcm(wave, 1000, 2)["active_regions_s"],
                         [[0, 0.1], [0.2, 0.25]])

    def test_merge_short_dip(self):
        wave = [100]*80 + [0]*20 + [100]*83
        self.assertEqual(inspect_pcm(wave, 1000, 1)["active_regions_s"], [[0, 0.183]])

    def test_incomplete(self):
        with self.assertRaises(ValueError):
            inspect_pcm([1], 1000, 2)
