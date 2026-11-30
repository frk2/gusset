"""Homegrown: the user's own shop.

A shop is a list of machines, each from a template in ``data/machines.toml`` with any value
overridden::

    [[machine]]
    id = "tormach"
    template = "tormach_pcnc_1100"
    name = "Tormach 1100"          # optional; any template key may be overridden

It is the user's, shared across projects: ``<Gusset's config folder>/homegrown.toml`` (Settings ->
Manufacturers -> Homegrown writes it; ``GUSSET_HOMEGROWN`` names another file). A project's
``gusset.toml`` may carry its own ``[[homegrown.machine]]`` list, which replaces the user's shop
for that project (so a project, an example or CI builds the same everywhere).

DFM for a Homegrown part checks that the shop has a machine for the process that the part fits
(``maker.capability``, ``maker.size``); stock that no data lists is a warning, as without a maker.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any

from .base import PROCESS_MACHINES, Maker, MakerError

ENV = "GUSSET_HOMEGROWN"
MACHINE_KINDS = ("mill", "lathe", "printer", "brake", "cutter", "tube_bender", "saw")
_ID_OK = set("abcdefghijklmnopqrstuvwxyz0123456789_-")


def shop_path() -> Path:
    if os.environ.get(ENV):
        return Path(os.environ[ENV]).expanduser()
    from ..vendors.settings import config_dir

    return config_dir() / "homegrown.toml"


def resolve(entries: list[dict[str, Any]], where: str) -> list[dict[str, Any]]:
    """Machines from shop entries: each template's values with the entry's on top."""
    from ..processes import data

    templates = data.machine_templates()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    if not isinstance(entries, list):
        raise MakerError(f"{where}: machine must be a list of [[machine]] tables")
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            raise MakerError(f"{where}: machine[{i}] must be a table")
        tpl = e.get("template")
        base: dict[str, Any] = {}
        if tpl is not None:
            if tpl not in templates:
                raise MakerError(f"{where}: machine[{i}] template {tpl!r} is unknown; templates: "
                                 f"{', '.join(templates)}")
            base = dict(templates[tpl])
        m = {**base, **e}
        mid = str(m.get("id") or tpl or "").strip().lower()
        if not mid or set(mid) - _ID_OK:
            raise MakerError(f"{where}: machine[{i}] needs an id (lowercase letters, digits, _ and -)")
        if mid in seen:
            raise MakerError(f"{where}: machine id {mid!r} is used twice")
        seen.add(mid)
        if m.get("kind") not in MACHINE_KINDS:
            raise MakerError(f"{where}: machine {mid!r} kind must be one of {', '.join(MACHINE_KINDS)}")
        m["id"] = mid
        m.setdefault("name", mid)
        out.append(m)
    return out


def _project_entries() -> list[dict[str, Any]] | None:
    from ..processes import data

    root = data.project_root()
    if root is None:
        return None
    path = Path(root) / "gusset.toml"
    try:
        doc = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    hg = doc.get("homegrown")
    if not isinstance(hg, dict) or "machine" not in hg:
        return None
    return hg["machine"]


def load_shop(path: Path | None = None) -> dict[str, Any]:
    """``{"machines": [...], "source": "project" | "user" | "none", "path": ...}``."""
    entries = None if path is not None else _project_entries()
    if entries is not None:
        return {"machines": resolve(entries, "gusset.toml [homegrown]"), "source": "project"}
    p = path or shop_path()
    try:
        doc = tomllib.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"machines": [], "source": "none", "path": str(p)}
    except tomllib.TOMLDecodeError as e:
        raise MakerError(f"{p}: {e}") from e
    return {"machines": resolve(doc.get("machine", []), str(p)), "source": "user", "path": str(p)}


def dump_shop(machines: list[dict[str, Any]]) -> str:
    """A ``homegrown.toml`` for shop entries (``id``, ``template`` and overrides)."""
    import json

    lines = ["# Your Homegrown shop: the machines Gusset checks Homegrown parts against.",
             "# Templates: gusset/data/machines.toml. Any template value may be overridden here.", ""]
    for m in machines:
        lines.append("[[machine]]")
        for k, v in m.items():
            if v is None:
                continue
            if isinstance(v, bool):
                val = "true" if v else "false"
            elif isinstance(v, (int, float)):
                val = repr(float(v))
            elif isinstance(v, (list, tuple)):
                val = "[" + ", ".join(repr(float(x)) for x in v) + "]"
            else:
                val = json.dumps(str(v))
            lines.append(f"{k} = {val}")
        lines.append("")
    return "\n".join(lines)


def save_shop(machines: list[dict[str, Any]], path: Path | None = None) -> Path:
    resolve(machines, "shop")  # refuse an invalid shop before writing it
    p = path or shop_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(dump_shop(machines), encoding="utf-8")
    tmp.replace(p)
    return p


class Homegrown(Maker):
    """The user's own machines (see the module docstring)."""

    id = "homegrown"
    kind = "homegrown"

    def shop(self) -> dict[str, Any]:
        return load_shop()

    def machines(self, kind: str | tuple[str, ...] | None = None) -> list[dict[str, Any]]:
        kinds = (kind,) if isinstance(kind, str) else kind
        return [m for m in self.shop()["machines"] if kinds is None or m["kind"] in kinds]

    def machines_for(self, process: str) -> list[dict[str, Any]]:
        return self.machines(PROCESS_MACHINES.get(process, ()))

    def printer(self, technology: str) -> dict[str, Any] | None:
        for m in self.machines("printer"):
            if m.get("technology", "FDM") == technology and m.get("volume"):
                return {"id": f"homegrown:{m['id']}", "name": m.get("name", m["id"]),
                        "volume": [float(v) for v in m["volume"]], "technology": technology}
        return None

    def printers(self) -> list[dict[str, Any]]:
        return [{"id": f"homegrown:{m['id']}", "name": m.get("name", m["id"]),
                 "volume": [float(v) for v in m.get("volume", [0, 0, 0])],
                 "technology": m.get("technology", "FDM")} for m in self.machines("printer")]

    def to_dict(self) -> dict[str, Any]:
        out = super().to_dict()
        try:
            shop = self.shop()
            out["machines"] = [{"id": m["id"], "kind": m["kind"], "name": m.get("name")} for m in shop["machines"]]
            out["shop"] = shop["source"]
        except MakerError as e:
            out["shop_error"] = str(e)
        return out
