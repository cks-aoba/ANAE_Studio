"""ANAE Python SDK (M2.5-07).

The formal Python authoring entry for ANAE. It is a thin façade over the
accepted Python Core: ``anae_core`` owns graph validation, transactions,
revisions, locks, undo, subgraphs, v4 project files, execution planning and the
native binding; this package adds one authoritative project session, file I/O,
an ordered revision/execution event stream, render/preview/export/analysis and a
strict public-error boundary.

Public API::

    from anae_sdk import create_sdk, Sdk, ProjectSession
    from anae_core import unwrap, ERROR_CODES, failure, ok

    sdk = create_sdk(modules)                      # registered NodeDefinition list
    session = unwrap(sdk.create_project("demo"))
    unwrap(session.apply_operations([...]))        # graph.apply semantics
    unwrap(session.commit_operations([...]))       # document transaction
    unwrap(session.export("out.wav"))              # real native DLL → WAV
    events = unwrap(session.events(after_sequence=0))

Every operation method (apply/commit/undo/save/render/preview/export/analyze/
import/... ) returns the Core ``Result`` shape and never raises for a contract
failure; query methods (``revision``/``read_graph``/``definitions``/... ) return
detached plain values, and ``event_stream`` returns an iterator. Programming
misuse that cannot be represented as a contract result (for example
``create_sdk`` with a non-list catalog, or two sessions with the same id) raises
``TypeError``/``ValueError``. The SDK shares the exact same project state and
revision stream that the future FastAPI/Studio entry (card 08) is meant to
expose: one ``Sdk`` per process, one ``ProjectSession`` per open project,
queries return detached copies and mutations go through the workspace's atomic
commit boundary.
"""

from anae_core.errors import (
    ERROR_CODES,
    CoreResultError,
    error_code,
    failure,
    is_ok,
    ok,
    unwrap,
)

from .analysis import analyze_samples, decode_pcm16_samples, encode_wav_bytes, parse_pcm16_wav
from .errors import SdkError, sdk_failure
from .events import EventLog
from .project_io import default_document, document_from_project_text, serialize_document
from .session import ProjectSession
from .sdk import Sdk, create_sdk

#: The ``anae-sdk`` distribution version (``pyproject.toml``); ``anae``,
#: ``anae_sdk`` and ``anae_core`` ship in one wheel, so the two facade packages
#: report it. ``anae_core.__version__`` tracks the SoundGraph contract instead.
__version__ = "0.3.0"

__all__ = [
    "CoreResultError",
    "ERROR_CODES",
    "EventLog",
    "ProjectSession",
    "Sdk",
    "SdkError",
    "analyze_samples",
    "create_sdk",
    "decode_pcm16_samples",
    "default_document",
    "document_from_project_text",
    "encode_wav_bytes",
    "error_code",
    "failure",
    "is_ok",
    "ok",
    "parse_pcm16_wav",
    "sdk_failure",
    "serialize_document",
    "unwrap",
]
