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

    def test_shared_source(self):
        a = Slice("a",0,10,.4,0,0)
        b = Slice("b",0,10,.8,0,0)
        targets = [(.5,0,0),(0,0,0)]
        self.assertEqual(assign([a,b],targets),[b,a])
        self.assertIsNone(assign([a,a],targets))

    @unittest.skipUnless(find_spec("numpy"), "optional offline audio tools")
    def test_bad_windows_and_short_hits(self):
        for x in [0.,.1,1.]:
            self.assertFalse(list(scan("x",[x]*4800,8000)))
        self.assertFalse(list(scan("x",[1.,-1.]*2400,8000)))
        self.assertEqual(next(scan("x",[.1,-.1]*800,8000)).length,1600)
        with self.assertRaises(ValueError):
            list(scan("x",[float("nan")],8000))
