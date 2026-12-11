"""The registered makers: Gusset's built-ins (``data/makers.toml``: OSH Cut, RMFG, SendCutSend,
JLCCNC, Arthan, JLC3DP, Fabworks, TraceFrame and Homegrown), every addon a Python package declares in the ``gusset.makers``
entry point group, and the makers the user added (``added.toml`` in the maker data folder: the agent researched
them and the user approved the task; ``gusset.makers.added``). An addon is declared e.g. in its ``pyproject.toml``::

    [project.entry-points."gusset.makers"]
    acme = "acme_gusset:AcmeMaker"

The entry point names a ``Maker`` subclass (or an instance, or a function returning one). An addon
that fails to load is skipped and listed in ``load_errors()``; it never breaks the app.
"""

from __future__ import annotations

import threading
from importlib import metadata
from typing import Any

from .base import Maker, MakerError

GROUP = "gusset.makers"
_LOCK = threading.Lock()
_MAKERS: dict[str, Maker] | None = None
_ADDED_KEY: tuple[str, int] | None = None  # the added.toml the makers were loaded with
_ERRORS: list[dict[str, str]] = []


def _builtins() -> list[Maker]:
    from ..processes import data
    from .homegrown import Homegrown

    out: list[Maker] = []
    for mid, table in data.load("makers")["maker"].items():
        out.append(Homegrown(mid, table) if table.get("kind") == "homegrown" else Maker(mid, table))
    return out


def _instantiate(obj: Any) -> Maker:
    if isinstance(obj, type) and issubclass(obj, Maker):
        obj = obj()
    elif callable(obj) and not isinstance(obj, Maker):
        obj = obj()
    if not isinstance(obj, Maker) or not obj.id:
        raise MakerError("the entry point is not a Maker (or has no id)")
    return obj


def _load() -> dict[str, Maker]:
    out: dict[str, Maker] = {}
    _ERRORS.clear()
    for m in _builtins():
        out[m.id] = m
    for ep in metadata.entry_points(group=GROUP):
        try:
            m = _instantiate(ep.load())
            m.origin = "addon"
            if m.id in out:
                raise MakerError(f"maker id {m.id!r} is already registered")
            out[m.id] = m
        except Exception as exc:  # noqa: BLE001 - a broken addon must not break Gusset
            _ERRORS.append({"entry_point": f"{ep.name} = {ep.value}", "error": f"{type(exc).__name__}: {exc}"})
    from ..processes import data

    for mid in data.added_makers():
        if mid in out:
            _ERRORS.append({"added": mid, "error": f"maker id {mid!r} is already registered"})
            continue
        try:
            out[mid] = Maker(mid, data.maker_table(mid))
        except Exception as exc:  # noqa: BLE001 - an added maker edited by hand must not break Gusset
            _ERRORS.append({"added": mid, "error": f"{type(exc).__name__}: {exc}"})
    return out


def makers() -> dict[str, Maker]:
    global _MAKERS, _ADDED_KEY
    from ..processes import data

    key = data.added_key()
    with _LOCK:
        if _MAKERS is None or key != _ADDED_KEY:
            _MAKERS, _ADDED_KEY = _load(), key
        return dict(_MAKERS)


def ids() -> list[str]:
    return list(makers())


def get(maker_id: str | None) -> Maker | None:
    return makers().get((maker_id or "").strip().lower())


def require(maker_id: str) -> Maker:
    m = get(maker_id)
    if m is None:
        raise MakerError(f"no maker {maker_id!r}; makers: {', '.join(makers())}")
    return m


def for_process(process: str) -> list[Maker]:
    return [m for m in makers().values() if m.offers(process)]


def reload() -> dict[str, Maker]:
    """Discover the makers again (after installing an addon; tests)."""
    global _MAKERS
    with _LOCK:
        _MAKERS = None
    return makers()


def load_errors() -> list[dict[str, str]]:
    makers()
    return list(_ERRORS)
