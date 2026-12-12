"""Graph <-> readable Python code view for the :mod:`anae` script facade.

The graph document is the authoritative representation. ``Project.to_code``
generates a deterministic, readable Python script that rebuilds the same
document: subgraph definitions, embedded samples, parameter envelopes, layers,
nodes/connections/parameters, output and timeline events. ``anae.from_code``
executes a script in a restricted authoring subset and returns the resulting
:class:`~anae.project.Project`, so the Python view and the visual view are two
editors over the same project.

Scope of this round (M2.5-12/13 P0):

* supported documents: graph + layers + envelopes + embedded samples +
  subgraph definitions (schemaVersion 0.2.0) + standard timeline triggers;
* generated sample references point at files under ``assets_dir``; use
  ``Project.save_code`` to extract the embedded bytes next to the code, then
  ``anae.from_code(source, base_dir=code_dir)`` to rebuild;
* unsupported: locked nodes/layers, definition schemaVersion 0.3.0 internal
  sample slots, unknown timeline event types, non-``main`` first layer;
* ``from_code`` validates an authoring subset (one ``import anae``, no file or
  network access, no functions/classes/while/dunder access). It is **not** a
  security boundary for untrusted code; the Agent draft pipeline must still run
  it in an isolated subprocess with OS limits (M3).

Loop/free-form Python authoring is supported for *generating* a document: the
document stores the expanded result and the generated code view is the expanded
form (Python loops are not decompiled).
"""

from __future__ import annotations

import ast
import base64
import copy
import hashlib
import keyword
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from anae_core.subgraph import normalize_subgraph_definition, subgraph_call_definition

from .errors import AneDeveloperError, Cancelled, InvalidSchema, UnsupportedCapability

__all__ = ["asset_files", "from_code", "project_to_code", "validate_code"]

_PREFERRED_SHORT = {
    "anae.sine": "sine", "anae.fm": "fm",
    "anae.white-noise": "noise.white", "anae.pink-noise": "noise.pink",
    "anae.noise-burst": "noise.burst",
    "anae.lowpass": "filter.lowpass", "anae.highpass": "filter.highpass",
    "anae.bandpass": "filter.bandpass", "anae.notch": "filter.notch",
    "anae.parametric-eq": "filter.parametric-eq",
    "anae.distortion": "distortion", "anae.saturation": "saturation",
    "anae.delay": "delay", "anae.reverb": "reverb",
    "anae.modal-resonator": "modal-resonator",
    "anae.compressor": "compressor", "anae.limiter": "limiter",
    "anae.gain": "gain", "anae.pan": "pan", "anae.mixer": "mixer",
    "anae.lfo": "lfo", "anae.gate": "gate",
    "anae.event-source": "event.source", "anae.sample-player": "sample.player",
    "anae.triangle": "triangle", "anae.square": "square",
    "anae.sawtooth": "sawtooth",
}

_SAFE_BUILTINS = {
    "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict,
    "enumerate": enumerate, "float": float, "int": int, "len": len,
    "list": list, "max": max, "min": min, "print": print, "range": range,
    "round": round, "str": str, "sum": sum, "tuple": tuple, "zip": zip,
}

_BLOCKED_NAMES = {
    "__builtins__", "__import__", "eval", "exec", "open", "compile",
    "globals", "locals", "vars", "getattr", "setattr", "delattr", "input",
    "breakpoint", "help", "memoryview", "object", "type", "super",
}

_FORBIDDEN_CALL_ATTRS = {
    "save", "export", "preview", "render", "analyze", "close", "session",
    "sdk", "native_library", "events", "undo", "refresh", "read_document",
    "read_graph", "apply", "apply_operations", "commit", "commit_operations",
    "to_code", "save_code", "from_code", "validate_code", "save_code",
}

_GRAPH_METHODS = {
    "add", "connect", "output", "trigger", "set_parameter", "remove",
    "nodes", "connections", "find", "editable", "project", "catalog",
    "output_node", "timeline", "layers", "layer_ids", "add_layer", "layer",
    "input", "expose", "envelope",
}
_NODE_ATTRS = {
    "id", "graph", "module_id", "module_version", "module", "layer_id",
    "parameters", "params", "inputs", "outputs", "set_parameter", "envelope",
    "envelopes", "sample",
}
_PROJECT_METHODS = {"edit", "subgraph", "add_sample", "graph", "code",
                    "set_metadata"}


# ---------------------------------------------------------------------------
# formatting helpers
# ---------------------------------------------------------------------------

def _format_value(value: Any) -> str:
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return repr(value)
    raise AneDeveloperError(f"cannot emit non-scalar value {value!r}")


def _format_points(points: Sequence[Mapping[str, Any]]) -> str:
    rendered = ", ".join(
        f"({_format_value(float(point.get('timeSeconds')))}, "
        f"{_format_value(float(point.get('value')))})"
        for point in points)
    return f"[{rendered}]"


def _safe_identifier(text: str) -> str:
    name = "".join(
        character if character.isalnum() or character == "_" else "_"
        for character in str(text))
    name = name.strip("_")
    if not name:
        name = "node"
    if name[0].isdigit():
        name = f"n_{name}"
    if not name.isidentifier():
        name = re.sub(r"[^0-9a-zA-Z_]+", "_", str(text)).strip("_") or "node"
        if name[0].isdigit():
            name = f"n_{name}"
    if keyword.iskeyword(name):
        name = f"{name}_"
    return name


#: Names the generated script already binds for its own handles. A node, layer,
#: sample or subgraph variable that reuses one of them shadows the handle and the
#: next statement calls a method on the wrong object, so they stay reserved.
_SCRIPT_NAMES = frozenset({"anae", "project", "graph", "subgraph"})

#: Longest variable name kept verbatim; longer document ids are truncated with a
#: stable digest so generated lines stay readable without losing uniqueness.
_MAX_NAME_CHARS = 40


def _shorten_identifier(name: str, seed: str) -> str:
    if len(name) <= _MAX_NAME_CHARS:
        return name
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:8]
    return f"{name[:_MAX_NAME_CHARS - 9]}_{digest}"


class _Names:
    """Hand out unique, deterministic Python names for the generated script.

    Every allocated name is remembered, including the ``_2``/``_3`` suffixes
    derived from a collision: only then is a later seed that looks like an
    earlier suffix distinguishable (``a-b`` and ``a_b`` both seed ``a_b``, so the
    document id ``a_b_2`` must not reuse the name handed to the second one).
    """

    def __init__(self, reserved: Sequence[str] = ()) -> None:
        self._used: set = set(_SCRIPT_NAMES) | set(_BLOCKED_NAMES) | set(reserved)

    def unique(self, seed: str) -> str:
        base = _shorten_identifier(_safe_identifier(seed), str(seed))
        candidate = base
        index = 1
        while candidate in self._used:
            index += 1
            candidate = f"{base}_{index}"
        self._used.add(candidate)
        return candidate


def _parameter_defaults(definition: Mapping[str, Any]) -> Dict[str, Any]:
    defaults: Dict[str, Any] = {}
    for parameter in definition.get("parameters") or []:
        if isinstance(parameter, Mapping) and isinstance(parameter.get("id"), str):
            defaults[str(parameter["id"])] = parameter.get("default")
    return defaults


def _port_kind(definition: Mapping[str, Any], direction: str,
               port_id: str) -> Optional[str]:
    key = "inputs" if direction == "input" else "outputs"
    for port in definition.get(key) or []:
        if isinstance(port, Mapping) and port.get("id") == port_id:
            kind = port.get("kind")
            return str(kind) if isinstance(kind, str) else None
    return None


def _preferred_target(definition: Mapping[str, Any], kind: str) -> Optional[str]:
    preferences = {"audio": ["audioIn", "in1", "in2", "in3", "in4", "in5",
                             "in6", "in7", "in8"],
                   "control": ["modulationIn"],
                   "event": ["open", "start", "trigger", "close", "stop"]}
    ids = [str(port.get("id")) for port in definition.get("inputs") or []
           if isinstance(port, Mapping) and port.get("kind") == kind]
    for preferred in preferences.get(kind, []):
        if preferred in ids:
            return preferred
    return ids[0] if ids else None


def _connection_needs_target_port(source_definition: Mapping[str, Any],
                                  source_port: str,
                                  target_definition: Mapping[str, Any],
                                  target_port: str) -> bool:
    kind = _port_kind(source_definition, "output", source_port)
    if kind is None:
        return True
    return _preferred_target(target_definition, kind) != target_port


def _connection_needs_source_port(definition: Mapping[str, Any],
                                  source_port: str) -> bool:
    outputs = [port for port in definition.get("outputs") or []
               if isinstance(port, Mapping)]
    return not (len(outputs) == 1 and outputs[0].get("id") == source_port)


_ID_SAFE = re.compile(r"[^a-z0-9._-]+")

#: ``Graph.add`` keyword arguments that are not parameter names. A definition may
#: legitimately declare a parameter with one of these ids, so such a value has to
#: travel through the ``parameters={...}`` mapping instead.
_RESERVED_KEYWORDS = frozenset({"id", "layer", "sample", "parameters"})


def _slug(text: str) -> str:
    cleaned = _ID_SAFE.sub("-", str(text).strip().lower()).strip("-")
    return cleaned or "node"


def _keyword_safe(name: str) -> bool:
    """Whether ``name`` can be emitted as a Python keyword argument."""

    return (name.isidentifier() and not keyword.iskeyword(name)
            and name not in _RESERVED_KEYWORDS)


def _port_attribute(port_id: str, *, what: str) -> str:
    """The attribute spelling of a port id, or ``UnsupportedCapability``."""

    if port_id.isidentifier() and not keyword.iskeyword(port_id) \
            and not port_id.startswith("_"):
        return port_id
    raise UnsupportedCapability(
        f"the code view cannot spell the {what} port {port_id!r} as a Python "
        "attribute; rename the port or set the output/trigger through the graph "
        "commands instead")


def _parameter_arguments(parameters: Mapping[str, Any],
                         defaults: Mapping[str, Any],
                         *,
                         skip: Sequence[str] = ()) -> List[str]:
    """Emit non-default parameters as keywords, or as one ``parameters`` mapping.

    Parameter ids follow the document id pattern, which allows ``-`` and ``.``,
    and a definition may also name a parameter ``id``/``layer``/``sample``.
    Neither can be a Python keyword argument, so those values are passed as the
    ``parameters={...}`` mapping that ``Graph.add`` also accepts.
    """

    keywords: List[str] = []
    mapping: List[str] = []
    for key, value in parameters.items():
        name = str(key)
        if name in skip:
            continue
        if name in defaults and value == defaults[name]:
            continue
        if _keyword_safe(name):
            keywords.append(f"{name}={_format_value(value)}")
        else:
            mapping.append(f"{name!r}: {_format_value(value)}")
    arguments = list(keywords)
    if mapping:
        arguments.append("parameters={" + ", ".join(mapping) + "}")
    return arguments


def _connection_arguments(connection: Mapping[str, Any], node_vars: Mapping[str, str],
                          source_definition: Mapping[str, Any],
                          target_definition: Mapping[str, Any],
                          used_ids: set) -> List[str]:
    source_node = str((connection.get("from") or {}).get("nodeId"))
    target_node = str((connection.get("to") or {}).get("nodeId"))
    source_port = str((connection.get("from") or {}).get("portId"))
    target_port = str((connection.get("to") or {}).get("portId"))
    arguments = [node_vars[source_node], node_vars[target_node]]
    if _connection_needs_source_port(source_definition, source_port):
        arguments.append(f"source_port={source_port!r}")
    if _connection_needs_target_port(source_definition, source_port,
                                     target_definition, target_port):
        arguments.append(f"target_port={target_port!r}")
    base = _slug(f"{source_node}-{target_node}")
    candidate = base
    counter = 1
    while candidate in used_ids:
        counter += 1
        candidate = f"{base}-{counter}"
    used_ids.add(candidate)
    if str(connection.get("id")) != candidate:
        arguments.append(f"id={connection.get('id')!r}")
    return arguments


# ---------------------------------------------------------------------------
# document helpers
# ---------------------------------------------------------------------------

def _catalogs(project: Any, document: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
    definitions_by_key: Dict[str, Mapping[str, Any]] = {}
    versions_by_id: Dict[str, List[str]] = {}
    base_definitions = getattr(project, "_base_catalog", project.catalog).definitions
    for definition in list(base_definitions) + [
            normalize_subgraph_definition(raw)
            for raw in document.get("subgraphDefinitions") or [] if raw]:
        module_id = str(definition.get("id"))
        version = str(definition.get("version"))
        definitions_by_key[f"{module_id}@{version}"] = definition
        versions_by_id.setdefault(module_id, []).append(version)
    call_definitions = {}
    for raw in document.get("subgraphDefinitions") or []:
        normalized = normalize_subgraph_definition(raw)
        if not normalized:
            continue
        call = subgraph_call_definition(normalized)
        call_definitions[f"{call['id']}@{call['version']}"] = call
    return {
        "definitions": definitions_by_key,
        "calls": call_definitions,
        "versions": versions_by_id,
    }


def _short_name(module_id: str, version: str,
                versions_by_id: Mapping[str, Sequence[str]]) -> str:
    versions = list(versions_by_id.get(module_id, []))
    preferred = _PREFERRED_SHORT.get(module_id)
    if preferred is not None and len(versions) == 1:
        return preferred
    return f"{module_id}@{version}"


def _asset_entries(document: Mapping[str, Any]) -> List[dict]:
    entries = []
    for asset in document.get("assets") or []:
        if not isinstance(asset, Mapping):
            continue
        try:
            payload = base64.b64decode(str(asset.get("bytes") or ""), validate=False)
        except (ValueError, TypeError):
            payload = b""
        entries.append({
            "assetId": str(asset.get("assetId")),
            "name": str(asset.get("name") or "sample.wav"),
            "payload": payload,
        })
    return entries


def _asset_filename(name: str, used: set, asset_id: str) -> str:
    base = re.sub(r"[^0-9a-zA-Z._-]+", "_", name).strip("._") or "sample.wav"
    if not base.lower().endswith(".wav"):
        base = f"{base}.wav"
    candidate = base
    if candidate in used:
        candidate = f"{asset_id[:8]}-{base}"
    used.add(candidate)
    return candidate


def asset_files(document: Mapping[str, Any]) -> List[dict]:
    """``[{filename, payload}]`` for embedded assets (used by ``save_code``)."""

    used: set = set()
    entries = []
    for asset in _asset_entries(document):
        entries.append({
            "filename": _asset_filename(asset["name"], used, asset["assetId"]),
            "payload": asset["payload"],
            "assetId": asset["assetId"],
        })
    return entries


# ---------------------------------------------------------------------------
# code generation
# ---------------------------------------------------------------------------

def project_to_code(project: Any, *, include_project_creation: bool = True,
                    include_save: bool = False,
                    project_path: Optional[str] = None,
                    assets_dir: str = "assets") -> str:
    """Generate a readable Python script that rebuilds the current document."""

    document = project.session.read_document()
    graph = document.get("graph") if isinstance(document, Mapping) else None
    if not isinstance(graph, Mapping):
        raise InvalidSchema("the project document has no graph object")
    layers = graph.get("layers") or []
    if not layers or not isinstance(layers[0], Mapping):
        raise InvalidSchema("the project graph has no layers")
    if str(layers[0].get("id")) != "main":
        raise UnsupportedCapability(
            "the code view expects the first layer to be 'main'")
    for layer in layers:
        if isinstance(layer, Mapping) and layer.get("locked"):
            raise UnsupportedCapability(
                "locked layers are not supported by the code view yet")
    for node in graph.get("nodes") or []:
        if isinstance(node, Mapping) and node.get("locked"):
            raise UnsupportedCapability(
                "locked nodes are not supported by the code view yet")
    for raw in document.get("subgraphDefinitions") or []:
        if isinstance(raw, Mapping) and raw.get("schemaVersion") == "0.3.0":
            raise UnsupportedCapability(
                "definition schemaVersion 0.3.0 internal sample slots are not "
                "supported by the code view yet")

    catalogs = _catalogs(project, document)
    definitions = catalogs["definitions"]
    calls = catalogs["calls"]
    versions = catalogs["versions"]
    all_names = _Names()
    node_names: Dict[str, str] = {}
    node_by_id: Dict[str, Mapping[str, Any]] = {}
    for node in graph.get("nodes") or []:
        node_id = str(node.get("id"))
        node_by_id[node_id] = node
    subgraph_vars: Dict[str, str] = {}

    lines: List[str] = []
    lines.append('"""Generated by ANAE code view; edit and run me."""')
    lines.append("")
    lines.append("import anae")
    lines.append("")
    if include_project_creation:
        lines.append(f"project = anae.Project(graph_id={graph.get('graphId', 'project')!r}, "
                     f"seed={graph.get('seed', 42)!r})")

    # -- subgraph definitions ------------------------------------------------
    for raw in document.get("subgraphDefinitions") or []:
        definition = normalize_subgraph_definition(raw)
        if not definition:
            continue
        key = f"{definition.get('id')}@{definition.get('version')}"
        var = all_names.unique(
            "sub_" + str(definition.get("id")).split(".")[-1])
        subgraph_vars[key] = var
        node_vars: Dict[str, str] = {}
        for node in definition.get("nodes") or []:
            node_vars[str(node.get("id"))] = all_names.unique(str(node.get("id")))
        lines.append("")
        lines.append(f"{var} = project.subgraph({str(definition.get('id')).split('.')[-1]!r}, "
                     f"id={definition.get('id')!r}, version={definition.get('version')!r}, "
                     f"description={definition.get('description')!r})")
        lines.append(f"with {var}.edit() as subgraph:")
        emitted = 0
        for node in definition.get("nodes") or []:
            node_id = str(node.get("id"))
            module_key = f"{node.get('moduleId')}@{node.get('moduleVersion')}"
            module_definition = definitions.get(module_key)
            if module_definition is None:
                raise UnsupportedCapability(
                    f"definition node module {module_key} is not in the catalog")
            arguments = [f"id={node_id!r}"]
            defaults = _parameter_defaults(module_definition)
            arguments.extend(_parameter_arguments(
                node.get("parameters") or {}, defaults))
            module_name = _short_name(str(node.get("moduleId")),
                                      str(node.get("moduleVersion")), versions)
            lines.append(f"    {node_vars[node_id]} = subgraph.add({module_name!r}, "
                         + ", ".join(arguments) + ")")
            for parameter, points in (node.get("envelopes") or {}).items():
                lines.append(
                    f"    {node_vars[node_id]}.envelope({parameter!r}, "
                    f"{_format_points(points)})")
            emitted += 1
        definition_nodes = {str(node.get("id")): node
                            for node in definition.get("nodes") or []}
        used_connection_ids: set = set()
        for connection in definition.get("connections") or []:
            source_node = str((connection.get("from") or {}).get("nodeId"))
            target_node = str((connection.get("to") or {}).get("nodeId"))
            source_definition = definitions.get(
                f"{definition_nodes[source_node].get('moduleId')}"
                f"@{definition_nodes[source_node].get('moduleVersion')}")
            target_definition = definitions.get(
                f"{definition_nodes[target_node].get('moduleId')}"
                f"@{definition_nodes[target_node].get('moduleVersion')}")
            arguments = _connection_arguments(
                connection, node_vars, source_definition, target_definition,
                used_connection_ids)
            lines.append(f"    subgraph.connect({', '.join(arguments)})")
        for port in definition.get("inputs") or []:
            targets = ", ".join(
                f"({node_vars[str(target.get('nodeId'))]}, {str(target.get('portId'))!r})"
                for target in port.get("targets") or [])
            arguments = [f"{port.get('id')!r}", f"kind={port.get('kind')!r}",
                         f"targets=[{targets}]"]
            if "required" in port:
                arguments.append(f"required={bool(port.get('required'))!r}")
            if "channels" in port:
                arguments.append(f"channels={int(port.get('channels'))!r}")
            lines.append(f"    subgraph.input({', '.join(arguments)})")
        for port in definition.get("outputs") or []:
            source = port.get("source") or {}
            node_id = str(source.get("nodeId"))
            lines.append(
                f"    subgraph.output(port_id={port.get('id')!r}, kind={port.get('kind')!r}, "
                f"source=({node_vars.get(node_id, repr(node_id))}, "
                f"{str(source.get('portId'))!r}))")
        for parameter in definition.get("parameters") or []:
            targets = []
            for target in parameter.get("targets") or []:
                kind = target.get("kind")
                entry = (f"({node_vars[str(target.get('nodeId'))]}, "
                         f"{str(target.get('parameterId'))!r}")
                if kind and kind != "parameter":
                    entry += f", {kind!r}"
                entry += ")"
                targets.append(entry)
            arguments = [f"{parameter.get('id')!r}", f"targets=[{', '.join(targets)}]",
                         f"description={parameter.get('description')!r}",
                         f"unit={parameter.get('unit')!r}",
                         f"minimum={_format_value(parameter.get('minimum'))}",
                         f"maximum={_format_value(parameter.get('maximum'))}",
                         f"default={_format_value(parameter.get('default'))}",
                         f"automatable={bool(parameter.get('automatable'))!r}"]
            lines.append(f"    subgraph.expose({', '.join(arguments)})")
        if emitted == 0:
            lines.append("    pass")

    # -- embedded samples ----------------------------------------------------
    sample_vars: Dict[str, str] = {}
    bindings = document.get("sampleBindings") if isinstance(
        document.get("sampleBindings"), Mapping) else {}
    asset_by_id = {asset["assetId"]: asset for asset in _asset_entries(document)}
    used_filenames: set = set()
    for asset in _asset_entries(document):
        filename = _asset_filename(asset["name"], used_filenames, asset["assetId"])
        var = all_names.unique("sample_" + Path(filename).stem)
        sample_vars[asset["assetId"]] = var
        lines.append("")
        lines.append(f"{var} = project.add_sample({(Path(assets_dir) / filename).as_posix()!r}, "
                     f"name={asset['name']!r})")

    # -- main graph ----------------------------------------------------------
    lines.append("")
    lines.append("with project.edit() as graph:")
    layer_vars: Dict[str, str] = {}
    for layer in layers[1:]:
        layer_id = str(layer.get("id"))
        var = all_names.unique(f"layer_{layer_id}")
        layer_vars[layer_id] = var
        lines.append(f"    {var} = graph.add_layer({layer.get('name')!r}, "
                     f"id={layer_id!r})")

    for node in graph.get("nodes") or []:
        node_names[str(node.get("id"))] = all_names.unique(str(node.get("id")))

    emitted = 0
    layout = document.get("layout") if isinstance(document.get("layout"), Mapping) else {}
    display_names = document.get("nodeNames") if isinstance(
        document.get("nodeNames"), Mapping) else {}
    for node in graph.get("nodes") or []:
        node_id = str(node.get("id"))
        module_key = f"{node.get('moduleId')}@{node.get('moduleVersion')}"
        module_definition = (definitions.get(module_key)
                             or calls.get(module_key))
        if module_definition is None:
            raise UnsupportedCapability(
                f"module {module_key} is not in the catalog")
        arguments = [f"id={node_id!r}"]
        if str(node.get("layerId")) in layer_vars:
            arguments.append(f"layer={layer_vars[str(node.get('layerId'))]}")
        binding = bindings.get(node_id) if isinstance(bindings, Mapping) else None
        sample_var = None
        if isinstance(binding, Mapping):
            sample_var = sample_vars.get(str(binding.get("assetId")))
            if sample_var is None:
                raise UnsupportedCapability(
                    f"sample binding for {node_id} has no embedded asset")
            arguments.append(f"sample={sample_var}")
        defaults = _parameter_defaults(module_definition)
        arguments.extend(_parameter_arguments(
            node.get("parameters") or {}, defaults,
            skip=("sampleId",) if sample_var is not None else ()))
        subgraph_variable = subgraph_vars.get(module_key)
        module_expression = (
            subgraph_variable if subgraph_variable is not None
            else repr(_short_name(str(node.get("moduleId")),
                                  str(node.get("moduleVersion")), versions)))
        readable = display_names.get(node_id)
        position = layout.get(node_id) if isinstance(layout.get(node_id), Mapping) else None
        if readable is not None or position is not None:
            comment_parts = []
            if readable is not None:
                comment_parts.append(f"name={readable!r}")
            if position is not None:
                comment_parts.append(
                    f"at=({position.get('x', 0)}, {position.get('y', 0)})")
            lines.append(f"    # {node_id}: " + ", ".join(comment_parts))
        lines.append(f"    {node_names[node_id]} = graph.add({module_expression}, "
                     + ", ".join(arguments) + ")")
        for parameter, points in (node.get("envelopes") or {}).items():
            lines.append(
                f"    {node_names[node_id]}.envelope({parameter!r}, "
                f"{_format_points(points)})")
        emitted += 1

    used_connection_ids = set()
    for connection in graph.get("connections") or []:
        source_node = str((connection.get("from") or {}).get("nodeId"))
        target_node = str((connection.get("to") or {}).get("nodeId"))
        source_definition = _node_definition(definitions, calls, node_by_id[source_node])
        target_definition = _node_definition(definitions, calls, node_by_id[target_node])
        arguments = _connection_arguments(connection, node_names, source_definition,
                                          target_definition, used_connection_ids)
        lines.append(f"    graph.connect({', '.join(arguments)})")

    output = graph.get("output")
    if isinstance(output, Mapping):
        node_id = str(output.get("nodeId"))
        port_id = str(output.get("portId"))
        definition = _node_definition(definitions, calls, node_by_id[node_id])
        audio_outputs = [str(port.get("id")) for port in definition.get("outputs") or []
                         if port.get("kind") == "audio"]
        if port_id == "audioOut" or (len(audio_outputs) == 1 and audio_outputs[0] == port_id):
            lines.append(f"    graph.output({node_names[node_id]})")
        else:
            attribute = _port_attribute(port_id, what="graph output")
            lines.append(f"    graph.output({node_names[node_id]}.{attribute})")

    for event in graph.get("timeline") or []:
        if not isinstance(event, Mapping):
            raise InvalidSchema("invalid timeline event in the project graph")
        if event.get("type") != "trigger":
            raise UnsupportedCapability(
                f"timeline event type {event.get('type')!r} is not supported by the code view")
        target = event.get("target") or {}
        node_id = str(target.get("nodeId"))
        port_id = _port_attribute(str(target.get("portId")), what="timeline trigger")
        arguments = [f"{node_names[node_id]}.{port_id}",
                     repr(float(event.get("timeSeconds")))]
        if event.get("id"):
            arguments.append(f"id={event.get('id')!r}")
        lines.append(f"    graph.trigger({', '.join(arguments)})")

    if emitted == 0:
        lines.append("    pass")

    if layout or display_names:
        metadata_arguments = []
        if layout:
            metadata_arguments.append(f"layout={dict(layout)!r}")
        if display_names:
            metadata_arguments.append(f"node_names={dict(display_names)!r}")
        lines.append("")
        lines.append(f"project.set_metadata({', '.join(metadata_arguments)})")

    if include_save:
        target = project_path or project.path
        if target is None:
            raise AneDeveloperError("include_save needs a project path")
        lines.append("")
        lines.append(f"project.save({str(target)!r})")

    return "\n".join(lines) + "\n"


def _node_definition(definitions: Mapping[str, Mapping[str, Any]],
                     calls: Mapping[str, Mapping[str, Any]],
                     node: Mapping[str, Any]) -> Mapping[str, Any]:
    key = f"{node.get('moduleId')}@{node.get('moduleVersion')}"
    definition = definitions.get(key) or calls.get(key)
    if definition is None:
        raise UnsupportedCapability(f"module {key} is not in the catalog")
    return definition


# ---------------------------------------------------------------------------
# restricted authoring subset
# ---------------------------------------------------------------------------

def _collect_allowed_attrs(project: Any) -> set:
    allowed: set = (set(_GRAPH_METHODS) | set(_NODE_ATTRS)
                    | set(_PROJECT_METHODS) | {"Project", "Catalog"})
    try:
        from .catalog import default_catalog

        catalog = default_catalog()
        definitions = list(catalog.definitions)
        for definition in definitions:
            for item in definition.get("parameters") or []:
                if isinstance(item, Mapping) and isinstance(item.get("id"), str):
                    allowed.add(str(item["id"]))
            for key in ("inputs", "outputs"):
                for port in definition.get(key) or []:
                    if isinstance(port, Mapping) and isinstance(port.get("id"), str):
                        allowed.add(str(port["id"]))
    except Exception:
        pass
    return allowed


def _node_handle_names(tree: ast.AST) -> set:
    """Names bound to ``graph.add(...)`` results, i.e. node handles.

    A node's ports are reached as attributes (``gate.open``, ``pulse.evtIn``),
    and a subgraph definition or a custom module chooses those port ids. They are
    therefore not in the catalog whitelist, so the validator has to recognise the
    handle the attribute is read from instead of whitelisting every port name.
    """

    names: set = set()
    for statement in ast.walk(tree):
        if not isinstance(statement, ast.Assign) or not isinstance(statement.value, ast.Call):
            continue
        func = statement.value.func
        if not (isinstance(func, ast.Attribute) and func.attr in {"add", "node"}):
            continue
        for target in statement.targets:
            if isinstance(target, ast.Name):
                names.add(target.id)
    return names


def _validate_ast(tree: ast.AST) -> None:
    allowed_attrs = _collect_allowed_attrs(None)
    node_handles = _node_handle_names(tree)

    class Validator(ast.NodeVisitor):
        def visit_Import(self, node: ast.Import) -> None:
            for alias in node.names:
                if alias.name != "anae":
                    raise InvalidSchema(
                        f"code view only allows 'import anae'; got 'import {alias.name}'")
            self.generic_visit(node)

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            if node.module != "anae":
                raise InvalidSchema(
                    f"code view only allows imports from anae; got 'from {node.module}'")
            for alias in node.names:
                if alias.name not in {"Project", "Catalog"}:
                    raise InvalidSchema(
                        f"code view does not allow importing anae.{alias.name}")
            self.generic_visit(node)

        def visit_Name(self, node: ast.Name) -> None:
            if node.id.startswith("_") or node.id in _BLOCKED_NAMES:
                raise InvalidSchema(f"code view does not allow the name {node.id!r}")
            self.generic_visit(node)

        def visit_Attribute(self, node: ast.Attribute) -> None:
            if node.attr.startswith("_"):
                raise InvalidSchema(f"code view does not allow attribute {node.attr!r}")
            is_node_port = (isinstance(node.value, ast.Name)
                            and node.value.id in node_handles
                            and node.attr not in _FORBIDDEN_CALL_ATTRS)
            if node.attr not in allowed_attrs and not is_node_port:
                raise InvalidSchema(
                    f"code view authoring subset does not allow attribute {node.attr!r}")
            self.generic_visit(node)

        def visit_Call(self, node: ast.Call) -> None:
            func = node.func
            if isinstance(func, ast.Name):
                if func.id not in _SAFE_BUILTINS and func.id not in {"anae"}:
                    raise InvalidSchema(
                        f"code view does not allow calling {func.id!r}")
            elif isinstance(func, ast.Attribute):
                if func.attr in _FORBIDDEN_CALL_ATTRS:
                    raise InvalidSchema(
                        f"code view does not allow calling .{func.attr}")
            else:
                raise InvalidSchema(
                    "code view only allows direct calls on graph/node/project names")
            self.generic_visit(node)

        def visit_With(self, node: ast.With) -> None:
            if len(node.items) != 1:
                raise InvalidSchema("code view expects exactly one 'with' context")
            context = node.items[0].context_expr
            if not (isinstance(context, ast.Call)
                    and isinstance(context.func, ast.Attribute)
                    and context.func.attr == "edit"):
                raise InvalidSchema(
                    "code view 'with' must be '<project-or-subgraph>.edit() as graph:'")
            self.generic_visit(node)

        def visit_Assign(self, node: ast.Assign) -> None:
            for target in node.targets:
                if not self._allowed_target(target):
                    raise InvalidSchema("code view does not allow this assignment target")
            self.generic_visit(node)

        def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
            if not self._allowed_target(node.target):
                raise InvalidSchema("code view does not allow this assignment target")
            self.generic_visit(node)

        @staticmethod
        def _allowed_target(target: ast.AST) -> bool:
            if isinstance(target, ast.Name):
                return not (target.id.startswith("_") or target.id in _BLOCKED_NAMES)
            if isinstance(target, ast.Attribute):
                if isinstance(target.value, ast.Attribute) and target.value.attr == "params":
                    return True
                return target.attr in allowed_attrs and not target.attr.startswith("_")
            return False

        def visit_For(self, node: ast.For) -> None:
            iterator = node.iter
            if isinstance(iterator, ast.Call) and isinstance(iterator.func, ast.Name) \
                    and iterator.func.id in {"range", "enumerate", "zip", "list", "tuple"}:
                pass
            elif isinstance(iterator, (ast.List, ast.Tuple)):
                pass
            else:
                raise InvalidSchema(
                    "code view 'for' loops must iterate over range()/literal lists")
            self.generic_visit(node)

        def _forbidden(self, node: ast.AST) -> None:
            raise InvalidSchema(
                f"code view authoring subset does not allow {type(node).__name__}")

        visit_FunctionDef = _forbidden
        visit_AsyncFunctionDef = _forbidden
        visit_ClassDef = _forbidden
        visit_Lambda = _forbidden
        visit_While = _forbidden
        visit_AsyncFor = _forbidden
        visit_AsyncWith = _forbidden
        visit_Await = _forbidden
        visit_Yield = _forbidden
        visit_YieldFrom = _forbidden
        visit_Try = _forbidden
        visit_Raise = _forbidden
        visit_Global = _forbidden
        visit_Nonlocal = _forbidden
        visit_Delete = _forbidden
        visit_Subscript = _forbidden

    Validator().visit(tree)


def validate_code(source: str) -> None:
    """Validate the restricted authoring subset (raises ``AneError``)."""

    if not isinstance(source, str) or not source.strip():
        raise InvalidSchema("the code view source must be a non-empty string")
    try:
        tree = ast.parse(source, filename="<anae-code>")
    except SyntaxError as error:
        raise InvalidSchema(f"code view syntax error: {error.msg}") from error
    _validate_ast(tree)


def from_code(source: str, *, base_dir: Optional[str | Path] = None,
              max_steps: Optional[int] = None,
              timeout_seconds: Optional[float] = None) -> Any:
    """Execute a code-view script and return the resulting :class:`Project`."""

    from .project import Project

    validate_code(source)
    import anae as anae_module

    def _safe_import(name: str, globals_: Any = None, locals_: Any = None,
                     fromlist: Any = (), level: int = 0) -> Any:
        if name != "anae" or level != 0:
            raise ImportError(f"code view only allows 'import anae', not {name!r}")
        return anae_module

    builtins = dict(_SAFE_BUILTINS)
    builtins["__import__"] = _safe_import
    namespace: Dict[str, Any] = {"__builtins__": builtins}
    namespace["anae"] = anae_module
    try:
        compiled = compile(source, "<anae-code>", "exec")
    except SyntaxError as error:
        raise InvalidSchema(f"code view syntax error: {error.msg}") from error
    previous = None
    if base_dir is not None:
        import os

        base = str(Path(base_dir))
        if not Path(base).is_dir():
            raise InvalidSchema(f"code view base_dir is not a directory: {base!r}")
        previous = os.getcwd()
        os.chdir(base)
    trace = None
    started = None
    if max_steps is not None or timeout_seconds is not None:
        import sys
        import time

        started = time.monotonic()
        steps = 0

        def trace(frame: Any, event: str, arg: Any) -> Any:
            nonlocal steps
            if event == "line" and frame.f_code.co_filename == "<anae-code>":
                steps += 1
                if max_steps is not None and steps > int(max_steps):
                    raise Cancelled("code view execution exceeded its step limit")
            if timeout_seconds is not None and \
                    time.monotonic() - started > float(timeout_seconds):
                raise Cancelled("code view execution exceeded its time limit")
            return trace

        sys.settrace(trace)
    try:
        exec(compiled, namespace)  # noqa: S102 - restricted subset, see docstring
    finally:
        if trace is not None:
            import sys

            sys.settrace(None)
        if previous is not None:
            import os

            os.chdir(previous)
    project = namespace.get("project")
    if not isinstance(project, Project):
        raise InvalidSchema("code view did not create a 'project' handle")
    if not project.is_open:
        raise InvalidSchema("code view closed the project before it was returned")
    return project
