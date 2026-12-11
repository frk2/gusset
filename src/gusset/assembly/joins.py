"""How a rigid joint is held: fastened, clamped, welded or pressed (``data/joins.toml``).

Pure Python (the UI process uses it to suggest a join and to refuse a rigid joint without one);
the kernel's check is ``solve.check_joins``. Which components are hardware, nuts, press-in or
self-clamping parts comes from their catalog category (``data/catalog.toml``), found from a
library component's ``[library] family`` or generator.
"""

from __future__ import annotations

import functools
import tomllib
from importlib import resources
from typing import Any

from ..processes import data as data_files
from .model import JOIN_KINDS

JOIN_HINT = ("fastened(screws...) (screws placed with fasten, into a nut or a tapped hole), clamped(parts...) "
             "(the part or parts that clamp), welded(edge(...)) (the edge the weld runs along) or pressed() "
             "(a press-in part such as a bearing; pressed(fit=\"H7/s7\") names the ISO fit, else the part's catalog "
             "data gives it: its overlap is then a press fit, not an interference)")


@functools.cache
def data() -> dict[str, Any]:
    text = resources.files("gusset.data").joinpath("joins.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)


@functools.cache
def _words() -> tuple[tuple[str, str], ...]:
    """(word, category) pairs for a bought component's description."""
    from ..catalog.index import families

    pairs = {c.replace("_", " "): c for c in {f["category"] for f in families().values()}}
    pairs.update(data().get("words") or {})
    return tuple(sorted(pairs.items(), key=lambda p: -len(p[0])))


def category(provenance: dict[str, Any] | None) -> str | None:
    """The catalog category of a component (``nut``, ``bearing``, ...) from its provenance: a library
    component's family, otherwise (a bought vendor or STEP component) the first category its
    description names; None for a made part or an unknown one."""
    prov = provenance or {}
    lib = prov.get("library") or {}
    if lib:
        from ..catalog.index import families, family_for_generator

        fam = families().get(lib.get("family") or "")
        if fam is None and lib.get("generator"):
            fam = family_for_generator(lib["generator"], lib.get("params") or {})
        return fam.get("category") if fam else None
    if prov.get("kind") != "bought":
        return None
    import re

    # the head noun: the last category word of the description's first phrase ("shaft coupling" is a
    # coupler, "ball bearing with snap ring groove" a bearing), the longer word where two end together
    phrase = re.split(r"[,;:(]| with | for | - ", str(prov.get("description") or "").lower())[0]
    text = " " + re.sub(r"[^a-z0-9-]+", " ", phrase) + " "
    found = []
    for word, cat in _words():
        for m in re.finditer(rf"(?<![a-z0-9-]){re.escape(word)}s?(?![a-z0-9-])", text):
            found.append((m.end(), len(word), cat))
    return max(found)[2] if found else None


def mock_category(provenance: dict[str, Any] | None) -> str | None:
    """The catalog category a mock that becomes a bought part names (its description read as a bought part's:
    "flanged sleeve bearing" is a bushing), or None for any other mock."""
    prov = provenance or {}
    if prov.get("kind") != "mock" or prov.get("becomes") not in ("bought", "either"):
        return None
    return category({"kind": "bought", "description": prov.get("description")})


def is_mock(provenance: dict[str, Any] | None) -> bool:
    return (provenance or {}).get("kind") == "mock"


def is_hardware(provenance: dict[str, Any] | None) -> bool:
    return category(provenance) in data()["hardware"]["categories"]


def is_nut(provenance: dict[str, Any] | None) -> bool:
    return category(provenance) in data()["fastened"]["nuts"]


def is_press_in(provenance: dict[str, Any] | None) -> bool:
    """A press-in part: a bought one of a press-in category, or a mock that will be one."""
    press = data()["pressed"]["categories"]
    return category(provenance) in press or mock_category(provenance) in press


def is_self_clamping(provenance: dict[str, Any] | None) -> bool:
    return category(provenance) in data()["clamped"]["self_clamping"]


def exempt(prov_a: dict[str, Any] | None, prov_b: dict[str, Any] | None) -> str | None:
    """Why a rigid joint between these two components needs no join of its own, or None."""
    for prov in (prov_a, prov_b):
        if is_mock(prov):
            return "mock"  # how a mock part is held is decided when it is locked to a real part
    for prov in (prov_a, prov_b):
        if is_hardware(prov):
            return "hardware"  # a nut, washer, set screw or ring: part of a fastened or clamped join
    return None


def suggest(prov_a: dict[str, Any] | None, prov_b: dict[str, Any] | None,
            names: tuple[str, str] = ("", "")) -> dict[str, Any]:
    """The join to offer first for a rigid joint between two components."""
    if any(is_press_in(p) for p in (prov_a, prov_b)):
        return {"kind": "pressed", "why": "a press-in part (bearing, bushing, insert) is pressed in"}
    for prov, name in zip((prov_a, prov_b), names, strict=True):
        if is_self_clamping(prov):
            return {"kind": "clamped", "clamps": [name] if name else [],
                    "why": f"{name or 'the coupler'} clamps with its own screws"}
    return {"kind": "fastened", "screws": [], "why": "add screws with fasten; each one joins this joint"}


def normalize(join: Any) -> dict[str, Any] | None:
    """A join from a tool call: "fastened" (kind only), or {"kind": ..., "screws": [...],
    "clamps": [...], "edge": <edge ref>}. Raises ValueError when it is not one."""
    if join is None:
        return None
    if isinstance(join, str):
        join = {"kind": join}
    if not isinstance(join, dict) or join.get("kind") not in JOIN_KINDS:
        raise ValueError(f"join must be one of {', '.join(JOIN_KINDS)}: {JOIN_HINT}")
    kind = join["kind"]
    out: dict[str, Any] = {"kind": kind}
    if kind == "fastened":
        out["screws"] = _names(join.get("screws"), "screws")
    elif kind == "clamped":
        out["clamps"] = _names(join.get("clamps") or join.get("by"), "clamps")
    elif kind == "welded":
        edge = join.get("edge") or join.get("along")
        if edge is None:
            raise ValueError("a welded join needs the weld's edge: {\"kind\": \"welded\", \"edge\": \"part/edge/<n>\"}")
        out["edge"] = edge
        process = join.get("process")
        if process is not None:
            known = tuple(data_files.load("welds")["process"])
            if process not in known:
                raise ValueError(f"a weld's process is one of {', '.join(known)} (or leave it out: the materials "
                                 f"choose), got {process!r}")
            out["process"] = process
    elif kind == "pressed" and join.get("fit") is not None:
        from ..fits import FitError, parse_fit

        fit = join["fit"]
        if not isinstance(fit, str):
            raise ValueError("a pressed join's fit is text such as \"H7/s7\"")
        try:
            parse_fit(fit)
        except FitError as e:
            raise ValueError(str(e)) from e
        out["fit"] = fit.strip()
    return out


def _names(value: Any, what: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) and v for v in value):
        raise ValueError(f"join {what} must be a list of component instance names")
    return list(dict.fromkeys(value))
