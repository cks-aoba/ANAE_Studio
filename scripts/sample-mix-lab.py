"""Local mix experiment using the same screened index as Studio."""
from pathlib import Path
import json
import numpy as np
import soundfile as sf
import anae
from sample_intake import collect
from sample_library import index, decode
from anae_agent.sample_search import assign

out = Path("work/m3-05s/auto-mix")
out.mkdir(exist_ok=True, parents=True)
root = Path("work/m3-05s")
files, report = collect(Path("docs/research/m3-05s/recordings.csv"),root/"research",root/"sample-cache")


pool, sources = index(files)
(out/"screening.json").write_text(json.dumps(report,indent=2),encoding="utf8")
print(len(sources),len(pool))

# Auditory roles, independent of source names. Playback speed baked into local excerpts.
layers = [
    ("attack", (.95,.55,.7), .86, 9800, [(0,0),(.015,.8),(.10,.52),(.29,0)]),
    ("body", (.25,.02,.12), .42, 900, [(0,0),(.07,.64),(.27,.55),(1.25,0)]),
    ("grain", (.45,.35,.48), .57, 4300, [(0,0),(.12,.24),(.32,.36),(.98,0)])]
records = []
selection = assign(pool, [item[1] for item in layers])
if not selection:
    raise ValueError("Insufficient distinct sources")
for (role, target, speed, cutoff, env), s in zip(layers, selection):
    path, rate, row = sources[s.source]
    y, _, _ = decode(path, s.start, s.length)
    y = np.interp(np.arange(0,len(y),speed*rate/48000),np.arange(len(y)),y)
    y -= y.mean()
    y[:96] *= np.linspace(0,1,96)
    y[-960:] *= np.linspace(1,0,960)
    sf.write(out/(role+".wav"), .6*y/max(abs(y).max(),1e-6),48000)
    records.append(dict(vars(s), role=role, rate=rate, speed=speed, **{
        k:row[k] for k in ("creator","title","license","origin_page_url","license_evidence_url","download_url","sha256")}))
    print(role,row["title"],round(s.start/rate,3))
(out/"sources.json").write_text(json.dumps(records,indent=2,ensure_ascii=False),encoding="utf8")

weights = dict.fromkeys((s.source for s in selection), 1.)
def build(mute=None, save=False):
    p = anae.Project()
    try:
        samples = [p.add_sample(out/(r+".wav")) for r,*_ in layers]
        with p.edit() as g:
            mix = g.add("mixer", inputs=len(layers))
            for i,(role,_,_,cutoff,env) in enumerate(layers):
                player = g.add("sample.player", id=role, sample=samples[i])
                filt = g.add("filter.lowpass", id=role+"-filter", cutoff=cutoff)
                gain = g.add("gain", id=role+"-level", gain=0)
                if role != mute:
                    gain.envelope("gain",[(t,v*weights[selection[i].source]) for t,v in env])
                g.connect(player,filt)
                g.connect(filt,gain)
                g.connect(gain,mix,target_port=f"in{i+1}")
            g.output(mix)
        if save:
            p.save(out/"mix.soundgraph")
        return p.render(duration=1.5).to_wav()
    finally:
        p.close()

def pcm(w):
    return np.frombuffer(w, dtype="<i2",offset=44).astype(float)/32768


# Attenuate a dominant bed when it buries both transient and detail.
initial = pcm(build())
levels = [float(np.mean((initial-pcm(build(role)))**2)**.5) for role,*_ in layers]
if min(levels) < .0001:
    raise ValueError("Inaudible layer")
for clip, level in zip(selection, levels):
    weights[clip.source] = min(1., 3*float(np.median(levels))/level)
print("layer scales",weights)
wav = build(save=True)
p = anae.open(out/"mix.soundgraph")
try:
    assert len(p.session.read_document()["sampleBindings"]) == 3
    assert p.render(duration=1.5).to_wav() == wav
finally:
    p.close()

print("peak",abs(pcm(wav)).max())
assert .001 < abs(pcm(wav)).max() < .999
for role,*_ in layers:
    delta = np.mean((pcm(wav)-pcm(build(role)))**2)**.5
    print(role,delta)
    assert delta > .0001
(out/"mix.wav").write_bytes(wav)
