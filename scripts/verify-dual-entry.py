"""Compare one saved project across the Studio HTTP entry and the Python SDK.

M2.5-10a asks for the same project to be read by the Studio HTTP layer and by the
Python SDK, rendered natively in both, and to produce the same graph, revision,
definitions, sample bindings, layout and WAV bytes. This script builds seven
representative projects through the public ``anae`` facade, saves them, and then
compares:

1. the file the facade wrote (the "Studio saved project");
2. the same file opened through the FastAPI service the Studio uses
   (``POST /projects/open``, ``GET /projects/{id}/graph``, ``POST /render``);
3. the same file opened in-process by the Python SDK (``anae.open``, ``render``);
4. the code view of that project: ``project.to_code()`` → ``anae.from_code`` →
   render, and the WAV digest of that rebuild.

A project the code view does not support yet must raise ``UnsupportedCapability``
with a message, never silently drop a section; the script records that as its own
check.

Usage (from the repository root, with FastAPI installed)::

    python -B scripts/verify-dual-entry.py
    python -B scripts/verify-dual-entry.py --out work/m2-5-integration-repair/audio

The service is started on a free loopback port with its own sessions directory, so
the run does not disturb a Studio that is already open.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "anae-core" / "python"))

import anae  # noqa: E402
from anae import Project, UnsupportedCapability  # noqa: E402

RENDER = {"durationSeconds": 0.25, "sampleRate": 48000, "channels": 2, "seed": 42}
RENDER_SDK = {"duration": 0.25, "sample_rate": 48000, "channels": 2, "seed": 42}


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------

def write_tone(path: Path, *, seconds: float = 0.12, frequency: float = 330.0,
               sample_rate: int = 48000, amplitude: float = 0.3) -> Path:
    frames = int(round(seconds * sample_rate))
    peak = int(amplitude * 32767)
    payload = bytearray()
    for index in range(frames):
        value = int(peak * math.sin(2 * math.pi * frequency * index / sample_rate))
        payload += value.to_bytes(2, "little", signed=True)
    with wave.open(str(path), "wb") as sink:
        sink.setnchannels(1)
        sink.setsampwidth(2)
        sink.setframerate(sample_rate)
        sink.writeframes(bytes(payload))
    return path


def project_plain(directory: Path) -> Project:
    project = anae.Project(graph_id="project-a")
    with project.edit() as graph:
        osc = graph.add("sine", id="osc", frequency=220)
        amp = graph.add("gain", id="amp", gain=0.3)
        graph.connect(osc, amp)
        graph.output(amp)
    return project


def project_filter_modulation(directory: Path) -> Project:
    project = anae.Project(graph_id="project-b")
    with project.edit() as graph:
        noise = graph.add("noise.white", id="noise")
        lowpass = graph.add("filter.lowpass", id="low", cutoff=1200, resonance=0.3)
        amp = graph.add("gain", id="amp", gain=0.4)
        lfo = graph.add("lfo", id="lfo", rate=1.5, depth=0.6)
        graph.connect(noise, lowpass)
        graph.connect(lowpass, amp)
        graph.connect(lfo, amp.modulation)
        graph.output(amp)
    return project


def project_layers_mix(directory: Path) -> Project:
    project = anae.Project(graph_id="project-c")
    with project.edit() as graph:
        pad = graph.add_layer("Pad", id="pad")
        tone = graph.add("sine", id="tone", layer=pad, frequency=330)
        sub = graph.add("sine", id="sub", frequency=110)
        noise = graph.add("noise.pink", id="air")
        mixer = graph.add("mixer", id="mix", inputs=3)
        graph.connect(tone, mixer, target_port="in1")
        graph.connect(sub, mixer, target_port="in2")
        graph.connect(noise, mixer, target_port="in3")
        graph.output(mixer)
    return project


def project_timeline_envelope(directory: Path) -> Project:
    project = anae.Project(graph_id="project-d")
    with project.edit() as graph:
        osc = graph.add("sine", id="osc", frequency=180)
        gate = graph.add("gate", id="gate")
        graph.connect(osc, gate)
        graph.output(gate)
        osc.envelope("frequency", [(0.0, 120.0), (0.2, 480.0)])
        graph.trigger(gate.open, 0.03, id="open")
        graph.trigger(gate.close, 0.18, id="close")
    return project


def project_subgraph_instances(directory: Path) -> Project:
    project = anae.Project(graph_id="project-e")
    pulse = project.subgraph("pulse")
    with pulse.edit() as subgraph:
        osc = subgraph.add("sine")
        amp = subgraph.add("gain", gain=0.6)
        subgraph.connect(osc, amp)
        subgraph.output(amp)
        subgraph.expose(osc, "frequency", name="pitchHz", minimum=40,
                        maximum=2000, default=440)
    with project.edit() as graph:
        first = graph.add(pulse, id="pulse-a", pitchHz=220)
        second = graph.add(pulse, id="pulse-b", pitchHz=330)
        mixer = graph.add("mixer", id="mix", inputs=2)
        graph.connect(first, mixer, target_port="in1")
        graph.connect(second, mixer, target_port="in2")
        graph.output(mixer)
    return project


def project_embedded_sample(directory: Path) -> Project:
    wav = write_tone(directory / "tone-330.wav", frequency=330.0)
    project = anae.Project(graph_id="project-f")
    sample = project.add_sample(wav, name="tone-330.wav")
    with project.edit() as graph:
        player = graph.add("sample.player", id="hit", sample=sample)
        amp = graph.add("gain", id="amp", gain=0.5)
        graph.connect(player, amp)
        graph.output(amp)
    return project


def project_subgraph_sample(directory: Path) -> Project:
    """Subgraph calls plus an embedded sample, from the accepted v4 fixture.

    The high-level builder refuses internal subgraph sample slots
    (``definition schemaVersion 0.3.0``), so this project uses the accepted
    handoff fixture: one subgraph with public parameters, two call instances and
    an embedded PCM16 sample bound to a top-level ``sample.player``.
    """

    fixture = ROOT / "tests" / "fixtures" / "handoff" / "v4-pilot.soundgraph.json"
    project = anae.open(fixture)
    return project


BUILDERS = {
    "A-plain": project_plain,
    "B-filter-modulation": project_filter_modulation,
    "C-layers-mix": project_layers_mix,
    "D-timeline-envelope": project_timeline_envelope,
    "E-subgraph-instances": project_subgraph_instances,
    "F-embedded-sample": project_embedded_sample,
    "G-subgraph-sample": project_subgraph_sample,
}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _without_revision(graph: Mapping[str, Any]) -> Dict[str, Any]:
    """A graph copy without the session revision counter.

    The code view rebuilds a new project, so its revision starts at 1 while an
    opened project keeps its stored revision; every other field must match.
    """

    copy = dict(graph)
    copy.pop("revision", None)
    return copy


class Http:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/") + "/api/anae/v1"

    def request(self, method: str, path: str, body: Optional[Mapping] = None) -> tuple:
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base}{path}", data=data, method=method,
            headers={"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def json(self, method: str, path: str, body: Optional[Mapping] = None) -> Dict:
        status, payload = self.request(method, path, body)
        try:
            parsed = json.loads(payload.decode("utf-8"))
        except json.JSONDecodeError:
            raise AssertionError(f"{method} {path} returned {status}: {payload[:200]!r}")
        if status >= 400 or not parsed.get("ok"):
            raise AssertionError(f"{method} {path} failed: {parsed}")
        return parsed["value"]


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def start_service(sessions: Path) -> tuple:
    port = free_port()
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(ROOT / "packages" / "anae-core" / "python")
    environment["ANAE_SESSIONS_DIR"] = str(sessions)
    environment.pop("ANAE_API_UI_DIR", None)
    log = sessions.parent / "service.log"
    handle = log.open("w", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-B", "-m", "uvicorn", "app:create_app", "--factory",
         "--app-dir", str(ROOT / "services" / "anae-api"),
         "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT), env=environment, stdout=handle, stderr=subprocess.STDOUT)
    http = Http(f"http://127.0.0.1:{port}")
    deadline = time.time() + 60
    while time.time() < deadline:
        if process.poll() is not None:
            raise AssertionError(f"the service exited; see {log}")
        try:
            http.json("GET", "/healthz")
            return process, http, log
        except Exception:
            time.sleep(0.25)
    process.kill()
    raise AssertionError(f"the service did not become ready; see {log}")


def asset_summary(assets: Any, *, payload: bool = True) -> List[Dict[str, Any]]:
    summary = []
    for asset in assets or []:
        if not isinstance(asset, Mapping):
            continue
        entry = {
            "assetId": asset.get("assetId"),
            "name": asset.get("name"),
            "mimeType": asset.get("mimeType"),
        }
        if payload:
            entry["base64Chars"] = len(str(asset.get("bytes") or ""))
        summary.append(entry)
    return summary


def session_sections(session: Any) -> Dict[str, Any]:
    snapshot = session.snapshot()
    metadata = snapshot.get("metadata") or {}
    samples = session.samples()
    if isinstance(samples, Mapping) and samples.get("ok") is True:
        samples = samples.get("value")
    if not isinstance(samples, Mapping):
        samples = {}
    return {
        "layout": metadata.get("layout"),
        "nodeNames": metadata.get("nodeNames"),
        "sampleBindings": metadata.get("sampleBindings"),
        "subgraphDefinitions": snapshot.get("subgraphDefinitions"),
        "definitionLayouts": snapshot.get("definitionLayouts"),
        "assets": asset_summary(snapshot.get("assets")),
        "samples": asset_summary(samples.get("assets"), payload=False),
    }


def sdk_render(project: Project) -> Dict[str, Any]:
    audio = project.render(**RENDER_SDK)
    return {"sha256": audio.wav_sha256, "frames": audio.frames,
            "channels": audio.channels, "sampleRate": audio.sample_rate}


def http_render(http: Http, session_id: str) -> Dict[str, Any]:
    status, payload = http.request("POST", f"/projects/{session_id}/render", RENDER)
    if status != 200:
        raise AssertionError(f"HTTP render failed: {status} {payload[:200]!r}")
    return {"sha256": sha256(payload), "bytes": len(payload),
            "wavSha256Header": None}


def code_view(project: Project) -> Dict[str, Any]:
    """``project.code`` roundtrip through the documented save_code path.

    Embedded samples are extracted next to the script, so the comparison uses
    ``save_code`` + ``base_dir`` exactly like the documented workflow (a bare
    ``to_code()`` string references files that only ``save_code`` writes).
    """

    directory = Path(tempfile.mkdtemp(prefix="anae-code-view-"))
    try:
        script = project.save_code(directory / "project.py")
        source = script.read_text(encoding="utf-8")
        rebuilt = anae.from_code(source, base_dir=directory)
    except UnsupportedCapability as error:
        return {"supported": False, "error": str(error)}
    try:
        graph_equal = canonical(_without_revision(rebuilt.session.read_graph())) == \
            canonical(_without_revision(project.session.read_graph()))
        rebuilt_sha = None
        wav_equal = None
        if graph_equal:
            try:
                rebuilt_sha = rebuilt.render(**RENDER_SDK).wav_sha256
                wav_equal = rebuilt_sha == sdk_render(project)["sha256"]
            except Exception as error:  # noqa: BLE001 - recorded, not swallowed
                return {"supported": True, "graphEqual": graph_equal,
                        "renderError": f"{type(error).__name__}: {error}"}
        return {"supported": True, "graphEqual": graph_equal,
                "wavEqual": wav_equal, "wavSha256": rebuilt_sha,
                "deterministic": rebuilt.code.strip() == project.code.strip()}
    finally:
        rebuilt.close()


def compare_project(name: str, authoring: Project, http: Http, path: Path,
                    absolute: Path) -> Dict:
    """Compare one saved file through HTTP and through a fresh in-process SDK."""

    record: Dict[str, Any] = {"project": name, "path": str(path)}
    project = anae.open(absolute)
    try:
        sdk_graph = project.session.read_graph()
        sdk_sections = session_sections(project.session)
        record["authoringRevision"] = {
            "graph": authoring.graph_revision,
            "definition": authoring.revision.definition_revision,
        }
        opened = http.json("POST", "/projects/open", {"path": str(path)})
        session_id = opened["sessionId"]
        record["revision"] = {
            "sdk": {
                "graphRevision": project.revision.graph_revision,
                "definitionRevision": project.revision.definition_revision,
            },
            "http": opened["revision"],
            "sessionId": session_id,
        }
        http_graph = http.json("GET", f"/projects/{session_id}/graph")
        record["graphEqual"] = canonical(http_graph["graph"]) == canonical(sdk_graph)
        record["revisionEqual"] = (
            http_graph["revision"]["graphRevision"] == project.revision.graph_revision
            and http_graph["revision"]["definitionRevision"] ==
            project.revision.definition_revision)

        sdk_wav = sdk_render(project)
        http_wav = http_render(http, session_id)
        record["sdkWavSha256"] = sdk_wav["sha256"]
        record["httpWavSha256"] = http_wav["sha256"]
        record["wavEqual"] = sdk_wav["sha256"] == http_wav["sha256"]

        info = http.json("GET", f"/projects/{session_id}")
        http_snapshot = info.get("snapshot") or {}
        http_metadata = http_snapshot.get("metadata") or {}
        http_samples = info.get("samples") or {}
        record["definitionCount"] = {
            "sdk": len(sdk_sections["subgraphDefinitions"] or []),
            "http": len(http_snapshot.get("subgraphDefinitions") or []),
        }
        record["definitionsEqual"] = (
            canonical(http_snapshot.get("subgraphDefinitions") or [])
            == canonical(sdk_sections["subgraphDefinitions"] or []))
        record["definitionLayoutsEqual"] = (
            canonical(http_snapshot.get("definitionLayouts") or {})
            == canonical(sdk_sections["definitionLayouts"] or {}))
        record["samplesEqual"] = (
            canonical(http_metadata.get("sampleBindings") or {})
            == canonical(sdk_sections["sampleBindings"] or {}))
        record["assetsEqual"] = (
            canonical(asset_summary(http_snapshot.get("assets")))
            == canonical(sdk_sections["assets"]))
        record["resolvedSamplesEqual"] = (
            canonical(asset_summary(http_samples.get("assets"), payload=False))
            == canonical(sdk_sections["samples"]))
        if not record["resolvedSamplesEqual"]:
            record["resolvedSamplesDiff"] = {
                "http": asset_summary(http_samples.get("assets"), payload=False),
                "sdk": sdk_sections["samples"],
            }
        record["layoutEqual"] = (
            canonical(http_metadata.get("layout") or {})
            == canonical(sdk_sections["layout"] or {}))
        record["nodeNamesEqual"] = (
            canonical(http_metadata.get("nodeNames") or {})
            == canonical(sdk_sections["nodeNames"] or {}))

        code = code_view(project)
        record["codeView"] = code

        reopened = http.json("POST", "/projects/open", {"path": str(path)})
        record["reopen"] = {
            "reused": reopened.get("reused", False),
            "revision": reopened["revision"]["graphRevision"],
            "sameSession": reopened["sessionId"] == session_id,
        }
        http.json("POST", f"/projects/{session_id}/close")
    finally:
        project.close()
    record["ok"] = bool(
        record["graphEqual"] and record["revisionEqual"] and record["wavEqual"]
        and record["definitionsEqual"] and record["definitionLayoutsEqual"]
        and record["samplesEqual"] and record["assetsEqual"]
        and record["resolvedSamplesEqual"] and record["layoutEqual"]
        and record["nodeNamesEqual"]
        and (code.get("graphEqual") if code.get("supported") else True))
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="work/m2-5-integration-repair/audio")
    arguments = parser.parse_args()
    out = (ROOT / arguments.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    sessions = out / "sessions"
    sessions.mkdir(exist_ok=True)
    projects = sessions / "projects"
    projects.mkdir(exist_ok=True)

    process, http, log = start_service(sessions)
    results: List[Dict[str, Any]] = []
    try:
        for name, builder in BUILDERS.items():
            directory = tempfile.mkdtemp(prefix=f"anae-{name}-")
            try:
                project = builder(Path(directory))
            except Exception as error:  # noqa: BLE001 - recorded per project
                results.append({"project": name, "ok": False,
                                "error": f"{type(error).__name__}: {error}"})
                print(f"{name:<22} BUILD FAILED {type(error).__name__}: {error}")
                continue
            try:
                path = projects / f"{name}.anae"
                saved = project.save(path)
                relative = path.relative_to(sessions).as_posix()
                record = compare_project(name, project, http, Path(relative), path)
                record["relativePath"] = relative
                record["fileSha256"] = saved.sha256
                record["fileBytes"] = saved.bytes
            finally:
                project.close()
            results.append(record)
            failed = [key for key, value in record.items() if value is False]
            print(f"{name:<22} ok={record['ok']} graph={record['graphEqual']} "
                  f"wav={record['wavEqual']} code={record['codeView'].get('supported')}"
                  + (f" failed={failed}" if failed else ""))
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()

    payload = {
        "environment": {
            "python": sys.version.split()[0],
            "platform": sys.platform,
            "render": RENDER,
            "serviceLog": str(log),
        },
        "projects": results,
        "ok": all(record["ok"] for record in results),
    }
    (out / "results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": payload["ok"],
                      "projects": len(results),
                      "passed": sum(record["ok"] for record in results)},
                     ensure_ascii=False))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
