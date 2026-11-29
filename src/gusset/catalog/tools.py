"""Catalog operations of the project service: ``catalog_search``, ``place`` (drop in),
``import_step``, ``component_frames`` and ``my_library``. Mixed into
``gusset.service.ProjectService``.

Drop in writes ``components/<name>/component.toml`` (a catalog entry, a copy of a My library
entry, or nothing for a component the project has), adds an instance to ``assembly.py`` and,
when a face or frame of another component is the target, the joint its mounting rule suggests
(``data/catalog.toml`` ``mount``): a bearing into a bore is rigid on the bore's axis, a screw into
a hole is fastened, a stepper onto a face sits on it with its pilot on the pilot hole, a coupling
slides onto a shaft. All of it is one history step, rolled back if the assembly fails to run.

Nothing here touches the network. McMaster parts enter a project only as STEP files the user
downloaded (``import_step``), stored in that project with their part number and product URL as
text; they never go into My library.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

from ..assembly import source as src
from . import component_file, library, mcmaster
from .index import CatalogError, Entry, entry, entry_for_library
from .search import describe_query, search

SHORT = {"bearing": "bearing", "screw": "screw", "set_screw": "set_screw", "nut": "nut", "washer": "washer",
         "insert": "insert", "motor": "stepper", "extrusion": "rail", "shaft": "shaft", "coupler": "coupler",
         "collar": "collar", "gear": "gear", "sprocket": "sprocket", "o_ring": "o_ring", "retaining_ring": "ring",
         "shaft_key": "key", "pipe": "pipe", "flange": "flange", "thread": "thread", "bushing": "bushing",
         "pem": "pem"}
STEP_SUFFIXES = (".step", ".stp")
NOT_FOUND_NOTE = (
    "The built-in catalog has no exact match ({missing}). Gusset never fetches McMaster-Carr: give the user the "
    "search term {term!r} (the Components panel's \"Search McMaster for this\" opens it in their own browser), ask "
    "them to download the part's STEP and drop it on Gusset; then import_step(path, part_number=...) stores it in "
    "this project with its frames and spec.")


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
    def catalog_search(self, query: str, category: str | None = None, limit: int | None = None) -> dict[str, Any]:
        """Search the built-in catalog (and My library) offline: ranked entries with size, specs,
        choices and the McMaster order term."""
        results = search(query, category, limit)
        out: dict[str, Any] = {"query": query, "parsed": describe_query(query), "results": results}
        mine = library.search(query)
        if mine:
            out["my_library"] = [{k: e.get(k) for k in ("id", "name", "description", "vendor", "part_number", "spec")
                                  if e.get(k)} for e in mine[:5]]
        best = results[0] if results else None
        term = (best or {}).get("order_as", {}).get("search") if best and not best.get("unmatched") else query
        out["mcmaster"] = {"search_term": term, "search_url_text": mcmaster.search_url(term),
                           "rule": "text only: Gusset never requests mcmaster.com; the user opens it in their browser"}
        if not best or best.get("unmatched"):
            missing = ", ".join(best["unmatched"]) if best else "nothing matched"
            out["note"] = NOT_FOUND_NOTE.format(missing=missing, term=query)
            out["exact"] = False
        else:
            out["exact"] = True
            out["next"] = ("place(component=<id>, choices={...}, target=<a face of another component>) drops it in "
                           "with the suggested joint")
        return out

    # ------------------------------------------------------------------ place
    def place(self, component: str, size: str | None = None, name: str | None = None,
              choices: dict[str, Any] | None = None, target: Any = None, joint: str | None = None,
              frame: str | None = None, offset: Any = None, flip: bool | None = None,
              at: list[float] | None = None, rotate: list[float] | None = None,
              ground: bool = False) -> dict[str, Any]:
        """Drop a component in: a catalog entry (``"bearing_deep_groove/M10-26-8"``, or a family
        with ``size``), a My library entry (``"lib:<name>"``) or a component the project has.
        Adds the component and an instance as one history step; with ``target`` (a face, edge or
        frame of another component) also the suggested joint (or ``joint``: a joint type)."""
        with self._lock:
            files, comp, ent, label = self._place_source(component, size, choices)
            known_frames = None
            tx = self.history.transaction(f"place {label}", kind="catalog",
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
                else:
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
                                   "summary": asm["summary"],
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
            info = {"name": jname, "type": "fasten", "a": src.ref_code(a), "b": f"{inst} head", "why": why}
            return line, info
        b = {"instance": inst, "kind": "frame", "name": fname}
        line = src.joint_code(jtype, jname, a, b, **({"offset": kw["offset"]} if "offset" in kw else {}),
                              **({"flip": kw["flip"]} if "flip" in kw else {}))
        info = {"name": jname, "type": jtype, "a": src.ref_code(a), "b": src.ref_code(b), "why": why}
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
                    description: str | None = None, url: str | None = None) -> dict[str, Any]:
        """Import a STEP file the user downloaded or named (a local path) as a bought component of
        this project: components/<name>/model.step and component.toml with its provenance, the
        frames and spec card Gusset proposes from the geometry. One history step."""
        if not isinstance(path, str) or re.match(r"^[a-z]+://", path.strip(), re.I):
            raise self._error("import_step takes a local file the user downloaded or dropped, not a URL. Gusset "
                              "never fetches McMaster (or any site): ask the user to download the STEP and drop it")
        p = Path(path).expanduser()
        if not p.is_absolute():
            p = (self.root / p).resolve()
        if not p.is_file():
            raise self._error(f"{path} does not exist")
        if p.suffix.lower() not in STEP_SUFFIXES:
            raise self._error(f"{p.name} is not a STEP file (.step or .stp)")
        vendor = (vendor or "mcmaster").strip().lower()
        guess = mcmaster.from_filename(p)
        if vendor == "mcmaster":
            part_number = (part_number or guess["part_number"] or "").strip().upper() or None
            if not part_number:
                raise self._error("a McMaster download needs its part number (the file name did not start with one); "
                                  "ask the user for it")
            url = url or mcmaster.product_url(part_number)
            origin = "user_download"
        else:
            origin = "user_step" if vendor == "own" else "user_download"
        description = (description or guess["description"] or p.stem).strip()
        from ..project import NAME_RE, load_project

        comps = {c.name for c in load_project(self.root).components}
        if name is not None and not NAME_RE.match(name):
            raise self._error(f"invalid component name {name!r}")
        base = name or (_slug(f"{vendor}_{part_number}") if part_number else _slug(description))
        comp = base if name else self._free_component_name(base, dict.fromkeys(comps))
        if name and name in comps:
            raise self._error(f"the project already has a component {name!r}")
        doc: dict[str, Any] = {"source": {"kind": "bought", "vendor": vendor, "part_number": part_number, "url": url,
                                          "description": description, "cad_origin": origin,
                                          "retrieved": dt.date.today().isoformat()}}
        rel = f"components/{comp}"
        with self._lock:
            tx = self.history.transaction(f"import {p.name} as {comp}", kind="import",
                                          info={"component": comp, "vendor": vendor, "part_number": part_number})
            try:
                tx.write(f"{rel}/model.step", p.read_bytes())
                tx.write(f"{rel}/component.toml", component_file.render(doc))
                try:
                    found = self.kernel.inspect_step(self.root / rel / "model.step", self.root / ".gusset" / "cache")
                except Exception as exc:
                    raise self._error(f"{p.name} could not be read: {exc}") from exc
                found["info"] = {**found["info"], "file": p.name, "stored_as": f"{rel}/model.step"}
                doc["spec"] = found["spec"]
                doc["frames"] = found["frames"]
                tx.write(f"{rel}/component.toml", component_file.render(doc))
                built = self.regen([], components=[comp], motion=False)
                item = next((b for b in built["built"] if b["name"] == comp), None)
                if item is None or not item.get("ok"):
                    raise self._error(f"{comp} did not build: {(item or {}).get('error')}")
                step = tx.commit()
            except Exception:
                if not tx.done:
                    tx.rollback()
                    self._rebuild_paths([f"{rel}/component.toml"])
                raise
        return {"component": comp, "provenance": doc["source"], "file": found["info"], "frames": found["frames"],
                "spec": found["spec"], "notes": found.get("notes", []), "metrics": found.get("metrics"),
                "history_step": step and {"id": step["id"], "title": step["title"]},
                "next": f"place({comp!r}, target=...) adds it to the assembly; component_frames({comp!r}, ...) refines "
                        "its frames and spec"}

    # ------------------------------------------------------------------ frames
    def component_frames(self, component: str, frames: dict[str, Any] | None = None, spec: dict[str, Any] | None = None,
                         remove: list[str] | None = None, propose: bool = False) -> dict[str, Any]:
        """Show, propose or edit a bought component's joint frames and spec card ([frames] and
        [spec] in its component.toml, which survive rebuilds). ``frames`` maps a name to a frame
        ({origin, z, x?, kind}) or to one of the component's faces ("face/12", "face/12@end").
        ``propose`` re-reads a STEP component's geometry for the proposal."""
        from ..assembly.frames import face_frame
        from ..project import load_project
        from ..provenance import parse_frames, parse_spec

        project = load_project(self.root)
        comp = next((c for c in project.components if c.name == component), None)
        if comp is None:
            parts = {p.name for p in project.parts}
            hint = " (a made part names its frames with FRAMES = {...} in its file)" if component in parts else ""
            raise self._error(f"no bought component {component!r}{hint}")
        path = comp.path / "component.toml"
        doc = component_file.load(path.read_text(encoding="utf-8"))
        if not (frames or spec or remove or propose):
            item = self.results.get(component) or {}
            return {"component": component, "frames": doc.get("frames", {}), "spec": doc.get("spec", {}),
                    "all_frames": item.get("frames") or {}, "provenance": doc.get("source")}
        new_frames = dict(doc.get("frames") or {})
        notes = []
        if propose:
            if comp.source and comp.source.library is not None:
                raise self._error(f"{component} is a catalog component: its generator gives its frames")
            found = self.kernel.inspect_step(comp.model_path, self.root / ".gusset" / "cache")
            new_frames = dict(found["frames"])
            doc["spec"] = {**found["spec"], **{k: v for k, v in (doc.get("spec") or {}).items()
                                               if k not in found["spec"]}}
            notes += found.get("notes", [])
        for fname, value in (frames or {}).items():
            if isinstance(value, str):
                m = re.fullmatch(r"(?:[a-z0-9_]+/)?face/(\d+)(?:@(start|mid|end))?", value.strip())
                if not m:
                    raise self._error(f"frames[{fname!r}]: give a frame {{origin, z, kind}} or \"face/<n>\"")
                from OCP.TopAbs import TopAbs_FACE

                from ..geometry import indexed_map

                shape = self._source_shape(component)
                fm = indexed_map(shape, TopAbs_FACE)
                idx = int(m.group(1))
                if not 1 <= idx <= fm.Extent():
                    raise self._error(f"{component} has no face {idx}")
                fr = face_frame(fm.FindKey(idx), at=m.group(2))
                value = {"kind": fr["kind"], "origin": fr["origin"], "z": fr["z"], "x": fr["x"],
                         "source": f"face {idx}{'@' + m.group(2) if m.group(2) else ''}"}
            new_frames[fname] = value
        for fname in remove or []:
            new_frames.pop(fname, None)
        new_spec = dict(doc.get("spec") or {})
        for k, v in (spec or {}).items():
            if v is None:
                new_spec.pop(k, None)
            else:
                new_spec[k] = v
        try:
            new_frames = parse_frames(new_frames, f"components/{component}/component.toml")
            new_spec = parse_spec(new_spec, f"components/{component}/component.toml")
        except Exception as exc:
            raise self._error(str(exc)) from exc
        doc["frames"], doc["spec"] = new_frames, new_spec
        text = component_file.render(doc)
        with self._lock:
            with self.history.transaction(f"frames of {component}", kind="component") as tx:
                tx.write(f"components/{component}/component.toml", text)
            self.regen([], components=[component])
        return {"component": component, "frames": new_frames, "spec": new_spec, "notes": notes,
                "all_frames": sorted((self.results.get(component) or {}).get("frames") or {})}

    # ------------------------------------------------------------------ My library
    def my_library(self, action: str = "list", component: str | None = None, name: str | None = None,
                   vendor: str | None = None, replace: bool = False) -> dict[str, Any]:
        """My library (the user's own STEP parts, across projects): list it, or add a project's
        STEP component to it. McMaster downloads are refused (their terms keep them in the project)."""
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
