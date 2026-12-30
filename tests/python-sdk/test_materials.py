import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import wave

import support
import anae

try:
    import numpy as np
    import soundfile as sf
except ImportError:
    sf = None


@unittest.skipUnless(sf, "Install the samples extra")
class Materials(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lib = anae.SampleLibrary()
        self.path = self.root / "tone.wav"
        x = .4*np.sin(2*np.pi*440*np.arange(8000)/16000)
        sf.write(self.path, np.stack([x, -x], axis=1), 16000)
        sf.write(self.root / "low.flac", x, 8000)
        self.row = dict(name="Tone", original_filename="tone.wav", file="tone.wav",
                        author="test", source_url="https://example.org/test", source_platform="test",
                        license="CC0-1.0", license_url="https://creativecommons.org/publicdomain/zero/1.0/",
                        attribution="", evidence_url="https://example.org/test", tags=["test"],
                        imported_at="2026-12-30T00:00:00Z", redistribution_status="reviewed",
                        modification_history=[], checksum=hashlib.sha256(self.path.read_bytes()).hexdigest(),
                        rights=dict(commercial=True, modify=True, redistribute_original=True,
                                    distribute_derivative=True, embed=True, attribution_required=False))

    def pack(self, *rows):
        raw = json.dumps(dict(schema=1, pack="test", version="1.0.0", assets=rows)).encode()
        (self.root/"pack.json").write_bytes(raw)
        return anae.SampleLibrary(official_digests=[hashlib.sha256(raw).hexdigest()])

    def test_private_search_and_change(self):
        (self.root/"bad.wav").write_bytes(b"broken")
        self.assertEqual(len(self.lib.scan(self.root)), 2)
        self.assertEqual(self.lib.diagnostics, [("bad.wav", "UNSUPPORTED_FORMAT")])
        tone, = self.lib.search("TONE", duration_max=.5, centroid_min=400, origin="private")
        self.assertAlmostEqual(tone.features["centroid"], 440, delta=5)
        self.assertEqual(tone.features["channels"], 2)
        self.assertEqual(self.lib.search(pitch_min=1), [])
        self.assertEqual(self.lib.resolve(tone.asset_id), tone)
        self.path.write_bytes(b"changed")
        with self.assertRaisesRegex(anae.MaterialError, "CHECKSUM_MISMATCH"):
            tone.preview()
        self.path.unlink()
        with self.assertRaisesRegex(anae.MaterialError, "MISSING"):
            tone.decode()

    def test_pins_duplicates_and_versions(self):
        lib = self.pack(self.row, dict(self.row, author="other"))
        with self.assertRaisesRegex(anae.MaterialError, "VERSION_MISMATCH"):
            lib.load_pack(self.root, version="2.0.0")
        a,b = lib.load_pack(self.root)
        self.assertEqual(a.origin, "official")
        self.assertEqual(len(lib.search(tag="test", pack="test")), 2)
        self.assertEqual(self.lib.load_pack(self.root)[0].origin, "third_party")
        with self.assertRaisesRegex(anae.MaterialError, "AMBIGUOUS_SOURCE"):
            lib.resolve(b.asset_id)

    def test_fail_closed(self):
        for field in self.row["rights"]:
            bad = dict(self.row, rights={**self.row["rights"], field: not self.row["rights"][field]})
            lib = self.pack(self.row, bad)
            with self.assertRaisesRegex(anae.MaterialError, "RIGHTS_DENIED"):
                lib.load_pack(self.root)
            self.assertFalse(lib.search())
        for name in ("../tone.wav", "C:/tone.wav", "x.wav:stream.wav"):
            with self.assertRaisesRegex(anae.MaterialError, "INVALID_PATH"):
                self.pack(dict(self.row, file=name)).load_pack(self.root)
        with self.assertRaisesRegex(anae.MaterialError, "CHECKSUM_MISMATCH"):
            self.pack(dict(self.row, checksum="0"*64)).load_pack(self.root)

    def test_region_and_embedding(self):
        tone = self.lib.import_file(self.path)
        opts = dict(start=.1, end=.3, reverse=True, playback_rate=.5, gain=.5, fade_in=.01, fade_out=.01)
        with wave.open(io.BytesIO(tone.preview(**opts))) as wav:
            self.assertEqual((wav.getnframes(), wav.getframerate()), (3200, 8000))
            samples = np.frombuffer(wav.readframes(3200), "<i2").reshape(-1,2)
            self.assertFalse(samples[[0,-1]].any())
            self.assertAlmostEqual(samples[200,0], tone.decode()[0][4799-200,0]*16384, delta=1)
        with self.assertRaisesRegex(anae.MaterialError, "INVALID_REGION"):
            tone.preview(start=.3, end=.1)
        project = anae.Project()
        self.addCleanup(project.close)
        sample = project.add_sample(tone, **opts)
        self.assertEqual(sample.asset_id, hashlib.sha256(tone.preview(**opts)).hexdigest())
        with project.edit() as graph:
            graph.output(graph.add("sample.player", sample=sample))
        self.assertNotIn(str(self.root), str(project.session.read_document()))
        self.assertEqual(len(project.session.read_document()["sampleBindings"]), 1)

    def test_selector(self):
        items = self.lib.scan(self.root)
        def run():
            selector = anae.SampleSelector(items, weights=[1,3], seed=5)
            return [selector.trigger() for _ in range(8)]
        draws = run()
        self.assertEqual(draws, run())
        self.assertTrue(all(a != b for a,b in zip(draws, draws[1:])))
        self.assertEqual(anae.SampleSelector(items, weights=[0,1], seed=1).trigger(), items[1])

    def test_local_vectors(self):
        class Local:
            model, version, preprocessing = "mock", "1", "p1"
            calls = 0

            def audio(self, pcm, rate):
                self.calls += 1
                return [1, 0] if rate == 8000 else [0, 1]

            def text(self, query):
                if query == "tone":
                    raise RuntimeError()
                return [1, 0]

        self.lib.scan(self.root)
        provider = Local()
        low = self.lib.search("unrelated", provider=provider)[0]
        self.assertEqual(low.name, "low")
        self.assertEqual(self.lib.search(similar=low, provider=provider)[0], low)
        self.assertEqual(provider.calls, 2)
        provider.preprocessing = "p2"
        self.lib.search("unrelated", provider=provider)
        self.assertEqual(provider.calls, 4)
        self.assertEqual(self.lib.search("tone", provider=provider)[0].name, "tone")
