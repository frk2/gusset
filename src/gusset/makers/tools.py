"""Maker operations of the project service, shared by the agent tools and the app: ``makers``,
``compare_makers``, ``set_maker`` and, for the app, ``homegrown_shop``, ``save_homegrown_shop`` and
``update_maker_data``. Mixed into ``gusset.service.ProjectService``.

``compare_makers`` without a part reads each maker's data for a process and material (before
geometry). With a part it also builds the part at every maker in ``.gusset/staging/makers/<maker>/``
(an overlay of the project whose part file names that maker), so each row carries that maker's real
DFM counts; nothing in ``parts/`` changes. ``set_maker`` rewrites the header's ``by=`` as one history
step and rebuilds.
"""

from __future__ import annotations

import ast
import shutil
from pathlib import Path
from typing import Any

from . import compare as cmp
from . import registry
from .base import MakerError

STAGING = Path(".gusset") / "staging" / "makers"


def set_maker_source(source: str, maker: str) -> str:
    """The part source with its header's ``made(by=...)`` set to ``maker`` (added when missing);
    everything else stays as written."""
    tree = ast.parse(source)
    call = None
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id == "PART" and isinstance(node.value, ast.Call)):
            call = node.value
            break
    if call is None:
        raise MakerError("the part has no `PART = made(...)` header")
    lines = source.splitlines(keepends=True)
    starts = [0]
    for ln in lines:
        starts.append(starts[-1] + len(ln))

    def offset(lineno: int, col: int) -> int:
        return starts[lineno - 1] + len(lines[lineno - 1].encode()[:col].decode(errors="ignore"))

    kw = next((k for k in call.keywords if k.arg == "by"), None)
    if kw is not None:
        a = offset(kw.value.lineno, kw.value.col_offset)
        b = offset(kw.value.end_lineno, kw.value.end_col_offset)
        return source[:a] + f'"{maker}"' + source[b:]
    # insert right after "made("
    a = offset(call.func.end_lineno, call.func.end_col_offset)
    paren = source.index("(", a) + 1
    return source[:paren] + f'by="{maker}", ' + source[paren:]


class MakerToolsMixin:
    """Needs the ``ProjectService`` state (root, project, history, kernel, results)."""

    # ----------------------------------------------------------------- info
    def maker_settings(self) -> dict[str, Any]:
        from ..project import load_project

        try:
            return dict(load_project(self.root).makers)
        except Exception:  # noqa: BLE001 - an invalid gusset.toml is reported by the build
            return {"allowed": None, "default": {}, "ship_to": None}

    def makers(self) -> dict[str, Any]:
        """Every maker (what it makes, where it is and ships, lead time, how a price is had, its data's
        date; Homegrown's machines) and the project's settings: allowed makers, default per process,
        ship-to country."""
        out: dict[str, Any] = {"makers": [m.to_dict() for m in registry.makers().values()],
                               "project": self.maker_settings()}
        errors = registry.load_errors()
        if errors:
            out["load_errors"] = errors
        return out

    # -------------------------------------------------------------- compare
    def compare_makers(self, part: str | None = None, process: str | None = None, material: str | None = None,
                       thickness: float | None = None, profile: str | None = None, size: Any = None,
                       wall: float | None = None, technology: str | None = None,
                       makers: list[str] | None = None) -> dict[str, Any]:
        """Rank the makers for a part (built at each maker: its real DFM) or for a process and material
        before geometry (each maker's stock and tooling). Best first: makes it, then check, then cannot."""
        settings = self.maker_settings()
        allowed = makers or settings.get("allowed")
        current = None
        if part is not None:
            item = self.results.get(part)
            if item is None:
                self.regen([part])
                item = self.results.get(part)
            prov = (item or {}).get("provenance") or {}
            if not prov:
                raise self._error(f"part {part!r} does not build: {(item or {}).get('error', 'not built')}")
            process, material = prov.get("process"), prov.get("material")
            thickness, profile, size = prov.get("thickness"), prov.get("profile"), prov.get("size")
            wall, technology = prov.get("wall"), prov.get("technology")
            current = prov.get("maker")
        if not process or not material:
            raise self._error("compare_makers needs a part, or a process and a material")
        rows = cmp.compare(process, material, allowed=allowed, thickness=thickness, profile=profile, size=size,
                           wall=wall, technology=technology, ship_to=settings.get("ship_to"))
        if part is not None:
            self._dfm_at_makers(part, rows, current)
            rows.sort(key=lambda r: (cmp.VERDICTS.index(r["verdict"]), "dfm" not in r,
                                     r.get("dfm", {}).get("errors", 0), r.get("dfm", {}).get("warnings", 0),
                                     r["kind"] == "homegrown"))
        for r in rows:
            r["current"] = r["maker"] == current if current else False
        return {"part": part, "process": process, "material": material, "ship_to": settings.get("ship_to"),
                "makers": rows,
                "note": "verdict ok = makes it; check = makes it, read the notes; no = cannot. Prices: OSH Cut "
                        "and RMFG quote live (coming); the others quote on their site (Get quote). Change a "
                        "part's maker with set_maker once the user agrees."}

    def _dfm_at_makers(self, part: str, rows: list[dict[str, Any]], current: str | None) -> None:
        src = self._part_path(part, must_exist=True).read_text(encoding="utf-8")
        for r in rows:
            if r["verdict"] == "no" and "does not make" in (r.get("reason") or ""):
                continue
            if r["maker"] == current and part in self.results:
                item = self.results[part]
            else:
                stage = self.root / STAGING / r["maker"]
                if stage.exists():
                    shutil.rmtree(stage)
                (stage / "parts").mkdir(parents=True)
                (stage / "parts" / f"{part}.py").write_text(set_maker_source(src, r["maker"]), encoding="utf-8")
                try:
                    raw = self.kernel.build(self.root, parts=[part], components=False, assembly=False,
                                            motion=False, overlay=stage)
                    item = next((i for i in raw["items"] if i["name"] == part), {})
                finally:
                    try:
                        self.kernel.drop_overlay(stage)
                    except Exception:  # noqa: BLE001 - the staging copy is only a cache
                        pass
                    shutil.rmtree(stage, ignore_errors=True)
            if not item.get("ok"):
                r["dfm"] = {"error": (item.get("error") or "did not build")[:300]}
                r["verdict"] = "no"
                continue
            summary = item.get("dfm_summary", {})
            r["dfm"] = {"errors": summary.get("errors", 0), "warnings": summary.get("warnings", 0),
                        "findings": [f"{f['rule']}: {f['message']}" for f in item.get("dfm", [])
                                     if f["severity"] in ("error", "warning")][:6]}
            if summary.get("errors"):
                r["verdict"] = "no"
            elif summary.get("warnings") and r["verdict"] == "ok":
                r["verdict"] = "check"
            info = item.get("process_info") or {}
            if info.get("flat_size"):
                r["flat_size"] = info["flat_size"]

    # ------------------------------------------------------------- set_maker
    def set_maker(self, part: str, maker: str) -> dict[str, Any]:
        """Change who makes a part: rewrite ``made(by=...)`` (one undoable step) and rebuild. The
        maker's stock and tooling then define the part, so its DFM and flat pattern can change."""
        m = registry.get(maker)
        if m is None:
            raise self._error(f"no maker {maker!r}; makers: {', '.join(registry.ids())}")
        path = self._part_path(part, must_exist=True)
        old = path.read_text(encoding="utf-8")
        before = self.results.get(part) or {}
        prov = before.get("provenance") or {}
        if prov.get("process") and not m.offers(prov["process"]):
            raise self._error(f"{m.name} does not make {prov['process'].replace('_', ' ')} parts; makers for it: "
                              f"{', '.join(x.id for x in registry.for_process(prov['process']))}")
        allowed = self.maker_settings().get("allowed")
        if allowed is not None and m.id not in allowed:
            raise self._error(f"{m.name} is not one of this project's makers ({', '.join(allowed)}); add it to "
                              "[makers] allowed in gusset.toml first")
        try:
            new = set_maker_source(old, m.id)
        except (MakerError, SyntaxError) as exc:
            raise self._error(f"cannot set the maker of {part}: {exc}") from exc
        if new == old:
            return {"part": part, "maker": m.id, "changed": False}
        self._check(new, part)
        with self.history.transaction(f"maker of {part}: {prov.get('maker', '?')} -> {m.id}", kind="part") as tx:
            tx.write(path, new)
        out = self._built(part)
        after = out.get("part") or {}
        out.update(changed=True, maker=m.id, previous=prov.get("maker"),
                   dfm_before={k: (before.get("dfm_summary") or {}).get(k) for k in ("errors", "warnings")},
                   dfm_after={k: (after.get("dfm") or {}).get(k) for k in ("errors", "warnings")})
        return out

    # ------------------------------------------------------------- the app
    def homegrown_shop(self) -> dict[str, Any]:
        """The Homegrown shop in use (the project's own, else the user's) and the machine templates."""
        from ..processes import data
        from .homegrown import load_shop, shop_path

        try:
            shop = load_shop()
        except MakerError as exc:
            shop = {"machines": [], "source": "error", "error": str(exc)}
        return {**shop, "user_path": str(shop_path()), "templates": data.machine_templates()}

    def save_homegrown_shop(self, machines: list[dict[str, Any]]) -> dict[str, Any]:
        """Write the user's shop (``<config>/homegrown.toml``; not a project file) and rebuild."""
        from ..processes import data
        from .homegrown import save_shop

        try:
            path = save_shop(machines)
        except MakerError as exc:
            raise self._error(str(exc)) from exc
        data.clear_caches()
        return {"path": str(path), "machines": len(machines), **self.regen()}

    def update_maker_data(self, maker: str) -> dict[str, Any]:
        """Download a maker's catalog on this machine (SendCutSend), when the user asks for it."""
        m = registry.get(maker)
        if m is None or not m.runtime:
            raise self._error(f"{maker!r} has no data to download; its data ships with Gusset")
        if m.id == "sendcutsend":
            from . import sendcutsend

            try:
                info = sendcutsend.update()
            except Exception as exc:  # noqa: BLE001 - network or format problems go to the user
                raise self._error(f"could not update {m.name}'s catalog: {exc}") from exc
            return {**info, **self.regen()}
        if m.id == "oshcut":
            from ..processes import oshcut

            try:
                info = oshcut.refresh()
            except Exception as exc:  # noqa: BLE001 - network or format problems go to the user
                raise self._error(f"could not update {m.name}'s stock list: {exc}") from exc
            return {**info, **self.regen()}
        raise self._error(f"no updater for {m.name}")
