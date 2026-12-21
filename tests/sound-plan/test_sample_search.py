import unittest
import sys
from pathlib import Path
from importlib.util import find_spec

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root/"scripts"))
sys.path.insert(0, str(root/"services/anae-api"))
from sample_intake import eligible
from anae_agent.sample_search import assign, scan, Slice


class Screening(unittest.TestCase):
    def test_policy(self):
        row = dict(license="CC0 1.0", bytes="125",
                   download_url="https://upload.wikimedia.org/wikipedia/commons/a/ab/file.ogg")
        for k in ("origin_page_url","license_url","license_evidence_url"):
            row[k] = "https://example.org"
        for k in ("use_project_embed","use_commercial_product","use_distribution"):
            row[k] = "允许（记录）"
        self.assertIsNone(eligible(row))
        for k,v in dict(license="unknown", bytes="999999999", use_distribution="条件允许",
                        download_url="https://example.org/x.ogg", license_url="").items():
            self.assertTrue(eligible(dict(row, **{k:v})))

    def test_speed_changes_the_best_recording(self):
        a = Slice("a", 0, 800, .1, .3, .2, brightness_curve=tuple(i*.06 for i in range(11)))
        b = Slice("b", 0, 800, .1, .6, .2, brightness_curve=tuple(.3+i*.06 for i in range(11)))
        target = (.1, .3, .2)
        self.assertEqual(assign([a,b], [target]), [a])
        self.assertEqual(assign([a,b], [target], speeds=[.5]), [b])
        self.assertAlmostEqual(b.brightness_at(.55), .33)
        self.assertEqual(assign([a,b], [target, target], speeds=[.5, 1]), [b,a])

    @unittest.skipUnless(find_spec("numpy"), "optional offline audio tools")
    def test_spectral_shift_at_half_speed(self):
        import numpy as np
        signal = .2*np.sin(np.arange(9600)*2*np.pi*3000/16000)
        clip = next(scan("tone",signal,16000))
        self.assertGreater(clip.brightness_at(1), .99)
        self.assertLess(clip.brightness_at(.5), .01)

    def test_shared_source(self):
        a = Slice("a",0,10,.4,0,0)
        b = Slice("b",0,10,.8,0,0)
        targets = [(.5,0,0),(0,0,0)]
        self.assertEqual(assign([a,b],targets),[b,a])
        self.assertIsNone(assign([a,a],targets))

    @unittest.skipUnless(find_spec("numpy"), "optional offline audio tools")
    def test_flatness_distinguishes_tone_and_noise(self):
        import numpy as np
        tone = next(scan("tone", .3*np.sin(np.arange(9600)*.25), 16000))
        noise = next(scan("noise", np.random.default_rng(12).normal(0,.1,9600), 16000))
        self.assertLess(tone.flatness, .1)
        self.assertGreater(noise.flatness, .8)
        self.assertEqual(assign([tone, noise], [(0, 0, 0, 1)]), [noise])

    @unittest.skipUnless(find_spec("numpy"), "optional offline audio tools")
    def test_bad_windows_and_short_hits(self):
        for x in [0.,.1,1.]:
            self.assertFalse(list(scan("x",[x]*4800,8000)))
        self.assertFalse(list(scan("x",[1.,-1.]*2400,8000)))
        self.assertEqual(next(scan("x",[.1,-.1]*800,8000)).length,1600)
        with self.assertRaises(ValueError):
            list(scan("x",[float("nan")],8000))


class HostResolution(unittest.TestCase):
    def test_reject_non_acoustic_input(self):
        from anae_agent.recordings import extract, SoundPlanError
        for patch in (dict(path="anything"), dict(url="https://example.org"),
                      dict(speed=True), dict(motion=float("nan")), dict(speed=2)):
            target = dict(attack=.2, brightness=.2, motion=.2, speed=1)
            target.update(patch)
            node = dict(nodeId="source", moduleId="anae.sample-player", sampleTarget=target)
            with self.assertRaises(SoundPlanError):
                extract({"layers": [{"nodes": [node]}]}, root)

    def test_corrupt_pcm(self):
        import tempfile
        from anae_agent.recordings import excerpt
        with tempfile.TemporaryDirectory() as folder:
            digest = "a"*64
            (Path(folder)/(digest+".pcm")).write_bytes(bytes(1600))
            with self.assertRaises(ValueError):
                excerpt(Path(folder), dict(rate=8000, digest=digest),
                        Slice("test", 0, 800, .1, .2, .3), 1)
