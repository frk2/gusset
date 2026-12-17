"""Catalog operations of the project service: ``catalog_search``, ``place`` (drop in),
``import_step``, ``component_frames`` and ``my_library``. Mixed into
``gusset.service.ProjectService``.

Drop in writes ``components/<name>/component.toml`` (a catalog entry, a copy of a My library
entry, or nothing for a component the project has), adds an instance to ``assembly.py`` and,
when a face or frame of another component is the target, the joint its mounting rule suggests
(``data/catalog.toml`` ``mount``): a bearing into a bore is rigid on the bore's axis, a screw into
a hole is fastened, a stepper onto a face sits on it with its pilot on the pilot hole, a coupling
slides onto a shaft. All of it is one history step, rolled back if the assembly fails to run.

Nothing here touches the network itself. A vendor's part enters a project as a STEP file
(``import_step``): one the user downloaded and dropped, or one the vendor returned (``gusset.vendors``,
``vendor_fetch_cad``; McMaster-Carr through mcmaster-cli). Its vendor's
policy decides the rest: McMaster's CAD stays in its project, git-ignored, never in My library.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

from .. import vendors
from ..assembly import source as src
from ..assembly.holds import holds_of
from ..assembly.tools import _moved, position_refused
from ..vendors.base import ORIGIN_DROPPED, Vendor
from . import component_file, library, sources
from .index import CatalogError, Entry, entry, entry_for_library
from .search import describe_query, search

SHORT = {"bearing": "bearing", "screw": "screw", "set_screw": "set_screw", "nut": "nut", "washer": "washer",
         "insert": "insert", "motor": "stepper", "extrusion": "rail", "shaft": "shaft", "coupler": "coupler",
         "collar": "collar", "gear": "gear", "sprocket": "sprocket", "o_ring": "o_ring", "retaining_ring": "ring",
         "shaft_key": "key", "pipe": "pipe", "flange": "flange", "thread": "thread", "bushing": "bushing",
         "pem": "pem"}
STEP_SUFFIXES = (".step", ".stp")
NOT_FOUND_NOTE = (
    "The built-in catalog has no exact match ({missing}). catalog_search(query={term!r}, catalog=\"mcmaster\") "
    "searches McMaster-Carr's own catalog: parts with their part number, McMaster's price basis and specs (a broad "
    "search lists product families: search again with family=<one of them>). vendor_lookup(vendor=\"mcmaster\", "
    "part_number=...) gives one part's full specs and price breaks, and vendor_fetch_cad(vendor=\"mcmaster\", "
    "part_number=...) imports its STEP into this project. Never browse or fetch a vendor's website yourself; a vendor with "
    "\"results\" below found it by its own search.")
GITIGNORE_HEADER = ("# Vendor CAD that may not be redistributed (added by Gusset; component.toml stays committed and "
                    "Gusset re-fetches the model by part number)")


def _slug(text: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    s = re.sub(r"_+", "_", s)[:limit].strip("_")
    if not s or not s[0].isalpha():
        s = "c_" + s
    return s


class CatalogToolsMixin:
    """Needs the ``ProjectService`` state (root, kernel, results, assembly, history, lock) and the
    assembly tools (``_ref``, ``_write``, ``_source_text``, ``_unique``, ``_names``)."""

    # ------------------------------------------------------------------ search
    def catalog_search(self, query: str, category: str | None = None, limit: int | None = None,
                       catalog: str | None = None, family: str | None = None,
                       filters: dict[str, str] | None = None) -> dict[str, Any]:
        """Search the built-in catalog (and My library) offline: ranked entries with size, specs,
        choices and the McMaster order term; the user's local catalogs too, and how to run each catalog searched
        on Enter. ``catalog``: search that one catalog only (an agentic catalog runs its agent, a vendor catalog the
        vendor's search; ``family`` picks one of the product families a vendor's broad search lists, ``filters`` narrows
        by its spec columns)."""
        if catalog:
            return self._search_one_catalog(catalog, query, limit, family, filters)
        results = search(query, category, limit)
        out: dict[str, Any] = {"query": query, "parsed": describe_query(query), "results": results}
        mine = library.search(query)
        if mine:
            out["my_library"] = [{k: e.get(k) for k in ("id", "name", "description", "vendor", "part_number", "spec")
                                  if e.get(k)} for e in mine[:5]]
        best = results[0] if results else None
        exact = bool(best and not best.get("unmatched"))
        term = (best or {}).get("order_as", {}).get("search") if exact else query
        out["vendors"] = self._vendor_options(query, term, exact)
        if not exact:
            missing = ", ".join(best["unmatched"]) if best else "nothing matched"
            out["note"] = NOT_FOUND_NOTE.format(missing=missing, term=query)
            out["exact"] = False
            if best and best.get("far"):
                out["not_in_catalog"] = f"Not in the built-in catalog: nothing near {best['far']}."
                out["note"] = out["not_in_catalog"] + " " + out["note"]
        else:
            out["exact"] = True
            out["next"] = ("place(component=<id>, choices={...}, target=<a face of another component>) drops it in "
                           "with the suggested joint")
        out["catalogs"] = self._other_catalogs(query, int(limit or 5))
        return out

    def _other_catalogs(self, query: str, limit: int) -> list[dict[str, Any]]:
        """The user's local catalogs' hits, and how to run each agentic catalog (it costs a search agent's turn)."""
        rows = []
        for cat in sources.catalogs(include_disabled=False):
            if cat.kind in sources.SPECIAL:
                continue
            row: dict[str, Any] = {"catalog": cat.id, "name": cat.name, "kind": cat.kind}
            if cat.agentic:
                row["run"] = (f"catalog_search(query=..., catalog={cat.id!r}) searches {cat.name} with a background "
                              "browser agent (slower; it returns parts with their exact product page)")
            elif cat.kind == "vendor":
                row["run"] = (f"catalog_search(query=..., catalog={cat.id!r}) searches {cat.name}'s own catalog (part "
                              "numbers, prices, specs; a few seconds)")
            else:
                row["results"] = sources.search_local(cat, query, limit)
            rows.append(row)
        return rows

    def _search_one_catalog(self, catalog: str, query: str, limit: int | None,
                            family: str | None = None, filters: dict[str, str] | None = None) -> dict[str, Any]:
        try:
            cat = sources.get(catalog)
        except sources.CatalogSourceError as exc:
            raise self._error(str(exc)) from exc
        if not cat.enabled:
            raise self._error(f"{cat.name} is turned off (catalog_save({cat.id!r}, {{\"enabled\": true}}) turns it on)")
        if cat.agentic:
            from .agentic import AgenticError, AgenticSearch

            try:
                out = AgenticSearch(cat, query).run()
            except AgenticError as exc:
                raise self._error(str(exc)) from exc
        elif cat.kind == "vendor":
            from .vendor_search import VendorSearch, VendorSearchError

            try:
                out = VendorSearch(cat, query, family=family, filters=filters, by_agent=True).run()
            except VendorSearchError as exc:
                raise self._error(str(exc)) from exc
            if limit and limit > 0:
                out["results"] = out["results"][:limit]
            if not out["results"] and filters and family:
                out.setdefault("note", "No parts matched. Check the family and filter spelling. When the column "
                               "heading includes the unit, use just the number as its value.")
            elif not out["results"] and out.get("families"):
                out["note"] = ("a broad search: it lists product families, not parts. Search again with family=<a "
                               "title from families>, or with more specific words (size, material)")
            elif out["results"] and (not filters or len(out["results"]) < out["total"]):
                out.setdefault("note", f"Showing {len(out['results'])} of {out['total']} in vendor order. "
                               "Narrow with filters={column: value}. Copy units as shown, e.g. "
                               "{\"Lg., mm\": \"10\"}. filter_examples are samples only. Verify exact sizes with "
                               "vendor_lookup.")
        else:
            out = {"catalog": cat.id, "query": query, "results": sources.search_offline(cat, query, int(limit or 8))}
        out["name"] = cat.name
        out["next"] = ("a hit with \"drop\" goes in with place(component=drop.entry), import_step(drop.step, url=...) or "
                       "vendor_fetch_cad(vendor, part_number); for a hit without it, give the user its product page "
                       "(url) to download the STEP, which they drop into Gusset")
        return out

    # ------------------------------------------------------------------ catalogs (the user's, not the project's)
    def catalogs(self, catalog: str | None = None) -> dict[str, Any]:
        """Every catalog the Components panel searches, or one catalog's whole definition."""
        if catalog:
            try:
                cat = sources.get(catalog)
            except sources.CatalogSourceError as exc:
                raise self._error(str(exc)) from exc
            builtin = sources.builtin_definitions().get(cat.id)
            return {**cat.summary(), "definition": {k: v for k, v in cat.definition.items() if not k.startswith("_")},
                    "builtin_definition": builtin, "user_error": cat.definition.get("_user_error"),
                    "user_dir": str(sources.user_dir()), "schema": sources.SCHEMA}
        return {"catalogs": [c.summary() for c in sources.catalogs()], "user_dir": str(sources.user_dir()),
                "schema": sources.SCHEMA}

    def catalog_save(self, catalog: str, definition: dict[str, Any], replace: bool = False) -> dict[str, Any]:
        """Add a catalog or customize one, in the user's catalogs folder (never Gusset's own files)."""
        if not isinstance(definition, dict):
            raise self._error("definition is a table of the catalog's fields")
        try:
            cat = sources.save(catalog, definition, replace=replace)
        except sources.CatalogSourceError as exc:
            raise self._error(str(exc)) from exc
        return {**cat.summary(), "saved": str(cat.path),
                "note": "The Components panel shows it now; the user's search runs it with the others."}

    def catalog_remove(self, catalog: str) -> dict[str, Any]:
        """Remove the user's catalog, or the user's changes to a built-in one."""
        try:
            return sources.remove(catalog)
        except sources.CatalogSourceError as exc:
            raise self._error(str(exc)) from exc

    def _vendor_options(self, query: str, term: str, exact: bool) -> list[dict[str, Any]]:
        """Each registered vendor's way to the part: the search term, its search (a vendor catalog, run with
        catalog_search), lookup and CAD (and, for a vendor with a search but no catalog of its own, its results when
        the catalog lacks the part)."""
        out = []
        searched_by_catalog = {c.vendor for c in sources.catalogs(include_disabled=False) if c.kind == "vendor"}
        for v in vendors.vendors().values():
            avail = v.available()
            row: dict[str, Any] = {"vendor": v.id, "name": v.name, "search_term": term, "available": sorted(avail)}
            if v.id in searched_by_catalog and "search" in avail:
                cid = next(c.id for c in sources.catalogs(include_disabled=False) if c.kind == "vendor"
                           and c.vendor == v.id)
                row["search"] = f"catalog_search(query=..., catalog={cid!r}) searches {v.name}'s own catalog"
            if "lookup" in avail:
                row["lookup"] = f"vendor_lookup(vendor={v.id!r}, part_number=...) with a part number the user gives"
            elif "lookup" in v.capabilities:
                row["api"] = v.status().get("text")
            if not exact and "search" in avail and v.policy.agent_may_fetch and v.id not in searched_by_catalog:
                try:
                    row["results"] = [r.to_dict() for r in v.search(query, 5)]
                except vendors.VendorError as exc:
                    row["error"] = str(exc)
            out.append(row)
        return out

    # ------------------------------------------------------------------ place
    def place(self, component: str, size: str | None = None, name: str | None = None,
              choices: dict[str, Any] | None = None, target: Any = None, joint: str | None = None,
              frame: str | None = None, offset: Any = None, flip: bool | None = None,
              at: list[float] | None = None, rotate: list[float] | None = None,
              ground: bool = False, _tx=None) -> dict[str, Any]:
        """Drop a component in: a catalog entry (``"bearing_deep_groove/M10-26-8"``, or a family
        with ``size``), a My library entry (``"lib:<name>"``) or a component the project has.
        Adds the component and an instance as one history step; with ``target`` (a face, edge or
        frame of another component) also the suggested joint (or ``joint``: a joint type).
        ``_tx``: a transaction that already wrote the component (an import), finished by this step."""
        with self._lock:
            files, comp, ent, label = self._place_source(component, size, choices)
            known_frames = None
            tx = _tx or self.history.transaction(f"place {label}", kind="catalog",
                                                 info={"component": comp, "entry": ent.id if ent else component})
            try:
                for rel, data in files.items():
                    tx.write(rel, data)
                if files or comp not in self.results:
                    built = self.regen([], components=[comp], motion=False)
                    item = next((b for b in built["built"] if b["name"] == comp), None)
                    if item is None or not item.get("ok"):
                        raise self._error(f"{comp} did not build: {(item or {}).get('error', 'not built')}")
                item = self.results.get(comp) or {}
                known_frames = item.get("frames") or {}
                category = ent.category if ent else self._category_of(comp)
                base = SHORT.get(category, comp)
                inst = name or self._unique(base)
                if name and name in self._names():
                    raise self._error(f"the name {name!r} is already used in assembly.py")
                if name and not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name):
                    raise self._error(f"invalid instance name {name!r}")
                text = self._source_text()
                has_instances = self.has_assembly() and any(s.kind == "add" for s in src.statements(text))
                joint_info = None
                lines = []
                if target is not None and has_instances:
                    jline, joint_info = self._drop_joint(ent, comp, inst, known_frames, target, joint, frame, offset, flip)
                    add_line = src.add_code(inst, comp)
                    lines = [add_line, jline]
                    text = src.insert(text, add_line, "add")
                    text = src.insert(text, jline, "joint")
                    if joint_info["type"] == "fasten":  # the screw joins the fastened joint it holds
                        text, held, tx = self._hold(text, inst, joint_info["target"], None, f"place {label}", tx)
                        if held:
                            joint_info["holds"] = held
                else:
                    if _moved(at, rotate) and has_instances and not ground:
                        raise self._error(position_refused(inst, at, rotate))
                    where = at if at is not None else (None if not has_instances else self._beside_assembly())
                    add_line = src.add_code(inst, comp, ground=ground or not has_instances, at=where, rotate=rotate)
                    lines = [add_line]
                    text = src.insert(text, add_line, "add")
                tx.info["instance"] = inst
                self._write(text, f"place {label}", tx=tx)
            except Exception:
                if not tx.done:
                    tx.rollback()
                    self._rebuild_paths(list(files) or ["assembly.py"])
                raise
            step = tx.step
            out = {"placed": inst, "component": comp, "new_component": bool(files), "code": lines,
                   "history_step": step and {"id": step["id"], "title": step["title"]},
                   "frames": sorted(known_frames or {})}
            if ent is not None:
                out["entry"] = ent.summary(choices)
            if joint_info:
                out["joint"] = joint_info
            asm = self.assembly or {}
            if asm.get("ok"):
                out["assembly"] = {"dof": asm["dof"]["total"], "floating": asm["floating"],
                                   "holds": holds_of(asm), "summary": asm["summary"],
                                   "problems": [f["message"] for f in asm["findings"] if f["severity"] == "error"][:8]}
                if inst in asm["floating"]:
                    out["note"] = (f"{inst} is floating: give a target (a face of another component) or add a joint "
                                   "with add_joint/fasten")
            return out

    def _category_of(self, comp: str) -> str | None:
        prov = (self.results.get(comp) or {}).get("provenance") or {}
        lib = prov.get("library") or {}
        e = entry_for_library(lib) if lib else None
        return e.category if e else None

    def _place_source(self, component: str, size: str | None, choices: dict[str, Any] | None
                      ) -> tuple[dict[str, bytes | str], str, Entry | None, str]:
        """(files to write, component name, catalog entry or None, label)."""
        from ..project import load_project

        if not isinstance(component, str) or not component.strip():
            raise self._error("place needs a component: a catalog id from catalog_search, \"lib:<name>\" or a "
                              "project component")
        component = component.strip()
        project = load_project(self.root)
        comps = {c.name: c for c in project.components}
        if component.startswith("lib:"):
            lname = component[4:]
            try:
                files = library.files_for_project(lname)
            except library.LibraryError as exc:
                raise self._error(str(exc)) from exc
            name = lname
            if name in comps:
                same = (comps[name].path / "component.toml").read_bytes() == files["component.toml"]
                if same:
                    return {}, name, None, f"{name} (My library)"
                name = self._free_component_name(name, comps)
            return ({f"components/{name}/{k}": v for k, v in files.items()}, name, None, f"{name} (My library)")
        if component in {x.name for x in project.parts} and component not in comps:
            return {}, component, None, component  # a made part (an imported STEP part)
        if component in comps and "/" not in component:
            if comps[component].error:
                raise self._error(comps[component].error)
            return {}, component, None, component
        try:
            ent = entry(component, size)
            chosen = ent.choose(choices)
        except CatalogError as exc:
            raise self._error(str(exc)) from exc
        params = ent.generator_params(chosen)
        for c in comps.values():
            lib = c.source.library if c.source else None
            if lib and lib.generator == ent.generator and lib.size == ent.size and lib.params == params and \
                    lib.options == {k: v for k, v in chosen.items() if k != "length"}:
                return {}, c.name, ent, f"{ent.title(chosen)} ({c.name})"
        name = self._free_component_name(ent.component_name(chosen), comps)
        return ({f"components/{name}/component.toml": ent.component_toml(chosen)}, name, ent, ent.title(chosen))

    @staticmethod
    def _free_component_name(base: str, comps: dict[str, Any]) -> str:
        name, n = base, 1
        while name in comps:
            n += 1
            name = f"{base}_{n}"
        return name

    def _beside_assembly(self) -> list[float]:
        """A spot next to the assembly (+X side) for a component dropped in without a target."""
        from OCP.gp import gp_Pnt

        from ..assembly import pose

        xmax, y, z = 0.0, 0.0, 0.0
        for inst in (self.assembly or {}).get("instances", []):
            item = self.results.get(inst.get("source")) or {}
            box = (item.get("metrics") or {}).get("bbox")
            if not box or not inst.get("placement"):
                continue
            t = pose.from_list(inst["placement"])
            for cx in (box["min"][0], box["max"][0]):
                for cy in (box["min"][1], box["max"][1]):
                    for cz in (box["min"][2], box["max"][2]):
                        p = gp_Pnt(cx, cy, cz).Transformed(t)
                        xmax = max(xmax, p.X())
        return [round(xmax + 40.0, 3), y, z]

    # ------------------------------------------------------------- the joint
    def _target_kind(self, ref: dict[str, Any]) -> str:
        if ref["kind"] == "frame":
            inst = self._instance(ref["instance"])
            fr = (self.results.get(inst["source"]) or {}).get("frames", {}).get(ref["name"]) or {}
            return {"axis": "axis", "plane": "plane"}.get(fr.get("kind"), "point")
        if ref["kind"] in ("face", "edge"):
            t = (ref.get("signature") or {}).get("type")
            if t in ("cylinder", "cone", "torus", "circle"):
                return "axis"
            if t == "plane":
                return "plane"
            if t == "line":
                return "line"
        return "body"

    def _drop_joint(self, ent: Entry | None, comp: str, inst: str, frames: dict[str, Any], target: Any,
                    joint: str | None, frame: str | None, offset: Any, flip: bool | None) -> tuple[str, dict[str, Any]]:
        from ..assembly.suggest import suggest_drop

        ref = self._ref(target, what="target")
        if ref["instance"] == inst:
            raise self._error("the target must be on another component")
        tkind = self._target_kind(ref)
        mount = (ent.fam.get("mount") if ent else None) or self._guess_mount(frames)
        plan = suggest_drop(mount, tkind, frames)
        jtype = joint or plan["type"]
        fname = frame or plan["frame"]
        if jtype != "fasten" and fname not in frames:
            raise self._error(f"{comp} has no frame {fname!r}; its frames: {', '.join(sorted(frames)) or 'none'}")
        why = plan["why"]
        a = dict(ref)
        kw: dict[str, Any] = {}
        tinst = ref["instance"]
        tsource = self._instance(tinst)["source"]
        tframes = (self.results.get(tsource) or {}).get("frames") or {}
        if mount == "face_mount" and tkind == "plane" and ref["kind"] == "face" and jtype == "rigid":
            hole = self._pilot_hole(tsource, ref["index"], (ent.specs.get("pilot") if ent else None))
            if hole is not None:
                a["at"] = hole["center"]
                why += f"; the pilot is centred on the Ø{hole['diameter']:g} hole in the face"
            else:
                why += "; no pilot hole in the face, so the motor is centred on it (cut a pilot hole and mate again)"
        if mount == "on_shaft" and tkind == "axis":
            shaft_frame = self._shaft_tip(ref, tsource, tframes)
            if shaft_frame:
                a = {"instance": tinst, "kind": "frame", "name": shaft_frame}
                why += f"; it slides onto {tinst}'s shaft from the tip ({shaft_frame})"
            elif ref["kind"] in ("face", "edge"):
                a["at"] = "end"
                why += "; from the face's +z end (pass flip/offset if the shaft points the other way)"
            depth = self._insertion(ent, comp)
            if offset is None:
                kw["offset"] = -depth
            why += f", {depth:g} mm on"
        if offset is not None:
            kw["offset"] = offset
        if flip is not None:
            kw["flip"] = flip
        jname = self._unique(f"{inst}_{'in' if mount in ('bore_seat', 'fasten') else 'on'}_{tinst}")
        if jtype == "fasten":
            if "head" not in frames:
                raise self._error(f"{comp} has no head frame; fasten needs a screw")
            line = src.fasten_code(inst, a, None, jname, 0.0)
            info = {"name": jname, "type": "fasten", "a": src.ref_code(a), "b": f"{inst} head", "why": why,
                    "target": tinst}
            return line, info
        b = {"instance": inst, "kind": "frame", "name": fname}
        join = None
        if jtype == "rigid":
            # how it is held: pressed for a bearing, clamped by a coupler or collar, else fastened (its
            # screws join it as they are fastened)
            from ..assembly import joins as joins_data

            prov_t = self._instance(tinst).get("provenance") or {}
            prov_n = (self.results.get(comp) or {}).get("provenance") or {}
            if not joins_data.exempt(prov_t, prov_n):
                join = joins_data.suggest(prov_t, prov_n, (tinst, inst))
                why += f"; {join['kind']}: {join['why']}"
        line = src.joint_code(jtype, jname, a, b, join=join, **({"offset": kw["offset"]} if "offset" in kw else {}),
                              **({"flip": kw["flip"]} if "flip" in kw else {}))
        info = {"name": jname, "type": jtype, "a": src.ref_code(a), "b": src.ref_code(b), "why": why,
                "target": tinst}
        if join is not None:
            info["join"] = {k: v for k, v in join.items() if k != "why"}
        return line, info

    @staticmethod
    def _guess_mount(frames: dict[str, Any]) -> str:
        if "head" in frames:
            return "fasten"
        if "outer" in frames:
            return "bore_seat"
        if "bore_a" in frames:
            return "on_shaft"
        if "face" in frames and "pilot" in frames:
            return "face_mount"
        if "end_a" in frames:
            return "end_mount"
        return "axis"

    def _insertion(self, ent: Entry | None, comp: str) -> float:
        """How far a bored part slides onto a shaft: the family's bore depth, else half its length."""
        if ent is not None:
            for key in ("depth_a",):
                if ent.extra.get(key):
                    return float(ent.extra[key])
            if ent.category == "coupler" and ent.specs.get("length"):
                return float(ent.specs["length"]) / 2
        box = ((self.results.get(comp) or {}).get("metrics") or {}).get("bbox", {}).get("size") or [0, 0, 10]
        if ent is not None and ent.category in ("gear", "sprocket", "collar"):
            return round(float(box[2]) + 1.0, 3)  # all of it on the shaft, 1 mm in from the tip
        return round(float(box[2]) / 2, 3)

    def _shaft_tip(self, ref: dict[str, Any], tsource: str, tframes: dict[str, Any]) -> str | None:
        """The target component's shaft-tip frame when the target is that shaft (a stepper's shaft
        face, its ``shaft``/``shaft_tip`` frame, a shaft's ``tip``)."""
        if ref["kind"] == "frame":
            if ref["name"] in ("shaft_tip", "tip"):
                return ref["name"]
            if ref["name"] == "shaft" and "shaft_tip" in tframes:
                return "shaft_tip"
            return None
        sig = ref.get("signature") or {}
        if sig.get("type") != "cylinder":
            return None
        for name in ("shaft_tip", "tip"):
            fr = tframes.get(name)
            if not fr:
                continue
            o, z = fr["origin"], fr["z"]
            c = sig.get("center") or o
            rel = [c[k] - o[k] for k in range(3)]
            along = sum(rel[k] * z[k] for k in range(3))
            off = sum((rel[k] - along * z[k]) ** 2 for k in range(3)) ** 0.5
            axis = sig.get("axis") or z
            parallel = abs(abs(sum(axis[k] * z[k] for k in range(3))) - 1) < 1e-3
            radius = float(sig.get("radius") or 0.0)
            # the face's centroid lies on the axis, or within the shaft (a D-flat moves it off)
            if parallel and off <= max(0.05, radius):
                return name
        return None

    def _pilot_hole(self, source: str, face_index: int, pilot: float | None) -> dict[str, Any] | None:
        """The round hole in a face that a motor's pilot fits (the smallest one at least the
        pilot's diameter), in the component's own coordinates."""
        from OCP.BRepAdaptor import BRepAdaptor_Curve
        from OCP.GeomAbs import GeomAbs_Circle
        from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
        from OCP.TopoDS import TopoDS

        from ..geometry import indexed_map

        shape = self._source_shape(source)
        face = indexed_map(shape, TopAbs_FACE).FindKey(int(face_index))
        edges = indexed_map(face, TopAbs_EDGE)
        holes = []
        for i in range(1, edges.Extent() + 1):
            c = BRepAdaptor_Curve(TopoDS.Edge(edges.FindKey(i)))
            if c.GetType() != GeomAbs_Circle:
                continue
            circ = c.Circle()
            d = 2 * circ.Radius()
            loc = circ.Location()
            holes.append({"diameter": round(d, 4), "center": [round(loc.X(), 4), round(loc.Y(), 4), round(loc.Z(), 4)]})
        if not holes:
            return None
        want = float(pilot or 0)
        fits = [h for h in holes if h["diameter"] >= want - 0.3 and h["diameter"] <= max(want * 1.6, want + 12)]
        return min(fits, key=lambda h: h["diameter"]) if fits else None

    # ------------------------------------------------------------------ import
    def import_step(self, path: str, name: str | None = None, vendor: str = "mcmaster", part_number: str | None = None,
                    description: str | None = None, url: str | None = None,
                    cad_origin: str | None = None, place: dict[str, Any] | None = None) -> dict[str, Any]:
        """Import a STEP file (a local path) as a bought component of this project:
        components/<name>/model.step and component.toml with its provenance, the frames and spec
        card Gusset proposes from the geometry. One history step. ``cad_origin``: how the file came
        (a dropped download, the vendor's CAD download). For a component whose model is
        missing (git-ignored vendor CAD), the same part number re-fetches its model.step only.
        ``place`` (the arguments of ``place``, e.g. ``{"target": ...}``) also drops the new component
        into the assembly in the same history step."""
        if not isinstance(path, str) or re.match(r"^[a-z]+://", path.strip(), re.I):
            raise self._error("import_step takes a local file the user downloaded or dropped, not a URL. Never fetch "
                              "a vendor's site yourself: vendor_fetch_cad imports a part number's STEP from a vendor "
                              "that has a CAD download (McMaster-Carr), or the user downloads it and drops it in")
        p = Path(path).expanduser()
        if not p.is_absolute():
            p = (self.root / p).resolve()
        if not p.is_file():
            raise self._error(f"{path} does not exist")
        if p.suffix.lower() not in STEP_SUFFIXES:
            raise self._error(f"{p.name} is not a STEP file (.step or .stp)")
        vendor = (vendor or "mcmaster").strip().lower()
        v = vendors.get(vendor)
        if v is not None:
            part_number = (v.normalize(part_number) if part_number else v.part_number_from(None, p.name)) or None
            if v.requires_part_number and not part_number:
                raise self._error(f"a {v.name} download needs its part number (the file name did not start with one); "
                                  "ask the user for it")
            url = url or (v.product_url(part_number) if part_number else None) or None
            guess = v.description_from(p.name)
            origin = cad_origin or ORIGIN_DROPPED
        else:
            part_number = (part_number or "").strip().upper() or None
            guess = Vendor.description_from(Vendor.__new__(Vendor), p.name)
            origin = "user_step" if vendor == "own" else (cad_origin or ORIGIN_DROPPED)
        from ..provenance import VENDOR_ORIGINS

        if origin not in VENDOR_ORIGINS + ("user_step",):
            raise self._error(f"cad_origin must be one of {', '.join(VENDOR_ORIGINS)}")
        description = (description or guess or p.stem).strip()
        from ..project import NAME_RE, load_project, shared_cache_dir

        comps = {c.name: c for c in load_project(self.root).components}
        if name is not None and not NAME_RE.match(name):
            raise self._error(f"invalid component name {name!r}")
        refetch = None
        if name and name in comps:
            c = comps[name]
            if (c.source is not None and c.source.library is None and not c.model_path.is_file()
                    and c.source.vendor == vendor and (c.source.part_number or None) == part_number):
                refetch = c
            else:
                raise self._error(f"the project already has a component {name!r}")
        base = name or (_slug(f"{vendor}_{part_number}") if part_number else _slug(description))
        comp = base if name else self._free_component_name(base, dict.fromkeys(comps))
        rel = f"components/{comp}"
        today = dt.date.today().isoformat()
        if refetch is not None:
            doc = component_file.load((refetch.path / "component.toml").read_text(encoding="utf-8"))
            doc["source"] = {**doc["source"], "cad_origin": origin, "retrieved": today}
            title = f"re-fetch {comp}'s model ({part_number})"
        else:
            doc = {"source": {"kind": "bought", "vendor": vendor, "part_number": part_number, "url": url,
                              "description": description, "cad_origin": origin, "retrieved": today}}
            title = f"import {p.name} as {comp}"
        with self._lock:
            tx = self.history.transaction(title, kind="import", info={"component": comp, "vendor": vendor,
                                                                      "part_number": part_number, "origin": origin,
                                                                      "refetch": refetch is not None})
            try:
                tx.write(f"{rel}/model.step", p.read_bytes())
                tx.write(f"{rel}/component.toml", component_file.render(doc))
                self._ignore_vendor_model(tx, comp, v)
                try:
                    found = self.kernel.inspect_step(self.root / rel / "model.step", shared_cache_dir(self.root))
                except Exception as exc:
                    raise self._error(f"{p.name} could not be read: {exc}") from exc
                found["info"] = {**found["info"], "file": p.name, "stored_as": f"{rel}/model.step"}
                if refetch is None:
                    doc["spec"] = found["spec"]
                    doc["frames"] = found["frames"]
                    tx.write(f"{rel}/component.toml", component_file.render(doc))
                built = self.regen([], components=[comp], motion=False)
                item = next((b for b in built["built"] if b["name"] == comp), None)
                if item is None or not item.get("ok"):
                    raise self._error(f"{comp} did not build: {(item or {}).get('error')}")
                placed = None
                if place is not None and refetch is None:
                    placed = self.place(comp, _tx=tx, **place)
                step = tx.commit()
            except Exception:
                if not tx.done:
                    tx.rollback()
                    self._rebuild_paths([f"{rel}/component.toml", "assembly.py"])
                raise
        out = {"component": comp, "provenance": doc["source"], "file": found["info"],
               "frames": doc.get("frames") or found["frames"], "spec": doc.get("spec") or found["spec"],
               "notes": found.get("notes", []), "metrics": found.get("metrics"),
               "history_step": step and {"id": step["id"], "title": step["title"]}}
        if v is not None:
            out["policy"] = v.policy.to_dict()
            if not v.policy.cad_redistributable:
                out["gitignored"] = f"{rel}/model.step"
        if placed is not None:
            out["placed"] = placed
        if refetch is not None:
            out["refetched"] = True
            out["next"] = f"{comp}'s model is back; its frames, spec and joints are unchanged"
        else:
            out["next"] = (f"place({comp!r}, target=...) adds it to the assembly; component_frames({comp!r}, ...) "
                           "refines its frames and spec")
        return out

    def _ignore_vendor_model(self, tx, comp: str, v: Vendor | None) -> None:
        """A vendor whose CAD may not be redistributed: git-ignore the model (in the same history
        step), so a shared project repository carries component.toml but not the vendor's file."""
        if v is None or v.policy.cad_redistributable:
            return
        line = f"/components/{comp}/model.step"
        gi = self.root / ".gitignore"
        text = gi.read_text(encoding="utf-8") if gi.is_file() else ""
        lines = text.splitlines()
        if line in lines:
            return
        if GITIGNORE_HEADER not in lines:
            lines += ([""] if lines and lines[-1].strip() else []) + [GITIGNORE_HEADER]
        lines.append(line)
        tx.write(".gitignore", "\n".join(lines) + "\n")

    # ------------------------------------------------------------------ frames
    def component_frames(self, component: str, frames: dict[str, Any] | None = None, spec: dict[str, Any] | None = None,
                         remove: list[str] | None = None, propose: bool = False,
                         datums: dict[str, Any] | None = None, *, _tx=None) -> dict[str, Any]:
        """Show, propose or edit a bought component's joint frames, datums and spec card ([frames], [datums] and
        [spec] in its component.toml, which survive rebuilds). ``frames`` and ``datums`` map a name to a frame
        ({origin, z, x?, kind}) or to one of the component's faces or edges ("face/12", "face/12@end", "edge/4").
        A datum is a frame the viewport always draws with its name (a hub's axle axis). ``remove`` drops frames and
        datums by name. ``propose`` re-reads a STEP component's geometry for the proposal."""
        from ..project import load_project, shared_cache_dir
        from ..provenance import ProvenanceError, parse_datums, parse_frames, parse_spec

        project = load_project(self.root)
        comp = next((c for c in project.components if c.name == component), None)
        if comp is None:
            parts = {p.name for p in project.parts}
            hint = (" (a made part names its frames with FRAMES = {...} and its datums with DATUMS = {...} in its "
                    "file)") if component in parts else ""
            raise self._error(f"no bought component {component!r}{hint}")
        path = comp.path / "component.toml"
        doc = component_file.load(path.read_text(encoding="utf-8"))
        if not (frames or spec or remove or propose or datums):
            item = self.results.get(component) or {}
            return {"component": component, "frames": doc.get("frames", {}), "datums": doc.get("datums", {}),
                    "spec": doc.get("spec", {}), "all_frames": item.get("frames") or {},
                    "provenance": doc.get("source")}
        new_frames = dict(doc.get("frames") or {})
        new_datums = dict(doc.get("datums") or {})
        notes = []
        if propose:
            if comp.source and comp.source.library is not None:
                raise self._error(f"{component} is a catalog component: its generator gives its frames")
            found = self.kernel.inspect_step(comp.model_path, shared_cache_dir(self.root))
            new_frames = {k: v for k, v in found["frames"].items() if k not in new_datums}
            doc["spec"] = {**found["spec"], **{k: v for k, v in (doc.get("spec") or {}).items()
                                               if k not in found["spec"]}}
            notes += found.get("notes", [])
        for table, given, what in ((new_frames, frames, "frames"), (new_datums, datums, "datums")):
            for fname, value in (given or {}).items():
                table[fname] = self._frame_value(component, value, f"{what}[{fname!r}]")
        for fname in datums or {}:
            new_frames.pop(fname, None)  # a frame named again as a datum becomes the datum
        for fname in remove or []:
            new_frames.pop(fname, None)
            new_datums.pop(fname, None)
        new_spec = dict(doc.get("spec") or {})
        for k, v in (spec or {}).items():
            if v is None:
                new_spec.pop(k, None)
            else:
                new_spec[k] = v
        where = f"components/{component}/component.toml"
        try:
            new_frames = parse_frames(new_frames, where)
            new_datums = parse_datums(new_datums, new_frames, where)
            new_spec = parse_spec(new_spec, where)
        except ProvenanceError as exc:
            raise self._error(str(exc)) from exc
        doc["frames"], doc["datums"], doc["spec"] = new_frames, new_datums, new_spec
        text = component_file.render(doc)
        if _tx is not None:  # a replacement group rebuilds all changed frames in its final solve
            _tx.write(f"components/{component}/component.toml", text)
        else:
            with self._lock:
                with self.history.transaction(f"frames of {component}", kind="component") as tx:
                    tx.write(f"components/{component}/component.toml", text)
                self.regen([], components=[component])
        return {"component": component, "frames": new_frames, "datums": new_datums, "spec": new_spec, "notes": notes,
                "all_frames": sorted((self.results.get(component) or {}).get("frames") or {})}

    def _frame_value(self, component: str, value: Any, what: str) -> Any:
        """A [frames] or [datums] entry from a frame table or a face or edge of the component ("face/12@end")."""
        if not isinstance(value, str):
            return value
        m = re.fullmatch(r"(?:[a-z0-9_]+/)?(face|edge)/(\d+)(?:@(start|mid|end))?", value.strip())
        if not m:
            raise self._error(f"{what}: give a frame {{origin, z, kind}}, \"face/<n>\" or \"edge/<n>\"")
        from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE

        from ..assembly.frames import FrameError, edge_frame, face_frame
        from ..geometry import indexed_map

        topo, idx, at = m.group(1), int(m.group(2)), m.group(3)
        shape = self._source_shape(component)
        fm = indexed_map(shape, TopAbs_FACE if topo == "face" else TopAbs_EDGE)
        if not 1 <= idx <= fm.Extent():
            raise self._error(f"{component} has no {topo} {idx}")
        try:
            fr = (face_frame if topo == "face" else edge_frame)(fm.FindKey(idx), at=at)
        except FrameError as exc:
            raise self._error(f"{what}: {exc}") from exc
        return {"kind": fr["kind"], "origin": fr["origin"], "z": fr["z"], "x": fr["x"],
                "source": f"{topo} {idx}{'@' + at if at else ''}"}

    # ------------------------------------------------------------------ My library
    def my_library(self, action: str = "list", component: str | None = None, name: str | None = None,
                   vendor: str | None = None, replace: bool = False) -> dict[str, Any]:
        """My library (the user's own STEP parts, across projects): list it, or add a project's
        STEP component to it. A vendor whose policy keeps its CAD in the project (McMaster) is refused."""
        try:
            if action == "list":
                return {"folder": str(library.library_dir()), "entries": library.entries(),
                        "note": "place(\"lib:<name>\") copies an entry into this project"}
            if action == "add":
                if not component:
                    raise self._error("my_library(action=\"add\") needs the project component")
                d = self.root / "components" / component
                if not (d / "component.toml").is_file():
                    raise self._error(f"no bought component {component!r} in this project")
                return library.add(d, name, vendor, replace)
            if action == "remove":
                if not name:
                    raise self._error("my_library(action=\"remove\") needs the entry's name")
                return library.remove(name)
        except library.LibraryError as exc:
            raise self._error(str(exc)) from exc
        raise self._error("action must be list, add or remove")
