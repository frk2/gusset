"""Maker operations of the project service, shared by the agent tools and the app: ``makers``,
``compare_makers``, ``set_maker``, ``maker_stock`` (each maker's stock and its refresh), ``add_maker`` and
``maker_page`` (a maker the user asked the agent to add) and, for the app, ``homegrown_shop``,
``save_homegrown_shop``, ``remove_added_maker`` and ``refresh_stock``. Mixed into ``gusset.service.ProjectService``.

``compare_makers`` without a part reads each maker's data for a process and material (before
geometry). With a part it also builds the part at every maker in ``.gusset/staging/makers/<maker>/``
(an overlay of the project whose part file names that maker), so each row carries that maker's real
DFM counts; nothing in ``parts/`` changes. ``set_maker`` rewrites the header's ``by=`` as one history
step and rebuilds.
"""

from __future__ import annotations

import ast
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from . import compare as cmp
from . import live, registry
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


def set_material_source(source: str, material: str) -> str:
    """The part source with its process's ``material=`` (in the ``PART = made(..., process=<Process>(...))`` header)
    set to ``material``; everything else stays as written."""
    tree = ast.parse(source)
    call = next((node.value for node in tree.body
                 if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                 and node.targets[0].id == "PART" and isinstance(node.value, ast.Call)), None)
    if call is None:
        raise MakerError("the part has no `PART = made(...)` header")
    process = next((k.value for k in call.keywords if k.arg == "process"), None)
    if not isinstance(process, ast.Call):
        raise MakerError("the header has no `process=<Process>(...)`")
    kw = next((k for k in process.keywords if k.arg == "material"), None)
    if kw is None:
        raise MakerError("the header's process names no material")
    lines = source.splitlines(keepends=True)
    starts = [0]
    for ln in lines:
        starts.append(starts[-1] + len(ln))

    def offset(lineno: int, col: int) -> int:
        return starts[lineno - 1] + len(lines[lineno - 1].encode()[:col].decode(errors="ignore"))

    a = offset(kw.value.lineno, kw.value.col_offset)
    b = offset(kw.value.end_lineno, kw.value.end_col_offset)
    return source[:a] + json.dumps(material) + source[b:]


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
            self._refuse_mock(part, prov, "compare makers for it")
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
            if part is not None and r.get("quote") == "live":
                r["live"] = self._live_summary(part, r["maker"])
            if r.get("quote") == "live" and (m := registry.get(r["maker"])) is not None:
                from . import mcp

                r["connection"] = mcp.connection(m)
                r["connections"] = mcp.connections(m)
        return {"part": part, "process": process, "material": material, "ship_to": settings.get("ship_to"),
                "makers": rows,
                "note": "verdict ok = makes it; check = makes it, read the notes; no = cannot. Prices: OSH Cut, "
                        "RMFG and Arthan check and quote live, each by the user's choice of connection: rest "
                        "(maker_quote, once the user allows it for the project) or mcp (maker_step, then the maker's "
                        "own MCP tools); a row's live is the last result, stale when the part changed since. The "
                        "others quote on their site (the user's Get quote). Change a part's maker with set_maker "
                        "once the user agrees."}

    def _live_summary(self, part: str, maker: str) -> dict[str, Any] | None:
        m = registry.get(maker)
        try:
            prov = self._built_prov(part)
            got = self._cached(part, m, self._live_spec(part, m, prov, 1)) if m else None
        except Exception:  # noqa: BLE001 - only a summary
            return None
        if not got:
            return None
        price = got.get("price") or {}
        std = next((o for o in price.get("options") or [] if str(o.get("name", "")).lower() == "standard"),
                   (price.get("options") or [None])[0])
        return {"at": got.get("at"), "stale": got["stale"], "qty": got.get("qty"), "dfm": got.get("dfm"),
                "price": std, "note": got.get("note")}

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
            from . import added

            if (maker or "").strip().lower() in added.staged(self.root):
                raise self._error(f"{maker!r} is added in this task and is not a maker yet: propose the task; once the "
                                  "user approves it, set_maker can use it (in a new task)")
            raise self._error(f"no maker {maker!r}; makers: {', '.join(registry.ids())}")
        path = self._part_path(part, must_exist=True)
        old = path.read_text(encoding="utf-8")
        before = self.results.get(part) or {}
        prov = before.get("provenance") or {}
        from ..project import part_header_kind

        if part_header_kind(old) == "mock":
            self._refuse_mock(part, {"kind": "mock"}, "set its maker")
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

    def set_material(self, part: str, material: str) -> dict[str, Any]:
        """Change a part's material: rewrite its process's ``material=`` (one undoable step) and rebuild. Its stock
        and DFM follow the new material at the same maker."""
        from ..processes import data

        path = self._part_path(part, must_exist=True)
        old = path.read_text(encoding="utf-8")
        before = self.results.get(part) or {}
        prov = before.get("provenance") or {}
        with data.material_project(self.root):
            canonical = data.material(material)[0]
        if not canonical:
            raise self._error(f"{material!r} is not a known material; materials(process=...) lists them")
        try:
            new = set_material_source(old, canonical)
        except (MakerError, SyntaxError) as exc:
            raise self._error(f"cannot set the material of {part}: {exc}") from exc
        if new == old:
            return {"part": part, "material": canonical, "changed": False}
        self._check(new, part)
        with self.history.transaction(f"material of {part}: {prov.get('material', '?')} -> {canonical}",
                                      kind="part") as tx:
            tx.write(path, new)
        out = self._built(part)
        after = out.get("part") or {}
        out.update(changed=True, material=canonical, previous=prov.get("material"),
                   dfm_before={k: (before.get("dfm_summary") or {}).get(k) for k in ("errors", "warnings")},
                   dfm_after={k: (after.get("dfm") or {}).get(k) for k in ("errors", "warnings")})
        return out

    def repair_options(self, part: str) -> dict[str, Any]:
        """Gusset's verified repair of an imported machined part's sharp corners, as a part file to offer."""
        from ..import_review import repair_options

        return repair_options(self, part)

    def try_part(self, part: str, code: str) -> dict[str, Any]:
        """Build ``code`` as ``part``'s file in a scratch overlay and report the build, its DFM and size: nothing is
        staged and no history step is written (the place to try code before staging it)."""
        if not isinstance(code, str) or not code.strip():
            raise self._error("give the whole part file as code")
        name = Path(part).stem
        stage = self.root / ".gusset" / "try" / name
        shutil.rmtree(stage, ignore_errors=True)
        (stage / "parts").mkdir(parents=True)
        (stage / "parts" / f"{name}.py").write_text(code, encoding="utf-8")
        for f in (self.root / "parts").glob(f"{name}.*"):  # the STEP an imported part reads, next to its file
            if f.suffix != ".py" and f.is_file():
                shutil.copy2(f, stage / "parts" / f.name)
        try:
            built = self.kernel.build(self.root, parts=[name], components=False, assembly=False, motion=False,
                                      overlay=stage)
            item = next((i for i in built["items"] if i["name"] == name), None) or {"ok": False, "error": "no result"}
        except Exception as exc:  # noqa: BLE001 - a try that does not build reports why
            item = {"ok": False, "error": str(exc)}
        finally:
            shutil.rmtree(stage, ignore_errors=True)
            try:
                self.kernel.drop_overlay(stage)
            except Exception:  # noqa: BLE001
                pass
        out: dict[str, Any] = {"part": name, "ok": bool(item.get("ok")), "staged": False}
        if not item.get("ok"):
            out["error"] = str(item.get("error") or "does not build")[:2000]
            return out
        out["dfm"] = {k: (item.get("dfm_summary") or {}).get(k, 0) for k in ("errors", "warnings")}
        out["findings"] = [{"severity": f.get("severity"), "rule": f.get("rule"), "message": f.get("message", "")}
                           for f in item.get("dfm") or [] if f.get("severity") in ("error", "warning")][:20]
        metrics = item.get("metrics") or {}
        out["bbox"] = (metrics.get("bbox") or {}).get("size")
        out["volume"] = metrics.get("volume")
        out["faces"] = metrics.get("faces")
        geometry = ((item.get("process_info") or {}).get("imported") or {}).get("geometry")
        if geometry:
            out["geometry"] = geometry
        return out

    # ------------------------------------------------------------ added makers
    @property
    def in_task(self) -> bool:
        """Whether this service is an app task's sandbox (``.gusset/staging/tasks/<id>``)."""
        return ".gusset" in self.root.parts

    def add_maker(self, id: str, maker: dict[str, Any]) -> dict[str, Any]:  # noqa: A002 - the tool's argument
        """Add a manufacturer for the user (``gusset.makers.added``): in the app it is staged in the open task and
        saved for the user (every project) when they approve it; without the app it is saved at once. The same id
        again replaces what this task (or the user's earlier approval) added."""
        from . import added

        mid = str(id or "").strip().lower()
        try:
            if self.in_task:
                table = added.stage(self.root, mid, maker)
                where = "staged in this task: saved for the user (every project) when they approve it"
            else:
                added.save({mid: maker})
                table = added.added()[mid]
                where = f"saved for the user in {added.data.added_path()}"
        except MakerError as exc:
            raise self._error(str(exc)) from exc
        return {"maker": added.summary(mid, table), "where": where,
                "next": "propose_task with a note naming the maker and where its numbers came from"
                        if self.in_task else "compare_makers(part=...) shows it beside the others"}

    def remove_added_maker(self, maker: str) -> dict[str, Any]:
        """Settings → Manufacturers: forget a maker the user added (a setting, not a project change)."""
        from . import added

        removed = added.remove(maker)
        users = [n for n, i in self.results.items() if ((i.get("provenance") or {}).get("maker")) == maker]
        out: dict[str, Any] = {"maker": maker, "removed": removed, "parts": users}
        if removed and users:
            out.update(self.regen(users))
        return out

    def maker_page(self, url: str) -> dict[str, Any]:
        """One public page of a manufacturer as text (its title, text and links), to research a maker before
        add_maker. Never a vendor's site; robots.txt is honoured."""
        from . import added

        try:
            return added.read_page(url)
        except MakerError as exc:
            raise self._error(str(exc)) from exc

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

    # ------------------------------------------------------------- stock
    def maker_stock(self, action: str = "status", maker: str | None = None,
                    user_asked: bool = False) -> dict[str, Any]:
        """Each maker's stock (state, source, last updated, age) and, with ``action="refresh"``, a download.
        The agent refreshes only when the user asked (``user_asked``) or when stock is not downloaded."""
        from . import stock

        if action == "status":
            return {"makers": stock.statuses(), "settings": stock.settings()}
        if action != "refresh":
            raise self._error("action must be status or refresh")
        if maker is not None and registry.get(maker) is None:
            raise self._error(f"unknown maker {maker!r}")
        sts = {s["maker"]: s for s in stock.statuses()}
        if maker is not None and not (sts.get(maker) or {}).get("downloadable"):
            raise self._error(f"{maker!r} has no stock to download"
                              + ("; its data is curated by Gusset" if maker in stock.CURATED else ""))
        targets = [maker] if maker else [m for m, s in sts.items() if s.get("downloadable")]
        if not user_asked:
            present = [m for m in targets if sts[m]["state"] != "not downloaded"]
            if maker is None:
                targets = [m for m in targets if m not in present]
            if (maker is not None and present) or not targets:
                raise self._error("refresh maker stock only when the user asks (user_asked=true) or when it is "
                                  "not downloaded; " + ", ".join(f"{m}: {sts[m]['state']}" for m in present or sts))
        return self.refresh_stock(targets)

    def stock_gauges(self) -> dict[str, dict[str, Any] | None]:
        """The stock row each built sheet or tube part uses at its maker now (part -> row facts or None)."""
        from ..processes import data

        out: dict[str, dict[str, Any] | None] = {}
        for name, item in list(getattr(self, "results", {}).items()):
            prov = item.get("provenance") or {}
            if prov.get("kind") != "made" or not prov.get("maker"):
                continue
            try:
                if prov.get("process") == "sheet_metal":
                    row = data.sheet_limits(prov["material"], prov["thickness"], prov["maker"])["gauge"]
                    key = "t"
                elif prov.get("process") == "tube" and prov.get("profile") != "custom" and prov.get("wall"):
                    row = data.tube_stock(prov["material"], prov["profile"], prov["size"], prov["wall"],
                                          prov["maker"])["row"]
                    key = "wall"
                else:
                    continue
            except (KeyError, TypeError, ValueError, data.MaterialError):
                continue
            out[name] = None if row is None else {"maker": prov["maker"], "process": prov["process"],
                                                  "material": prov["material"], "value": float(row[key]),
                                                  "size": row.get("size"), "label": row.get("label"),
                                                  "stock": row.get("stock")}
        return out

    def refresh_stock(self, makers: list[str] | None = None) -> dict[str, Any]:
        """Refresh makers' stock (all when None), one attempt each, then rebuild the project when a maker its
        parts use has new stock, and say which parts' gauges changed."""
        from . import stock

        before = self.stock_gauges()
        results = stock.refresh_many(makers)
        return {"stock": results, **self.after_stock_refresh(results, before)}

    def after_stock_refresh(self, results: dict[str, dict[str, Any]],
                            before: dict[str, dict[str, Any] | None]) -> dict[str, Any]:
        """Rebuild when a maker the project's parts use got new stock (its first download fixes a part
        built with generic limits, e.g. a bend radius that moved a joint), and note changed gauges."""
        from ..processes import data

        data.clear_caches()
        changed = {m for m, r in results.items() if r.get("changed")}
        used = {(i.get("provenance") or {}).get("maker") for i in getattr(self, "results", {}).values()}
        out: dict[str, Any] = {"changed_makers": sorted(changed), "regenerated": False, "gauge_changes": []}
        if not changed & used:
            return out
        after = self.stock_gauges()
        notes: dict[str, str] = {}
        for part, old in before.items():
            new = after.get(part)
            if old is None or old["maker"] not in changed:
                continue
            what = "gauge" if old["process"] == "sheet_metal" else "tube wall"
            name = registry.get(old["maker"]).name if registry.get(old["maker"]) else old["maker"]
            label = f" ({old['label']})" if old.get("label") else ""
            if new is None:
                notes[part] = (f"{name} no longer stocks the {old['material']} {what}{label} this part uses "
                               f"({old['value']:g} mm); see its DFM")
            elif abs(new["value"] - old["value"]) > 1e-6:
                notes[part] = (f"{name}'s {old['material']} {what}{label} is now {new['value']:g} mm "
                               f"(was {old['value']:g} mm): the part rebuilt with the new {what}")
        kept = {p: m for p, m in getattr(self, "stock_notes", {}).items()
                if not (before.get(p) and before[p]["maker"] in changed)}
        self.stock_notes = {**kept, **notes}
        out["gauge_changes"] = [{"part": p, "message": m} for p, m in notes.items()]
        out.update(regenerated=True, **self.regen())
        return out

    # ------------------------------------------------------------------ live
    # OSH Cut, RMFG and Arthan check and price a part themselves. By REST (mcp.connection) Gusset calls their APIs
    # once the user allows it for the project (live.py, maker_quote); only the user prepares a cart (prepare_cart is
    # not an agent tool). By MCP the task agent calls the maker's MCP server as the user set it up in their agent CLI:
    # Gusset exports the STEP (maker_step), uploads it to the maker's upload link (maker_upload) and keeps the result
    # the agent reports (record_quote). Nothing checks out or pays.

    def _built_prov(self, part: str) -> dict[str, Any]:
        item = self.results.get(part)
        if item is None:
            self.regen([part])
            item = self.results.get(part)
        prov = (item or {}).get("provenance") or {}
        if not prov or not (item or {}).get("ok", True):
            raise self._error(f"part {part!r} does not build: {(item or {}).get('error', 'not built')}")
        self._refuse_mock(part, prov, "check, quote or order it")
        return prov

    def _refuse_mock(self, part: str, prov: dict[str, Any], what: str) -> None:
        """A mock part has no maker, DFM or quote until it is locked down."""
        if prov.get("kind") == "mock":
            raise self._error(
                f"{part} is a mock part (its source is not decided), so Gusset cannot {what}. Lock it down first: "
                "lock_mock(part, component=...) for a bought component, or rewrite it as "
                "made(by=..., process=...) with its process's builder (compare_makers(process=..., material=...) "
                "helps choose the maker before geometry)")

    def _stock_row(self, prov: dict[str, Any], maker: str) -> dict[str, Any] | None:
        from ..processes import data

        try:
            if prov.get("process") == "sheet_metal":
                return data.sheet_limits(prov["material"], prov["thickness"], maker).get("gauge")
            if prov.get("process") == "tube":
                return data.tube_stock(prov["material"], prov.get("profile"), prov.get("size"), prov.get("wall"),
                                       maker).get("row")
        except Exception:  # noqa: BLE001 - an unknown material is the DFM's to report
            return None
        return None

    def _live_maker(self, part: str, maker: str | None, prov: dict[str, Any]):
        m = registry.get(maker or prov.get("maker"))
        if m is None:
            raise self._error(f"no maker {maker!r}; makers: {', '.join(registry.ids())}")
        if m.quote != "live" or live.client(m) is None:
            how = f"it quotes on its site: {m.upload_url}" if m.quote == "upload" and m.upload_url else "it has no quote"
            raise self._error(f"{m.name} has no live check or quote ({how}). Live makers: "
                              + ", ".join(x.name for x in registry.makers().values() if x.quote == "live"))
        if not m.offers(prov.get("process", "")):
            raise self._error(f"{m.name} does not make {str(prov.get('process')).replace('_', ' ')} parts")
        return m

    def _live_spec(self, part: str, m, prov: dict[str, Any], qty: int) -> dict[str, Any]:
        src = self._part_path(part, must_exist=True).read_text(encoding="utf-8")
        row = self._stock_row(prov, m.id)
        return {"part": part, "qty": int(qty), "provenance": prov, "stock": row,
                "hash": live.part_hash(src, prov, (row or {}).get("id"))}

    def _with_file(self, spec: dict[str, Any], m) -> dict[str, Any]:
        out_dir = live.maker_dir(self.root, m.id) / "upload" / spec["part"]
        if out_dir.exists():
            shutil.rmtree(out_dir)
        try:
            out = self.kernel.export(self.root, spec["part"], "step", out=out_dir)
        except Exception as exc:  # noqa: BLE001 - the kernel's text goes to the user
            raise self._error(f"could not export {spec['part']} as STEP: {exc}") from exc
        step = next((f["path"] for f in out["files"] if f["path"].endswith(".step")), None)
        if step is None:
            raise self._error(f"{spec['part']} exported no STEP file")
        return {**spec, "file": step}

    def _check_consent(self, m, part: str | None) -> None:
        state = live.consent(self.root, m.id)
        if state is None:
            raise live.ConsentNeeded(m.id, m.name, part)
        if state is False:
            raise self._error(f"the user turned off live checks at {m.name} for this project; they can turn them on "
                              "in the maker dialog (Check live). Use the built-in DFM meanwhile.")

    def live_consent(self) -> dict[str, Any]:
        """Which live makers this project may send geometry to (None: never asked)."""
        return {m.id: live.consent(self.root, m.id) for m in registry.makers().values() if m.quote == "live"}

    def set_live_consent(self, maker: str, allowed: bool | None) -> dict[str, Any]:
        """The user's answer (the app's question, never the agent's): send this project's parts to the maker's
        API or not. Kept in .gusset/makers/consent.json (git-ignored: consent is the user's)."""
        m = registry.get(maker)
        if m is None or m.quote != "live":
            raise self._error(f"{maker!r} has no live check")
        live.set_consent(self.root, m.id, allowed)
        return self.live_consent()

    def _cached(self, part: str, m, spec: dict[str, Any]) -> dict[str, Any] | None:
        got = live.read_cached(self.root, m.id, part)
        if not got:
            return None
        return {**got, "stale": got.get("hash") != spec["hash"]}

    def maker_quote(self, part: str, maker: str | None = None, quantity: int = 1,
                    refresh: bool = False) -> dict[str, Any]:
        """A live manufacturability check and price for a part at OSH Cut, RMFG or Arthan (default: the part's maker),
        through Gusset's REST client (the user's choice of connection; by MCP the agent uses maker_step).
        Sends the part's STEP to the maker's API, only after the user allowed it for this project; the
        result is cached until the part changes. Never orders: carts are the user's to prepare."""
        from . import mcp

        quantity = max(1, int(quantity or 1))
        prov = self._built_prov(part)
        m = self._live_maker(part, maker, prov)
        spec = self._live_spec(part, m, prov, quantity)
        cached = self._cached(part, m, spec)
        if cached and not refresh and not cached["stale"] and cached.get("qty") == quantity:
            return {**cached, "cached": True}
        if mcp.connection(m) == "mcp":
            raise self._error(f"the user reaches {m.name} through its MCP server (the Manufacturers tab's choice): "
                              f"call maker_step(part={part!r}, maker={m.id!r}) and go on with {m.name}'s own tools")
        self._check_consent(m, part)
        item = self._with_file(spec, m)
        try:
            got = live.client(m).quote(self.root, item)
        except MakerError as exc:
            raise self._error(f"{m.name}: {exc}") from exc
        findings = got.get("findings", [])
        result = {"maker": m.id, "maker_name": m.name, "part": part, "qty": quantity, "hash": spec["hash"],
                  "at": live.now(), "stock": (spec["stock"] or {}).get("label"), **got,
                  "dfm": live.summarize(findings), "stale": False, "cached": False}
        if prov.get("maker") != m.id:
            result["built_at"] = prov.get("maker")
            result.setdefault("note", f"geometry as built for {prov.get('maker_name', prov.get('maker'))}; "
                                      f"{m.name} checks it with its own tooling")
        live.write_cached(self.root, m.id, part, result)
        return result

    def _mcp_maker(self, part: str, maker: str | None, prov: dict[str, Any]):
        """The maker the user reaches through its MCP server, set up in this agent's CLI (else its setup page)."""
        from . import mcp

        m = self._live_maker(part, maker, prov)
        if mcp.connection(m) != "mcp":
            raise self._error(f"the user reaches {m.name} through Gusset's REST client (the Manufacturers tab's "
                              f"choice): call maker_quote(part={part!r}, maker={m.id!r})")
        st = mcp.status(m)
        if st is None or not st["configured"]:
            raise self._error(mcp.not_set_up(m))
        return m, st

    def maker_step(self, part: str, maker: str | None = None) -> dict[str, Any]:
        """For a maker the user reaches through its MCP server: export the part's STEP for it and say its file name,
        size and SHA-256 (what the maker's upload tool asks for), the maker's server in the agent's tools and what to
        call next. Refused, with the maker's setup page, when the agent's CLI does not have the server."""
        from ..processes import data

        prov = self._built_prov(part)
        m, st = self._mcp_maker(part, maker, prov)
        spec = self._live_spec(part, m, prov, 1)
        path = Path(self._with_file(spec, m)["file"])
        raw = path.read_bytes()
        state = live.read_state(self.root, m.id)
        state.setdefault("step", {})[part] = {"hash": spec["hash"], "file": str(path)}
        live.write_state(self.root, m.id, state)
        table = data.maker_table(m.id)
        canonical = data.material(prov.get("material") or "")[0] or prov.get("material")
        out = {"part": part, "maker": m.id, "maker_name": m.name, "filename": f"{part}.step", "size_bytes": len(raw),
               "sha256": hashlib.sha256(raw).hexdigest(), "server": st["name"], "material": canonical,
               "process": prov.get("process"),
               "next": (f"Use {m.name}'s tools (mcp__{st['name']}__*) to reserve an upload for this file, then "
                        f"maker_upload(part={part!r}, maker={m.id!r}, url=..., headers=...) with the link and headers "
                        f"it returns, then its check and quote. Report every finding in {m.name}'s words, then "
                        "record_quote with the result. Never order or pay; a checkout link is for the user."),
               "how": table.get("mcp_notes") or ""}
        codes = table.get("material_codes") or {}
        if codes.get(canonical):
            out["material_code"] = codes[canonical]
        elif codes:
            out["material_note"] = f"{m.name} machines only {', '.join(codes)}, not {canonical}"
        return out

    def maker_upload(self, part: str, maker: str, url: str, headers: dict[str, str] | None = None,
                     method: str = "PUT") -> dict[str, Any]:
        """Upload the STEP that maker_step exported to the upload link the maker's MCP server returned (the agent
        cannot send a file itself): an https link only (the tests' loopback stand-in aside), the bytes maker_step
        measured, never an Authorization header."""
        import urllib.parse

        prov = self._built_prov(part)
        m, _st = self._mcp_maker(part, maker, prov)
        got = (live.read_state(self.root, m.id).get("step") or {}).get(part)
        spec = self._live_spec(part, m, prov, 1)
        if not got or got.get("hash") != spec["hash"] or not Path(got["file"]).is_file():
            raise self._error(f"call maker_step(part={part!r}, maker={m.id!r}) first: the part changed since, or its "
                              "STEP was not exported for this maker")
        u = urllib.parse.urlsplit(url)
        if u.scheme != "https" and not (u.scheme == "http" and live._loopback(u.hostname or "")):
            raise self._error("the upload link must be https")
        if method.upper() not in ("PUT", "POST"):
            raise self._error("the upload method is PUT or POST")
        hdrs = {str(k): str(v) for k, v in (headers or {}).items() if str(k).lower() != "authorization"}
        try:
            status, _h, _body = live.request(url, method=method.upper(), headers=hdrs,
                                             data=Path(got["file"]).read_bytes(), timeout=600.0)
        except live.HttpError as exc:
            if exc.status != 412:  # 412: the file is already stored
                raise self._error(f"{m.name}'s upload link refused the file: {exc}") from exc
            status = 412
        except MakerError as exc:
            raise self._error(f"{m.name}: {exc}") from exc
        return {"part": part, "maker": m.id, "status": status, "uploaded": True,
                "next": f"finish the upload with {m.name}'s tools, then check and quote it"}

    def record_quote(self, part: str, maker: str, quantity: int = 1, status: str = "", verdict: str | None = None,
                     total: float | None = None, unit: float | None = None, currency: str = "usd",
                     lead_time: str | None = None, ship_date: str | None = None,
                     findings: list[dict[str, Any]] | None = None, review_url: str | None = None,
                     quote_id: str | None = None, note: str | None = None) -> dict[str, Any]:
        """Keep a maker's check and price that the agent got through the maker's MCP server, as Gusset keeps a REST
        check: the Manufacturers tab, the BOM and compare_makers show it until the part changes (stale)."""
        quantity = max(1, int(quantity or 1))
        prov = self._built_prov(part)
        m, _st = self._mcp_maker(part, maker, prov)
        spec = self._live_spec(part, m, prov, quantity)
        clean = []
        for f in findings or []:
            sev = str(f.get("severity") or "warning").lower()
            clean.append(live.finding(sev if sev in live.SEVERITIES else "warning", str(f.get("code") or m.id),
                                      str(f.get("message") or f.get("detail") or "")))
        price = None
        if total is not None:
            price = {"currency": str(currency or "usd").lower(), "quantity": quantity,
                     "options": [{"name": "Standard", "total": round(float(total), 2), "lead_time": lead_time,
                                  "ship_date": ship_date}],
                     "unit": round(float(unit), 2) if unit is not None else None,
                     "note": f"{m.name}'s price before shipping and tax" + (f"; lead time {lead_time}" if lead_time
                                                                           else "")}
        result = {"maker": m.id, "maker_name": m.name, "part": part, "qty": quantity, "hash": spec["hash"],
                  "at": live.now(), "stock": (spec["stock"] or {}).get("label"), "findings": clean,
                  "status": str(status or "").lower(), "verdict": verdict, "price": price, "quote": quote_id,
                  "via": "mcp", "review_url": review_url, "note": note, "dfm": live.summarize(clean),
                  "stale": False, "cached": False}
        result = {k: v for k, v in result.items() if v is not None}
        live.write_cached(self.root, m.id, part, result)
        return result

    def live_results(self, part: str) -> dict[str, Any]:
        """The cached live checks of a part at each live maker, each marked stale when the part has changed
        since (no network)."""
        prov = self._built_prov(part)
        out = []
        for m in registry.makers().values():
            if m.quote != "live" or not m.offers(prov.get("process", "")):
                continue
            spec = self._live_spec(part, m, prov, 1)
            got = self._cached(part, m, spec)
            if got:
                out.append(got)
        return {"part": part, "results": out, "consent": self.live_consent(), "connection": self.live_connections()}

    def live_connections(self) -> dict[str, Any]:
        """How Gusset reaches each live maker (the user's pick: rest or mcp) and its MCP server's state."""
        from . import mcp

        return {m.id: {"connection": mcp.connection(m), "connections": mcp.connections(m), "mcp": mcp.status(m)}
                for m in registry.makers().values() if m.quote == "live"}

    def _quantities(self) -> dict[str, int]:
        try:
            from ..assembly import bom

            return {r["name"]: int(r["qty"]) for r in bom.rows(self._solved(), self._hardware())
                    if r.get("kind") == "part"}
        except Exception:  # noqa: BLE001 - no assembly: one of each
            return {}

    def cart_parts(self, maker: str) -> dict[str, Any]:
        """The parts the maker makes in this project with their quantity in the assembly (for "Prepare cart")."""
        m = registry.get(maker)
        if m is None:
            raise self._error(f"no maker {maker!r}")
        qty = self._quantities()
        parts = [{"part": n, "qty": qty.get(n, 1)} for n, it in sorted(self.results.items())
                 if (it.get("provenance") or {}).get("maker") == m.id and it.get("kind", "part") == "part"
                 and it.get("ok")]
        return {"maker": m.id, "maker_name": m.name, "parts": parts}

    def prepare_cart(self, maker: str, parts: dict[str, int] | list[str] | None = None) -> dict[str, Any]:
        """Put parts in a cart at OSH Cut or RMFG (Arthan: a checkout link per part) and return its link, for the user to review and check out on
        the maker's site. Only the user's click calls this (it is not an agent tool); Gusset never checks
        out or pays."""
        m = registry.get(maker)
        if m is None or m.quote != "live" or live.client(m) is None:
            raise self._error(f"{maker!r} has no cart Gusset can prepare; its quote is on its site")
        if parts is None:
            wanted = {p["part"]: p["qty"] for p in self.cart_parts(m.id)["parts"]}
        elif isinstance(parts, dict):
            wanted = {k: int(v) for k, v in parts.items() if int(v) > 0}
        else:
            wanted = dict.fromkeys(parts, 1)
        if not wanted:
            raise self._error(f"no parts to put in a {m.name} cart")
        from . import mcp

        if mcp.connection(m) == "mcp":
            raise self._error(f"{m.name} is reached through its MCP server (the Manufacturers tab's choice): ask the "
                              "agent for its checkout")
        self._check_consent(m, None)
        items = []
        for part, qty in wanted.items():
            prov = self._built_prov(part)
            if not m.offers(prov.get("process", "")):
                raise self._error(f"{m.name} does not make {part} ({str(prov.get('process')).replace('_', ' ')})")
            items.append(self._with_file(self._live_spec(part, m, prov, qty), m))
        try:
            out = live.client(m).cart(self.root, items)
        except MakerError as exc:
            raise self._error(f"{m.name}: {exc}") from exc
        result = {"maker": m.id, "maker_name": m.name, "at": live.now(), **out}
        d = live.maker_dir(self.root, m.id)
        d.mkdir(parents=True, exist_ok=True)
        (d / "cart.json").write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
        return result

    def quote_files(self, part: str, maker: str | None = None) -> dict[str, Any]:
        """For a maker that quotes on its own site (SendCutSend, JLCCNC, JLC3DP): export the files it takes into
        exports/<maker>/ and return them with its upload page, which the app opens for the user."""
        prov = self._built_prov(part)
        m = registry.get(maker or prov.get("maker"))
        if m is None:
            raise self._error(f"no maker {maker!r}")
        if m.quote != "upload" or not m.upload_url:
            raise self._error(f"{m.name} has no upload page" + (" (it quotes live: use maker_quote)"
                                                                 if m.quote == "live" else ""))
        process = prov.get("process", "")
        if not m.offers(process):
            raise self._error(f"{m.name} does not make {process.replace('_', ' ')} parts")
        kinds = list((m.table.get("upload_files") or {}).get(process) or ["step"])
        out_dir = self.root / "exports" / m.id
        files: list[dict[str, Any]] = []
        for kind in kinds:
            try:
                got = self.kernel.export(self.root, part, kind, out=out_dir)
            except Exception as exc:  # noqa: BLE001 - the kernel's text goes to the user
                raise self._error(f"could not export {part} as {kind}: {exc}") from exc
            for f in got["files"]:
                p = Path(f["path"]).resolve()
                files.append({"name": p.name, "path": p.relative_to(self.root).as_posix()
                              if p.is_relative_to(self.root) else str(p), "bytes": f.get("bytes")})
        return {"part": part, "maker": m.id, "maker_name": m.name, "url": m.upload_url, "folder": str(out_dir),
                "files": files, "account": m.account or None,
                "note": f"Upload these on {m.name}'s site for a price. Gusset sends nothing to {m.name}."}
