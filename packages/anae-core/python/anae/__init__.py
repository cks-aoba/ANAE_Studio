"""ANAE Python script facade (``import anae``).

This is the bpy-style authoring entry for ANAE: one :class:`Project` handle, a
``with project.edit() as graph:`` transaction that submits one atomic Core graph
command, node/port/parameter handles, script-friendly module names, offline
``render`` returning an :class:`Audio` buffer, analysis and resumable events.

The facade is additive: it runs on the accepted ``anae_sdk``/Python Core and
does not change the Core rules, project format, HTTP/TS contracts or C ABI.
``anae_sdk`` remains the lower-level, Result-based API for hosts.

Reference::

    import anae

    project = anae.Project()
    with project.edit() as graph:
        noise = graph.add("noise.white")
        lowpass = graph.add("filter.lowpass", cutoff=1200)
        gain = graph.add("gain", value=0.5)
        lfo = graph.add("lfo", rate=0.9)
        graph.connect(noise, lowpass)
        graph.connect(lowpass, gain)
        graph.connect(lfo, gain.modulation)
        graph.output(gain)

    audio = project.render(duration=5, sample_rate=48000)
    project.save("sound.anae")
"""

from __future__ import annotations

from .audio import Analysis, Audio
from .catalog import Catalog, CatalogEntry, default_catalog
from .code import from_code, validate_code
from .errors import (
    AneDeveloperError,
    AneError,
    Cancelled,
    EditContextError,
    Internal,
    InvalidGraph,
    InvalidSchema,
    LockedScope,
    NativeUnavailable,
    NotFound,
    RevisionConflict,
    StaleHandle,
    UnknownModule,
    UnknownParameter,
    UnsupportedCapability,
)
from .events import Event, EventStream
from .graph import Connection, Graph, GraphView, Node, NodeView, ParameterProxy, PortRef
from .models import Layer, Revision, Sample, SaveInfo
from .materials import EmbeddingProvider, Material, MaterialError, SampleLibrary, SampleSelector
from .project import EditSession, Project, open
from .subgraph import Subgraph

__version__ = "0.3.0"

__all__ = [
    Analysis,
    AneDeveloperError,
    AneError,
    Audio,
    Cancelled,
    Catalog,
    CatalogEntry,
    Connection,
    EditContextError,
    EditSession,
    Event,
    EventStream,
    Graph,
    GraphView,
    Internal,
    InvalidGraph,
    InvalidSchema,
    Layer,
    LockedScope,
    NativeUnavailable,
    Node,
    NodeView,
    NotFound,
    ParameterProxy,
    PortRef,
    Project,
    Revision,
    RevisionConflict,
    Sample,
    Material,
    MaterialError,
    SampleLibrary,
    SampleSelector,
    EmbeddingProvider,
    SaveInfo,
    StaleHandle,
    Subgraph,
    UnknownModule,
    UnknownParameter,
    UnsupportedCapability,
    default_catalog,
    from_code,
    validate_code,
    open,
    __version__,
]
