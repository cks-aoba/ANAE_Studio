"""Load the same bounded acoustic principles for every planning request."""
import os
from functools import lru_cache
from pathlib import Path

_ROOT = Path(__file__).with_name("skills") / "sound_design"
_SECTIONS = ("SKILL", "excitation", "spectrum", "texture", "motion", "mix")


@lru_cache(maxsize=1)
def _principles() -> str:
    return "\n".join(
        (_ROOT / (name + ".md")).read_text(encoding="utf-8-sig").strip()
        for name in _SECTIONS
    )


def guidance(*, editing: bool = False) -> str:
    if os.getenv("ANAE_SOUND_DESIGN", "on") == "off":
        return ""
    try:
        text = _principles()
    except (OSError, UnicodeError):
        # Older distributions may not bundle the optional knowledge files.
        return ""
    return "\n\n" + text + _appendices(["editing", "review"] if editing else ["methods", "design-lab"])


@lru_cache(maxsize=7)
def _chapter(name: str) -> str:
    return (_ROOT / "references" / (name + ".md")).read_text(encoding="utf-8-sig").strip()


def _appendices(names) -> str:
    parts = []
    for name in names:
        try:
            parts.append(_chapter(name))
        except (OSError, UnicodeError):
            continue
    return "".join("\n\n" + part for part in parts)


def generation_guidance(plan, *, editing=False, repairing=False) -> str:
    """Only host-selected stages and validated plan shape select static files."""
    if os.getenv("ANAE_SOUND_DESIGN", "on") == "off":
        return ""
    names = ["editing" if editing else "routing"]
    if editing:
        timed = (plan.get("targets") or {}).get("envelopes")
    else:
        timed = any(node.get("envelopes") for layer in plan.get("layers") or []
                    for node in layer.get("nodes") or [])
        timed = timed or any(node.get("envelopes") for node in plan.get("sharedNodes") or [])
    if timed:
        names.append("timing")
    if repairing:
        names.append("repair")
    return _appendices(names)
