"""Per-stage model generation parameters (M3-05a, M3-05b).

The model settings UI lets the user set ``temperature``, ``topP``,
``maxOutputTokens`` and ``thinking``. Structured host tasks (intent routing,
planning, editing, operation generation, plan repair) must not silently
override those settings, and must also be usable with real models whose
defaults are impractical for JSON tasks. This module defines one precedence
chain, shared by every structured task:

1. **Server safety bounds** — hard per-stage ceilings on output tokens,
   temperature and wall-clock timeout. They are never exceeded.
2. **User profile settings** — used when present, clamped into the safety
   bounds; a clamp is reported (``clamped``), never silent.
3. **Task defaults** — used only when the profile does not set the value.

Structured JSON tasks also get a stage-level policy:

* ``jsonMode`` — the host asks the provider for a JSON object (the provider only
  sends ``response_format`` for presets that support it); the host still
  validates every byte it parses.
* ``thinking`` — when the user has **not** set a thinking preference, structured
  tasks default to ``False`` (send the provider's disable switch) because the
  task needs a deterministic JSON answer, not open-ended reasoning. An explicit
  user setting always wins, and the effective value/source is reported.
* Thinking-enabled plan calls get a larger answer budget and timeout because a
  hybrid reasoning model (e.g. Qwen3.8 Omni) consumes minutes and its thinking
  tokens are not counted against ``max_tokens``.

The resolved values are returned with the model call result and recorded in the
execution summary, so tests and the Studio can verify what the provider really
received.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional


#: Task defaults. Used only when the active profile does not set the value.
STAGE_DEFAULTS: Dict[str, Dict[str, Any]] = {
    # Intent routing is a tiny JSON decision.
    "router": {"maxTokens": 600, "temperature": 0.0, "timeoutMs": 30_000,
               "thinking": False, "jsonMode": True},
    # Sound design planning writes a full SoundPlan (JSON object).
    "plan": {"maxTokens": 4096, "temperature": 0.2, "timeoutMs": 180_000,
             "thinking": False, "jsonMode": True},
    # One bounded repair of an invalid/truncated plan reply.
    "plan-repair": {"maxTokens": 6000, "temperature": 0.0, "timeoutMs": 180_000,
                    "thinking": False, "jsonMode": True},
    # Local edit planning writes a small SoundEditPlan (JSON object).
    "edit-plan": {"maxTokens": 3000, "temperature": 0.1, "timeoutMs": 120_000,
                  "thinking": False, "jsonMode": True},
    # Restricted operation generation (creation or edit) writes a JSON batch.
    "generate": {"maxTokens": 6000, "temperature": 0.2, "timeoutMs": 240_000,
                 "thinking": False, "jsonMode": True},
}

#: Defaults used when the caller explicitly enabled thinking for a plan-shaped
#: task: reasoning tokens are *not* counted against Qwen ``max_tokens``, so the
#: answer itself needs more room, and the call takes substantially longer.
THINKING_STAGE_OVERRIDES: Dict[str, Dict[str, Any]] = {
    "plan": {"maxTokens": 8192, "timeoutMs": 300_000},
    "plan-repair": {"maxTokens": 8192, "timeoutMs": 300_000},
    "edit-plan": {"maxTokens": 6000, "timeoutMs": 240_000},
    "generate": {"maxTokens": 8192, "timeoutMs": 300_000},
}

#: Server safety bounds (hard limits, per stage). ``maxTokens`` is the answer
#: token ceiling; ``temperature`` is the accepted range; ``timeoutMs`` bounds
#: one call.
STAGE_LIMITS: Dict[str, Dict[str, tuple]] = {
    "router": {"maxTokens": (64, 2048), "temperature": (0.0, 2.0),
               "timeoutMs": (5_000, 120_000)},
    "plan": {"maxTokens": (256, 16384), "temperature": (0.0, 2.0),
             "timeoutMs": (10_000, 600_000)},
    "plan-repair": {"maxTokens": (256, 16384), "temperature": (0.0, 2.0),
                    "timeoutMs": (10_000, 600_000)},
    "edit-plan": {"maxTokens": (256, 16384), "temperature": (0.0, 2.0),
                  "timeoutMs": (10_000, 600_000)},
    "generate": {"maxTokens": (256, 16384), "temperature": (0.0, 2.0),
                 "timeoutMs": (10_000, 600_000)},
}

DEFAULT_STAGE = "generate"


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _option(options: Any, name_attr: str, fallback_attr: str) -> Any:
    if isinstance(options, Mapping):
        if name_attr in options:
            return options.get(name_attr)
        return options.get(fallback_attr)
    value = getattr(options, name_attr, None)
    if value is None:
        value = getattr(options, fallback_attr, None)
    return value


def resolve_model_parameters(options: Any, stage: str = DEFAULT_STAGE) -> Dict[str, Any]:
    """Resolve the parameters one structured call must use.

    ``options`` is a ``ProfileOptions`` (or any object/mapping exposing the same
    field names). Returns a JSON-safe dict that is also recorded in the plan and
    the execution summary.
    """

    name = stage if stage in STAGE_DEFAULTS else DEFAULT_STAGE
    defaults = dict(STAGE_DEFAULTS[name])
    limits = STAGE_LIMITS[name]
    clamped: List[str] = []

    user_max = _number(_option(options, "max_output_tokens", "maxOutputTokens"))
    user_temp = _number(_option(options, "temperature", "temperature"))
    user_top_p = _number(_option(options, "top_p", "topP"))
    user_timeout = _number(_option(options, "timeout_ms", "timeoutMs"))
    user_thinking = _option(options, "thinking", "thinking")

    # Thinking is a user setting when explicit; otherwise structured JSON tasks
    # default to off (see module docstring).
    if isinstance(user_thinking, bool):
        thinking = user_thinking
        thinking_source = "profile"
    else:
        thinking = bool(defaults.get("thinking", False))
        thinking_source = "default"
    if thinking:
        override = THINKING_STAGE_OVERRIDES.get(name)
        if override:
            defaults.update(override)
            defaults["maxTokensThinking"] = override["maxTokens"]
            defaults["timeoutMsThinking"] = override["timeoutMs"]

    max_low, max_high = limits["maxTokens"]
    temp_low, temp_high = limits["temperature"]
    timeout_low, timeout_high = limits["timeoutMs"]

    if user_max is None:
        max_tokens = int(defaults["maxTokens"])
        max_source = "default-thinking" if (thinking and name in THINKING_STAGE_OVERRIDES) else "default"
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

    if user_timeout is None:
        timeout_ms = int(defaults["timeoutMs"])
        timeout_source = "default-thinking" if (thinking and name in THINKING_STAGE_OVERRIDES) else "default"
    else:
        timeout_ms = int(round(user_timeout))
        timeout_source = "profile"
        if timeout_ms > timeout_high:
            timeout_ms = int(timeout_high)
            clamped.append("timeoutMs")
        if timeout_ms < timeout_low:
            timeout_ms = int(timeout_low)
            clamped.append("timeoutMs")

    result: Dict[str, Any] = {
        "stage": name,
        "maxTokens": max_tokens,
        "temperature": temperature,
        "maxTokensSource": max_source,
        "temperatureSource": temperature_source,
        "thinking": bool(thinking),
        "thinkingSource": thinking_source,
        "timeoutMs": timeout_ms,
        "timeoutSource": timeout_source,
        "jsonMode": bool(defaults.get("jsonMode", False)),
        "clamped": clamped,
    }
    if user_top_p is not None:
        result["topP"] = max(0.0, min(1.0, float(user_top_p)))
        result["topPSource"] = "profile"
    else:
        result["topP"] = None
        result["topPSource"] = "default"
    return result
