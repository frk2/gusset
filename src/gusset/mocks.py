"""Mock parts: stand-ins for parts whose source (vendor or maker) is not decided yet.

A mock is a part file with ``PART = mock("what it is", becomes=..., mass=...)``, modelled in plain
build123d around at least one attach point (``FRAMES``). It takes space, mass and joints in the
assembly, so the mechanism can be checked, but it has no maker, no DFM rules and no quote. Later the
user locks it down: to a bought component (``lock_mock``: the component replaces it and every joint
moves to the component's frames) or to a made part (the agent rewrites the file as
``made(by=..., process=...)`` through the process's builder, keeping ``FRAMES``).

Mixed into ``gusset.service.ProjectService``. Each operation is one history step.
"""

from __future__ import annotations

import ast
from typing import Any

from .assembly import ASSEMBLY_FILE
from .assembly import source as src
from .assembly.model import JOINT_TYPES
from .project import ProjectError, check_name, part_header_kind
from .provenance import MOCK_BECOMES, ProvenanceError

MOCK_TEMPLATE_HINT = (
    "A mock part file declares what it stands in for, models it in plain build123d and names its attach "
    "points (at least one) in FRAMES:\n\n"
    "from build123d import *\n"
    "from gusset import mock\n\n"
    'PART = mock("Gear pump, about 52 x 40 x 54 mm, 8 mm shaft, two M4 feet", becomes="bought", mass=0.35)\n\n'
    "body = Box(36, 40, 46, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
    "result = body\n\n"
    'FRAMES = {"mount": Plane(origin=(0, 0, 0), x_dir=(1, 0, 0), z_dir=(0, 0, -1))}\n'
)


class MockToolsMixin:
    """Needs ``ProjectService`` (history, regen, results) and ``AssemblyToolsMixin`` (``_ref``,
    ``_write``, ``_source_text``) and ``CatalogToolsMixin`` (``_place_source``)."""

    # ------------------------------------------------------------------ create
    def new_mock(self, name: str, code: str, attach: list[dict[str, Any]], instance: str | None = None
                 ) -> dict[str, Any]:
        """Add a mock part and join it to the assembly at its attach points, as one history step.

        ``code`` is the part file (``PART = mock(...)``, plain build123d, ``FRAMES``). ``attach`` lists
        at least one attach point: ``{"frame": <a FRAMES name of the mock>, "to": <a face, edge or frame of
        another component>, "type": "rigid" (default) | "revolute" | "linear" | "cylindrical" | "ball",
        "offset": ..., "flip": ..., "angle": ..., "name": ...}``. The first places the mock; each further
        one closes a loop that the assembly checks."""
        try:
            name = check_name(name)
        except ProjectError as exc:
            raise self._error(str(exc)) from exc
        path = self._part_path(name, must_exist=False)
        if path.exists():
            raise self._error(f"part {name!r} already exists; edit it with edit_part")
        if part_header_kind(code) != "mock":
            raise self._error(f"new_mock needs a mock part file (PART = mock(...)).\n\n{MOCK_TEMPLATE_HINT}")
        self._check_mock(code, name)
        if not isinstance(attach, list) or not attach:
            raise self._error("a mock part needs at least one attach point: attach=[{\"frame\": \"mount\", "
                              "\"to\": \"<component>/face/<n>\"}]")
        if not self.has_assembly():
            raise self._error("a mock attaches to other components, and the project has no assembly.py yet; "
                              "add the components it attaches to first")
        with self._lock:
            inst = instance or self._unique(name)
            if inst in self._names():
                raise self._error(f"the name {inst!r} is already used in assembly.py")
            plan = [self._attach_plan(a, i) for i, a in enumerate(attach)]  # refs resolve before any write
            tx = self.history.transaction(f"new mock {name}", kind="part", info={"mock": name, "instance": inst})
            try:
                tx.write(f"parts/{name}.py", code)
                self.regen([name], motion=False)
                item = self.results.get(name) or {}
                if not item.get("ok"):
                    raise self._error(f"parts/{name}.py does not build: {item.get('error', 'not built')}")
                frames = item.get("frames") or {}
                text = src.insert(self._source_text(), src.add_code(inst, name), "add")
                lines = [src.add_code(inst, name)]
                used = self._names() | {inst}
                for p in plan:
                    if p["frame"] not in frames:
                        raise self._error(f"attach point {p['frame']!r} is not in {name}'s FRAMES "
                                          f"({', '.join(sorted(frames)) or 'none'})")
                    jname = p["name"] or f"{inst}_{p['frame']}"
                    base, n = jname, 1
                    while jname in used:
                        n += 1
                        jname = f"{base}_{n}"
                    used.add(jname)
                    line = src.joint_code(p["type"], jname, p["to"], {"instance": inst, "kind": "frame",
                                                                      "name": p["frame"]}, **p["kw"])
                    text = src.insert(text, line, "joint")
                    lines.append(line)
                self._write(text, f"new mock {name}", tx=tx)
            except Exception:
                if not tx.done:
                    tx.rollback()
                    self._rebuild_paths([f"parts/{name}.py", ASSEMBLY_FILE])
                raise
            step = tx.step
        return {"mock": name, "instance": inst, "code": lines, **self._mock_report(name, inst),
                "history_step": step and {"id": step["id"], "title": step["title"]}}

    def _attach_plan(self, a: Any, i: int) -> dict[str, Any]:
        where = f"attach[{i}]"
        if not isinstance(a, dict) or not a.get("frame") or a.get("to") is None:
            raise self._error(f"{where} must be {{\"frame\": <the mock's attach point>, \"to\": <a face, edge or "
                              "frame of another component>}")
        jtype = a.get("type") or "rigid"
        if jtype not in JOINT_TYPES:
            raise self._error(f"{where}: type must be one of {', '.join(JOINT_TYPES)}")
        to = self._ref(a["to"], what=f"{where}.to")
        kw = {"values": self._values(jtype, a.get("angle"), a.get("position"), a.get("angles")),
              "limits": self._limits(jtype, a.get("limits"), a.get("angle_limits"), a.get("position_limits")),
              "offset": a.get("offset"), "offset_rotate": a.get("offset_rotate"), "flip": a.get("flip")}
        return {"frame": str(a["frame"]), "to": to, "type": jtype, "kw": kw, "name": a.get("name")}

    def _check_mock(self, code: str, name: str) -> None:
        from .project import check_part_source

        try:
            check_part_source(code, where=f"parts/{name}.py")
        except ProvenanceError as exc:
            raise self._error(f"{exc}\n\n{MOCK_TEMPLATE_HINT}") from exc

    # ----------------------------------------------------------------- report
    def mocks(self) -> dict[str, Any]:
        """The project's mock parts: what each stands in for, what it becomes, its size, mass and attach
        points, its instances and the joints on them."""
        out = []
        for p in self.project.parts:
            if part_header_kind(p.path.read_text(encoding="utf-8")) != "mock":
                continue
            out.append({"part": p.name, **self._mock_report(p.name, None)})
        return {"mocks": out, "count": len(out),
                "note": "a mock has no maker, DFM rules or quote; use collect_group then place_group for a set of bought "
                        "replacements in a task, lock_mock for one bought instance, or make it by "
                        "rewriting it as made(by=..., process=...) (made)"}

    def _mock_report(self, part: str, instance: str | None) -> dict[str, Any]:
        item = self.results.get(part) or {}
        prov = item.get("provenance") or {}
        out: dict[str, Any] = {"ok": bool(item.get("ok")), "description": prov.get("description"),
                               "becomes": prov.get("becomes"), "attach_points": sorted(item.get("frames") or {})}
        if prov.get("mass"):
            out["mass_kg"] = prov["mass"]
        size = ((item.get("metrics") or {}).get("bbox") or {}).get("size")
        if size:
            out["size"] = [round(v, 2) for v in size]
        if not item.get("ok"):
            out["error"] = item.get("error")
        asm = self.assembly or {}
        if asm.get("ok"):
            insts = [i["name"] for i in asm["instances"] if i["source"] == part]
            if instance:
                insts = [instance] if instance in insts else insts
            out["instances"] = insts
            out["joints"] = [{"name": j["name"], "type": j["type"], "status": j["status"],
                              "a": j["a"].get("label"), "b": j["b"].get("label")}
                             for j in asm["joints"] if {j["a"].get("instance"), j["b"].get("instance")} & set(insts)]
            mine = [f for f in asm["findings"] if f["severity"] in ("error", "warning") and (
                set(insts) & set(f.get("components") or [])
                or set(insts) & {r.get("component") for r in f.get("refs") or []}
                or any(i in f["message"] for i in insts))]
            out["checks"] = [{"rule": f["rule"], "severity": f["severity"], "message": f["message"]} for f in mine][:10]
            out["assembly"] = {"dof": asm["dof"]["total"], "summary": asm["summary"]}
        return out

    # -------------------------------------------------------------- lock down
    def replacement_plan(self, parts: list[str], extras: list[str]) -> dict[str, dict]:
        """Expand mock sources to the actual moving instances and their existing seats."""
        asm = self._solved()
        joints = {j["name"]: j for j in asm["joints"]}
        seats = {}
        for part in parts:
            path = self._part_path(part, must_exist=True)
            if part_header_kind(path.read_text(encoding="utf-8")) != "mock":
                raise self._error(f"{part} is not a mock part")
            instances = [i for i in asm["instances"] if i["source"] == part]
            if not instances:
                raise self._error(f"{part} has no instance to replace")
            for i in instances:
                n = i["name"]
                j = joints.get(i.get("placed_by"))
                if not j or i.get("floating"):
                    raise self._error(f"{n} needs a placing joint before a grouped replacement")
                host = j["b"] if j["a"]["instance"] == n else j["a"]
                seats[n] = {"part": part, "host": host["instance"], "joint": j["name"], "type": j["type"],
                            "pose": i["pose"], "world": j.get("world"), "offset": j.get("offset"),
                            "join": j.get("join")}
        taken = self._names() | set(seats)
        for n in extras:
            try:
                check_name(n)
            except ProjectError as exc:
                raise self._error(str(exc)) from exc
            joint = f"{n}_seat"
            if {n, joint} & taken:
                raise self._error(f"Use a new name for {n} and its joint {joint}")
            taken.update((n, joint))
            seats[n] = {"joint": joint, "type": "rigid", "new": True}
        return seats

    def collect_replacement(self, part: str | None, vendor: str, member: dict) -> dict:
        """Reuse this project's STEP or import it through the vendor's normal policy and history path."""
        comp = member.get("component")
        if not comp:
            v = self._vendor(vendor, "cad")
            pn = v.normalize(member["part_number"])
            comp = next((c["component"] for c in self.vendor_components()
                         if c["vendor"] == v.id and c["part_number"] == pn and not c["missing_model"]), None)
            if not comp:
                comp = self.vendor_fetch_cad(v.id, pn)["component"]
        info = self.component_frames(comp)
        geometry = self.joint_frames(comp)
        faces = sorted(geometry["faces"], key=lambda f: -f.get("area", 0))
        return {"component": comp, "source": info["provenance"], "spec": info["spec"],
                "frames": info["all_frames"], "mock_frames": self.results[part]["frames"] if part else {},
                "bbox": self.results[comp]["metrics"]["bbox"],
                "seats": [f for f in faces if f["type"] == "plane"][:8],
                "cylinders": [f for f in faces if f["type"] == "cylinder"][:8]}

    def place_replacements(self, replacements: dict[str, str], frames: dict, frame_map: dict,
                           joints: dict, extras: dict) -> dict:
        """Fit the collected group with a single solve. Keep the collected components on a failed fit."""
        with self._lock:
            mocks = replacements.keys() - extras.keys()
            seats = self.replacement_plan(list(mocks), list(extras))
            if set(frames) - replacements.keys() or set(frame_map) - mocks:
                raise self._error("Key frames by member or extra and frame_map by mock part")
            by_joint = {s["joint"]: n for n, s in seats.items() if n not in extras}
            if set(joints) - by_joint.keys():
                raise self._error(f"Edit only the group's placing joints: {', '.join(by_joint)}")
            text = self._source_text()
            for name, edit in joints.items():
                if not isinstance(edit, dict) or set(edit) - {"join", "offset", "offset_rotate", "flip"}:
                    raise self._error(f"{name}: give join, offset, offset_rotate or flip")
                seat = seats[by_joint[name]]
                kw = src.joint_kwargs(seat["type"], **{k: v for k, v in edit.items() if k != "join"})
                if "join" in edit:
                    if seat["type"] != "rigid":
                        raise self._error(f"{name} is not rigid")
                    join = self._join(edit["join"], {"instance": seat["host"]}, {"instance": by_joint[name]},
                                      required=True)
                    if join:
                        kw["join"] = src.join_code(join)
                text = src.set_kwargs(text, name, kw)
                self._refuse_position_joint(text, name)
            tx = self.history.transaction("Fit bought parts together", kind="catalog")
            try:
                with tx:
                    for part, comp in replacements.items():
                        available = set(self.results[comp].get("frames") or {})
                        if frames.get(part):
                            self.component_frames(comp, frames=frames[part], _tx=tx)
                            available.update(frames[part])
                        if part in extras:
                            continue
                        text, _, _ = self._relink(text, part, comp, frame_map.get(part, {}),
                                                  list(self.results[part]["frames"]), sorted(available))
                        tx.delete(f"parts/{part}.py")
                    for n, spec in extras.items():
                        text, seats[n]["host"] = self._extra_seat(text, n, replacements[n], seats[n]["joint"], spec)
                    tx.write(ASSEMBLY_FILE, text)
                    result = self.regen([], components=sorted({replacements[p] for p in frames}))
                    asm = self._solved()
                    placed = {i["name"]: i.get("placed_by") for i in asm["instances"] if i.get("placement")}
                    if any(placed.get(n) != s["joint"] for n, s in seats.items()):
                        raise self._error("The replacement lost a placing joint. Check the component frames.")
            except Exception:
                if tx.before:
                    self._rebuild_paths(list(tx.before))
                raise
            return {"placed_by": {n: placed[n] for n in seats}, "assembly": result["assembly"],
                    "mates": {n: s["host"] for n, s in seats.items()},
                    "poses": {i["name"]: i["pose"] for i in asm["instances"] if i["name"] in seats},
                    "checks": [{k: f[k] for k in ("rule", "message", "components", "joint", "severity") if k in f}
                               for f in asm["findings"] if f["severity"] != "info"
                               and set(f.get("components") or []) & seats.keys()]}

    def _extra_seat(self, text: str, name: str, component: str, joint: str, spec: dict) -> tuple[str, str]:
        """An additional stock item such as a shim, fitted to an existing seat in the same solve."""
        options = {"offset", "offset_rotate", "flip"}
        if (not spec.get("target") or not spec.get("frame") or not spec.get("join")
                or set(spec) - options - {"target", "frame", "join"}):
            raise self._error(f"{name} needs target, frame and join, optionally offset, offset_rotate and flip")
        a = self._ref(spec["target"])
        b = {"kind": "frame", "instance": name, "name": spec["frame"]}
        join = self._join(spec["join"], a, b, required=True)
        line = src.joint_code("rigid", joint, a, b, join=join, **{k: spec[k] for k in options & spec.keys()})
        text = src.insert(text, src.add_code(name, component), "add")
        text = src.insert(text, line, "joint")
        self._refuse_position_joint(text, joint)
        return text, a["instance"]

    def lock_mock(self, part: str, component: str, frame_map: dict[str, str] | None = None,
                  size: str | None = None, choices: dict[str, Any] | None = None) -> dict[str, Any]:
        """Lock a mock down to a bought component, as one history step: the component (a catalog id, a My
        library entry "lib:<name>" or a component the project has, such as an imported STEP) replaces the mock
        in every instance, each joint on a mock attach point moves to the component's frame
        (``frame_map``: mock frame -> component frame; same-named frames map themselves) and the mock's
        part file is removed. Reports the size change and the assembly checks."""
        path = self._part_path(part, must_exist=True)
        old_code = path.read_text(encoding="utf-8")
        if part_header_kind(old_code) != "mock":
            raise self._error(f"{part} is not a mock part")
        with self._lock:
            asm = self._solved()
            before = self._world_boxes(part, asm)
            mock_frames = sorted((self.results.get(part) or {}).get("frames") or {})
            files, comp, ent, label = self._place_source(component, size, choices)
            tx = self.history.transaction(f"lock down mock {part} -> {label}", kind="catalog",
                                          info={"mock": part, "component": comp})
            try:
                for rel, data in files.items():
                    tx.write(rel, data)
                built = self.regen([], components=[comp], motion=False)
                item = next((b for b in built["built"] if b["name"] == comp), None)
                if item is None or not item.get("ok"):
                    raise self._error(f"{comp} did not build: {(item or {}).get('error', 'not built')}")
                comp_frames = sorted((self.results.get(comp) or {}).get("frames") or {})
                text, mapping, instances = self._relink(self._source_text(), part, comp, frame_map or {},
                                                        mock_frames, comp_frames)
                tx.delete(f"parts/{part}.py")
                self._write(text, f"lock down mock {part}", tx=tx)
            except Exception:
                if not tx.done:
                    tx.rollback()
                    self._rebuild_paths([f"parts/{part}.py", ASSEMBLY_FILE, *files])
                raise
            step = tx.step
            after = self._world_boxes(comp, self.assembly or {}, only=instances)
            asm = self.assembly or {}
            out: dict[str, Any] = {
                "locked": part, "component": comp, "instances": instances, "frame_map": mapping,
                "history_step": step and {"id": step["id"], "title": step["title"]},
                "size": {i: {"mock": before.get(i), "component": after.get(i),
                             "difference": _diff(before.get(i), after.get(i))} for i in instances},
            }
            # the joint that places each instance now (the mock's, renamed to the component's frames): the guided
            # assembly flies the bought part in by it, the way the agent's comes_from says (app/incoming.py way_keys)
            placed = {i["name"]: i.get("placed_by") for i in asm.get("instances") or [] if i["name"] in instances}
            joints = {j.get("name") for j in asm.get("joints") or []}
            out["placed_by"] = {i: placed[i] for i in instances if placed.get(i) in joints}
            if ent is not None:
                out["entry"] = ent.summary(choices)
            if asm.get("ok"):
                out["assembly"] = {"dof": asm["dof"]["total"], "floating": asm["floating"], "summary": asm["summary"],
                                   "problems": [f["message"] for f in asm["findings"] if f["severity"] == "error"][:8]}
                unheld = sorted({f["joint"] for f in asm["findings"] if f["rule"] == "assembly.rigid_join"
                                 and f.get("joint") and set(f.get("components") or []) & set(instances)})
                if unheld:
                    out["note"] = (f"now that {part} is a real component, say how it is held: give "
                                   f"{', '.join(unheld)} a join (edit_joint join=fastened, clamped, welded or pressed)")
            return out

    def _relink(self, text: str, part: str, comp: str, frame_map: dict[str, str], mock_frames: list[str],
                comp_frames: list[str]) -> tuple[str, dict[str, str], list[str]]:
        """assembly.py with every instance of ``part`` made an instance of ``comp`` and every frame ref on
        those instances renamed by the frame map."""
        stmts = src.statements(text)
        adds = [s for s in stmts if s.kind == "add" and _add_source(s) == part]
        instances = [s.name for s in adds]
        if not instances:
            raise self._error(f"{part} has no instance in assembly.py; add it, or delete the mock with delete_part")
        tree = ast.parse(text)
        starts = src._offsets(text)
        edits: list[tuple[int, int, str]] = []
        used: dict[str, str] = {}
        bad: list[str] = []
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id in src.REF_FUNCS and node.args):
                continue
            inst = node.args[0].value if isinstance(node.args[0], ast.Constant) else None
            if inst not in instances:
                continue
            if node.func.id != "frame" or len(node.args) < 2 or not isinstance(node.args[1], ast.Constant):
                bad.append(ast.get_source_segment(text, node) or node.func.id)
                continue
            old = node.args[1].value
            new = frame_map.get(old) or (old if old in comp_frames else None)
            if new is None:
                raise self._error(
                    f"say which frame of {comp} takes the mock's attach point {old!r}: frame_map={{{old!r}: <frame>}}. "
                    f"{comp}'s frames: {', '.join(comp_frames) or 'none'} (component_frames adds or refines them)")
            if new not in comp_frames:
                raise self._error(f"{comp} has no frame {new!r}; its frames: {', '.join(comp_frames) or 'none'}")
            used[old] = new
            arg = node.args[1]
            edits.append((src._abs(starts, arg.lineno, arg.col_offset, text),
                          src._abs(starts, arg.end_lineno, arg.end_col_offset, text), src.q(new)))
        if bad:
            raise self._error(f"joints on {part} use more than its attach points ({'; '.join(bad[:4])}); a mock is "
                              "replaced at its named frames only. Change those joints to frame(...) refs first")
        for s in adds:
            call = s.call
            if len(call.args) >= 2:
                a = call.args[1]
                edits.append((src._abs(starts, a.lineno, a.col_offset, text),
                              src._abs(starts, a.end_lineno, a.end_col_offset, text), src.q(comp)))
            else:
                a = call.args[0]
                end = src._abs(starts, a.end_lineno, a.end_col_offset, text)
                edits.append((end, end, f", {src.q(comp)}"))
        for start, end, new in sorted(edits, reverse=True):
            text = text[:start] + new + text[end:]
        unmapped = [f for f in frame_map if f not in mock_frames]
        if unmapped:
            raise self._error(f"frame_map names {', '.join(unmapped)}, which {part} does not have "
                              f"(its attach points: {', '.join(mock_frames)})")
        return text, used, instances

    def _world_boxes(self, source: str, asm: dict[str, Any], only: list[str] | None = None
                     ) -> dict[str, list[float]]:
        """World bounding-box size (x, y, z, mm) of each instance of ``source``."""
        from OCP.gp import gp_Pnt

        from .assembly import pose

        box = ((self.results.get(source) or {}).get("metrics") or {}).get("bbox")
        out: dict[str, list[float]] = {}
        if not box:
            return out
        for inst in asm.get("instances", []):
            if inst.get("source") != source and inst["name"] not in (only or []):
                continue
            if not inst.get("placement"):
                continue
            t = pose.from_list(inst["placement"])
            pts = [gp_Pnt(x, y, z).Transformed(t) for x in (box["min"][0], box["max"][0])
                   for y in (box["min"][1], box["max"][1]) for z in (box["min"][2], box["max"][2])]
            lo = [min(getattr(p, a)() for p in pts) for a in ("X", "Y", "Z")]
            hi = [max(getattr(p, a)() for p in pts) for a in ("X", "Y", "Z")]
            out[inst["name"]] = [round(h - lo_, 2) for lo_, h in zip(lo, hi, strict=True)]
        return out


def _add_source(stmt) -> str:
    """The source an ``ASSEMBLY.add(name[, source])`` statement instances."""
    args = stmt.call.args
    if len(args) >= 2 and isinstance(args[1], ast.Constant):
        return args[1].value
    kw = {k.arg: k.value for k in stmt.call.keywords}
    if isinstance(kw.get("source"), ast.Constant):
        return kw["source"].value
    return stmt.name


def _diff(a: list[float] | None, b: list[float] | None) -> list[float] | None:
    if not a or not b:
        return None
    return [round(y - x, 2) for x, y in zip(a, b, strict=True)]


__all__ = ["MOCK_BECOMES", "MOCK_TEMPLATE_HINT", "MockToolsMixin"]
