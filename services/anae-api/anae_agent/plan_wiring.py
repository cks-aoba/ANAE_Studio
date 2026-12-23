"""Lower unambiguous audio fan-in and scheduled bursts into native modules."""
from collections import defaultdict
from copy import deepcopy


def normalize(plan, catalog, graph):
    if plan["intent"]["designType"] != "oneshot":
        return False
    edges = plan["connections"]
    shared = plan["sharedNodes"]
    nodes = {node["nodeId"]: node for layer in plan["layers"] for node in (layer.get("nodes") or [])}
    nodes.update({node["nodeId"]: node for node in shared})
    used = set(nodes) | {e["connectionId"] for e in edges}
    for key in ("nodes", "connections"):
        used.update(n.get("id") for n in (graph or {}).get(key, []))
    modules = {item["id"]: item for item in catalog}
    changed = False

    def fresh(prefix):
        index = 1
        while f"{prefix}-{index}" in used:
            index += 1
        name = f"{prefix}-{index}"
        used.add(name)
        return name

    def add(module, params):
        key = fresh("route")
        shared.append(dict(nodeId=key, moduleId=module, moduleVersion=modules[module]["version"],
                           parameters=params, envelopes={}))
        return key

    def connect(src, target, port="audioOut"):
        edges.append({"connectionId": fresh("wire"), "from": dict(nodeId=src, portId=port),
                      "to": target})

    def output(key, port):
        return dict(nodeId=key, portId=port)

    def incoming(key):
        return [e for e in edges if e["to"]["nodeId"] == key]

    # A noise-burst only plays at t=0. Use a sustained source and separate
    # open/close event trains to retain the intended pulse width and timing.
    required = {"anae.white-noise", "anae.event-source", "anae.gate"}
    for key, burst in list(nodes.items()):
        if burst["moduleId"] != "anae.noise-burst" or not required <= modules.keys():
            continue
        if burst.get("envelopes") or "duration" not in burst["parameters"]:
            continue
        triggers = incoming(key)
        if len(triggers) != 1 or triggers[0]["to"]["portId"] != "trigger":
            continue
        trigger = triggers[0]
        source = nodes[trigger["from"]["nodeId"]]
        if source["moduleId"] != "anae.event-source" or trigger["from"]["portId"] != "eventOut":
            continue
        params = deepcopy(source["parameters"])
        width = burst["parameters"]["duration"]
        if "atSeconds" not in params or params.get("intervalSeconds", 0) <= width and params.get("count", 1) > 1:
            continue
        params["atSeconds"] += width
        gate = add("anae.gate", {})
        for edge in edges:
            if edge["from"] == output(key, "audioOut"):
                edge["from"]["nodeId"] = gate
        if plan.get("output") == output(key, "audioOut"):
            plan["output"]["nodeId"] = gate
        trigger["to"] = output(gate, "open")
        connect(add("anae.event-source", params), output(gate, "close"), "eventOut")
        connect(key, output(gate, "audioIn"))
        burst.update(moduleId="anae.white-noise", moduleVersion=modules["anae.white-noise"]["version"],
                     parameters={})
        changed = True

    for key, gate in nodes.items():
        if gate["moduleId"] != "anae.gate" or not required <= modules.keys():
            continue
        inputs = incoming(key)
        ports = {e["to"]["portId"]: e for e in inputs}
        if len(inputs) != 3 or set(ports) != {"audioIn", "open", "close"}:
            continue
        if ports["open"]["from"] != ports["close"]["from"]:
            continue
        clock = nodes.get(ports["open"]["from"]["nodeId"])
        if not clock or clock["moduleId"] != "anae.event-source":
            continue
        # Only infer a release for a single, private burst through static filters.
        edge = ports["audioIn"]
        seen = set()
        while edge["from"]["nodeId"] not in seen:
            src = edge["from"]["nodeId"]
            seen.add(src)
            node = nodes.get(src)
            if not node or node.get("envelopes") or sum(e["from"]["nodeId"] == src for e in edges) != 1:
                break
            if node["moduleId"] == "anae.noise-burst":
                width = node["parameters"].get("duration")
                params = deepcopy(clock["parameters"])
                if not width or "atSeconds" not in params or incoming(src):
                    break
                if params.get("count", 1) > 1 and params.get("intervalSeconds", 0) <= width:
                    break
                params["atSeconds"] += width
                ports["close"]["from"]["nodeId"] = add("anae.event-source", params)
                node.update(moduleId="anae.white-noise",
                            moduleVersion=modules["anae.white-noise"]["version"], parameters={})
                changed = True
                break
            if node["moduleId"] not in ("anae.highpass", "anae.lowpass", "anae.bandpass") or len(incoming(src)) != 1:
                break
            edge = incoming(src)[0]

    # A private burst sent directly into a delayed gain can expire in silence.
    # Schedule it at the declared onset, retaining its duration and downstream gain.
    for layer in plan["layers"]:
        start = (layer.get("time") or {}).get("startSeconds", 0)
        if not start or not required <= modules.keys():
            continue
        for node in (layer.get("nodes") or []):
            if node["moduleId"] != "anae.noise-burst" or node.get("envelopes"):
                continue
            key = node["nodeId"]
            width = node["parameters"].get("duration")
            outgoing = [e for e in edges if e["from"]["nodeId"] == key]
            if not width or start <= width or len(outgoing) != 1 or incoming(key):
                continue
            edge = outgoing[0]
            gain = nodes[edge["to"]["nodeId"]]
            if gain["moduleId"] != "anae.gain" or edge["to"]["portId"] != "audioIn":
                continue
            if any(e["to"]["portId"] != "audioIn" for e in incoming(gain["nodeId"])):
                continue
            points = (gain.get("envelopes") or {}).get("gain") or []
            if not points or points[0]["timeSeconds"] > start or points[0]["value"] != 0:
                continue
            first = next((i for i, pt in enumerate(points) if pt["value"] > 0), None)
            if not first or points[first-1]["timeSeconds"] != start:
                continue
            if points[0]["timeSeconds"] > 0:
                points.insert(0, {"timeSeconds": 0.0, "value": 0.0})
            gate = add("anae.gate", {})
            edge["from"]["nodeId"] = gate
            connect(key, output(gate, "audioIn"))
            for port, time in (("open", start), ("close", start+width)):
                clock = add("anae.event-source", dict(atSeconds=time, intervalSeconds=0, count=1))
                connect(clock, output(gate, port), "eventOut")
            node.update(moduleId="anae.white-noise", moduleVersion=modules["anae.white-noise"]["version"],
                        parameters={})
            changed = True

    groups = defaultdict(list)
    for edge in edges:
        groups[edge["to"]["nodeId"], edge["to"]["portId"]].append(edge)
    for (key, port), group in groups.items():
        if len(group) < 2 or len(group) > 8 or "anae.mixer" not in modules:
            continue
        target = modules.get(nodes[key]["moduleId"], {})
        if not any(p["id"] == port and p["kind"] == "audio" for p in target.get("inputs", [])):
            continue
        if len({(e["from"]["nodeId"], e["from"]["portId"]) for e in group}) != len(group):
            continue
        mix = add("anae.mixer", {"inputs": len(group)})
        connect(mix, output(key, port))
        for i, edge in enumerate(group, 1):
            edge["to"] = output(mix, f"in{i}")
        changed = True
    return changed
