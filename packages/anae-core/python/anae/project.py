"""``anae.Project``: the script-level project handle.

The facade is additive: it keeps one accepted ``anae_sdk.Sdk`` + one
``ProjectSession`` per :class:`Project` and translates the bpy-like script
surface (handles, keyword parameters, context-managed edits) into the existing
atomic Core commands. No Core rule, project format or HTTP/TS contract changes.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Mapping, Optional

from anae_core.subgraph import normalize_subgraph_definition, subgraph_call_definition
from anae_sdk import create_sdk
from anae_sdk.sdk import Sdk

from .audio import Analysis, Audio
from .catalog import Catalog, default_catalog
from .errors import (
    AneDeveloperError,
    EditContextError,
    InvalidSchema,
    NativeUnavailable,
    UnsupportedCapability,
    error_from_result,
    raise_for_result,
)
from .events import EventStream
from .graph import Graph, GraphView
from .models import Revision, Sample, SaveInfo
from .subgraph import Subgraph

__all__ = ["EditSession", "Project", "open"]


def _native_missing(result: Mapping[str, Any]) -> bool:
    error = result.get("error") if isinstance(result, Mapping) else None
    message = str((error or {}).get("message", "")) if isinstance(error, Mapping) else ""
    return "native engine library" in message or "build.ps1" in message


def _raise_render_failure(result: Mapping[str, Any]) -> None:
    if _native_missing(result):
        raise NativeUnavailable(
            "the native engine library is missing; build it with "
            "`powershell -File packages/native-engine/build.ps1` or set "
            "ANAE_NATIVE_LIBRARY before render/preview/export",
            result=dict(result),
        )
    raise error_from_result(result)


class EditSession:
    """``with project.edit() as graph:`` — one atomic graph command."""

    def __init__(self, project: "Project", *, expected_revision: Optional[int] = None,
                 command_id: Optional[str] = None) -> None:
        self._project = project
        self._expected_revision = expected_revision
        self._command_id = command_id
        self._graph: Optional[Graph] = None
        self._entered = False

    @property
    def command_id(self) -> str:
        return str(self._command_id)

    def __enter__(self) -> Graph:
        project = self._project
        project._ensure_open()
        if project._active_edit is not None:
            raise EditContextError("nested project.edit() blocks are not supported")
        if not isinstance(self._expected_revision, (type(None), int)) or \
                isinstance(self._expected_revision, bool):
            raise AneDeveloperError("expected_revision must be an integer or None")
        if self._command_id is None:
            self._command_id = project._sdk.next_id("edit")
        graph = Graph(project, command_id=str(self._command_id))
        project._active_edit = self
        self._graph = graph
        self._entered = True
        return graph

    def __exit__(self, exc_type, exc_value, traceback) -> bool:
        project = self._project
        graph = self._graph
        try:
            if graph is not None and self._entered and exc_type is None:
                project._commit_graph(
                    graph,
                    expected_revision=self._expected_revision,
                    command_id=str(self._command_id),
                )
                pending_samples = graph._take_pending_samples()
                if pending_samples:
                    project._commit_sample_bindings(pending_samples)
        finally:
            if graph is not None:
                graph._close()
            if project._active_edit is self:
                project._active_edit = None
            self._entered = False
        return False


class Project:
    """One open ANAE project (new or opened from a file)."""

    def __init__(self, path: Optional[str | Path] = None, *,
                 catalog: Optional[Catalog] = None,
                 sdk: Optional[Sdk] = None,
                 graph_id: str = "project",
                 seed: int = 42,
                 library: Any = None,
                 library_path: Optional[str] = None) -> None:
        if sdk is not None:
            self._sdk = sdk
            self._owns_sdk = False
            base = catalog if catalog is not None else Catalog(sdk.base_modules())
        else:
            base = catalog if catalog is not None else default_catalog()
            self._sdk = create_sdk(base.definitions,
                                   library=library, library_path=library_path)
            self._owns_sdk = True
        self._base_catalog = base
        self._subgraph_definitions: list = []
        self.catalog = base
        self._active_edit: Any = None
        self._closed = False
        self._owns_session = True
        if path is not None:
            self._session = raise_for_result(self._sdk.open_project(str(path)))
            self._path: Optional[Path] = Path(str(path)).resolve()
        else:
            self._session = raise_for_result(
                self._sdk.create_project(graph_id, seed=int(seed)))
            self._path = None
        self._load_document_state()

    # -- lifecycle ----------------------------------------------------------
    @classmethod
    def from_session(cls, session: Any, *,
                     catalog: Optional[Catalog] = None) -> "Project":
        """Wrap an existing ``ProjectSession`` without owning it.

        Used by the HTTP service/editor: code generation and apply run against
        the same authoritative session, and closing the wrapper must not close
        the service's session.
        """

        project = cls.__new__(cls)
        project._sdk = getattr(session, "_sdk", None)
        project._owns_sdk = False
        project._owns_session = False
        base = catalog if catalog is not None else Catalog(session.modules())
        project._base_catalog = base
        project._subgraph_definitions = []
        project.catalog = base
        project._active_edit = None
        project._closed = False
        project._session = session
        path = getattr(session, "path", None)
        project._path = Path(str(path)).resolve() if path else None
        project._load_document_state()
        return project

    def _load_document_state(self) -> None:
        document = self._session.read_document()
        self._document = document
        self._revision = Revision.from_plain(self._session.revision())
        graph = document.get("graph") if isinstance(document, Mapping) else {}
        layers = (graph or {}).get("layers") or []
        self._default_layer_id = (
            str(layers[0]["id"])
            if layers and isinstance(layers[0], Mapping) else "main")
        definitions = []
        for raw in document.get("subgraphDefinitions") or []:
            normalized = normalize_subgraph_definition(raw)
            if normalized:
                definitions.append(copy.deepcopy(normalized))
        self._subgraph_definitions = definitions
        self._refresh_catalog()

    def _refresh_catalog(self) -> None:
        call_definitions = [subgraph_call_definition(definition)
                            for definition in self._subgraph_definitions]
        self.catalog = Catalog([*self._base_catalog.definitions, *call_definitions])

    @property
    def document(self) -> Mapping[str, Any]:
        """Read-only snapshot of the authored v4 document."""

        self._ensure_open()
        return copy.deepcopy(self._session.read_document())

    @property
    def subgraph_definitions(self) -> tuple:
        return tuple(copy.deepcopy(self._subgraph_definitions))

    @property
    def samples(self) -> tuple:
        self._ensure_open()
        assets = self._session.read_document().get("assets") or []
        return tuple(Sample.from_plain({
            "assetId": asset.get("assetId"), "name": asset.get("name"),
            "mimeType": asset.get("mimeType"),
            "sampleRate": (asset.get("sampleRate") or 0),
            "channels": (asset.get("channels") or 0),
            "durationSeconds": (asset.get("durationSeconds") or 0.0),
        }) for asset in assets if isinstance(asset, Mapping))

    def add_sample(self, source: Any, *, name: Optional[str] = None, **region) -> Sample:
        """Embed PCM16 WAV bytes/path or an offline Material region."""
        from .materials import Material, MaterialError

        self._ensure_open()
        if self._active_edit is not None:
            raise EditContextError(
                "import samples before project.edit(); then pass sample= to graph.add")
        if isinstance(source, Material):
            if source.origin != "private":
                rights = source.metadata["rights"]
                if not rights["embed"] or not rights["modify"]:
                    raise MaterialError("RIGHTS_DENIED", source.asset_id)
            name = name or source.asset_id[:16] + ".wav"
            source = source.preview(**region)
        elif region:
            raise TypeError("Region options require an anae.Material")
        result = self._session.import_sample(source, name=name)
        value = raise_for_result(result)
        self._load_document_state()
        return Sample.from_plain(value)

    def subgraph(self, name: str, *, id: Optional[str] = None,
                 version: str = "0.1.0",
                 description: Optional[str] = None) -> Subgraph:
        """Start a new subgraph definition builder (commit with ``sub.edit()``)."""

        self._ensure_open()
        if self._active_edit is not None:
            raise EditContextError(
                "define subgraphs outside project.edit(); the definition commits "
                "before call nodes are added")
        candidate = Subgraph(self, name, id=id, version=version,
                             description=description)
        for definition in self._subgraph_definitions:
            if (definition.get("id") == candidate.id
                    and definition.get("version") == candidate.version):
                raise UnsupportedCapability(
                    f"subgraph {candidate.key} already exists; editing an existing "
                    "definition is not supported in B0, create a new version")
        return candidate

    def _commit_definition(self, definition: Mapping[str, Any],
                           graph: Any, command_id: str) -> None:
        result = self._session.commit_operations(
            [{"type": "definition.put", "definition": copy.deepcopy(dict(definition))}],
            edit_id=command_id)
        raise_for_result(result)
        self._load_document_state()

    def set_metadata(self, *, layout: Optional[Mapping[str, Any]] = None,
                     node_names: Optional[Mapping[str, Any]] = None) -> Revision:
        """Set editor layout / display names as one metadata transaction."""

        self._ensure_open()
        if self._active_edit is not None:
            raise EditContextError("cannot set metadata inside project.edit()")
        current = self._session.read_document()
        operation: dict = {"type": "metadata.set"}
        if layout is not None:
            operation["layout"] = copy.deepcopy(dict(layout))
        if node_names is not None:
            operation["nodeNames"] = copy.deepcopy(dict(node_names))
        result = self._session.commit_operations([operation], edit_id="sdk-metadata")
        raise_for_result(result)
        self._load_document_state()
        return self._revision

    def _commit_sample_bindings(self, pending: Any) -> None:
        bindings = copy.deepcopy(
            (self._session.read_document().get("sampleBindings") or {}))
        for node_id, sample in pending:
            bindings[str(node_id)] = sample.as_binding()
        result = self._session.commit_operations(
            [{"type": "metadata.set", "sampleBindings": bindings}],
            edit_id=f"sdk-sample-bind-{len(pending)}")
        raise_for_result(result)
        self._load_document_state()

    @classmethod
    def open(cls, path: str | Path, **options: Any) -> "Project":
        return cls(path=path, **options)

    @property
    def is_open(self) -> bool:
        if self._closed:
            return False
        closed = getattr(self._session, "closed", False)
        return not (closed() if callable(closed) else closed)

    def __enter__(self) -> "Project":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> bool:
        self.close()
        return False

    def close(self) -> None:
        if self._closed:
            return
        if self._active_edit is not None:
            raise AneDeveloperError("cannot close a project inside project.edit()")
        self._closed = True
        if getattr(self, "_owns_session", True):
            self._session.close()
        if self._owns_sdk:
            self._sdk.close()

    def __repr__(self) -> str:
        return (f"<Project {self._revision.graph_id} rev {self._revision.graph_revision}"
                f"{' at ' + str(self._path) if self._path else ''}>{'' if self.is_open else ' (closed)'}")

    # -- low-level access (advanced users / host code) ----------------------
    @property
    def sdk(self) -> Sdk:
        return self._sdk

    @property
    def session(self) -> Any:
        return self._session

    @property
    def path(self) -> Optional[Path]:
        return self._path

    @property
    def graph_id(self) -> str:
        return self._revision.graph_id

    @property
    def default_layer_id(self) -> str:
        return self._default_layer_id

    def _ensure_open(self) -> None:
        if not self.is_open:
            raise AneDeveloperError("this Project is closed")

    # -- revisions / snapshots ---------------------------------------------
    @property
    def revision(self) -> Revision:
        return self._revision

    @property
    def graph_revision(self) -> int:
        return self._revision.graph_revision

    @property
    def definition_revision(self) -> int:
        return self._revision.definition_revision

    def refresh(self) -> Revision:
        """Re-read the authoritative revision and graph snapshot."""

        self._ensure_open()
        self._revision = Revision.from_plain(self._session.revision())
        self._document = self._session.read_graph()
        return self._revision

    @property
    def graph(self) -> GraphView:
        """Read-only snapshot of the current graph."""

        self._ensure_open()
        return GraphView.from_plain(self._session.read_graph(), revision=self._revision)

    @property
    def timeline(self) -> tuple:
        return tuple(self.graph.timeline)

    # -- editing ------------------------------------------------------------
    def edit(self, *, expected_revision: Optional[int] = None,
             command_id: Optional[str] = None) -> EditSession:
        """Open a transaction block; the exit submits one atomic graph command."""

        self._ensure_open()
        return EditSession(self, expected_revision=expected_revision,
                           command_id=command_id)

    def _commit_graph(self, graph: Graph, *, expected_revision: Optional[int],
                      command_id: str) -> Optional[Revision]:
        operations = graph._pending_operations
        if not operations:
            return None
        result = self._session.apply_operations(
            operations, command_id=command_id, expected_revision=expected_revision)
        value = raise_for_result(result)
        del value
        self._load_document_state()
        return self._revision

    def undo(self) -> Revision:
        """Undo one committed operation (monotonic revision, voided command ids).

        The current revision is sent as the expectation, so a project changed by
        another writer answers ``REVISION_CONFLICT`` instead of undoing their
        work (M2.5-10h).
        """

        self._ensure_open()
        if self._active_edit is not None:
            raise EditContextError("cannot undo inside project.edit()")
        value = raise_for_result(self._session.undo(
            expected_graph_revision=self._revision.graph_revision,
            expected_definition_revision=self._revision.definition_revision))
        del value
        self._load_document_state()
        return self._revision

    def redo(self) -> Revision:
        """Re-apply the last undone operation (M2.5-10f-02)."""

        self._ensure_open()
        if self._active_edit is not None:
            raise EditContextError("cannot redo inside project.edit()")
        value = raise_for_result(self._session.redo(
            expected_graph_revision=self._revision.graph_revision,
            expected_definition_revision=self._revision.definition_revision))
        del value
        self._load_document_state()
        return self._revision

    def history(self) -> dict:
        """Usable undo/redo depth of this session (``undoDepth``/``redoDepth``)."""

        self._ensure_open()
        return raise_for_result(self._session.history())

    # -- project files ------------------------------------------------------
    def save(self, path: Optional[str | Path] = None) -> SaveInfo:
        """Write the v4 ``anae-project`` JSON (``.anae`` is a plain extension)."""

        self._ensure_open()
        target = Path(path) if path is not None else self._path
        if target is None:
            raise AneDeveloperError("this project has no saved path; pass a path to save()")
        if self._active_edit is not None:
            raise EditContextError("cannot save inside project.edit()")
        value = raise_for_result(self._session.save(target))
        info = SaveInfo.from_plain(value)
        self._path = info.path
        return info

    # -- graph <-> code view ------------------------------------------------
    def to_code(self, *, include_project_creation: bool = True,
                include_save: bool = False,
                project_path: Optional[str] = None,
                assets_dir: str = "assets") -> str:
        """Generate a readable Python script that rebuilds the current document."""

        self._ensure_open()
        from .code import project_to_code

        return project_to_code(self, include_project_creation=include_project_creation,
                               include_save=include_save, project_path=project_path,
                               assets_dir=assets_dir)

    @property
    def code(self) -> str:
        """The readable Python view of the current graph (see ``to_code``)."""

        return self.to_code()

    def save_code(self, path: str | Path, *, extract_assets: bool = True,
                  assets_dir: str = "assets", **options: Any) -> Path:
        """Write the code view (and extracted embedded samples) to disk."""

        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.to_code(assets_dir=assets_dir, **options),
                          encoding="utf-8")
        if extract_assets:
            from .code import asset_files

            destination = target.parent / Path(assets_dir)
            destination.mkdir(parents=True, exist_ok=True)
            for entry in asset_files(self.session.read_document()):
                (destination / entry["filename"]).write_bytes(entry["payload"])
        return target

    # -- execution ----------------------------------------------------------
    @staticmethod
    def _render_options(*, duration: Optional[float], duration_seconds: Optional[float],
                        sample_rate: int, block_frames: int, channels: int,
                        seed: Optional[int], expected_revision: Optional[int]) -> dict:
        if duration is not None and duration_seconds is not None and \
                float(duration) != float(duration_seconds):
            raise AneDeveloperError("pass either duration= or duration_seconds=, not both")
        seconds = duration if duration is not None else duration_seconds
        if seconds is None:
            seconds = 1.0
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds <= 0:
            raise AneDeveloperError("render duration must be a positive number")
        options: dict[str, Any] = {
            "duration_seconds": float(seconds),
            "sample_rate": int(sample_rate),
            "block_frames": int(block_frames),
            "channels": int(channels),
        }
        if seed is not None:
            options["seed"] = int(seed)
        if expected_revision is not None:
            options["expected_revision"] = int(expected_revision)
        return options

    def render(self, duration: Optional[float] = None, *,
               duration_seconds: Optional[float] = None,
               sample_rate: int = 48000, block_frames: int = 128,
               channels: int = 1, seed: Optional[int] = None,
               expected_revision: Optional[int] = None,
               progress: Any = None, cancel: Any = None) -> Audio:
        """Render offline through the native engine; returns an ``Audio`` buffer."""

        self._ensure_open()
        if self._active_edit is not None:
            raise EditContextError("cannot render inside project.edit(); leave the block first")
        options = self._render_options(
            duration=duration, duration_seconds=duration_seconds,
            sample_rate=sample_rate, block_frames=block_frames,
            channels=channels, seed=seed, expected_revision=expected_revision)
        if progress is not None:
            options["progress"] = progress
        if cancel is not None:
            options["cancel"] = cancel
        result = self._session.render(**options)
        if not result.get("ok"):
            _raise_render_failure(result)
        value = result.get("value") or {}
        return Audio.from_plain(value)

    def preview(self, duration: float = 0.5, *,
                duration_seconds: Optional[float] = None,
                sample_rate: int = 48000, block_frames: int = 128,
                channels: int = 1, seed: Optional[int] = None,
                expected_revision: Optional[int] = None) -> Audio:
        """Short offline render whose WAV bytes a host can play on user gesture."""

        self._ensure_open()
        if self._active_edit is not None:
            raise EditContextError("cannot preview inside project.edit()")
        options = self._render_options(
            duration=duration, duration_seconds=duration_seconds,
            sample_rate=sample_rate, block_frames=block_frames,
            channels=channels, seed=seed, expected_revision=expected_revision)
        result = self._session.preview(**options)
        if not result.get("ok"):
            _raise_render_failure(result)
        return Audio.from_plain(result.get("value") or {})

    def export(self, path: str | Path, *, duration: Optional[float] = None,
               duration_seconds: Optional[float] = None,
               sample_rate: int = 48000, block_frames: int = 128,
               channels: int = 1, seed: Optional[int] = None,
               expected_revision: Optional[int] = None) -> SaveInfo:
        """Render and atomically write a 16-bit PCM WAV."""

        self._ensure_open()
        if self._active_edit is not None:
            raise EditContextError("cannot export inside project.edit()")
        options = self._render_options(
            duration=duration, duration_seconds=duration_seconds,
            sample_rate=sample_rate, block_frames=block_frames,
            channels=channels, seed=seed, expected_revision=expected_revision)
        result = self._session.export(str(path), **options)
        if not result.get("ok"):
            _raise_render_failure(result)
        return SaveInfo.from_plain(result.get("value") or {})

    def analyze(self, audio: Optional[Audio] = None, *, duration: Optional[float] = None,
                duration_seconds: Optional[float] = None,
                sample_rate: int = 48000, block_frames: int = 128,
                channels: int = 1, seed: Optional[int] = None,
                expected_revision: Optional[int] = None) -> Analysis:
        """Analyze an existing ``Audio`` buffer or render fresh readings."""

        buffer = audio if isinstance(audio, Audio) else None
        if buffer is None:
            buffer = self.render(duration=duration, duration_seconds=duration_seconds,
                                 sample_rate=sample_rate, block_frames=block_frames,
                                 channels=channels, seed=seed,
                                 expected_revision=expected_revision)
        return buffer.analyze()

    def native_library(self) -> dict:
        """Describe the lazily loaded native engine library."""

        self._ensure_open()
        result = self._sdk.native_library()
        if not result.get("ok"):
            raise NativeUnavailable(
                "the native engine library is missing; build it with "
                "`powershell -File packages/native-engine/build.ps1` or set "
                "ANAE_NATIVE_LIBRARY", result=dict(result))
        return dict(result.get("value") or {})

    # -- events -------------------------------------------------------------
    @property
    def events(self) -> EventStream:
        self._ensure_open()
        return EventStream(self._session)

    @property
    def last_sequence(self) -> int:
        self._ensure_open()
        return int(self._session.last_sequence())


def open(path: str | Path, **options: Any) -> Project:  # noqa: A001 - script-facing name
    """Open an existing project (``anae.open("sound.anae")``)."""

    return Project.open(path, **options)
