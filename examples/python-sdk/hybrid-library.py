"""Offline pack → embedded region + synthesis → portable project and WAV."""
import argparse
from pathlib import Path

import anae


def build(folder, output):
    library = anae.SampleLibrary()
    library.load_pack(folder)
    material = library.search(limit=1)[0]
    with anae.Project() as project:
        sample = project.add_sample(material, end=min(.5, material.features["duration"]),
                                    playback_rate=.9, fade_in=.005, fade_out=.04)
        with project.edit() as graph:
            source = graph.add("sample.player", sample=sample)
            osc = graph.add("sine", frequency=180)
            gain = graph.add("gain", value=.04)
            mix = graph.add("mixer", inputs=2)
            graph.connect(osc, gain)
            graph.connect(source, mix, target_port="in1")
            graph.connect(gain, mix, target_port="in2")
            graph.output(mix)
        wav = project.render(duration=.6, channels=2).to_wav()
        project.save(output)
    with anae.Project(output) as reopened:
        if reopened.render(duration=.6, channels=2).to_wav() != wav:
            raise RuntimeError("Render changed after reopening")
    output.with_suffix(".wav").write_bytes(wav)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("pack", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.pack, args.output)
