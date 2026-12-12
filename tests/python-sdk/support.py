"""Shared fixtures and helpers for the Python SDK tests (M2.5-07).

The SDK under test lives in ``packages/anae-core/python`` next to the Core. The
acceptance command is run from the migration root as::

    python -B -m unittest discover -s tests/python-sdk -v

``unittest discover`` puts ``tests/python-sdk`` on ``sys.path`` but not the
repository root, so this module adds the package directory once, on first
import, and every test module imports it first.

Fixtures are shared with the accepted suites instead of copied:

* ``tests/python-core/module-catalog.json`` - the 28 accepted ``id@version``
  module definitions;
* ``tests/fixtures/handoff/v4-pilot.soundgraph.json`` - the accepted v4 project
  with a subgraph, public parameters and an embedded sample;
* ``tests/fixtures/handoff/v4-reference.wav`` - the accepted Web Audio render of
  that project (48 kHz stereo, 0.5 s);
* ``docs/contracts/anae-0.2.0.schema.json#/$defs/Error`` - the frozen public
  error object.

The combined project used by the project/events/render tests is constructed at
test time from the v4-pilot fixture (never committed as a new binary fixture):
a top-level ``anae.gate@0.1.0`` is inserted after the pilot's mixer, the graph
output is moved to the gate, and two timeline triggers open/close the gate at
0.05 s / 0.30 s. The gate's event ports are read from the registered module
definition, not hard-coded. Its mono render measures gate windowed RMS
0 / 0.09308966 / 0 (before open / open / after close), the accepted dossier
reading.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from array import array
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
CORE_PYTHON = REPO_ROOT / "packages" / "anae-core" / "python"
if str(CORE_PYTHON) not in sys.path:
    sys.path.insert(0, str(CORE_PYTHON))

from anae_core import ERROR_CODES, native_binding, native_plan, project_v4  # noqa: E402
from anae_core.errors import failure  # noqa: E402
from anae_sdk import (  # noqa: E402
    ProjectSession,
    Sdk,
    create_sdk,
    default_document,
    document_from_project_text,
    serialize_document,
    unwrap,
)

#: The native engine DLL built for the current tree. Tests must verify the
#: *actually loaded* file and the current build fingerprint instead of pinning a
#: hash from an earlier build (07a/Tech-Leader finding: a shared-worktree DLL
#: hash made the suite fail in an independent snapshot).
LIBRARY = REPO_ROOT / "work" / "m2-5-native-engine" / "build" / "anae-native.dll"
HAS_LIBRARY = LIBRARY.exists()
BUILD_JSON = REPO_ROOT / "work" / "m2-5-native-engine" / "build" / "build.json"


def build_artifact(name: str) -> dict:
    """One artifact entry from the current ``build/build.json`` (or ``{}``)."""

    if not BUILD_JSON.exists():
        return {}
    try:
        payload = json.loads(BUILD_JSON.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    for artifact in payload.get("artifacts", []):
        if artifact.get("name") == name:
            return artifact
    return {}


def library_fingerprint(sdk: Any) -> dict:
    """Compare the loaded native library with the current build fingerprint."""

    described = unwrap(sdk.native_library())
    loaded_path = Path(str(described.get("path")))
    actual_sha256 = sha256_bytes(loaded_path.read_bytes()) if loaded_path.is_file() else None
    artifact = build_artifact("anae-native.dll")
    expected_sha256 = artifact.get("sha256")
    return {
        "loadedPath": str(loaded_path),
        "defaultPath": str(LIBRARY),
        "usesDefaultPath": loaded_path.resolve() == LIBRARY.resolve() if LIBRARY.exists() else None,
        "actualSha256": actual_sha256,
        "buildJson": str(BUILD_JSON.relative_to(REPO_ROOT)),
        "buildJsonExists": BUILD_JSON.exists(),
        "buildSha256": expected_sha256,
        "buildBytes": artifact.get("bytes"),
        "actualBytes": loaded_path.stat().st_size if loaded_path.is_file() else None,
        "matchesBuildFingerprint": bool(
            actual_sha256 is not None and expected_sha256 is not None
            and actual_sha256 == expected_sha256
        ),
        "sdkReportedSha256": described.get("sha256"),
    }

MODULE_CATALOG_PATH = REPO_ROOT / "tests" / "python-core" / "module-catalog.json"
MODULE_CATALOG = json.loads(MODULE_CATALOG_PATH.read_text(encoding="utf-8"))
CORE_FIXTURES = json.loads(
    (REPO_ROOT / "tests" / "python-core" / "fixtures.json").read_text(encoding="utf-8"))
PYPROJECT_PATH = CORE_PYTHON / "pyproject.toml"


def distribution_version() -> str:
    """The ``anae-sdk`` distribution version from ``pyproject.toml``."""

    import re

    match = re.search(r'^version\s*=\s*"([^"]+)"',
                      PYPROJECT_PATH.read_text(encoding="utf-8-sig"), re.MULTILINE)
    if match is None:
        raise AssertionError("packages/anae-core/python/pyproject.toml has no version")
    return match.group(1)

V4_PILOT_PATH = REPO_ROOT / "tests" / "fixtures" / "handoff" / "v4-pilot.soundgraph.json"
V4_REFERENCE_PATH = REPO_ROOT / "tests" / "fixtures" / "handoff" / "v4-reference.wav"
SCHEMA_PATH = REPO_ROOT / "docs" / "contracts" / "anae-0.2.0.schema.json"

#: Frozen native/Web-Audio tolerance owned by
#: ``work/m2-5-native-engine/compare-wav.py`` for the modules the v4-pilot
#: exercises: at most one PCM16 LSB of difference and at most one LSB RMS.
REFERENCE_TOLERANCE = {"maxAbsDiffLsb": 1, "rmsDiffLsb": 1.0}
#: Accepted reading of the v4-pilot SDK render against the Web Audio reference
#: (M2.5-07 dossier): 517 of 48000 samples differ by exactly 1 LSB, RMS diff
#: 0.103783 LSB. Pinning the number catches a silent sound-identity regression.
V4_PILOT_REFERENCE_READING = {
    "differentSamples": 517,
    "samples": 48000,
    "maxAbsDiffLsb": 1,
    "rmsDiffLsb": 0.103783,
}
#: Example v4-pilot SDK render digest at 48 kHz stereo 0.5 s seed 42.
V4_PILOT_WAV_SHA256 = (
    "78dcfbcc7d50ec1bf91d26052c813ad7dfb4bd82ccc1598295ffa477c1090c0c"
)
#: Combined project (v4-pilot + gate + two triggers) mono render digest.
COMBINED_MONO_WAV_SHA256 = (
    "bc8a35dbb43ed1c677b4baceb1010b7977c92337199384bf549bedaadf4e97ed"
)
#: Combined project gate windowed RMS readings (mono, 48 kHz, 0.5 s, seed 42).
COMBINED_GATE_WINDOWS = {
    "beforeOpenRms": 0.0,
    "gateOpenRms": 0.09308966,
    "afterCloseRms": 0.0,
}
#: Plain sine 220 Hz -> gain fixtures from the accepted Core fixtures.
PLAIN_GRAPH_ID = "sdk-plain"

_SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# SDk/module fixtures
# ---------------------------------------------------------------------------


def modules() -> list:
    """A fresh deep copy of the accepted 28-entry module catalog."""

    return copy.deepcopy(MODULE_CATALOG)


def define_module(module_id: str, source_id: str = "anae.gain") -> dict:
    """A copy of a registered module renamed to ``module_id`` (L0 extension)."""

    source = next(entry for entry in MODULE_CATALOG if entry["id"] == source_id)
    definition = copy.deepcopy(source)
    definition["id"] = module_id
    definition["description"] = f"registered test module {module_id}"
    return definition


def subgraph_definition(module_id: str = "anae.subgraph.sdk-test-ext",
                        version: str = "0.1.0",
                        frequency: float = 330.0) -> dict:
    """A minimal valid subgraph definition (``anae.subgraph.*`` id, L1 data)."""

    return {
        "schemaVersion": "0.2.0",
        "id": module_id,
        "version": version,
        "description": "SDK extension test subgraph",
        "inputs": [],
        "outputs": [{
            "id": "audioOut",
            "kind": "audio",
            "source": {"nodeId": "osc", "portId": "audioOut"},
        }],
        "parameters": [],
        "nodes": [{
            "id": "osc",
            "moduleId": "anae.sine",
            "moduleVersion": "0.1.0",
            "layerId": "local",
            "parameters": {"frequency": frequency},
        }],
        "connections": [],
    }


def new_sdk(*, allow_node_lock: bool = False,
            allow_layer_lock: bool = False, **options: Any) -> Sdk:
    return create_sdk(modules(), allow_node_lock=allow_node_lock,
                      allow_layer_lock=allow_layer_lock, **options)


def plain_operations(graph_id: str = PLAIN_GRAPH_ID) -> list:
    """sine 220 Hz -> gain 0.2 -> output, as one all-or-nothing batch."""

    del graph_id  # the operations do not carry the graph id; commands do
    return [
        {"type": "node.add", "node": {
            "id": "osc", "moduleId": "anae.sine", "moduleVersion": "0.1.0",
            "layerId": "main", "parameters": {"frequency": 220}}},
        {"type": "node.add", "node": {
            "id": "amp", "moduleId": "anae.gain", "moduleVersion": "0.1.0",
            "layerId": "main", "parameters": {"gain": 0.2}}},
        {"type": "connection.add", "connection": {
            "id": "osc-amp",
            "from": {"nodeId": "osc", "portId": "audioOut"},
            "to": {"nodeId": "amp", "portId": "audioIn"}}},
        {"type": "output.set", "output": {"nodeId": "amp", "portId": "audioOut"}},
    ]


def parameter_command(value: float, command_id: str, expected_revision: int,
                      node_id: str = "amp", parameter_id: str = "gain",
                      graph_id: str = PLAIN_GRAPH_ID) -> dict:
    return {
        "schemaVersion": "0.2.0",
        "type": "graph.apply",
        "graphId": graph_id,
        "commandId": command_id,
        "expectedRevision": expected_revision,
        "operations": [{
            "type": "parameter.set",
            "nodeId": node_id,
            "parameterId": parameter_id,
            "value": value,
        }],
    }


def plain_session(test: unittest.TestCase, sdk: Sdk,
                  graph_id: str = PLAIN_GRAPH_ID) -> ProjectSession:
    """Create the reference plain project and build the sine -> gain graph."""

    session = unwrap(sdk.create_project(graph_id, seed=42))
    applied = session.apply_operations(plain_operations(graph_id), command_id="plain-build")
    test.assertTrue(applied["ok"], f"plain graph build failed: {applied.get('error')}")
    return session


def sine_gain_operations(frequency: float = 440.0, gain: float = 0.5,
                         layer_id: str = "main") -> list:
    return [
        {"type": "node.add", "node": {
            "id": "osc", "moduleId": "anae.sine", "moduleVersion": "0.1.0",
            "layerId": layer_id, "parameters": {"frequency": frequency}}},
        {"type": "node.add", "node": {
            "id": "amp", "moduleId": "anae.gain", "moduleVersion": "0.1.0",
            "layerId": layer_id, "parameters": {"gain": gain}}},
        {"type": "connection.add", "connection": {
            "id": "osc-amp",
            "from": {"nodeId": "osc", "portId": "audioOut"},
            "to": {"nodeId": "amp", "portId": "audioIn"}}},
        {"type": "output.set", "output": {"nodeId": "amp", "portId": "audioOut"}},
    ]


# ---------------------------------------------------------------------------
# v4-pilot / combined project fixtures (built at test time)
# ---------------------------------------------------------------------------


def v4_pilot_text() -> str:
    return V4_PILOT_PATH.read_text(encoding="utf-8")


def v4_pilot_document() -> dict:
    """Parse the accepted v4-pilot fixture through the accepted reader."""

    parsed = project_v4.parse_v4_project(v4_pilot_text(), modules())
    if not parsed["ok"]:
        raise AssertionError(f"the accepted v4-pilot fixture no longer parses: {parsed['error']}")
    document = project_v4.v4_project_to_document(parsed["value"]["project"])
    document = copy.deepcopy(document)
    document["_diagnostics"] = list(parsed["value"].get("diagnostics") or [])
    return document


def gate_event_ports() -> tuple[str, str]:
    """The gate's two event input port ids, read from the registered catalog."""

    gate = next(entry for entry in MODULE_CATALOG if entry["id"] == "anae.gate")
    event_ports = [port["id"] for port in gate.get("inputs") or []
                   if port.get("kind") == "event"]
    if len(event_ports) < 2:
        raise AssertionError("anae.gate no longer has two event inputs")
    return event_ports[0], event_ports[1]


_COMBINED_TEXT: Optional[str] = None


def combined_project_text() -> str:
    """v4-pilot + top-level gate + output reroute + two timeline triggers.

    The serialized text is produced by the accepted v4 writer
    (``anae_core.project_v4.serialize_v4_project``) from the accepted reader's
    authored document, exactly as the dossier constructed the project.
    """

    global _COMBINED_TEXT
    if _COMBINED_TEXT is not None:
        return _COMBINED_TEXT
    document = v4_pilot_document()
    document.pop("_diagnostics", None)
    graph = document["graph"]
    open_port, close_port = gate_event_ports()
    graph["nodes"].append({
        "id": "gate",
        "moduleId": "anae.gate",
        "moduleVersion": "0.1.0",
        "layerId": "main",
        "parameters": {},
    })
    graph["connections"].append({
        "id": "mix-gate",
        "from": {"nodeId": "mix", "portId": "audioOut"},
        "to": {"nodeId": "gate", "portId": "audioIn"},
    })
    graph["output"] = {"nodeId": "gate", "portId": "audioOut"}
    graph["timeline"].extend([
        {"id": "gate-open", "type": "trigger", "timeSeconds": 0.05,
         "target": {"nodeId": "gate", "portId": open_port}},
        {"id": "gate-close", "type": "trigger", "timeSeconds": 0.30,
         "target": {"nodeId": "gate", "portId": close_port}},
    ])
    serialized = serialize_document(document, modules())
    if not serialized["ok"]:
        raise AssertionError(f"the combined project no longer serializes: {serialized['error']}")
    _COMBINED_TEXT = serialized["value"]
    return _COMBINED_TEXT


def open_combined_project(sdk: Sdk) -> ProjectSession:
    opened = sdk.open_project_text(combined_project_text())
    if not opened["ok"]:
        raise AssertionError(f"the combined project no longer opens: {opened['error']}")
    return opened["value"]


#: Gate audio window boundaries used by the events/render tests:
#: silent before the 0.05 s open, audible while open, silent after the 0.30 s close.
GATE_WINDOWS = ((0.0, 0.04), (0.06, 0.29), (0.32, 0.50))


# ---------------------------------------------------------------------------
# WAV / PCM helpers
# ---------------------------------------------------------------------------


def write_test_wav(path: os.PathLike | str, *, seconds: float = 0.1,
                   frequency: float = 440.0, sample_rate: int = 48000,
                   channels: int = 1, amplitude: float = 0.25) -> Path:
    """Write a deterministic PCM16 WAV fixture, no repository state involved.

    Sample-import tests used to read ``examples/python-sdk/out/quick-start.wav``,
    which only exists after somebody runs the example; a generated fixture makes
    the test independent of earlier runs. The generator is a plain sine with an
    integer frame count, so the bytes are identical on every platform.
    """

    import math

    target = Path(path)
    frames = int(round(seconds * sample_rate))
    peak = int(amplitude * 32767)
    samples = array("h")
    for index in range(frames):
        value = int(peak * math.sin(2.0 * math.pi * frequency * index / sample_rate))
        for _ in range(channels):
            samples.append(value)
    target.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(target), "wb") as sink:
        sink.setnchannels(channels)
        sink.setsampwidth(2)
        sink.setframerate(sample_rate)
        sink.writeframes(samples.tobytes())
    return target


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_pcm16_file(path: os.PathLike | str) -> tuple[int, int, int, array]:
    with wave.open(str(path), "rb") as source:
        return (source.getframerate(), source.getnchannels(),
                source.getnframes(), array("h", source.readframes(source.getnframes())))


def decode_pcm16_wav_bytes(data: bytes) -> tuple[int, int, int, array]:
    import io

    with wave.open(io.BytesIO(data), "rb") as source:
        return (source.getframerate(), source.getnchannels(),
                source.getnframes(), array("h", source.readframes(source.getnframes())))


def wav_metrics(reference: Sequence[int], actual: Sequence[int]) -> dict:
    """PCM16 sample comparison shaped like ``compare-wav.py``'s per-plan rows."""

    count = min(len(reference), len(actual))
    different = 0
    maximum = 0
    total = 0
    for index in range(count):
        difference = actual[index] - reference[index]
        if difference:
            different += 1
            total += difference * difference
            maximum = max(maximum, abs(difference))
    return {
        "samples": count,
        "differentSamples": different,
        "maxAbsDiffLsb": maximum,
        "rmsDiffLsb": round(math.sqrt(total / count), 6) if count else 0.0,
    }


def window_rms(pcm: array, channels: int, start_seconds: float, end_seconds: float,
               sample_rate: int = 48000) -> float:
    start = int(start_seconds * sample_rate) * channels
    end = min(int(end_seconds * sample_rate) * channels, len(pcm))
    window = pcm[start:end]
    if not window:
        return 0.0
    return math.sqrt(sum(value * value for value in window) / len(window)) / 32768.0


def gate_windows(wav_bytes: bytes, channels: int = 1,
                 windows: Iterable[tuple[float, float]] = GATE_WINDOWS) -> dict:
    rate, wav_channels, _, pcm = decode_pcm16_wav_bytes(wav_bytes)
    if wav_channels != channels:
        raise AssertionError(f"expected {channels} channel(s), got {wav_channels}")
    readings = [window_rms(pcm, wav_channels, start, end, rate)
                for start, end in windows]
    return {
        "beforeOpenRms": readings[0],
        "gateOpenRms": readings[1],
        "afterCloseRms": readings[2],
        "frames": len(pcm) // wav_channels,
        "sampleRate": rate,
        "channels": wav_channels,
    }


def wav_header(data: bytes) -> dict:
    """Read the canonical PCM16 RIFF header fields of an in-memory WAV."""

    if len(data) < 44 or data[0:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise AssertionError("the SDK returned bytes that are not a RIFF/WAVE file")
    import struct

    audio_format, channels, sample_rate = struct.unpack("<HHI", data[20:28])
    bits = struct.unpack("<H", data[34:36])[0]
    data_size = struct.unpack("<I", data[40:44])[0]
    return {
        "audioFormat": audio_format,
        "channels": channels,
        "sampleRate": sample_rate,
        "bits": bits,
        "dataBytes": data_size,
        "bytes": len(data),
    }


# ---------------------------------------------------------------------------
# Contract error-object validation
# ---------------------------------------------------------------------------

try:  # jsonschema is the acceptance dependency of the error-schema test
    from jsonschema import Draft202012Validator

    ERROR_VALIDATOR = Draft202012Validator({
        "$ref": "#/$defs/Error",
        "$defs": _SCHEMA["$defs"],
    })
except ModuleNotFoundError:  # pragma: no cover - the workspace ships jsonschema
    Draft202012Validator = None  # type: ignore[assignment]
    ERROR_VALIDATOR = None  # type: ignore[assignment]


def error_definition() -> dict:
    return _SCHEMA["$defs"]["Error"]


def assert_public_error(test: unittest.TestCase, result: Any,
                        expected_codes: Optional[Sequence[str] | str] = None) -> dict:
    """Assert ``result`` is the strict public failure shape; return its error dict."""

    test.assertIsInstance(result, dict, f"a public failure must be a Result dict, got {result!r}")
    test.assertIs(result.get("ok"), False,
                  f"expected a public failure, got ok={result.get('ok')!r}: {result!r}")
    test.assertIn("error", result)
    test.assertEqual(set(result.keys()), {"ok", "error"},
                     "a failure Result carries exactly ok and error")
    error = result["error"]
    test.assertIsInstance(error, dict)
    test.assertIn("code", error)
    test.assertIn(error["code"], ERROR_CODES,
                  f"error code {error['code']!r} is not one of the frozen codes")
    test.assertIsInstance(error.get("message"), str)
    test.assertTrue(error["message"].strip(), "a public error needs a diagnostic message")
    test.assertTrue(set(error.keys()) <= {"code", "message", "path"},
                    f"unexpected error fields: {error!r}")
    if expected_codes is not None:
        codes = [expected_codes] if isinstance(expected_codes, str) else list(expected_codes)
        test.assertIn(error["code"], codes,
                      f"expected one of {codes}, got {error['code']}: {error['message']}")
    if ERROR_VALIDATOR is None:  # pragma: no cover
        test.skipTest("jsonschema is required to validate the public error object")
    problems = sorted(ERROR_VALIDATOR.iter_errors(error), key=lambda item: list(item.path))
    test.assertEqual(
        [problem.message for problem in problems], [],
        f"the public error does not validate against #/$defs/Error: {error!r}")
    return error


def assert_ok(test: unittest.TestCase, result: dict, context: str = "") -> Any:
    test.assertIsInstance(result, dict, f"{context}: expected a Result dict")
    test.assertTrue(result.get("ok"), f"{context}: expected success, got {result.get('error')}")
    return result.get("value")


# ---------------------------------------------------------------------------
# Events helpers
# ---------------------------------------------------------------------------


def event_records(session: ProjectSession) -> list:
    return unwrap(session.events())["events"]


def event_types(session: ProjectSession) -> list[str]:
    return [record["type"] for record in event_records(session)]


def events_of_type(session: ProjectSession, event_type: str) -> list:
    return [record for record in event_records(session) if record["type"] == event_type]


# ---------------------------------------------------------------------------
# Temp workspace / subprocess helpers
# ---------------------------------------------------------------------------


def temp_dir(test: unittest.TestCase, prefix: str = "anae-sdk-") -> Path:
    directory = Path(tempfile.mkdtemp(prefix=prefix))
    test.addCleanup(shutil.rmtree, directory, True)
    return directory


def run_python(script: str, *, env: Optional[Mapping[str, str]] = None,
               timeout: int = 120) -> subprocess.CompletedProcess:
    """Run one Python snippet from the migration root with the package on path.

    The snippet is prefixed with the same ``sys.path`` setup the test modules
    use, so a subprocess reproduces the documented import recipe.
    """

    preamble = (
        "import sys\n"
        f"sys.path.insert(0, {str(CORE_PYTHON)!r})\n"
        "import json\n"
    )
    environment = dict(os.environ)
    if env:
        environment.update({str(key): str(value) for key, value in env.items()})
    return subprocess.run(
        [sys.executable, "-B", "-c", preamble + script],
        cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=timeout,
        env=environment,
    )


def parse_stdout_json(completed: subprocess.CompletedProcess) -> dict:
    """Return the last stdout line that parses as a JSON object."""

    for line in reversed(completed.stdout.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)
    raise AssertionError(
        f"the subprocess printed no JSON object.\nstdout:\n{completed.stdout}\n"
        f"stderr:\n{completed.stderr}")


__all__ = [
    "BUILD_JSON",
    "COMBINED_GATE_WINDOWS",
    "COMBINED_MONO_WAV_SHA256",
    "CORE_FIXTURES",
    "CORE_PYTHON",
    "ERROR_VALIDATOR",
    "GATE_WINDOWS",
    "HAS_LIBRARY",
    "HERE",
    "LIBRARY",
    "MODULE_CATALOG",
    "MODULE_CATALOG_PATH",
    "PLAIN_GRAPH_ID",
    "ProjectSession",
    "REFERENCE_TOLERANCE",
    "REPO_ROOT",
    "Sdk",
    "V4_PILOT_PATH",
    "V4_PILOT_REFERENCE_READING",
    "V4_PILOT_WAV_SHA256",
    "V4_REFERENCE_PATH",
    "assert_ok",
    "assert_public_error",
    "build_artifact",
    "combined_project_text",
    "decode_pcm16_wav_bytes",
    "define_module",
    "error_definition",
    "event_records",
    "event_types",
    "events_of_type",
    "gate_event_ports",
    "gate_windows",
    "library_fingerprint",
    "modules",
    "new_sdk",
    "open_combined_project",
    "parse_stdout_json",
    "plain_operations",
    "plain_session",
    "read_pcm16_file",
    "run_python",
    "sha256_bytes",
    "sine_gain_operations",
    "subgraph_definition",
    "temp_dir",
    "v4_pilot_document",
    "v4_pilot_text",
    "wav_header",
    "wav_metrics",
    "window_rms",
    "write_test_wav",
]
