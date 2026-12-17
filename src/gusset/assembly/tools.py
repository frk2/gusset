"""Assembly operations of the project service (the agent's assembly tools and the UI's Mate,
sliders and BOM). Mixed into ``gusset.service.ProjectService``.

Each change edits one statement of ``assembly.py`` (``source``), is one step of the project
history (``gusset.history``: undo restores the file byte-for-byte) and re-solves the assembly in
the kernel. A change that makes the file fail to run is rolled back and reported.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from . import ASSEMBLY_FILE, bom
from . import joins as joins_data
from . import source as src
from .holds import holds_of
from .model import JOINT_TYPES, NAME_RE

ASSEMBLY_HINT = (
    "assembly.py lists component instances and joints, one statement each:\n"
    "  ASSEMBLY.add(\"base_plate\", ground=True)            # one grounded component\n"
    "  ASSEMBLY.add(\"screw_1\", \"screw_m5x12\")              # instance name, source part/component\n"
    "  ASSEMBLY.revolute(\"spin\", frame(\"bearing\", \"bore\"), face(\"shaft\", 8, type=\"cylinder\", radius=5), "
    "angle=0, limits=(0, 360))\n"
    "Joint sides are refs on component instances: \"inst\" (origin), \"inst/frame/<name>\", \"inst/face/<n>\" or "
    "\"inst/edge/<n>\", optionally with @start, @mid or @end (where on an axis the frame sits). "
    "joint_frames(component) lists a component's named frames and faces.\n"
    "A rigid joint says how it is held: join=fastened(\"screw_1\", ...) (screws placed with fasten, each into a "
    "nut or a tapped hole), clamped(\"clamp\") (the part or parts that clamp), welded(edge(...)) (the edge the "
    "weld runs along) or pressed() (a press-in part such as a bearing or bushing; pressed(fit=\"H7/s7\") names the "
    "ISO 286 fit, else the part's catalog data gives it). A pressed joint's two sides may overlap as a press fit "
    "without an interference error; check_assembly advises the made seat's tolerance and how to hold it.\n"
    "Dimensions and constraints (drawn in the viewport, checked on every solve) follow the joints:\n"
    "  ASSEMBLY.dimension(\"pivot_to_axle\", datum(\"arm\", \"pivot\"), datum(\"arm\", \"axle\"), value=420, tol=0.5)\n"
    "  ASSEMBLY.constrain(\"axle_parallel\", \"parallel\", datum(\"arm\", \"axle\"), datum(\"arm\", \"pivot\"))\n"
    "A datum is a part's DATUMS entry (a component's [datums]): a named axis, plane or point, also a joint frame.\n"
    "Reference geometry is the assembly's own, placed on a primary plane (top XY, front XZ, right YZ) and left "
    "floating; its driving dimensions place it (near is only where it starts):\n"
    "  ASSEMBLY.plane(\"plane_1\", \"front\", near=45)    ASSEMBLY.axis(\"axis_1\", \"top\", near=(40, 10))\n"
    "  ASSEMBLY.point(\"point_1\", \"top\", near=(5, 5))    ASSEMBLY.line(\"line_1\", \"top\", near=((0, 0), (60, 0)))\n"
    "Dimensions and constraints measure to it with reference(\"plane_1\") (\"ref:plane_1\" in tools; "
    "\"ref:top\" a primary plane, \"ref:origin\" the origin; reference(\"line_1\", \"end\") a line's end). They need "
    "no part: in a project with none, add_reference and add_dimension create assembly.py."
)


class AssemblyToolsMixin:
    """Needs ``self.root``, ``self.kernel``, ``self.results``, ``self.project``, ``self._lock``,
    ``self.listeners`` and ``self.regen`` from ``ProjectService``."""

    assembly: dict[str, Any] | None = None
    # The positions the user allowed in this task (the app sets it on a task's sandbox): () -> {instance: {"at",
    # "rotate"}}. None (the standalone server): no window can ask, so fix_position trusts the agent asked in chat.
    position_grants: Any = None

    # ----------------------------------------------------------------- state
    @property
    def assembly_path(self) -> Path:
        return self.root / ASSEMBLY_FILE

    def has_assembly(self) -> bool:
        return self.assembly_path.is_file()

    def _solved(self) -> dict[str, Any]:
        if not self.has_assembly():
            raise self._error("the project has no assembly.py yet; add_component creates it")
        if self.assembly is None:
            self.regen()
        if not self.assembly or not self.assembly.get("ok"):
            raise self._error(f"assembly.py does not run: {(self.assembly or {}).get('error', 'not built')}")
        return self.assembly

    @staticmethod
    def _error(message: str) -> Exception:
        from ..service import ServiceError

        return ServiceError(message)

    def solve(self, motion: bool = True) -> dict[str, Any]:
        """Re-solve the assembly without rebuilding parts."""
        return self.regen([], motion=motion)

    # ------------------------------------------------------------ references
    def _instance(self, name: str) -> dict[str, Any]:
        asm = self._solved()
        inst = next((i for i in asm["instances"] if i["name"] == name), None)
        if inst is None:
            sources = {i["source"] for i in asm["instances"]}
            known = set(self.results)
            hint = (f"; {name} is a part/component but has no instance - add_component({name!r}) first"
                    if name in known else "")
            if name in sources:
                names = [i["name"] for i in asm["instances"] if i["source"] == name]
                hint = f"; its instances are {', '.join(names)}"
            raise self._error(f"{name!r} is not a component of the assembly{hint}. Joints connect components only.")
        return inst

    def _source_shape(self, source: str):
        from ..geometry import read_brep

        item = self.results.get(source)
        if not item or not item.get("ok"):
            raise self._error(f"{source} has not built")
        cache = self.__dict__.setdefault("_shape_cache", {})
        path = Path(item["brep"])
        key = (str(path), path.stat().st_mtime_ns)
        if key not in cache:
            cache.clear() if len(cache) > 64 else None
            cache[key] = read_brep(path)
        return cache[key]

    def _ref(self, ref: Any, *, what: str = "joint side") -> dict[str, Any]:
        """A joint side from a selection reference (dict) or an id string."""
        from ..geometry import indexed_map
        from .frames import TOPABS, signature
        from .model import POINT_AT

        at = None
        if isinstance(ref, str) and ref.startswith("ref:"):
            name, _, end = ref[4:].partition("/")
            ref = {"reference": name, **({"at": end} if end else {})}
        if isinstance(ref, dict) and (ref.get("reference") or ref.get("kind") == "reference"):
            return self._reference_ref(ref.get("reference") or ref.get("name"), what, ref.get("at"))
        if isinstance(ref, str):
            text, _, at = ref.partition("@")
            at = at or None
            bits = text.strip().split("/")
            ref = {"component": bits[0]}
            if len(bits) == 3 and bits[1] in ("frame", "datum"):
                ref["frame"] = bits[2]
            elif len(bits) == 3 and bits[1] in ("face", "edge", "vertex") and bits[2].isdigit():
                ref.update(topology=bits[1], index=int(bits[2]))
            elif len(bits) == 4 and bits[1] == "edge" and bits[2].isdigit() and bits[3] in POINT_AT:
                ref.update(topology="edge", index=int(bits[2]), point=bits[3])
            elif len(bits) == 2 and bits[1] == "body" or len(bits) == 1:
                ref["topology"] = "body"
            else:
                raise self._error(f"{what}: {text!r} is not a reference; use \"inst\", \"inst/frame/<name>\", "
                                  "\"inst/datum/<name>\", \"inst/face/<n>\", \"inst/edge/<n>\", \"inst/vertex/<n>\", "
                                  "\"inst/edge/<n>/mid\" (a point on an edge: start, mid, end or center) or "
                                  "\"ref:<name>\" (the assembly's reference point, axis or plane; ref:top, ref:front, "
                                  "ref:right the primary planes, ref:origin the origin)")
        if not isinstance(ref, dict):
            raise self._error(f"{what} must be a component reference, got {type(ref).__name__}. Joints connect "
                              "components only.")
        name = ref.get("component") or ref.get("instance")
        if not isinstance(name, str):
            raise self._error(f"{what}: the reference names no component. Joints connect components only.")
        inst = self._instance(name)
        at = ref.get("at", at)
        if at is not None and not (at in ("start", "mid", "end", "center") or isinstance(at, (list, tuple))):
            raise self._error(f"{what}: at must be start, mid, end or a point")
        if ref.get("frame") or ref.get("kind") == "frame" or ref.get("topology") == "datum":
            fname = ref.get("frame") or ref.get("name")
            frames = self.results.get(inst["source"], {}).get("frames") or {}
            if fname not in frames:
                raise self._error(f"{what}: {name} has no frame {fname!r}; its frames: "
                                  f"{', '.join(sorted(frames)) or 'none'}")
            out = {"instance": name, "kind": "frame", "name": fname}
            if (frames.get(fname) or {}).get("datum"):
                out["datum"] = True
            return out
        topo = ref.get("topology") or ref.get("kind")
        if topo in (None, "body", "origin"):
            return {"instance": name, "kind": "origin"}
        if topo not in ("face", "edge", "vertex"):
            raise self._error(f"{what}: topology must be face, edge, vertex or body")
        index = int(ref.get("index") or 0)
        shape = self._source_shape(inst["source"])
        m = indexed_map(shape, TOPABS[topo])
        if not 1 <= index <= m.Extent():
            raise self._error(f"{what}: {name} has no {topo} {index} (it has {m.Extent()})")
        sig = signature(m.FindKey(index), topo)
        if topo == "vertex":
            return {"instance": name, "kind": "vertex", "index": index,
                    "signature": {"center": [round(v, 4) for v in sig["center"]]}}
        point = ref.get("point")
        if point is True:  # a ref as the model writes it: point=True, at says where
            point = at or "mid"
        if point:
            if topo != "edge" or point not in POINT_AT:
                raise self._error(f"{what}: a point is on an edge, at {', '.join(POINT_AT)}; got {topo} at {point!r}")
            if point == "center" and sig.get("type") != "circle":
                raise self._error(f"{what}: {name} edge {index} is a {sig.get('type')}, not a circle: it has no centre")
            at = None
        keep = {"type": sig["type"]}
        for key in ("radius", "center", "normal", "axis"):
            if key in sig and not (key == "axis" and sig["type"] in ("plane",)):
                keep[key] = [round(v, 4) for v in sig[key]] if isinstance(sig[key], list) else round(sig[key], 4)
        if keep["type"] == "plane":
            keep.pop("axis", None)
        out = {"instance": name, "kind": topo, "index": index, "signature": keep}
        if point:
            out.update(at=point, point=True)
        elif at is not None:
            out["at"] = at
        return out

    def _reference_ref(self, name: Any, what: str, at: Any = None) -> dict[str, Any]:
        """A ref to the assembly's own reference point, axis, plane or line (``at``: a line's start, mid or end), or
        a built-in one (a primary plane, the origin): for dimensions and constraints only (joints connect components).
        A project with no assembly.py yet has only the built-in ones."""
        from .references import BUILTIN, ENDS

        if not what.startswith("ref"):
            raise self._error(f"{what}: {name!r} is a reference point, axis, plane or line of the assembly; joints "
                              "connect components only")
        refs = (self._solved().get("annotations") or {}).get("references") or [] if self.has_assembly() else []
        known = {r["name"]: r for r in refs}
        if name not in BUILTIN and name not in known:
            names = ", ".join(f"ref:{n}" for n in [*BUILTIN, *sorted(known)])
            raise self._error(f"{what}: the assembly has no reference {name!r}; its references: {names}")
        out = {"instance": "", "kind": "reference", "name": name}
        if at is not None:
            if at not in ENDS or (known.get(name) or {}).get("kind") != "line":
                raise self._error(f"{what}: ref:{name}/{at}: only a reference line has a point, "
                                  f"{', '.join(ENDS)}")
            out["at"] = at
        return out

    # ------------------------------------------------------------------ edits
    def _write(self, new: str, title: str = "edit assembly", tx=None, check=None) -> dict[str, Any]:
        """Write assembly.py as one history step and re-solve; a file that fails to run is
        rolled back (no step). With ``tx`` (a transaction that already wrote other files, such as
        a dropped-in component) the step is that transaction, rolled back whole on failure."""
        try:
            src.statements(new)
        except src.SourceError as exc:
            if tx is not None:
                tx.rollback()
            raise self._error(str(exc)) from exc
        tx = tx or self.history.transaction(title, kind="assembly")
        tx.write(ASSEMBLY_FILE, new)
        out = self.solve()
        asm = self.assembly or {}
        if not asm.get("ok"):
            tx.rollback()
            self.solve()
            raise self._error(f"the change was undone: {asm.get('error', 'assembly.py failed')}")
        problem = check(asm) if check is not None else None
        if problem:
            tx.rollback()
            self.solve()
            raise self._error(f"the change was undone: {problem}")
        tx.commit()
        return out

    def _source_text(self) -> str:
        if self.has_assembly():
            return self.assembly_path.read_text(encoding="utf-8")
        return src.new_file(self.project.name)

    def _unique(self, base: str) -> str:
        used = self._names()
        if base not in used:
            return base
        n = 1
        while f"{base}_{n}" in used:
            n += 1
        return f"{base}_{n}"

    def _names(self) -> set[str]:
        if not self.has_assembly():
            return set()
        return {s.name for s in src.statements(self.assembly_path.read_text(encoding="utf-8"))}

    def _result(self, changed: list[str], code: list[str]) -> dict[str, Any]:
        out = self.list_assembly()
        out["changed"] = changed
        out["code"] = code
        return out

    # ------------------------------------------------------------------ joins
    def _provenance(self, name: str) -> dict[str, Any]:
        return self._instance(name).get("provenance") or {}

    def suggest_join(self, a: str, b: str) -> dict[str, Any]:
        """The join to offer first for a rigid joint between two instances (pressed for a bearing,
        clamped for a coupler or collar, otherwise fastened), or {"kind": None} when it needs none."""
        pa, pb = self._provenance(a), self._provenance(b)
        why = joins_data.exempt(pa, pb)
        if why:
            return {"kind": None, "exempt": why}
        return joins_data.suggest(pa, pb, (a, b))

    def _join(self, join: Any, ra: dict[str, Any], rb: dict[str, Any], *, required: bool) -> dict[str, Any] | None:
        """A rigid joint's join from a tool call, checked against the assembly; refuses a missing
        join unless one side is hardware (a nut, washer, set screw) or a mock part."""
        try:
            out = joins_data.normalize(join)
        except ValueError as exc:
            raise self._error(str(exc)) from exc
        sides = (ra["instance"], rb["instance"])
        if out is None:
            if not required or joins_data.exempt(self._provenance(sides[0]), self._provenance(sides[1])):
                return None
            hint = self.suggest_join(*sides)
            raise self._error(f"a rigid joint must say how {sides[0]} and {sides[1]} are held: give join = "
                              f"{joins_data.JOIN_HINT}. Suggested here: {hint['kind']} ({hint['why']}).")
        names = {i["name"] for i in self._solved()["instances"]}
        for key in ("screws", "clamps"):
            for n in out.get(key, []):
                if n not in names:
                    raise self._error(f"join {key}: {n!r} is not a component of the assembly")
        if out["kind"] == "welded":
            edge = self._ref(out["edge"], what="weld edge")
            if edge["kind"] != "edge" or edge["instance"] not in sides:
                raise self._error(f"the weld edge must be an edge of {sides[0]} or {sides[1]} (\"<inst>/edge/<n>\")")
            out["edge"] = edge
        return out

    def _set_join(self, text: str, name: str, join: dict[str, Any] | None) -> str:
        return src.set_kwargs(text, name, {"join": src.join_code(join) if join is not None else None})

    def _link_screw(self, text: str, screw: str, hole_instance: str, holds: str | None,
                    threads_into: set[str] | None = None) -> tuple[str, str | None]:
        """Add a fastened screw to the rigid joint it holds: ``holds`` (a rigid joint's name), or
        the one fastened rigid joint on the hole's component (of several, the one whose other side
        the screw threads into)."""
        rigid = [st for st in src.statements(text) if st.kind == "joint" and st.method == "rigid"]
        if holds is not None:
            stmt = next((st for st in rigid if st.name == holds), None)
            if stmt is None:
                raise self._error(f"holds: assembly.py has no rigid joint named {holds!r}")
            if hole_instance not in src.joint_sides(stmt):
                raise self._error(f"holds: {holds} does not join {hole_instance} (the hole's component)")
            join = src.join_of(stmt)
            if join is not None and join["kind"] != "fastened":
                raise self._error(f"holds: {holds} is {join['kind']}, not fastened")
        else:
            cands = self._fastened_on(text, hole_instance)
            if len(cands) > 1 and threads_into:
                cands = [st for st in cands if (set(src.joint_sides(st)) - {hole_instance}) & threads_into]
            if len(cands) != 1:
                return text, None
            stmt = cands[0]
            join = src.join_of(stmt)
        join = join or {"kind": "fastened", "screws": []}
        if screw not in join["screws"]:
            join["screws"].append(screw)
        return self._set_join(text, stmt.name, join), stmt.name

    def _hold(self, text: str, screw: str, hole_instance: str, holds: str | None, title: str, tx=None):
        """Link a just-fastened screw to the rigid joint it holds (``_link_screw``). When the hole's
        part has several fastened joints, the new text is written in ``tx`` (a new transaction if
        none) and solved once to see what the screw threads into. Returns (text, joint or None, tx)."""
        into: set[str] = set()
        if holds is None and len(self._fastened_on(text, hole_instance)) > 1:
            tx = tx or self.history.transaction(title, kind="assembly")
            tx.write(ASSEMBLY_FILE, text)
            self.solve(motion=False)
            inst = next((i for i in (self.assembly or {}).get("instances", []) if i["name"] == screw), {})
            into = set(inst.get("threads_into") or [])
        text, held = self._link_screw(text, screw, hole_instance, holds, into)
        return text, held, tx

    @staticmethod
    def _fastened_on(text: str, instance: str) -> list[Any]:
        return [st for st in src.statements(text) if st.kind == "joint" and st.method == "rigid"
                and instance in src.joint_sides(st) and (src.join_of(st) or {}).get("kind") == "fastened"]

    def _drop_from_joins(self, text: str, gone: set[str]) -> str:
        """Remove deleted instances from the fastened and clamped lists of the joints that stay."""
        for st in src.statements(text):
            if st.kind != "joint" or st.method != "rigid":
                continue
            join = src.join_of(st)
            key = {"fastened": "screws", "clamped": "clamps"}.get((join or {}).get("kind"))
            if key and gone & set(join[key]):
                join[key] = [n for n in join[key] if n not in gone]
                text = self._set_join(text, st.name, join)
        return text

    # ------------------------------------------------------------------ tools
    def list_assembly(self) -> dict[str, Any]:
        """Instances, joints, DOF and the checks' findings."""
        if not self.has_assembly():
            return {"exists": False, "file": ASSEMBLY_FILE, "format": ASSEMBLY_HINT,
                    "note": "no assembly yet: add_component(source, ground=True) starts one"}
        asm = self.assembly
        if asm is None:
            self.solve()
            asm = self.assembly
        if not asm or not asm.get("ok"):
            return {"exists": True, "ok": False, "error": (asm or {}).get("error"), "file": ASSEMBLY_FILE,
                    "format": ASSEMBLY_HINT}
        instances = []
        for i in asm["instances"]:
            prov = i.get("provenance") or {}
            instances.append({"name": i["name"], "source": i["source"], "tag": i.get("tag"),
                              "grounded": i.get("ground", False), "floating": i.get("floating", False),
                              **({"fixed": True} if i.get("fixed") else {}),
                              "placed_by": i.get("placed_by"), "pose": i.get("pose"),
                              "frames": i.get("frames", []), "ok": i.get("ok"),
                              "material": prov.get("material"), "vendor": prov.get("vendor")})
        joints = []
        for j in asm["joints"]:
            joints.append({k: j[k] for k in ("name", "type", "dof", "values", "limits", "status", "join",
                                             "join_exempt", "join_error", "join_warning") if k in j}
                          | {"a": j["a"].get("label"), "b": j["b"].get("label"),
                             **({"error": j["error"]} if j.get("error") else {}),
                             **({"loop": j["loop"]} if j.get("loop") else {})})
        return {"exists": True, "ok": True, "file": ASSEMBLY_FILE, "instances": instances, "joints": joints,
                **annotation_summary(asm),
                "dof": asm["dof"]["total"], "dof_detail": asm["dof"], "floating": asm["floating"],
                "fixed": asm.get("fixed") or [],
                "summary": asm["summary"],
                "findings": [{k: f[k] for k in ("rule", "severity", "message") if k in f}
                             | ({"refs": [r["id"] for r in f.get("refs", [])][:6]} if f.get("refs") else {})
                             for f in asm["findings"]],
                "format": ASSEMBLY_HINT}

    def joint_frames(self, component: str, face_indices: list[int] | None = None,
                     compact: bool = False) -> dict[str, Any]:
        """Where joints can attach on a component: its named frames and its faces (cylinders,
        cones, spheres, and the larger planes) with each one's inferred frame."""
        from OCP.TopAbs import TopAbs_FACE

        from ..geometry import indexed_map
        from .frames import face_frame, signature

        if self.has_assembly() and any(i["name"] == component for i in (self.assembly or {}).get("instances", [])):
            inst = self._instance(component)
            name, source = component, inst["source"]
        elif component in self.results:
            name, source = component, component
        else:
            raise self._error(f"no component or part named {component!r}")
        item = self.results.get(source) or {}
        shape = self._source_shape(source)
        m = indexed_map(shape, TopAbs_FACE)
        faces = []
        indices = range(1, m.Extent() + 1) if face_indices is None else dict.fromkeys(face_indices)
        for i in indices:
            if not 1 <= i <= m.Extent():
                raise self._error(f"{name} has no face {i} (it has {m.Extent()})")
            sig = signature(m.FindKey(i), "face")
            if sig["type"] not in ("cylinder", "cone", "sphere", "plane"):
                if face_indices is not None:
                    faces.append({"ref": f"{name}/face/{i}", **sig})
                continue
            fr = face_frame(m.FindKey(i))
            entry = {"ref": f"{name}/face/{i}", "type": sig["type"], "center": sig["center"],
                     "frame": {"origin": fr["origin"], "z": fr["z"], "kind": fr["kind"]}}
            for key in ("radius", "normal", "area"):
                if key in sig:
                    entry[key] = sig[key]
            faces.append(entry)
        planes = sorted((f for f in faces if f["type"] == "plane"), key=lambda f: -f.get("area", 0))[:12]
        others = [f for f in faces if f["type"] != "plane"]
        frames = [{"ref": f"{name}/{'datum' if v.get('datum') else 'frame'}/{k}", "kind": v.get("kind"),
                   "origin": v["origin"], "z": v["z"], "source": v.get("source", ""),
                   **({"datum": True} if v.get("datum") else {})}
                  for k, v in sorted((item.get("frames") or {}).items())]
        shown = others + planes if face_indices is None else faces
        out = {"component": name, "source": source, "frames": frames,
                "note": "axis frames (cylinders) sit at the face's lowest point along +z by default; add @end or "
                        "@mid to the ref. Plane frames point out of the material."}
        if compact:
            out["face_columns"] = ["index", "type", "radius", "origin", "z", "area"]
            out["faces"] = [[int(f["ref"].rsplit("/", 1)[1]), f["type"], f.get("radius"),
                             f.get("frame", {}).get("origin"), f.get("frame", {}).get("z"), f.get("area")]
                            for f in shown]
        else:
            out["faces"] = shown
        return out

    def add_component(self, source: str, name: str | None = None, count: int = 1, ground: bool = False,
                      at: list[float] | None = None, rotate: list[float] | None = None) -> dict[str, Any]:
        """Add instance(s) of a part or bought component to assembly.py (created if missing)."""
        with self._lock:
            known = set(self.results) or {p.name for p in self.project.parts} | {c.name for c in self.project.components}
            if source not in known:
                raise self._error(f"no part or component named {source!r}")
            if name is not None and not NAME_RE.match(name):
                raise self._error(f"invalid instance name {name!r}")
            count = int(count)
            if count < 1 or count > 100:
                raise self._error("count must be 1..100")
            text = self._source_text()
            first = not self.has_assembly() or not any(s.kind == "add" for s in src.statements(text))
            if _moved(at, rotate) and not (ground or first and count == 1):
                raise self._error(position_refused(name or source, at, rotate))
            names, code = [], []
            used = {s.name for s in src.statements(text)}
            for k in range(count):
                base = name or source
                if count > 1:
                    base = f"{name or source}_{k + 1}"
                n = base
                i = 1
                while n in used:
                    n = f"{base}_{i}"
                    i += 1
                used.add(n)
                line = src.add_code(n, source, ground=(ground or first) and k == 0, at=at, rotate=rotate)
                text = src.insert(text, line, "add")
                names.append(n)
                code.append(line)
            self._write(text, f"add {', '.join(names)}")
            return self._result(names, code)

    def add_joint(self, type: str, a: Any, b: Any, name: str | None = None, angle: float | None = None,  # noqa: A002
                  position: float | None = None, angles: list[float] | None = None, limits: Any = None,
                  angle_limits: list[float] | None = None, position_limits: list[float] | None = None,
                  offset: Any = None, offset_rotate: list[float] | None = None,
                  flip: bool | None = None, join: Any = None) -> dict[str, Any]:
        """Connect two components with a joint (rigid, revolute, linear, cylindrical or ball). A
        rigid joint needs ``join``: how the two are held (fastened, clamped, welded or pressed)."""
        if type not in JOINT_TYPES:
            raise self._error(f"type must be one of {', '.join(JOINT_TYPES)}")
        with self._lock:
            ra, rb = self._ref(a, what="side a"), self._ref(b, what="side b")
            if ra["instance"] == rb["instance"]:
                raise self._error("both sides are on the same component; a joint connects two components")
            name = name or self._unique(f"{rb['instance']}_{type}")
            if name in self._names():
                raise self._error(f"the name {name!r} is already used in assembly.py")
            if join is not None and type != "rigid":
                raise self._error(f"join is for rigid joints; a {type} joint moves")
            jn = self._join(join, ra, rb, required=type == "rigid")
            values, lims = self._values(type, angle, position, angles), self._limits(type, limits, angle_limits,
                                                                                    position_limits)
            line = src.joint_code(type, name, ra, rb, join=jn, values=values, limits=lims, offset=offset,
                                  offset_rotate=offset_rotate, flip=flip)
            text = src.insert(self._source_text(), line, "joint")
            self._refuse_position_joint(text, name)
            self._write(text, f"add {type} joint {name}")
            out = self._result([name], [line])
            out["joint"] = next((j for j in out.get("joints", []) if j["name"] == name), None)
            return out

    @staticmethod
    def _values(joint_type: str, angle, position, angles) -> dict[str, Any]:
        values: dict[str, Any] = {}
        if angle is not None and joint_type in ("revolute", "cylindrical"):
            values["angle"] = float(angle)
        if position is not None and joint_type in ("linear", "cylindrical"):
            values["position"] = float(position)
        if angles is not None and joint_type == "ball":
            values.update(zip(("rx", "ry", "rz"), (float(v) for v in angles), strict=True))
        return values

    @staticmethod
    def _limits(joint_type: str, limits, angle_limits, position_limits) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if joint_type == "revolute" and limits is not None:
            out["angle"] = limits
        elif joint_type == "linear" and limits is not None:
            out["position"] = limits
        elif joint_type == "cylindrical":
            if angle_limits is not None:
                out["angle"] = angle_limits
            if position_limits is not None:
                out["position"] = position_limits
        elif joint_type == "ball" and limits is not None:
            out["angles"] = limits
        return out

    def edit_joint(self, name: str, type: str | None = None, a: Any = None, b: Any = None,  # noqa: A002
                   angle: float | None = None, position: float | None = None, angles: list[float] | None = None,
                   limits: Any = None, angle_limits: list[float] | None = None,
                   position_limits: list[float] | None = None, offset: Any = None,
                   offset_rotate: list[float] | None = None, flip: bool | None = None,
                   join: Any = None) -> dict[str, Any]:
        """Change a joint: its type, sides, values, limits, offset, flip or (rigid) join."""
        import ast

        with self._lock:
            text = self._source_text()
            stmt = src.find(text, name)
            if stmt is None or stmt.kind != "joint":
                raise self._error(f"assembly.py has no joint named {name!r}")
            if stmt.method == "fasten" and (type or a or b or join is not None):
                raise self._error("a fasten joint changes with fasten(); remove it and fasten again")
            new_type = type or stmt.method
            if new_type not in JOINT_TYPES and new_type != "fasten":
                raise self._error(f"type must be one of {', '.join(JOINT_TYPES)}")
            if join is not None and new_type != "rigid":
                raise self._error(f"join is for rigid joints; {name} is {new_type}")
            jn = None
            if new_type == "rigid" and (join is not None or stmt.method != "rigid" or a is not None or b is not None):
                sa, sb = src.joint_sides(stmt)
                ra = self._ref(a, what="side a") if a is not None else {"instance": sa}
                rb = self._ref(b, what="side b") if b is not None else {"instance": sb}
                had = src.join_of(stmt) if stmt.method == "rigid" else None
                jn = self._join(join, ra, rb, required=had is None)
            if type is not None or a is not None or b is not None:
                def piece(node: ast.AST) -> str:
                    s0 = ast.get_source_segment(text, node)
                    if s0 is None:
                        raise self._error(f"could not read joint {name!r} from assembly.py")
                    return s0

                a_code = src.ref_code(self._ref(a, what="side a")) if a is not None else piece(stmt.call.args[1])
                b_code = src.ref_code(self._ref(b, what="side b")) if b is not None else piece(stmt.call.args[2])
                keep = {k.arg: piece(k.value) for k in stmt.call.keywords
                        if k.arg in ("offset", "offset_rotate", "flip") or (new_type == stmt.method)}
                kw = src.joint_kwargs(new_type, values=self._values(new_type, angle, position, angles),
                                      limits=self._limits(new_type, limits, angle_limits, position_limits),
                                      offset=offset, offset_rotate=offset_rotate, flip=flip)
                keep.update(kw)
                if jn is not None:
                    keep = {"join": src.join_code(jn), **{k: v for k, v in keep.items() if k != "join"}}
                args = [src.q(name), a_code, b_code] + [f"{k}={v}" for k, v in keep.items()]
                text = src.replace(text, name, f"{src.VAR}.{new_type}({', '.join(args)})")
            else:
                kw = src.joint_kwargs(new_type, values=self._values(new_type, angle, position, angles),
                                      limits=self._limits(new_type, limits, angle_limits, position_limits),
                                      offset=offset, offset_rotate=offset_rotate, flip=flip)
                if jn is not None:
                    kw["join"] = src.join_code(jn)
                if not kw:
                    raise self._error("edit_joint: nothing to change")
                text = src.set_kwargs(text, name, kw)
            self._refuse_position_joint(text, name)
            self._write(text, f"edit joint {name}")
            new = src.find(text, name)
            return self._result([name], [text[new.start:new.end]] if new else [])

    def _refuse_position_joint(self, text: str, name: str) -> None:
        """A rigid joint from one component's origin to another's with only an offset is a position dressed as a joint
        (no face, frame or edge says where): refused like a position."""
        stmt = src.find(text, name)
        if stmt is None or stmt.method != "rigid" or len(stmt.call.args) < 3:
            return
        if not all(src.is_origin(node) for node in stmt.call.args[1:3]):
            return
        kw = {k.arg: k.value for k in stmt.call.keywords}
        moved = [src.literal(kw[k]) for k in ("offset", "offset_rotate") if k in kw]
        if any(_moved(v) for v in moved):
            b = src.joint_sides(stmt)[1] or src.literal(stmt.call.args[2])
            raise self._error(f"{name}: a rigid joint from one component's origin to another's with only an offset is "
                              f"a position, not a joint. Join {b} by a face, frame or edge that holds it "
                              "(joint_frames lists them), or, if nothing can hold it yet, ask the user: "
                              "ask_position(component, at, rotate, why), then fix_position once they allow it.")

    # ------------------------------------------------------------- positions
    def fix_position(self, component: str, at: list[float] | None = None, rotate: list[float] | None = None,
                     release: bool = False) -> dict[str, Any]:
        """Hold a component at a position in the world instead of by a joint (``fixed=True``): only a position the user
        allowed (ask_position, their Allow). ``release=True`` takes the position away: it floats until a joint
        places it."""
        with self._lock:
            text = self._source_text()
            stmt = src.find(text, component)
            if stmt is None or stmt.kind != "add":
                raise self._error(f"assembly.py has no component named {component!r}: add_component first, without "
                                  "a position")
            kw = {k.arg: k.value for k in stmt.call.keywords}
            if src.literal(kw.get("ground")) is True:
                raise self._error(f"{component} is the grounded component: it is fixed already")
            source = src.literal(stmt.call.args[1]) if len(stmt.call.args) > 1 else None
            if release:
                line = src.add_code(component, source)
                title = f"release {component}'s position"
            else:
                at, rotate = _vec3(at, "at"), _vec3(rotate, "rotate")
                grants = self.position_grants() if callable(self.position_grants) else None
                if grants is not None:
                    grant = grants.get(component)
                    if grant is None:
                        raise self._error(f"the user has not allowed a position for {component}. "
                                          + position_refused(component, at, rotate))
                    if not (_same(grant.get("at"), at) and _same(grant.get("rotate"), rotate)):
                        raise self._error(f"the user allowed {component} at {_fmt(grant.get('at'))}, rotate "
                                          f"{_fmt(grant.get('rotate'))}, not at {_fmt(at)}, rotate {_fmt(rotate)}: "
                                          "use the position they allowed, or ask_position again")
                line = src.add_code(component, source, at=at, rotate=rotate, fixed=True)
                title = f"fix {component} at {_fmt(at)}"
            text = src.replace(text, component, line)
            self._write(text, title)
            return self._result([component], [line])

    def set_joint_value(self, name: str, value: Any = None, angle: float | None = None,
                        position: float | None = None, angles: list[float] | None = None) -> dict[str, Any]:
        """Set a joint's value: angle (deg) for revolute, position (mm) for linear, both for
        cylindrical, angles (rx, ry, rz) for ball. ``value`` is the single value of a 1-DOF joint."""
        asm = self._solved()
        j = next((j for j in asm["joints"] if j["name"] == name), None)
        if j is None:
            raise self._error(f"no joint named {name!r}")
        t = j["type"]
        if value is not None:
            if t == "revolute":
                angle = value
            elif t == "linear":
                position = value
            elif t == "ball":
                angles = value
            elif t == "cylindrical" and isinstance(value, dict):
                angle, position = value.get("angle", angle), value.get("position", position)
            elif t == "cylindrical" and isinstance(value, (list, tuple)):
                angle, position = value
            else:
                raise self._error(f"{name} is {t}; give angle and/or position")
        if t == "rigid":
            raise self._error(f"{name} is rigid; it has no value")
        values = self._values(t, angle, position, angles)
        if not values:
            raise self._error(f"give the {t} joint's {'angle' if t == 'revolute' else 'position' if t == 'linear' else 'values'}")
        for key, v in values.items():
            lo, hi = j["limits"].get(key, (-1e18, 1e18))
            if not lo - 1e-9 <= v <= hi + 1e-9:
                raise self._error(f"{name}: {key} {v:g} is outside its limits {lo:g}..{hi:g}")
        return self.edit_joint(name, angle=values.get("angle"), position=values.get("position"),
                               angles=[values[k] for k in ("rx", "ry", "rz")] if t == "ball" else None)

    def remove(self, name: str | list[str]) -> dict[str, Any]:
        """Remove an instance (and the joints, dimensions and constraints that reference it), a joint, a reference
        point, axis, plane or line (and the dimensions and constraints to it), a dimension or a constraint from
        assembly.py. Several names (a chain of lines) go in one undoable step."""
        names = [name] if isinstance(name, str) else list(name)
        with self._lock:
            text = self._source_text()
            removed: list[str] = []
            added: set[str] = set()
            for n in names:
                stmt = src.find(text, n)
                if stmt is None:
                    raise self._error(f"assembly.py has no instance, joint, reference, dimension or constraint named "
                                      f"{n!r}")
                if n not in removed:
                    removed.append(n)
                if stmt.kind == "add":
                    added.add(n)
            # what references a removed instance or reference goes too, and so on: a reference placed on a removed
            # part's face or on a removed reference plane, and the dimensions and constraints to it
            i = 0
            while i < len(removed):
                n = removed[i]
                i += 1
                stmt = src.find(text, n)
                if stmt is not None and stmt.kind in ("add", "reference"):
                    for s in src.statements(text):
                        if (s.kind in ("joint", "annotation", "reference") and s.name != n and src.references(s, n)
                                and s.name not in removed):
                            removed.append(s.name)
            for n in removed:
                text = src.remove(text, n)
            if added:
                text = self._drop_from_joins(text, added)
            self._write(text, f"remove {', '.join(removed)}")
            return self._result(removed, [])

    def fasten(self, screw: str, hole: Any, seat: Any = None, name: str | None = None,
               depth: float = 0.0, holds: str | None = None) -> dict[str, Any]:
        """Put a screw into a hole: screw axis on the hole axis, head seated on the face around it.
        ``screw`` is a screw instance, or a screw component (a new instance is added). The screw
        joins the fastened rigid joint it holds: ``holds`` (that joint's name), or the one
        fastened rigid joint on the hole's component."""
        with self._lock:
            asm = self._solved()
            names = {i["name"] for i in asm["instances"]}
            added = []
            text = self._source_text()
            if screw not in names:
                if screw not in self.results:
                    raise self._error(f"no screw instance or component named {screw!r}")
                n = 1
                while f"{screw}_{n}" in self._names():
                    n += 1
                inst_name = f"{screw}_{n}"
                text = src.insert(text, src.add_code(inst_name, screw), "add")
                added.append(inst_name)
                source, screw = screw, inst_name
            else:
                source = next(i["source"] for i in asm["instances"] if i["name"] == screw)
            frames = (self.results.get(source) or {}).get("frames") or {}
            if "head" not in frames:
                raise self._error(f"{screw} has no 'head' frame; fasten works with library screws and bolts "
                                  "(or a part with FRAMES['head'])")
            rh = self._ref(hole, what="hole")
            if rh["kind"] not in ("face", "edge"):
                raise self._error("hole must be a cylindrical face or circular edge")
            rs = self._ref(seat, what="seat") if seat is not None else None
            jname = name or f"fasten_{screw}"
            if jname in {s.name for s in src.statements(text)}:
                raise self._error(f"the name {jname!r} is already used in assembly.py")
            line = src.fasten_code(screw, rh, rs, jname, depth)
            text = src.insert(text, line, "joint")
            title = f"fasten {screw} in {rh['instance']}"
            text, held, tx = self._hold(text, screw, rh["instance"], holds, title)
            self._write(text, title, tx=tx)
            out = self._result(added + [jname] + ([held] if held else []), [line])
            out["holds"] = held
            if held is None:
                out["note"] = ("no fastened rigid joint on " + rh["instance"] + " took this screw; give holds=<the "
                               "rigid joint it holds> (or set that joint's join to fastened)")
            return out

    def check_assembly(self, motion: bool = True) -> dict[str, Any]:
        """Run every assembly check: DOF per joint and in total, floating components, loop
        consistency, interference at the current pose and sampled over each joint's motion."""
        self._solved()
        self.solve(motion=motion)
        asm = self._solved()
        by_rule: dict[str, list[dict[str, Any]]] = {}
        for f in asm["findings"]:
            by_rule.setdefault(f["rule"], []).append(
                {k: f[k] for k in ("severity", "message", "measured", "unit", "joint", "components", "value")
                 if k in f} | ({"refs": [r["id"] for r in f.get("refs", [])][:8]} if f.get("refs") else {}))
        return {
            "dof": asm["dof"]["total"],
            "dof_per_joint": {j["name"]: {"type": j["type"], "dof": j["dof"], "status": j["status"]}
                              for j in asm["joints"]},
            "floating": asm["floating"],
            "holds": holds_of(asm),  # what holds each floating one, in the model tree's words (holds.py)
            "loops": [{"joint": n, **(next(j for j in asm["joints"] if j["name"] == n).get("loop") or {})}
                      for n in asm["loops"]],
            **annotation_summary(asm),
            "interference": by_rule.get("assembly.interference", []),
            "motion_interference": by_rule.get("assembly.motion_interference", []),
            "motion": asm.get("motion", []),
            "errors": [f for rule, fs in by_rule.items() for f in fs if f["severity"] == "error"
                       and rule not in ("assembly.interference", "assembly.motion_interference")],
            "summary": asm["summary"],
            "seconds": asm.get("seconds"),
        }

    # -------------------------------------------------------- dimensions and constraints
    def measure(self, queries: list[dict[str, Any]]) -> dict[str, Any]:
        """Measure against the current solve. A bad ref only fails its own row."""
        from ..service import ServiceError

        if not queries:
            raise ServiceError("measure needs at least one query with a and optionally b and kind")
        with self._lock:
            self._solved()
            rows = []
            for query in queries:
                try:
                    if "a" not in query or query.keys() - {"a", "b", "kind"}:
                        raise ServiceError("expected a, optional b and optional kind")
                    refs = [self._ref(query["a"], what="ref a")]
                    if query.get("b") is not None:
                        refs.append(self._ref(query["b"], what="ref b"))
                    rows.append({"refs": refs, "kind": query.get("kind")})
                except (ServiceError, TypeError, ValueError) as exc:
                    rows.append({"status": "error", "error": str(exc)})
            return self.kernel.measure(self.root, rows)

    def add_dimension(self, name: str, a: Any, b: Any = None, kind: str | None = None, value: float | None = None,
                      tol: float | None = None, at: Any = None, direct: bool = False) -> dict[str, Any]:
        """Add (or, under the name of an existing one, replace) a dimension in assembly.py: the distance or angle
        between two refs, or the diameter or radius of one round face or edge. ``value`` makes it a target the
        design must hold within ``tol``; ``at`` (x, y, z in the first ref's component's coordinates) is where the
        viewport draws its value (the Dimension tool's placement). Returns what it measures. ``direct``: the user's
        own add (no agent), refused too when the components it would move cannot move so it holds."""
        with self._lock:
            refs = [self._ref(a, what="ref a")] + ([self._ref(b, what="ref b")] if b is not None else [])
            try:
                line = src.dimension_code(name, refs, kind, value, tol, at)
            except src.SourceError as exc:
                raise self._error(str(exc)) from exc
            text = self._annotation_text(name, line)
            self._write(text, f"dimension {name}", check=lambda asm: _refused(asm, name, "dimensions", direct))
            return self._annotation_result(name, line, "dimensions")

    def add_constraint(self, name: str, kind: str, a: Any, b: Any, tol: float | None = None,
                       about: Any = None, direct: bool = False) -> dict[str, Any]:
        """Add (or replace) a constraint in assembly.py: ``a`` and ``b`` parallel, perpendicular, coaxial,
        coincident, midpoint, equal, or symmetric ``about`` a plane, axis or line. The viewport draws its symbol;
        every solve checks it, moving the references and the components with freedom left so it holds. Returns
        whether it holds. ``direct``: as for add_dimension."""
        with self._lock:
            ra, rb = self._ref(a, what="ref a"), self._ref(b, what="ref b")
            rm = self._ref(about, what="ref about") if about is not None else None
            try:
                line = src.constraint_code(name, kind, ra, rb, tol, about=rm)
            except src.SourceError as exc:
                raise self._error(str(exc)) from exc
            text = self._annotation_text(name, line)
            self._write(text, f"constraint {name}", check=lambda asm: _refused(asm, name, "constraints", direct))
            return self._annotation_result(name, line, "constraints")

    def set_dimension(self, name: str, value: float | None = None, tol: float | None = None,
                      variable: bool = False) -> dict[str, Any]:
        """Make a dimension driving or variable, or give it a new target. Driving (the default): ``value`` (or, without
        one, what it measures now) is a target the design must hold within ``tol`` (``assembly.constraint`` fails
        when a change breaks it). ``variable=True`` drops the target: a variable dimension only measures, for
        display."""
        with self._lock:
            if not self.has_assembly():
                raise self._error("the project has no assembly.py")
            text = self._source_text()
            stmt = src.find(text, name)
            if stmt is None or stmt.method != "dimension":
                raise self._error(f"assembly.py has no dimension named {name!r}")
            if value is not None and not (isinstance(value, (int, float)) and math.isfinite(value)):
                raise self._error(f"value must be a number, got {value!r}")
            if tol is not None and not (isinstance(tol, (int, float)) and tol >= 0):
                raise self._error(f"tol must be a number >= 0, got {tol!r}")
            if variable:
                kw: dict[str, str | None] = {"value": None, "tol": None}
            else:
                if value is None:
                    found = next((d for d in ((self.assembly or {}).get("annotations") or {}).get("dimensions", [])
                                  if d["name"] == name), None)
                    if not found or found.get("value") is None:
                        raise self._error(f"dimension {name!r} has no measured value to hold: give value")
                    value = round(found["value"], 4)
                kw = {"value": src.num(value)}
                if tol is not None:
                    kw["tol"] = src.num(tol)
            new = src.set_kwargs(text, name, kw)
            what = "variable" if variable else f"driving {value:g}"
            self._write(new, f"dimension {name} {what}", check=lambda asm: _refused(asm, name, "dimensions"))
            line = src.find(self._source_text(), name)
            return self._annotation_result(name, self._source_text()[line.start:line.end] if line else "", "dimensions")

    def place_dimension(self, name: str, at: Any) -> dict[str, Any]:
        """Move where dimension ``name``'s value is drawn (a drag of its tag in the viewport): ``at``, x, y, z in its
        first ref's component's coordinates. One undoable step; nothing it measures changes."""
        with self._lock:
            if not self.has_assembly():
                raise self._error("the project has no assembly.py")
            text = self._source_text()
            stmt = src.find(text, name)
            if stmt is None or stmt.method != "dimension":
                raise self._error(f"assembly.py has no dimension named {name!r}")
            try:
                new = src.set_kwargs(text, name, {"at": src.point_code(at)})
            except src.SourceError as exc:
                raise self._error(str(exc)) from exc
            self._write(new, f"move dimension {name}", check=lambda asm: _refused(asm, name, "dimensions"))
            line = src.find(self._source_text(), name)
            return self._annotation_result(name, self._source_text()[line.start:line.end] if line else "", "dimensions")

    # ------------------------------------------------------------ Ctrl-drag
    def drag_start(self, instance: str, grab: list[float]) -> dict[str, Any]:
        """The user's Ctrl-press on ``instance`` at ``grab`` (a world point on it): a drag through its degrees of
        freedom starts in the kernel (``assembly/drag.py``). Its DOF left, or an error when it cannot move."""
        from ..kernel.client import KernelError

        try:
            return self.kernel.drag_start(self.root, instance, grab)
        except KernelError as exc:
            raise self._error(str(exc).removeprefix("DragError: ")) from exc

    def drag_move(self, origin: list[float], direction: list[float]) -> dict[str, Any]:
        """The cursor's line of sight during a drag: the components the pull moved and where (placement lists)."""
        from ..kernel.client import KernelError

        try:
            return self.kernel.drag_move(origin, direction)
        except KernelError as exc:
            raise self._error(str(exc).removeprefix("DragError: ")) from exc

    def drag_end(self, keep: bool = True) -> dict[str, Any]:
        """The drag's release: with ``keep``, where it left the components is written into assembly.py (each floating
        root's ``at`` and ``rotate``, each joint's values) as one undoable step, without the agent (decided with Faraz
        on 2026-12-08, Q3 B of "Component DOF and Ctrl-drag"). Returns what changed."""
        from ..kernel.client import KernelError

        try:
            out = self.kernel.drag_end()
        except KernelError as exc:
            raise self._error(str(exc)) from exc
        if not keep or not (out.get("poses") or out.get("joints")):
            return {**out, "written": False}
        with self._lock:
            text = self._source_text()
            for name, p in out["poses"].items():
                at = [round(float(v), 3) + 0.0 for v in p["at"]]
                rotate = [round(float(v), 3) + 0.0 for v in p["rotate"]]
                text = src.set_kwargs(text, name, {"at": src.vec(at) if any(at) else None,
                                                   "rotate": src.vec(rotate) if any(rotate) else None})
            for name, values in out["joints"].items():
                stmt = src.find(text, name)
                if stmt is None or stmt.kind != "joint":
                    continue
                text = src.set_kwargs(text, name, src.joint_kwargs(stmt.method, values=values))
            self._write(text, f"drag {out.get('instance', 'component')}")
        return {**out, "written": True}

    def rename_annotation(self, name: str, new_name: str) -> dict[str, Any]:
        """Rename a dimension, constraint or reference point, axis or plane in assembly.py (a reference's dimensions
        and constraints follow it)."""
        with self._lock:
            if not NAME_RE.match(new_name or ""):
                raise self._error(f"invalid name {new_name!r}: lowercase letters, digits and _, starting with a letter")
            if not self.has_assembly():
                raise self._error("the project has no assembly.py")
            text = self._source_text()
            if new_name != name and src.find(text, new_name) is not None:
                raise self._error(f"the name {new_name!r} is already used in assembly.py")
            try:
                new = src.rename(text, name, new_name)
            except src.SourceError as exc:
                raise self._error(str(exc)) from exc
            from .references import BUILTIN

            if new_name in BUILTIN and src.find(text, name).kind == "reference":
                raise self._error(f"{new_name!r} is a built-in reference's name (the primary planes and the origin); "
                                  "choose another")
            self._write(new, f"rename {name} to {new_name}")
            stmt = src.find(new, new_name)
            table = ("references" if stmt.kind == "reference" else "dimensions" if stmt.method == "dimension"
                     else "constraints")
            stmt = src.find(self._source_text(), new_name)
            return self._annotation_result(new_name, self._source_text()[stmt.start:stmt.end], table)

    def rename_datum(self, part: str, name: str, new_name: str) -> dict[str, Any]:
        """Rename datum ``name`` of ``part`` (its DATUMS entry in parts/<part>.py, or a component's [datums]) when no
        joint, dimension or constraint uses it. One undoable step; the part is rebuilt."""
        if not NAME_RE.match(new_name or ""):
            raise self._error(f"invalid name {new_name!r}: lowercase letters, digits and _, starting with a letter")
        return self._edit_datum(part, name, new_name)

    def remove_datum(self, part: str, name: str) -> dict[str, Any]:
        """Remove datum ``name`` of ``part`` (its DATUMS entry, or a component's [datums]) when no joint, dimension
        or constraint uses it. One undoable step; the part is rebuilt."""
        return self._edit_datum(part, name, None)

    def _edit_datum(self, part: str, name: str, new_name: str | None) -> dict[str, Any]:
        from ..project import load_project
        from . import datums

        with self._lock:
            self.project = load_project(self.root)
            if self.has_assembly():
                used = datums.users(self._source_text(), part, name)
                if used:
                    raise self._error(f"datum {name!r} of {part} is used by {', '.join(used)} in assembly.py: only a "
                                      f"datum nothing uses is {'renamed' if new_name else 'removed'} this way")
            comp = next((c for c in self.project.components if c.name == part), None)
            path = (comp.path / "component.toml") if comp is not None else self.project.part_path(part)
            if not path.is_file():
                raise self._error(f"no part or component named {part!r}")
            where = f"components/{part}/component.toml" if comp is not None else f"parts/{part}.py"
            text = path.read_text(encoding="utf-8")
            try:
                if comp is not None:
                    taken = set(datums._table(text)) | set(comp.source.frames if comp.source else ())
                    new = (datums.rename_in_toml(text, name, new_name) if new_name
                           else datums.remove_from_toml(text, name))
                else:
                    taken = set(datums.part_datums(text) or [])
                    new = (datums.rename_in_part(text, name, new_name) if new_name
                           else datums.remove_from_part(text, name))
            except datums.DatumError as exc:
                raise self._error(f"{where}: {exc}") from exc
            if new_name and new_name != name and new_name in taken:
                raise self._error(f"{part} already has a datum or frame named {new_name!r}")
            title = f"rename datum {name} of {part} to {new_name}" if new_name else f"remove datum {name} of {part}"
            tx = self.history.transaction(title, kind="component" if comp is not None else "part")
            tx.write(path, new)
            out = self.regen([] if comp is not None else [part], components=[part] if comp is not None else None)
            item = self.results.get(part)
            if item is None or not item.get("ok"):
                tx.rollback()
                self.regen([] if comp is not None else [part], components=[part] if comp is not None else None)
                raise self._error(f"the change was undone: {(item or {}).get('error', f'{part} did not build')}")
            tx.commit()
            return {"part": part, "datum": new_name or name, "renamed_from": name if new_name else None,
                    "removed": new_name is None, "file": where, "seconds": out.get("seconds")}

    def _on(self, on: Any) -> str | dict[str, Any]:
        """The plane a reference is placed on: a primary plane's name (``top``, ``front``, ``right``), a part's flat
        face (``bracket/face/7``, or a selection dict), a part's plane datum (``arm/datum/centre``) or a reference
        plane of the assembly (``ref:plane_1``, or its bare name)."""
        from .references import PRIMARY, GeometryError, on_value

        if isinstance(on, str) and on.lower() in PRIMARY:
            return on.lower()
        if isinstance(on, str) and on.startswith("ref:") and on[4:].lower() in PRIMARY:
            return on[4:].lower()
        if isinstance(on, str) and "/" not in on and not on.startswith("ref:"):
            on = f"ref:{on}"
        ref = self._ref(on, what="ref on")
        if ref.get("kind") == "face" and (ref.get("signature") or {}).get("type") not in (None, "plane"):
            raise self._error(f"on: {ref['instance']} face {ref.get('index')} is not flat; a reference goes on a flat "
                              "face, a plane datum or a plane")
        if ref.get("kind") == "frame":
            fr = ((self.results.get(self._source_of(ref["instance"])) or {}).get("frames") or {}).get(ref["name"])
            if fr is not None and fr.get("kind") != "plane":
                raise self._error(f"on: {ref['instance']}'s {ref['name']} is a{'n' if fr.get('kind') == 'axis' else ''} "
                                  f"{fr.get('kind')}, not a plane")
        if ref.get("kind") == "reference":
            known = {r["name"]: r for r in ((self._solved().get("annotations") or {}).get("references") or [])}
            if (known.get(ref["name"]) or {}).get("kind") != "plane":
                raise self._error(f"on: ref:{ref['name']} is not a reference plane")
        try:
            return on_value(ref)
        except GeometryError as exc:
            raise self._error(str(exc)) from exc

    def _source_of(self, instance: str) -> str | None:
        asm = self._solved()
        return next((i["source"] for i in asm.get("instances", []) if i["name"] == instance), None)

    def add_reference(self, name: str | None, kind: str, on: Any, near: Any = None, along: str | None = None,
                      about: str | None = None, joins: Any = None) -> dict[str, Any]:
        """Add (or, under the name of an existing one, replace) a reference point, axis, plane or line of the
        assembly, placed on the plane ``on`` and left floating: a primary plane (top XY, front XZ, right YZ), a part's
        flat face (``"bracket/face/7"``: it follows the face), a part's plane datum (``"arm/datum/centre"``) or a
        reference plane (``"ref:plane_1"``). A point on it, an axis square to it (``along="normal"``) or in it
        (``along`` one of its axes: a primary plane's or a face parallel to one ``x``/``y``/``z``, a slanted face's
        ``u``, along its longest straight edge, or ``v``, across it), a plane parallel to it (or tilting ``about`` one
        of its axes), a line (a segment) on it; ``near`` is (u, v) on it. ``near`` is only where it starts; the driving
        dimensions and constraints on it place it (the kernel solves them on every change). It never changes a part;
        dimensions and constraints measure to it as ``ref:<name>`` (a line's ends ``ref:<name>/start``, ``/mid``,
        ``/end``). A project with no assembly.py yet (no part added) gets one: references and dimensions start before
        any part. With no ``name`` it gets the next id of its kind (``point_3``), which reads as unnamed. ``joins``
        holds it coincident with each ref there (a point on a point, axis, plane, edge or face; an axis through a point,
        or lying in a plane or along an axis), as the Point and Axis tools' snaps do: one undoable step, undone whole
        when a join cannot be measured or over-defines it. A join may name another constraint instead,
        ``{"constraint": "coaxial" | "coincident" | "parallel" | "perpendicular", "to": ref}``, or
        ``{"constraint": "symmetric", "between": [ref, ref]}`` (the two mirrored about this one).

        An axis made from geometry has no plane (``on=None``): ``near`` = [[x, y, z], [dx, dy, dz]], a point and its
        direction in world coordinates (4 free), and ``joins`` hold it there, as the Axis tool writes it: coaxial with
        a round face; coincident with a straight edge; coincident with two circles' centres; parallel to one of two
        parallel edges and symmetric between them; through a point (coincident) and parallel to an edge or axis, or
        perpendicular to a flat face or plane."""
        from .references import BUILTIN

        with self._lock:
            if not name:
                text = self._source_text()
                name = _next_name(kind if kind in ("point", "axis", "plane", "line") else "reference",
                                  {st.name for st in src.statements(text)} | set(BUILTIN))
            if name in BUILTIN:
                raise self._error(f"{name!r} is a built-in reference's name (the primary planes and the origin); "
                                  "choose another")
            if on is None and kind != "axis":
                raise self._error(f"{kind}: on, its plane, is needed (only an axis made from geometry has none)")
            on = None if on is None else self._on(on)
            if isinstance(on, dict) and on.get("kind") == "reference" and on.get("name") == name:
                raise self._error(f"{name!r} cannot be placed on itself")
            try:
                line = src.reference_code(name, kind, on, near, along, about)
            except src.SourceError as exc:
                raise self._error(str(exc)) from exc
            if not NAME_RE.match(name or ""):
                raise self._error(f"invalid name {name!r}: lowercase letters, digits and _, starting with a letter")
            text = self._source_text()  # a new assembly.py when the project has none yet
            stmt = src.find(text, name)
            if stmt is not None and stmt.kind != "reference":
                raise self._error(f"the name {name!r} is already used in assembly.py by {stmt.method}")
            text = src.replace(text, name, line) if stmt is not None else src.insert(text, line, "reference")
            if joins is not None and not isinstance(joins, (list, tuple)):
                raise self._error(f"joins: a list of refs to hold it coincident with, got {joins!r}")
            taken = {st.name for st in src.statements(text)} | set(BUILTIN)
            constraints, code = [], [line]
            me = {"instance": "", "kind": "reference", "name": name}
            for to in joins or []:
                kind_of = to.get("constraint") if isinstance(to, dict) and "constraint" in to else "coincident"
                if kind_of not in ("coincident", "coaxial", "parallel", "perpendicular", "symmetric"):
                    raise self._error(f"joins: a join's constraint is coincident, coaxial, parallel, perpendicular or "
                                      f"symmetric, got {kind_of!r}")
                cname = _next_name(kind_of, taken)
                taken.add(cname)
                try:
                    if kind_of == "symmetric":
                        pair = to.get("between")
                        if not (isinstance(pair, (list, tuple)) and len(pair) == 2):
                            raise self._error("joins: symmetric needs between, the two refs mirrored about it")
                        c = src.constraint_code(cname, "symmetric", self._ref(pair[0], what="ref to join"),
                                                self._ref(pair[1], what="ref to join"), about=me)
                    else:
                        target = to["to"] if isinstance(to, dict) and "constraint" in to else to
                        c = src.constraint_code(cname, kind_of, me, self._ref(target, what="ref to join"))
                except src.SourceError as exc:
                    raise self._error(str(exc)) from exc
                text = src.insert(text, c, "annotation")
                constraints.append(cname)
                code.append(c)

            def refused(asm: dict[str, Any]) -> str | None:
                for c in constraints:
                    problem = _refused(asm, c, "constraints")
                    if problem:
                        return f"{c}: {problem}"
                return None

            self._write(text, f"{kind} {name}", check=refused if constraints else None)
            asm = self.assembly or {}
            found = next((x for x in (asm.get("annotations") or {}).get("references", []) if x["name"] == name), None)
            return {"changed": [name, *constraints], "code": code, "reference": found, "constraints": constraints,
                    "name": name, "summary": asm.get("summary")}

    def add_polyline(self, on: Any, points: Any, joins: Any = None, names: Any = None) -> dict[str, Any]:
        """Add a chain of reference lines on the plane ``on`` (a primary plane, a part's flat face, a plane datum or a
        reference plane, as add_reference takes it), as the Line tool draws it: ``points`` are its
        vertices [u, v] in order, one line from each to the next (``line_1``, ``line_2``... unless ``names``), each
        end joined to the next line's start by a coincident constraint, as in a sketch. ``joins`` adds more: each
        ``{"at": i, "to": ref}`` holds vertex ``i`` coincident with ``ref`` (a part's edge, face or vertex, a datum,
        another reference or a line's end), or with this chain's own vertex ``{"vertex": j}`` (closing it). Every
        line floats on its plane as add_reference's does; one undoable step, undone whole when a join cannot be
        measured."""
        from .references import BUILTIN, on_label

        with self._lock:
            on = self._on(on)
            if not isinstance(points, (list, tuple)) or len(points) < 2:
                raise self._error("points: a chain needs at least two vertices [u, v]")
            pts = []
            for p in points:
                if not (isinstance(p, (list, tuple)) and len(p) == 2
                        and all(isinstance(v, (int, float)) and math.isfinite(v) for v in p)):
                    raise self._error(f"points: each vertex is [u, v] on the plane, got {p!r}")
                pts.append((float(p[0]), float(p[1])))
            if any(math.dist(a, b) < 1e-6 for a, b in zip(pts, pts[1:], strict=False)):
                raise self._error("points: two vertices in a row are the same point (a line has length)")
            text = self._source_text()
            used = {s.name for s in src.statements(text)} | set(BUILTIN)
            count = len(pts) - 1
            if names is None:
                names = []
                for _ in range(count):
                    names.append(_next_name("line", used | set(names)))
            if not (isinstance(names, (list, tuple)) and len(names) == count):
                raise self._error(f"names: one per line, {count}, got {names!r}")
            for n in names:
                if not isinstance(n, str) or not NAME_RE.match(n):
                    raise self._error(f"invalid name {n!r}: lowercase letters, digits and _, starting with a letter")
                if n in used:
                    raise self._error(f"the name {n!r} is already used in assembly.py")
            if len(set(names)) != count:
                raise self._error("names: each line needs its own name")

            def vertex(i: Any) -> dict[str, Any]:
                if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i <= count:
                    raise self._error(f"joins: a vertex is 0 to {count}, got {i!r}")
                return {"instance": "", "kind": "reference", "name": names[0] if i == 0 else names[i - 1],
                        "at": "start" if i == 0 else "end"}

            pairs = [(vertex(i), {**vertex(i), "name": names[i], "at": "start"}) for i in range(1, count)]
            for j in joins or []:
                if not isinstance(j, dict) or "at" not in j or "to" not in j:
                    raise self._error(f"joins: each is {{\"at\": vertex, \"to\": ref}}, got {j!r}")
                to = j["to"]
                own = isinstance(to, dict) and set(to) == {"vertex"}
                other = vertex(to["vertex"]) if own else self._ref(to, what="ref to")
                pairs.append((vertex(j["at"]), other))
            lines = [src.reference_code(n, "line", on, (pts[i], pts[i + 1])) for i, n in enumerate(names)]
            for code in lines:
                text = src.insert(text, code, "reference")
            taken = used | set(names)
            constraints = []
            for a, b in pairs:
                cname = _next_name("coincident", taken)
                taken.add(cname)
                try:
                    code = src.constraint_code(cname, "coincident", a, b)
                except src.SourceError as exc:
                    raise self._error(str(exc)) from exc
                text = src.insert(text, code, "annotation")
                constraints.append(cname)
                lines.append(code)

            def refused(asm: dict[str, Any]) -> str | None:
                for c in constraints:
                    problem = _refused(asm, c, "constraints")
                    if problem:
                        return f"{c}: {problem}"
                return None

            self._write(text, f"{count} line{'s' if count > 1 else ''} on {on_label(on)}", check=refused)
            asm = self.assembly or {}
            ann = asm.get("annotations") or {}
            refs = {x["name"]: x for x in ann.get("references", []) if x["name"] in names}
            held = {x["name"]: x.get("status") for x in ann.get("constraints", []) if x["name"] in constraints}
            return {"changed": [*names, *constraints], "code": lines, "lines": names, "constraints": constraints,
                    "references": [refs.get(n) for n in names], "held": held, "summary": asm.get("summary")}

    def _annotation_text(self, name: str, line: str) -> str:
        if not NAME_RE.match(name or ""):
            raise self._error(f"invalid name {name!r}: lowercase letters, digits and _, starting with a letter")
        text = self._source_text()  # a new assembly.py when the project has none yet: its built-in references
        stmt = src.find(text, name)
        if stmt is not None and stmt.kind != "annotation":
            raise self._error(f"the name {name!r} is already used in assembly.py by {stmt.method}")
        return src.replace(text, name, line) if stmt is not None else src.insert(text, line, "annotation")

    def _annotation_result(self, name: str, line: str, table: str) -> dict[str, Any]:
        asm = self.assembly or {}
        found = next((x for x in (asm.get("annotations") or {}).get(table, []) if x["name"] == name), None)
        return {"changed": [name], "code": [line], table[:-1]: _brief(found) if found else None,
                "summary": asm.get("summary")}

    def bom_view(self, assembly: dict[str, Any] | None = None,
                 results: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
        """The BOM panel's groups (``bom.groups``) of the solved assembly (default: the project's last build), with the
        prices Gusset already has: each made part's cached live quote at OSH Cut, RMFG or Arthan, each vendor part's looked-up
        price (``vendor_lookup``'s cache). Reads files only: nothing reaches a maker or a vendor."""
        from ..makers import live
        from ..makers import registry as makers
        from ..vendors import registry as vendors

        asm = self.assembly if assembly is None else assembly
        results = self.results if results is None else results
        if not asm or not asm.get("ok"):
            return {**bom.groups([]), "error": (asm or {}).get("error") if asm else None}
        hardware = {n: hw for n, r in results.items() if (hw := (r.get("process_info") or {}).get("hardware"))}
        sizes = {n: ((r.get("metrics") or {}).get("bbox") or {}).get("size") for n, r in results.items()
                 if (r.get("provenance") or {}).get("kind") == "mock"}
        ops = {n: o for n, r in results.items() if (o := (r.get("process_info") or {}).get("second_ops"))}
        table = bom.rows(asm, hardware, sizes, ops)
        prices: dict[str, dict[str, Any]] = {}
        leads: dict[str, str] = {}
        for r in table:
            if r["kind"] == "made":
                m = makers.get(r["maker_id"])
                if m is None:
                    continue
                leads.setdefault(r["supplier"], m.lead_time)
                cached = live.read_cached(self.root, m.id, r["name"]) if m.quote == "live" else None
                if not cached or not cached.get("price"):
                    continue
                try:
                    prov = (results.get(r["name"]) or {}).get("provenance") or {}
                    stale = cached.get("hash") != self._live_spec(r["name"], m, prov, 1)["hash"]
                except Exception:  # noqa: BLE001 - the part's file is gone: its quote is old
                    stale = True
                got = bom.live_price(int(r["qty"]), cached, stale)
                if got:
                    prices[r["name"]] = got
            elif r.get("buy_pn"):
                v = vendors.get(r["buy_vendor"])
                if v is None:
                    continue
                try:
                    data = json.loads(self._vendor_cache(v, v.normalize(r["buy_pn"])).read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                got = bom.vendor_price(int(r["qty"]), {**data, "vendor_name": v.name})
                if got:
                    prices[r["name"]] = got
        return bom.groups(table, prices, leads)

    def bom_fetch_prices(self) -> dict[str, Any]:
        """The user's Get prices in the BOM panel: look up each bought part that has a vendor part number (McMaster:
        mcmaster-cli), which keeps its price in this project's vendor cache for ``bom_view``. Never an agent tool."""
        view = self.bom_view()
        wanted = sorted({(r["buy_vendor"], r["buy_pn"]) for g in view["groups"] for r in g["rows"] if r.get("buy_pn")})
        errors = []
        for vendor, pn in wanted:
            try:
                self.vendor_lookup(vendor, pn, price=True, by_agent=False)
            except Exception as exc:  # noqa: BLE001 - one part's failure is reported, the rest go on
                errors.append(f"{pn}: {exc}")
        return {"looked_up": len(wanted) - len(errors), "errors": errors}

    def export_bom(self, kind: str = "all") -> dict[str, Any]:
        """Write the bill of materials (exports/bom.csv and bom.md) from the assembly's instances."""
        if kind not in ("all", "csv", "md", "markdown"):
            raise self._error("kind must be all, csv or md")
        asm = self._solved()
        sizes = {n: ((r.get("metrics") or {}).get("bbox") or {}).get("size") for n, r in self.results.items()
                 if (r.get("provenance") or {}).get("kind") == "mock"}
        ops = {n: o for n, r in self.results.items() if (o := (r.get("process_info") or {}).get("second_ops"))}
        table = bom.rows(asm, self._hardware(), sizes, ops)
        files = bom.write(table, self.root / "exports", "bom", f"{self.project.name}: bill of materials", kind)
        out = {"rows": table, "files": [{"path": p.relative_to(self.root).as_posix(), "bytes": p.stat().st_size}
                                        for p in files],
               "lines": len(table), "components": sum(int(r["qty"]) for r in table)}
        mocks = [r["name"] for r in table if r["kind"] == "mock"]
        if mocks:
            out["not_decided"] = mocks
            out["note"] = f"{len(mocks)} mock part(s) not decided yet: lock them down before ordering"
        return out


def _next_name(prefix: str, used: set[str]) -> str:
    n = 1
    while f"{prefix}_{n}" in used:
        n += 1
    return f"{prefix}_{n}"


def _refused(asm: dict[str, Any], name: str, table: str, direct: bool = False) -> str | None:
    """A new dimension or constraint that cannot be measured (a ref that is not there, a diameter of something
    that is not round) or over-defines a reference is refused; one whose target or relation does not hold yet is
    kept, with its error. ``direct`` (the user's own add): one the components cannot move to hold is refused too
    (the agent's is kept: it changes the parts or joints so it holds)."""
    found = next((x for x in (asm.get("annotations") or {}).get(table, []) if x["name"] == name), None)
    if found and direct and found.get("unreached"):
        return f"{name} cannot hold: {found['unreached']}"
    return found.get("error") if found and found.get("status") == "error" else None


def _brief(x: dict[str, Any]) -> dict[str, Any]:
    keep = ("name", "kind", "refs", "about", "text", "value", "unit", "target", "tol", "off", "status", "error", "note", "drives", "unreached")
    return {k: x[k] for k in keep if k in x}


def annotation_summary(asm: dict[str, Any]) -> dict[str, Any]:
    """The assembly's datums (per instance), dimensions (measured) and constraints (held or how far off), and the
    ones that are redundant (``annotations.redundant``)."""
    ann = asm.get("annotations") or {}
    datums: dict[str, list[str]] = {}
    for d in ann.get("datums") or []:
        datums.setdefault(d["instance"], []).append(f"{d['name']} ({d.get('kind')})")
    refs = {r["name"]: f"{r['kind']} on {r['on']}, " + (f"{r['free']} of {r['dof']} free" if r.get("free") else "fixed")
            for r in ann.get("references") or []}
    out = {"datums": datums, "references": refs, "dimensions": [_brief(d) for d in ann.get("dimensions") or []],
           "constraints": [_brief(c) for c in ann.get("constraints") or []]}
    if ann.get("redundant"):
        # define nothing the rest does not: remove the ones you added; the user's own stay unless they ask
        out["redundant"] = [{k: r[k] for k in ("what", "name", "why")} for r in ann["redundant"]]
    return out


# ------------------------------------------------------------------ positions
def _moved(at: Any = None, rotate: Any = None) -> bool:
    """Whether a position (mm) or rotation (degrees) is given and not all zero."""
    for v in (at, rotate):
        if v is None:
            continue
        try:
            if any(abs(float(x)) > 1e-9 for x in v):
                return True
        except (TypeError, ValueError):
            return True  # not numbers: still an attempt at a position
    return False


def _vec3(v: Any, what: str) -> list[float]:
    if v is None:
        return [0.0, 0.0, 0.0]
    try:
        out = [float(x) for x in v]
    except (TypeError, ValueError):
        out = []
    if len(out) != 3:
        from ..service import ServiceError

        raise ServiceError(f"{what} must be three numbers (x, y, z), got {v!r}")
    return out


def _same(a: Any, b: Any, tol: float = 1e-3) -> bool:
    try:
        return len(a) == len(b) == 3 and all(abs(float(x) - float(y)) <= tol for x, y in zip(a, b, strict=True))
    except (TypeError, ValueError):
        return False


def _fmt(v: Any) -> str:
    try:
        return "(" + ", ".join(f"{float(x):g}" for x in v) + ")"
    except (TypeError, ValueError):
        return str(v)


def position_refused(component: str, at: Any = None, rotate: Any = None) -> str:
    """Why a position is refused and what to do instead: a joint, or the user's yes."""
    where = f" at {_fmt(at)}" if at is not None else ""
    return (f"{component}: a position{where} places only the grounded component; every other component is placed by "
            "a joint. Join it by a face, frame or edge (add_joint, fasten, or place(target=...); joint_frames lists "
            "where). If nothing can hold it yet, add it without a position and ask the user: "
            "ask_position(component, at, rotate, why). Gusset shows them Allow / Use a joint; only after they "
            "allow it does fix_position(component, at, rotate) hold it there (fixed=True, drawn with an anchor).")
