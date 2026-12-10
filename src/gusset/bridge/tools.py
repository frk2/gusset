"""Bridge operations of the project service: ``bridge_context``, ``propose_bridge`` and
``apply_bridge``. Mixed into ``gusset.service.ProjectService``.

A proposal stages each variant in ``.gusset/staging/<id>/<letter>/`` (an overlay of the
project: the new part file, the bridged parts' changed files, new screw components and the
changed ``assembly.py``) and builds and solves it in the kernel, never in the project's own
``parts/``. Each variant reports its process and material, mass, stiffness (FE deflection under
the stated load), DFM, interference with the keep-out (current pose and over motion), the
fasteners and the changes to bridged parts. Applying one writes those files as one history
step, rebuilds, and rolls the whole step back if any file fails to run.

A variant never changes a bought component: it attaches to the component's own frames and
faces, or seats it. It may add mounting features (PEM nut holes, tapped holes) to a made
support part.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from ..assembly import ASSEMBLY_FILE
from ..assembly import source as src
from ..processes import data
from . import BridgeError

STAGING = Path(".gusset") / "staging"
LETTERS = "ABCD"
SUFFIX = {"sheet_z_bracket": "bracket", "machined_block": "block", "printed_tower": "tower", "tube_strut": "strut"}
KEEP_PROPOSALS = 3

BRIDGE_HINT = (
    "Variant specs for propose_bridge: {\"template\": name, \"params\": {...}} uses a template "
    "(bridge_context lists them with their defaults), or {\"code\": part file, \"holes\": [{\"at\": [x, y], "
    "\"size\": \"M4\"}], \"edits\": [{\"part\", \"find\", \"replace\"}]} is your own part. Part code is in bridge "
    "coordinates: z = 0 on the support face under the supported attachment, which is at z = gap. Gusset adds "
    "FRAMES 'mount' and 'seat' so the rigid joints keep the supported component where it is, the support's "
    "mounting features for each hole, and a library screw per hole (fastened from the new part's side)."
)


def _sha(text: str | bytes) -> str:
    raw = text.encode("utf-8") if isinstance(text, str) else text
    return hashlib.sha256(raw).hexdigest()


def _sig(face) -> dict[str, Any]:
    """The geometric signature a joint keeps for a face (as the assembly tools write it)."""
    from ..topology import face_signature

    sig = face_signature(face)
    keep: dict[str, Any] = {"type": sig["type"]}
    for key in ("radius", "center", "normal", "axis"):
        if key in sig and not (key == "axis" and sig["type"] == "plane"):
            keep[key] = [round(v, 4) for v in sig[key]] if isinstance(sig[key], list) else round(sig[key], 4)
    return keep


def find_hole(shape, radius: float, through, tol: float = 0.05) -> tuple[int, Any]:
    """The cylindrical face of ``radius`` whose axis passes through a point (own coordinates)."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopoDS import TopoDS

    from ..geometry import indexed_map

    m = indexed_map(shape, TopAbs_FACE)
    best = None
    for i in range(1, m.Extent() + 1):
        face = TopoDS.Face(m.FindKey(i))
        surf = BRepAdaptor_Surface(face)
        if surf.GetType() != GeomAbs_Cylinder:
            continue
        cyl = surf.Cylinder()
        if abs(cyl.Radius() - radius) > tol:
            continue
        ax = cyl.Axis()
        o, d = ax.Location(), ax.Direction()
        v = [through[0] - o.X(), through[1] - o.Y(), through[2] - o.Z()]
        s = v[0] * d.X() + v[1] * d.Y() + v[2] * d.Z()
        dist = sum((v[k] - s * c) ** 2 for k, c in enumerate((d.X(), d.Y(), d.Z()))) ** 0.5
        if best is None or dist < best[0]:
            best = (dist, i, face)
    if best is None or best[0] > 0.1:
        raise BridgeError(f"no Ø{2 * radius:g} hole through {tuple(round(c, 2) for c in through)}")
    return best[1], best[2]


def axial_length(face) -> float:
    from ..assembly.frames import face_frame

    fr = face_frame(face, "start")
    end = face_frame(face, "end")
    return sum((a - b) ** 2 for a, b in zip(fr["origin"], end["origin"], strict=True)) ** 0.5


def _plane_code(frame: dict[str, Any]) -> str:
    def v(p):
        return "(" + ", ".join(f"{round(c, 6) + 0.0:g}" for c in p) + ")"

    return f"Plane(origin={v(frame['origin'])}, x_dir={v(frame['x'])}, z_dir={v(frame['z'])})"


def _builder_vars(code: str) -> tuple[str | None, str | None, int | None]:
    """(builder variable, base region variable, line of `result = ...`) of a part file."""
    tree = ast.parse(code)
    builder = base = None
    line = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            val = node.value
            if name == "result":
                line = node.lineno
                if isinstance(val, ast.Call) and isinstance(val.func, ast.Attribute) and \
                        isinstance(val.func.value, ast.Name):
                    builder = val.func.value.id
            elif isinstance(val, ast.Call) and isinstance(val.func, ast.Attribute) and val.func.attr == "base_flange":
                base = name
    return builder, base, line


def _insert_before_result(code: str, lines: list[str]) -> str:
    _b, _base, line = _builder_vars(code)
    if line is None:
        raise BridgeError("the part file has no `result = ...` to add features before")
    rows = code.splitlines(keepends=True)
    at = line - 1
    while at > 0 and rows[at - 1].strip() == "":
        at -= 1
    block = "".join(s.rstrip("\n") + "\n" for s in lines)
    return "".join(rows[:at]) + block + "".join(rows[at:])


class BridgeToolsMixin:
    """Needs the ``ProjectService`` state (root, kernel, results, assembly, history, lock)."""

    selection_provider = None  # the app sets a callable returning the viewport selection

    # ------------------------------------------------------------------ state
    @property
    def _bridge(self) -> dict[str, Any]:
        st = self.__dict__.get("_bridge_state")
        if st is None:
            st = {"proposals": {}, "order": [], "next": 1, "listeners": [], "lock": threading.RLock()}
            self.__dict__["_bridge_state"] = st
        return st

    @property
    def bridge_listeners(self) -> list:
        return self._bridge["listeners"]

    def _emit_bridge(self, kind: str, payload: dict[str, Any]) -> None:
        for fn in list(self.bridge_listeners):
            fn(kind, payload)

    def _selection_arg(self, selection: Any) -> Any:
        if selection:
            return selection
        provider = self.selection_provider
        sel = provider() if provider else []
        if not sel:
            raise self._error("bridge: nothing is selected; select two or more components (or faces of components) "
                              "or pass selection=[\"inst\", \"inst/face/<n>\", ...]")
        return sel

    def _context(self, selection: Any, load: dict[str, Any] | None) -> dict[str, Any]:
        from .context import build_context

        asm = self._solved()
        try:
            return build_context(self._selection_arg(selection), asm, self.results, self._source_shape, load)
        except BridgeError as exc:
            raise self._error(str(exc)) from exc

    # ------------------------------------------------------------------ tools
    def bridge_context(self, selection: Any = None, load: dict[str, Any] | None = None) -> dict[str, Any]:
        """What a bridge between the selected components needs: each component's attachment and
        role, gap and span, keep-out volumes (swept over motion), default process, fasteners that
        fit, the default load and the templates that apply."""
        ctx = self._context(selection, load)
        out = dict(ctx)
        out["components"] = [{k: v for k, v in c.items() if k not in ("frame",)} for c in ctx["components"]]
        out["pairs"] = [{k: v for k, v in p.items() if k != "bridge_frame_trsf"} for p in ctx["pairs"]]
        out["how"] = BRIDGE_HINT
        return out

    def propose_bridge(self, variants: list[dict[str, Any]] | None = None, selection: Any = None,
                       load: dict[str, Any] | None = None, supported: str | None = None) -> dict[str, Any]:
        """Build and evaluate 1-4 variants in a staging area and show them as ghosts."""
        with self._lock:
            ctx = self._context(selection, load)
            specs = variants or [{"template": t["template"]} for t in ctx["templates"] if t["ok"]][:3]
            if not isinstance(specs, list) or not 1 <= len(specs) <= len(LETTERS):
                raise self._error(f"propose_bridge takes 1 to {len(LETTERS)} variants")
            st = self._bridge
            pid = f"b{st['next']}"
            st["next"] += 1
            stage = self.root / STAGING / pid
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)
            out_variants = []
            t0 = time.perf_counter()
            for letter, spec in zip(LETTERS, specs, strict=False):
                t1 = time.perf_counter()
                try:
                    v = self._stage_variant(ctx, spec if isinstance(spec, dict) else {"template": str(spec)}, letter,
                                            stage / letter, supported)
                except (BridgeError, ValueError, RuntimeError) as exc:
                    v = {"letter": letter, "ok": False, "error": str(exc), "spec": spec}
                v["seconds"] = round(time.perf_counter() - t1, 2)
                out_variants.append(v)
            proposal = {"id": pid, "uid": uuid.uuid4().hex[:12], "context": {"support": ctx["support"], "supported": ctx["supported"],
                                               "pairs": [{k: p.get(k) for k in ("from", "to", "gap", "span")}
                                                         for p in ctx["pairs"]],
                                               "process": ctx["process"], "load": ctx["load"]},
                        "variants": out_variants, "seconds": round(time.perf_counter() - t0, 2),
                        "dof_before": (self.assembly or {}).get("dof", {}).get("total"),
                        "floating_before": list((self.assembly or {}).get("floating", []))}
            stage.mkdir(parents=True, exist_ok=True)
            (stage / "proposal.json").write_text(json.dumps(proposal, indent=1, default=str), encoding="utf-8")
            st["proposals"][pid] = proposal
            st["order"].append(pid)
            for old in st["order"][:-KEEP_PROPOSALS]:
                st["proposals"].pop(old, None)
                shutil.rmtree(self.root / STAGING / old, ignore_errors=True)
                self._drop_overlays(old)
            st["order"] = st["order"][-KEEP_PROPOSALS:]
        self._emit_bridge("proposed", proposal)
        return self._proposal_summary(proposal)

    def _drop_overlays(self, pid: str) -> None:
        for letter in LETTERS:
            try:
                self.kernel.drop_overlay(self.root / STAGING / pid / letter)
            except Exception:
                pass

    def bridge_proposal(self, bridge: str | None = None) -> dict[str, Any]:
        st = self._bridge
        pid = bridge or (st["order"][-1] if st["order"] else None)
        if pid is None or pid not in st["proposals"]:
            raise self._error("no bridge proposal; call propose_bridge first" if pid is None
                              else f"no bridge proposal {pid!r} (proposals: {', '.join(st['order'])})")
        return st["proposals"][pid]

    def ghost(self, variant: str, bridge: str | None = None) -> dict[str, Any]:
        prop = self.bridge_proposal(bridge)
        v = next((v for v in prop["variants"] if v["letter"] == str(variant).upper()), None)
        if v is None or not v.get("ghost"):
            raise self._error(f"variant {variant!r} has no preview")
        return v["ghost"]

    @staticmethod
    def _proposal_summary(prop: dict[str, Any]) -> dict[str, Any]:
        rows = []
        for v in prop["variants"]:
            if v.get("error") and not v.get("process"):
                rows.append({"letter": v["letter"], "ok": False, "error": v["error"]})
                continue
            rows.append({k: v.get(k) for k in ("letter", "ok", "name", "template", "process", "tag", "material", "maker",
                                                 "description", "mass_g", "flex_mm", "flex_case", "stiffness", "dfm",
                                                 "interference", "checks", "fasteners", "changes", "problems",
                                                 "params", "notes", "files", "code", "error") if v.get(k) is not None})
        return {"bridge": prop["id"], "context": prop["context"], "variants": rows, "seconds": prop["seconds"],
                "next": "the variants are shown as cards and ghosts; apply_bridge(variant) applies one when the "
                        "user picks it"}

    # ----------------------------------------------------------- staging
    def _stage_build(self, stage: Path, parts: list[str], assembly: bool = False) -> dict[str, Any]:
        from ..kernel.client import KernelError

        try:
            return self.kernel.build(self.root, parts=parts, components=False, assembly=assembly, motion=True,
                                     overlay=stage)
        except KernelError as exc:
            raise BridgeError(f"staging build failed: {exc}") from exc

    def _stage_variant(self, ctx: dict[str, Any], spec: dict[str, Any], letter: str, stage: Path,
                       supported: str | None) -> dict[str, Any]:
        from OCP.TopAbs import TopAbs_FACE

        from ..assembly import pose
        from ..assembly.frames import canonical, face_frame
        from ..geometry import indexed_map, read_brep
        from ..project import NAME_RE
        from . import templates as tpl
        from .context import mass_of, point

        stage.mkdir(parents=True, exist_ok=True)
        (stage / "parts").mkdir(exist_ok=True)
        plan = tpl.Plan(ctx, supported or spec.get("supported"))
        if spec.get("template"):
            d = tpl.draft(spec["template"], ctx, spec.get("params") or {}, plan.target["component"])
            code, holes, template = d.code, d.holes, d.template
            meta = {"process": d.process, "material": d.material, "description": spec.get("description") or d.description,
                    "params": d.params, "notes": d.notes, "joining": d.joining}
        elif spec.get("code"):
            code, holes, template = spec["code"], list(spec.get("holes") or []), "custom"
            meta = {"description": spec.get("description") or "custom bridge part", "params": {}, "notes": [],
                    "joining": "screws" if holes else spec.get("joining", "seat")}
        else:
            raise BridgeError("a variant needs a template or code")
        instances = {i["name"]: i for i in self.assembly["instances"]}
        support = instances[ctx["support"]]
        target = instances[plan.target["component"]]
        used = {p.name for p in self.project.parts} | {c.name for c in self.project.components} | set(instances)
        name = spec.get("name") or f"{plan.target['component']}_{SUFFIX.get(template, 'bridge')}"
        name = re.sub(r"[^a-z0-9_]+", "_", str(name).strip().lower()).strip("_")[:60]  # "Stiff Z-bracket" too
        if name and not name[0].isalpha():
            name = f"bridge_{name}"
        if not NAME_RE.match(name):
            raise BridgeError(f"invalid part name {name!r}")
        base, n = name, 2
        while name in used:
            name = f"{base}_{n}"
            n += 1
        files: dict[str, str] = {}
        changes = []
        support_item = self.results[support["source"]]
        support_prov = support_item.get("provenance") or {}

        # 1. the bridged parts' changes: mounting features on a made support, and the agent's edits
        edited: dict[str, str] = {}
        for e in spec.get("edits") or []:
            part = e.get("part")
            inst_src = instances.get(part, {}).get("source", part)
            item = self.results.get(inst_src) or {}
            kind = (item.get("provenance") or {}).get("kind")
            if kind != "made":
                what = "a mock part (its source is not decided)" if kind == "mock" else "a bought component"
                raise BridgeError(f"edit {part!r}: a variant never changes {what} (it attaches to its own "
                                  "frames and holes, or clamps or seats it); only made parts can get features")
            text = edited.get(inst_src) or (self.root / "parts" / f"{inst_src}.py").read_text(encoding="utf-8")
            if e.get("code"):
                text = e["code"]
            else:
                if text.count(e.get("find", "\0")) != 1:
                    raise BridgeError(f"edit {part!r}: `find` must match exactly once in parts/{inst_src}.py")
                text = text.replace(e["find"], e.get("replace", ""))
            edited[inst_src] = text
            changes.append({"part": inst_src, "what": e.get("why") or "edited by the variant"})
        T = plan.T
        P_s = pose.from_list(support["placement"])
        to_support = pose.mul(P_s.Inverted(), T)  # bridge coordinates -> the support's own
        hole_kind = None
        screws_spec = []
        if holes:
            if support_prov.get("kind") != "made":
                what = "a mock part" if support_prov.get("kind") == "mock" else "bought"
                raise BridgeError(f"{support['name']} is {what}, so Gusset cannot add holes to it; use its own holes "
                                  "(write the variant with code and joints) or a seat")
            process = support_prov.get("process")
            sizes = {h.get("size", "M4") for h in holes}
            if len(sizes) != 1:
                raise BridgeError("use one screw size per variant")
            size = sizes.pop()
            local = [point(to_support, (h["at"][0], h["at"][1], 0.0)) for h in holes]
            text = edited.get(support["source"]) or (self.root / "parts" / f"{support['source']}.py").read_text(
                encoding="utf-8")
            builder, base_var, _line = _builder_vars(text)
            if builder is None:
                raise BridgeError(f"parts/{support['source']}.py: cannot find its builder (`result = <builder>.part()`)")
            n_local = ctx_support_normal(ctx)
            if abs(n_local[2] - 1.0) > 1e-6:
                raise BridgeError(f"Gusset adds mounting holes on a +Z face of {support['source']}; this face's normal "
                                  f"is {tuple(round(c, 3) for c in n_local)} (write the variant with edits)")
            pts = "[" + ", ".join(f"({tpl._g(p[0])}, {tpl._g(p[1])})" for p in local) + "]"
            if process == "sheet_metal":
                t = float(support_prov.get("thickness") or 0)
                nut = data.pem_nut(size, t)
                if nut is None:
                    raise BridgeError(f"no {size} PEM nut fits {t:g} mm sheet")
                hole_kind = {"kind": "pem", "part_number": nut[0], "diameter": nut[1]["hole"]}
                on = f", on={base_var}" if base_var else ""
                lines = [f"# bridge ({name}): {nut[0]} PEM nuts for its {size} screws",
                         f"{builder}.pem({tpl._q(nut[0])}, at={pts}{on})"]
                changes.append({"part": support["source"], "what": f"{len(local)}x {nut[0]} PEM nut (Ø{nut[1]['hole']:g} "
                                f"hole) for the {size} screws", "points": [[round(c, 3) for c in p] for p in local]})
            elif process in ("machined",):
                th = data.thread(size) or {}
                hole_kind = {"kind": "tapped", "thread": size, "diameter": th.get("tap_drill", 3.3)}
                lines = [f"# bridge ({name}): {size} tapped holes for its screws",
                         f"{builder}.setup(\"bridge_{name}\", \"+Z\").tap({tpl._q(size)}, depth={tpl._g(2 * th.get('major', 4))}, "
                         f"at={pts})"]
                changes.append({"part": support["source"], "what": f"{len(local)}x {size} tapped hole",
                                "points": [[round(c, 3) for c in p] for p in local]})
            else:
                raise BridgeError(f"Gusset adds mounting features to sheet metal (PEM nuts) and machined (tapped) "
                                  f"supports; {support['source']} is {process}")
            edited[support["source"]] = _insert_before_result(text, lines)
            screws_spec = [{"at": h["at"], "size": size, "local": p} for h, p in zip(holes, local, strict=True)]
        for part, text in edited.items():
            (stage / "parts" / f"{part}.py").write_text(text, encoding="utf-8")
            files[f"parts/{part}.py"] = text
        staged_items: dict[str, dict[str, Any]] = {}
        if edited:
            built = self._stage_build(stage, sorted(edited))
            for item in built["items"]:
                staged_items[item["name"]] = item
                if not item.get("ok"):
                    raise BridgeError(f"the change to {item['name']} does not build: {item.get('error')}")

        def shape_of(source: str):
            item = staged_items.get(source) or self.results[source]
            return read_brep(item["brep"])

        # 2. the joints' frames, so the supported component stays where it is
        if hole_kind:
            sshape = shape_of(support["source"])
            idx, face = find_hole(sshape, hole_kind["diameter"] / 2, screws_spec[0]["local"])
            axis = canonical(face_frame(face)["z"])
            at = "end" if axis[2] > 0 else "start"
            mount_ref = {"instance": support["name"], "kind": "face", "index": idx, "signature": _sig(face), "at": at}
            l_mount = face_frame(face, at)
            for s in screws_spec:
                i2, f2 = find_hole(sshape, hole_kind["diameter"] / 2, s["local"])
                s["support_hole"] = i2
                s["support_length"] = axial_length(f2)
        else:
            fr = plan.support["frame_ref"]
            if fr.get("frame"):
                mount_ref = {"instance": support["name"], "kind": "frame", "name": fr["frame"]}
                l_mount = (support_item.get("frames") or {})[fr["frame"]]
            else:
                face = indexed_map(shape_of(support["source"]), TopAbs_FACE).FindKey(fr["index"])
                mount_ref = {"instance": support["name"], "kind": fr["topology"], "index": fr["index"],
                             "signature": _sig(face)}
                l_mount = face_frame(face)
        tr = plan.target["frame_ref"]
        P_t = pose.from_list(target["placement"])
        if tr.get("frame"):
            seat_ref = {"instance": target["name"], "kind": "frame", "name": tr["frame"]}
            l_seat = (self.results[target["source"]].get("frames") or {})[tr["frame"]]
        else:
            face = indexed_map(shape_of(target["source"]), TopAbs_FACE).FindKey(tr["index"])
            seat_ref = {"instance": target["name"], "kind": "face", "index": tr["index"], "signature": _sig(face)}
            l_seat = face_frame(face)
        T_inv = T.Inverted()
        mount = pose.trsf_frame(pose.mul(T_inv, P_s, pose.frame_trsf(l_mount)), "plane")
        seat = pose.trsf_frame(pose.mul(T_inv, P_t, pose.frame_trsf(l_seat)), "plane")
        code = code.rstrip("\n") + (
            "\n\n# bridge frames (added by Gusset): where the rigid joints attach, in this part's coordinates\n"
            "FRAMES = {**globals().get(\"FRAMES\", {}),\n"
            f"          \"mount\": {_plane_code(mount)},  # on {support['name']}\n"
            f"          \"seat\": {_plane_code(seat)}}}  # under {target['name']}\n")
        (stage / "parts" / f"{name}.py").write_text(code, encoding="utf-8")
        files[f"parts/{name}.py"] = code

        # 3. build the new part in the staging area
        built = self._stage_build(stage, [name])
        item = next(i for i in built["items"] if i["name"] == name)
        staged_items[name] = item
        result: dict[str, Any] = {"letter": letter, "name": name, "template": template, "spec": spec,
                                  "process": (item.get("provenance") or {}).get("process") or meta.get("process"),
                                  "tag": (item.get("provenance") or {}).get("tag"),
                                  "material": (item.get("provenance") or {}).get("material") or meta.get("material"),
                                  "maker": (item.get("provenance") or {}).get("maker_name")
                                  or (item.get("provenance") or {}).get("maker"),
                                  **meta, "code": code, "changes": changes}
        if not item.get("ok"):
            result.update(ok=False, error=f"parts/{name}.py does not build: {item.get('error')}",
                          traceback=item.get("traceback"), files=sorted(files))
            return result
        pshape = read_brep(item["brep"])

        # 4. screws from the library, one per hole, fastened from the new part's side
        bd = data.bridge_data()
        fasteners = []
        new_components: dict[str, str] = {}
        if screws_spec:
            size = screws_spec[0]["size"]
            sc = bd["screws"]["size"][size]
            for s in screws_spec:
                idx, face = find_hole(pshape, sc["clearance"] / 2, (s["at"][0], s["at"][1], 0.0))
                s["part_hole"] = {"index": idx, "signature": _sig(face)}
                grip = axial_length(face) + s["support_length"]
                need = grip + (bd["engagement"]["pem"] if hole_kind["kind"] == "pem"
                               else bd["engagement"]["tapped_factor"] * float(size[1:]))
                s["length"] = next((L for L in bd["screws"]["lengths"] if L >= need - 1e-6), bd["screws"]["lengths"][-1])
            length = max(s["length"] for s in screws_spec)
            comp = f"screw_{size.lower()}x{length}"
            existing = next((c for c in self.project.components if c.name == comp), None)
            if existing is None:
                toml = screw_component_toml(size, sc, length, bd["screws"])
                (stage / "components" / comp).mkdir(parents=True, exist_ok=True)
                (stage / "components" / comp / "component.toml").write_text(toml, encoding="utf-8")
                new_components[comp] = toml
                files[f"components/{comp}/component.toml"] = toml
            elif existing.source is None or existing.source.library is None or \
                    existing.source.library.size != sc["size"]:
                raise BridgeError(f"components/{comp} exists but is not a {sc['size']} library screw")
            into = (f"{hole_kind['part_number']} PEM nuts in {support['source']}" if hole_kind["kind"] == "pem"
                    else f"{size} tapped holes in {support['source']}")
            fasteners.append({"component": comp, "qty": len(screws_spec), "size": size, "length": length,
                              "description": f"{len(screws_spec)}x {size}x{length} socket head cap screw into {into}",
                              "new": comp in new_components})
            if hole_kind["kind"] == "pem":
                fasteners.append({"component": hole_kind["part_number"], "qty": len(screws_spec), "kind": "pem",
                                  "description": f"{len(screws_spec)}x {hole_kind['part_number']} PEM nut, pressed into "
                                                 f"{support['source']} by the sheet metal shop"})

        # 5. the assembly: the new instance, its rigid joints, the screws
        text = self.assembly_path.read_text(encoding="utf-8")
        names = {s.name for s in src.statements(text)}

        def unique(base: str) -> str:
            n, cand = 1, base
            while cand in names:
                n += 1
                cand = f"{base}_{n}"
            names.add(cand)
            return cand

        add_new = src.add_code(name, None)
        text = src.insert(text, add_new, "add")
        names.add(name)
        stmt = src.find(text, target["name"])
        if stmt is not None and stmt.kind == "add":
            text = src.set_kwargs(text, target["name"], {"at": None, "rotate": None})
        j_mount = unique(f"{name}_on_{support['name']}")
        j_seat = unique(f"{target['name']}_on_{name}")
        new_ref = {"instance": name, "kind": "frame"}
        screw_instances = []
        fasten_lines: list[str] = []
        for s in screws_spec:
            comp = fasteners[0]["component"]
            k = 1
            while f"{comp}_{k}" in names:
                k += 1
            inst_name = f"{comp}_{k}"
            names.add(inst_name)
            screw_instances.append(inst_name)
            text = src.insert(text, src.add_code(inst_name, comp), "add")
            hole = {"instance": name, "kind": "face", "index": s["part_hole"]["index"],
                    "signature": s["part_hole"]["signature"]}
            fasten_lines.append(src.fasten_code(inst_name, hole, None, f"fasten_{inst_name}"))
            names.add(f"fasten_{inst_name}")
        # how each rigid joint is held: the part on its support by the screws; the supported
        # component in the part's seat as its kind suggests (a bearing is pressed in)
        from ..assembly import joins as joins_data

        prov_target = next((i.get("provenance") or {} for i in (self.assembly or {}).get("instances", [])
                            if i["name"] == target["name"]), {})
        seat_join = None if joins_data.exempt(prov_target, {}) else joins_data.suggest({}, prov_target,
                                                                                       (name, target["name"]))
        mount_join: dict[str, Any] = {"kind": "fastened", "screws": screw_instances}
        if meta.get("joining") == "weld":  # welded at both ends: along the part's outer edge at each frame
            mount_join = _weld_join(name, pshape, mount["origin"])
            seat_join = _weld_join(name, pshape, seat["origin"])
        joint_lines = [src.joint_code("rigid", j_mount, mount_ref, {**new_ref, "name": "mount"}, flip=False,
                                      join=mount_join),
                       src.joint_code("rigid", j_seat, {**new_ref, "name": "seat"}, seat_ref, flip=False,
                                      join=seat_join)] + fasten_lines
        for line in joint_lines:
            text = src.insert(text, line, "joint")
        (stage / ASSEMBLY_FILE).write_text(text, encoding="utf-8")
        files[ASSEMBLY_FILE] = text

        # 6. solve the staged assembly (interference now and over motion, DOF, floating)
        built = self._stage_build(stage, [], assembly=True)
        asm = built.get("assembly") or {}
        if not asm.get("ok"):
            result.update(ok=False, error=f"the staged assembly.py does not run: {asm.get('error')}", files=sorted(files))
            return result
        ours = {name, *screw_instances}
        inst_out = {i["name"]: i for i in asm["instances"]}
        interference = [{"rule": f["rule"], "message": f["message"], "components": f.get("components"),
                         "volume": f.get("measured"), **({"at": f["value"]} if f.get("value") else {})}
                        for f in asm["findings"] if f["rule"] in ("assembly.interference", "assembly.motion_interference")
                        and set(f.get("components") or []) & ours]
        errors = [f["message"] for f in asm["findings"] if f["severity"] == "error"
                  and f["rule"] not in ("assembly.interference", "assembly.motion_interference")]
        bridged = {support["name"], target["name"]}
        checks = {"dof_before": (self.assembly or {}).get("dof", {}).get("total"), "dof_after": asm["dof"]["total"],
                  "floating_before": list((self.assembly or {}).get("floating", [])),
                  "floating_after": list(asm["floating"]), "errors": errors,
                  "bridged_floating": sorted(bridged & set(asm["floating"])),
                  "summary": asm["summary"]}
        moved = {}
        p_before, p_after = target["placement"], inst_out.get(target["name"], {}).get("placement")
        if p_after:
            moved = {"distance": round(sum((p_before[k] - p_after[k]) ** 2 for k in (3, 7, 11)) ** 0.5, 6)}
        checks["supported_moved"] = moved

        # 7. mass and stiffness
        mass = mass_of(item)
        load = ctx["load"]
        prov = item.get("provenance") or {}
        mech = data.mechanics(prov.get("material"), prov.get("process"), prov.get("infill"))
        sdata = bd["stiffness"]
        from .stiffness import mesh_size

        size_mm = mesh_size((item.get("metrics") or {}).get("bbox", {}).get("size") or [10, 10, 10],
                            prov.get("thickness"), sdata)
        new_inst = inst_out[name]
        stiff: dict[str, Any]
        try:
            stiff = self.kernel.stiffness(
                part=item["brep"], placement=new_inst["placement"],
                fixed=[{"brep": (staged_items.get(support["source"]) or self.results[support["source"]])["brep"],
                        "placement": inst_out[support["name"]]["placement"]}],
                loaded=[{"brep": self.results[target["source"]]["brep"],
                         "placement": inst_out[target["name"]]["placement"]}],
                force=load["force"], direction=load["direction"], cases=load.get("cases"),
                weakest_horizontal=load.get("weakest_horizontal", False), E=mech["E"], nu=mech["nu"], size=size_mm,
                max_nodes=int(sdata["max_nodes"]), contact=float(sdata["contact"]))
            stiff.update(load=load["text"], material=mech)
            stiff["worst_case"] = worst_case(stiff, load.get("cases") or [])
        except Exception as exc:  # noqa: BLE001 - report it with the variant
            stiff = {"error": f"{type(exc).__name__}: {exc}", "load": load["text"]}

        # 8. the ghost: the new part, its screws and the changed features of bridged parts
        ghost = {"part": {"name": name, "brep": item["brep"], "placement": new_inst["placement"],
                          "tag": prov.get("tag", "BOUGHT")},
                 "fasteners": [{"name": s, "brep": inst_out[s].get("brep"), "placement": inst_out[s].get("placement")}
                               for s in screw_instances if inst_out.get(s, {}).get("placement")],
                 "changed": []}
        if hole_kind:
            for inst in self.assembly["instances"]:
                if inst["source"] == support["source"] and inst.get("placement"):
                    ghost["changed"].append({"name": inst["name"], "brep": staged_items[support["source"]]["brep"],
                                             "placement": inst_out.get(inst["name"], inst)["placement"],
                                             "faces": sorted(s["support_hole"] for s in screws_spec)})
        dfm = {**(item.get("dfm_summary") or {}),
               "findings": [{k: f[k] for k in ("rule", "severity", "message") if k in f} for f in item.get("dfm", [])
                            if f["severity"] != "info"]}
        changed_dfm = {p: (staged_items[p].get("dfm_summary") or {}) for p in edited}
        problems = []
        if dfm.get("errors"):
            problems.append(f"{dfm['errors']} DFM error(s)")
        if interference:
            problems.append(f"{len(interference)} interference finding(s)")
        if checks["bridged_floating"]:
            problems.append(f"still floating: {', '.join(checks['bridged_floating'])}")
        if errors:
            problems.append(f"{len(errors)} assembly error(s)")
        if moved.get("distance", 0) > 0.01:
            problems.append(f"{target['name']} would move {moved['distance']:g} mm")
        for p, s in changed_dfm.items():
            if s.get("errors"):
                problems.append(f"{p}: {s['errors']} DFM error(s) after the change")
        result.update(
            ok=not problems, problems=problems, mass_g=mass["grams"], mass=mass,
            flex_mm=(stiff.get("worst_case") or {}).get("deflection", stiff.get("deflection")),
            flex_case=(stiff.get("worst_case") or {}).get("short"), stiffness=stiff, dfm=dfm, changed_dfm=changed_dfm,
            interference=interference, checks=checks, fasteners=fasteners, ghost=ghost,
            files=sorted(files), file_text=files, new_components=sorted(new_components),
            base={rel: _sha((self.root / rel).read_bytes()) if (self.root / rel).is_file() else None for rel in files},
            joints=[j_mount, j_seat], screws=screw_instances, support=support["name"], supported=target["name"],
            stage=str(stage))
        return result

    # ------------------------------------------------------------------ apply
    def apply_bridge(self, variant: str, bridge: str | None = None) -> dict[str, Any]:
        """Apply a proposed variant as one history step: write the new part, the bridged parts'
        changes, new screw components and assembly.py; rebuild; run DFM and the assembly checks.
        If any file fails to run, the whole step is rolled back."""
        with self._lock:
            prop = self.bridge_proposal(bridge)
            letter = str(variant).strip().upper()
            v = next((x for x in prop["variants"] if x["letter"] == letter), None)
            if v is None:
                raise self._error(f"proposal {prop['id']} has no variant {variant!r} "
                                  f"(variants: {', '.join(x['letter'] for x in prop['variants'])})")
            if not v.get("file_text"):
                raise self._error(f"variant {letter} cannot be applied: {v.get('error', 'it did not build')}")
            if v.get("applied"):
                raise self._error(f"variant {letter} of {prop['id']} is already applied")
            for rel, sha in v["base"].items():
                p = self.root / rel
                cur = _sha(p.read_bytes()) if p.is_file() else None
                if cur != sha:
                    raise self._error(f"{rel} changed since the proposal was made; propose the bridge again")
            title = (f"bridge {v['supported']} → {v['support']}: {letter} {v.get('description') or v['template']}")
            tx = self.history.transaction(title, kind="bridge",
                                          info={"bridge": prop["id"], "uid": prop.get("uid"), "variant": letter,
                                                "part": v["name"]})
            for rel, text in v["file_text"].items():
                tx.write(rel, text)
            parts = sorted(Path(rel).stem for rel in v["file_text"] if rel.startswith("parts/"))
            try:
                built = self.regen(parts, components=bool(v.get("new_components")) or None)
            except Exception as exc:
                tx.rollback()
                self._rebuild_paths(list(v["file_text"]))
                raise self._error(f"the bridge was rolled back: {exc}") from exc
            failed = [b for b in built["built"] if b["name"] in set(parts) | set(v.get("new_components") or [])
                      and not b.get("ok")]
            asm = self.assembly or {}
            if failed or not asm.get("ok"):
                tx.rollback()
                self._rebuild_paths(list(v["file_text"]))
                why = "; ".join(f"{b['name']}: {b.get('error')}" for b in failed) or asm.get("error", "assembly.py failed")
                raise self._error(f"the bridge was rolled back (no files changed): {why}")
            step = tx.commit()
            v["applied"] = True
            report = self._bridge_report(v, step)
        self._emit_bridge("applied", report)
        return report

    def adopt_bridge_proposals(self, other: Any) -> None:
        """Take a copy of ``other``'s proposals (a task's sandbox from the project's): a variant proposed
        before the task opened can be applied in it. Their files and bases are the project's, which the
        sandbox starts from."""
        src, st = other._bridge, self._bridge
        with src["lock"]:
            props = copy.deepcopy(src["proposals"])
            order, nxt = list(src["order"]), src["next"]
        with st["lock"]:
            for pid in order:
                if pid not in st["proposals"]:
                    st["proposals"][pid] = props[pid]
                    st["order"].append(pid)
            st["next"] = max(st["next"], nxt)

    def applied_bridges(self) -> list[list[str]]:
        """The bridge variants applied (and not undone) in this project's history, as [uid, letter]."""
        return sorted([list(k) for k in self._live_bridges()])

    def _live_bridges(self) -> set[tuple[str, str]]:
        try:
            steps = self.history.steps()
        except Exception:  # noqa: BLE001 - an unreadable log: nothing is applied
            steps = []
        live: set[tuple[str, str]] = set()
        for s in steps:
            info = s.get("info") or {}
            if not s.get("applied"):
                continue
            if s.get("kind") == "bridge" and info.get("uid"):
                live.add((info["uid"], info.get("variant")))
            elif s.get("kind") == "task":  # a task that applied a variant in its sandbox
                live.update((uid, letter) for uid, letter in info.get("bridges") or [])
        return live

    def sync_bridge_applied(self) -> dict[str, str | None]:
        """Which variant of each proposal is applied now, read from the history (an undone apply
        is not applied; redo applies it again; a task step counts the variants it applied). Updates
        the proposals and tells the listeners."""
        live = self._live_bridges()
        state: dict[str, str | None] = {}
        for pid, prop in self._bridge["proposals"].items():
            state[pid] = None
            for v in prop["variants"]:
                v["applied"] = (prop.get("uid"), v["letter"]) in live
                if v["applied"]:
                    state[pid] = v["letter"]
        self._emit_bridge("state", state)
        return state

    def _bridge_report(self, v: dict[str, Any], step: dict[str, Any] | None) -> dict[str, Any]:
        check = self.check_assembly(motion=True)
        dfm = {p: self.dfm(p)["summary"] for p in [v["name"]] + [Path(r).stem for r in v["file_text"]
                                                                  if r.startswith("parts/") and Path(r).stem != v["name"]]}
        new_dfm = self.dfm(v["name"])
        from ..assembly import bom

        rows = bom.rows(self.assembly, self._hardware())
        return {"applied": v["letter"], "part": v["name"], "process": v.get("process"), "tag": v.get("tag"),
                "material": v.get("material"), "description": v.get("description"),
                "files": sorted(v["file_text"]), "history_step": step and {"id": step["id"], "title": step["title"]},
                "joints": v.get("joints"), "screws": v.get("screws"), "fasteners": v.get("fasteners"),
                "dfm": dfm, "dfm_findings": [{k: f[k] for k in ("rule", "severity", "message") if k in f}
                                             for f in new_dfm["findings"] if f["severity"] != "info"],
                "checks": {"dof": check["dof"], "floating": check["floating"], "holds": check["holds"],
                           "interference": check["interference"], "motion_interference": check["motion_interference"],
                           "errors": check["errors"], "summary": check["summary"]},
                "mass_g": v.get("mass_g"), "flex_mm": v.get("flex_mm"), "flex_case": v.get("flex_case"),
                "bom": [{k: r[k] for k in ("qty", "name", "kind", "tag", "process", "material", "part_number",
                                           "order_ref") if r.get(k)} for r in rows],
                "undo": "undo() restores every file of this step byte-for-byte"}

    def _hardware(self) -> dict[str, list[dict[str, Any]]]:
        """Hardware pressed into made parts (PEM nuts), by source, for the BOM."""
        out = {}
        for name, item in self.results.items():
            hw = (item.get("process_info") or {}).get("hardware")
            if hw:
                out[name] = hw
        return out


def worst_case(stiff: dict[str, Any], cases: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The load case the part flexes most under (the weakest horizontal direction included), with
    the card's short word for it."""
    rows = list(stiff.get("cases") or [])
    if stiff.get("weakest_horizontal"):
        rows.append(stiff["weakest_horizontal"])
    if not rows:
        return None
    worst = max(rows, key=lambda r: r["deflection"])
    shorts = {c["name"]: c.get("short") for c in cases}
    short = shorts.get(worst["name"]) or ("sideways" if worst["name"].startswith("side") else worst.get("label"))
    return {"name": worst["name"], "label": worst.get("label"), "short": short, "deflection": worst["deflection"],
            "direction": worst.get("direction")}


def ctx_support_normal(ctx: dict[str, Any]) -> list[float]:
    sup = next(c for c in ctx["components"] if c["component"] == ctx["support"])
    return list(sup["frame"]["z"])


def screw_component_toml(size: str, row: dict[str, Any], length: int, screws: dict[str, Any]) -> str:
    today = time.strftime("%Y-%m-%d")
    return (
        "[source]\n"
        'kind = "bought"\n'
        'vendor = "library"\n'
        f'description = "Socket head cap screw {size} x {length}, ISO 4762 (added by a bridge)"\n'
        'cad_origin = "parametric"\n'
        f'retrieved = "{today}"\n\n'
        "[library]\n"
        f'generator = "{screws["generator"]}"\n'
        f'size = "{row["size"]}"\n'
        f'params = {{ length = {length}, fastener_type = "{screws["fastener_type"]}" }}\n'
        f'order_as = {{ vendor = "{screws["order_as"]}", search = "{size} x {length} socket head cap screw" }}\n'
    )


def _weld_join(instance: str, shape, origin) -> dict[str, Any]:
    """A welded join along the new part's outermost circular edge centred on ``origin`` (a tube's
    end, where it is welded), in the part's own coordinates; fastened (no screws, so the check
    says so) when there is none."""
    from OCP.TopAbs import TopAbs_EDGE

    from ..geometry import indexed_map
    from ..topology import edge_signature

    m = indexed_map(shape, TopAbs_EDGE)
    best = None
    for i in range(1, m.Extent() + 1):
        sig = edge_signature(m.FindKey(i))
        if sig.get("type") != "circle" or "center" not in sig:
            continue
        if sum((a - b) ** 2 for a, b in zip(sig["center"], origin, strict=True)) ** 0.5 > 0.05:
            continue
        if best is None or sig["radius"] > best[1]["radius"]:
            best = (i, sig)
    if best is None:
        return {"kind": "fastened", "screws": []}
    keep = {k: (round(v, 4) if isinstance(v, float) else [round(x, 4) for x in v] if isinstance(v, list) else v)
            for k, v in best[1].items() if k in ("type", "radius", "center", "axis")}
    return {"kind": "welded", "edge": {"instance": instance, "kind": "edge", "index": best[0], "signature": keep}}
