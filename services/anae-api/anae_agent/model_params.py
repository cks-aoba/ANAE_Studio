"""Per-stage model generation parameters (M3-05a).

The model settings UI lets the user set ``temperature``, ``topP`` and
``maxOutputTokens``. Structured host tasks (intent routing, planning, editing,
operation generation) must not silently override those settings. This module
defines one precedence chain, shared by every structured task:

1. **Server safety bounds** — a hard per-stage ceiling on output tokens and
   temperature. They exist to bound cost/latency and are never exceeded.
2. **User profile settings** — used when present, clamped into the safety
   bounds; a clamp is reported (`clamped`), never silent.
3. **Task defaults** — used only when the profile does not set the value.

``topP`` and ``thinking`` are profile-only (there is no per-task default), so
they always follow the user's settings.

The resolved values are returned with the model call result and recorded in the
execution summary, so tests and the Studio can verify what the provider really
received.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional


#: Task defaults. Used only when the active profile does not set the value.
STAGE_DEFAULTS: Dict[str, Dict[str, Any]] = {
    # Intent routing is a tiny JSON decision.
    "router": {"maxTokens": 600, "temperature": 0.0},
    # Sound design planning writes a full SoundPlan.
    "plan": {"maxTokens": 4096, "temperature": 0.2},
    # Local edit planning writes a small SoundEditPlan.
    "edit-plan": {"maxTokens": 2400, "temperature": 0.1},
    # Restricted operation generation (creation or edit) writes a batch.
    "generate": {"maxTokens": 6000, "temperature": 0.2},
}

#: Server safety bounds (hard limits, per stage). `maxTokens` is the output
#: token ceiling; `temperature` is the accepted range.
STAGE_LIMITS: Dict[str, Dict[str, tuple]] = {
    "router": {"maxTokens": (64, 2048), "temperature": (0.0, 2.0)},
    "plan": {"maxTokens": (256, 16384), "temperature": (0.0, 2.0)},
    "edit-plan": {"maxTokens": (256, 16384), "temperature": (0.0, 2.0)},
    "generate": {"maxTokens": (256, 16384), "temperature": (0.0, 2.0)},
}

DEFAULT_STAGE = "generate"


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def resolve_model_parameters(options: Any, stage: str = DEFAULT_STAGE) -> Dict[str, Any]:
    """Resolve the parameters one structured call must use.

    ``options`` is a ``ProfileOptions`` (or any object/mapping exposing the same
    field names). Returns a JSON-safe dict that is also recorded in the plan and
    the execution summary.
    """

    name = stage if stage in STAGE_DEFAULTS else DEFAULT_STAGE
    defaults = STAGE_DEFAULTS[name]
    limits = STAGE_LIMITS[name]
    clamped: List[str] = []
    max_low, max_high = limits["maxTokens"]
    temp_low, temp_high = limits["temperature"]

    def option(name_attr: str, fallback_attr: str) -> Any:
        if isinstance(options, Mapping):
            if name_attr in options:
                return options.get(name_attr)
            return options.get(fallback_attr)
        value = getattr(options, name_attr, None)
        if value is None:
            value = getattr(options, fallback_attr, None)
        return value

    user_max = _number(option("max_output_tokens", "maxOutputTokens"))
    user_temp = _number(option("temperature", "temperature"))
    user_top_p = _number(option("top_p", "topP"))

    if user_max is None:
        max_tokens = int(defaults["maxTokens"])
        max_source = "default"
    else:
        max_tokens = int(round(user_max))
        max_source = "profile"
        if max_tokens > max_high:
            max_tokens = int(max_high)
            clamped.append("maxTokens")
        if max_tokens < max_low:
            max_tokens = int(max_low)
            clamped.append("maxTokens")

    if user_temp is None:
        temperature = float(defaults["temperature"])
        temperature_source = "default"
    else:
        temperature = float(user_temp)
        temperature_source = "profile"
        if temperature > temp_high:
            temperature = float(temp_high)
            clamped.append("temperature")
        if temperature < temp_low:
            temperature = float(temp_low)
            clamped.append("temperature")

    result: Dict[str, Any] = {
        "stage": name,
        "maxTokens": max_tokens,
        "temperature": temperature,
        "maxTokensSource": max_source,
        "temperatureSource": temperature_source,
        "clamped": clamped,
    }
    if user_top_p is not None:
        result["topP"] = max(0.0, min(1.0, float(user_top_p)))
        result["topPSource"] = "profile"
    else:
        result["topP"] = None
        result["topPSource"] = "default"
    return result
