"""Modified bought parts: a bought catalog part a maker then machines or turns to fit.

A part file declares the bought component it starts from, the maker and the process, and what is done to it::

    PART = modified("rail_2020", by="homegrown", process=Machined(material="6063-T5"),
                    changes=["Cut to 280 mm", "Two 5.5 mm holes through, 20 mm from each end"])
    result = PART.builder(modify=lambda rail: rail - holes).part()

The kernel loads the bought component's solid (``components/<name>/``: its catalog generator or its STEP, unchanged)
and passes it to ``modify``, in the component's own coordinates. The result:

* may only **remove material**: a cut, a drilled or tapped hole, a milled flat, a turned-down diameter. Material added
  is a ``BuilderError`` (a bought part is never welded onto or printed over here), and so is an edit that changes
  nothing;
* keeps the component's **frames** (and datums), so the joints on the bought part hold after it is swapped in (a
  turned part is moved to its lathe pose, and its frames with it);
* runs its process's DFM only on the faces the changes made: the bought part's own geometry (a T-slot's sharp
  corners, an extrusion's centre bore) is what the vendor sells, not something the maker machines;
* reports what Gusset measures against the bought solid (``partdiff``: regions removed, holes added), matched to the
  agent's ``changes`` one by one, in ``summary()["modified"]``.

Only machined and turned parts can be modified (``provenance.MODIFY_PROCESSES``). It costs a purchase and a machining
job, so the agent makes one only when the user allowed it: see the gusset:gusset-modified-bought skill.
"""

from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from typing import Any

from .base import BuilderError, Finding, as_part
from .imported import ImportedMachinedBuilder, ImportedTurnedBuilder, _to_lathe, turning_axis

# Set by the kernel while it runs a part file: loads a bought component of the project by name and returns
# {"shape": TopoDS_Shape, "frames": {...}, "provenance": {...}, "label": "McMaster 47065T101"}.
BASE_LOADER: ContextVar[Callable[[str], dict[str, Any]] | None] = ContextVar("modified_base_loader", default=None)

# Boolean noise on a cut can leave slivers of "added" material: below this (mm³, or this fraction of the bought part's
# volume, whichever is larger) a region does not count as material added.
ADDED_NOISE_MM3 = 1e-3
ADDED_NOISE_FRACTION = 1e-7
# A face is the bought part's own when its sample points lie on the bought solid's boundary within this distance (mm):
# the mesh's deflection plus the boolean's tolerance.
MESH_DEFLECTION = 0.01
ON_BOUNDARY = 0.03
# Rules about where the stock comes from: the stock of a modified part is the bought part itself.
STOCK_RULES = ("turned.bar_size",)


def modified_builder(part, modify: Callable[[Any], Any] | None, **options: Any):
    """The builder of a modified bought part (``PART.builder(modify=fn)``): its process's import builder with the
    bought part's solid, edited by ``modify``."""
    kind = part.process.kind
    cls = MODIFIED_BUILDERS.get(kind)
    if cls is None:
        raise BuilderError(f"a bought part is only modified by machining or turning, not {kind.replace('_', ' ')}")
    from . import data

    material, info = data.material(part.process.material)
    if material is None or kind not in info.get("processes", []):
        raise BuilderError(f"{part.process.material!r} is not a known material for {kind}; give the bought part's "
                           "material (materials lists them) or define it for this process in materials.toml")
    loader = BASE_LOADER.get()
    if loader is None:
        raise BuilderError("a modified bought part builds in Gusset's kernel, which loads its bought component")
    if not callable(modify):
        raise BuilderError("PART.builder(modify=fn) is required: fn takes the bought part's solid and returns it "
                           "with the maker's changes (cuts, holes, flats)")
    base = loader(part.component)
    from build123d import Shape

    solids = Shape.cast(base["shape"]).solids()
    if len(solids) != 1:
        raise BuilderError(f"components/{part.component} has {len(solids)} solids; only a one-solid bought part can be "
                           "modified")
    bought = as_part(solids[0])
    edited = modify(as_part(solids[0]))
    if hasattr(edited, "part") and not hasattr(edited, "wrapped"):
        edited = edited.part  # a BuildPart
    if not isinstance(edited, Shape) or edited.wrapped is None or len(edited.solids()) != 1 or not edited.is_valid:
        raise BuilderError("PART.builder(modify=...) must return one valid build123d solid: the bought part with the "
                           "maker's changes")
    edited = as_part(edited.solids()[0])
    from .. import partdiff

    opts = partdiff.settings()
    regs, _ = partdiff.regions(bought.wrapped, edited.wrapped, opts)
    noise = max(ADDED_NOISE_MM3, ADDED_NOISE_FRACTION * bought.volume)
    added = [r for r in regs if r["kind"] == "added" and r["volume"] > noise]
    if added:
        total = sum(r["volume"] for r in added)
        where = ", ".join(str(r["centroid"]) for r in added[:3])
        raise BuilderError(f"a modification only removes material from the bought part; modify() adds "
                           f"{partdiff._vol(total)} (near {where}). Make a separate part for what it adds")
    removed = [r for r in regs if r["kind"] == "removed" and r["volume"] > noise]
    if not removed:
        raise BuilderError("modify() leaves the bought part as it is: a part that is not changed stays the bought "
                           "component")
    source = {"file": f"components/{part.component}", "bought": part.component}
    builder = cls(part, edited, source, **options)
    builder._init_modified(base, bought, regs, opts)
    return builder


def _transform_frames(frames: dict[str, dict[str, Any]], loc) -> dict[str, dict[str, Any]]:
    """A component's frames moved by ``loc`` (a turned part's lathe pose)."""
    from OCP.gp import gp_Dir, gp_Pnt

    trsf = loc.wrapped.Transformation()
    out = {}
    for name, fr in frames.items():
        fr = dict(fr)
        if fr.get("origin") is not None:
            p = gp_Pnt(*map(float, fr["origin"])).Transformed(trsf)
            fr["origin"] = [round(p.X(), 9), round(p.Y(), 9), round(p.Z(), 9)]
        for key in ("z", "x"):
            if fr.get(key) is not None:
                d = gp_Dir(*map(float, fr[key])).Transformed(trsf)
                fr[key] = [round(d.X(), 12), round(d.Y(), 12), round(d.Z(), 12)]
        out[name] = fr
    return out


def _sample_points(face, count: int = 5) -> list[tuple[float, float, float]]:
    """Points inside a face: the centroids of its largest mesh triangles (the mesh is made if missing)."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopLoc import TopLoc_Location

    loc = TopLoc_Location()
    tri = BRep_Tool.Triangulation_s(face, loc)
    if tri is not None and tri.NbTriangles() > 0:
        trsf = loc.Transformation()
        nodes = [tri.Node(i).Transformed(trsf) for i in range(1, tri.NbNodes() + 1)]
        pts = []
        for i in range(1, tri.NbTriangles() + 1):
            a, b, c = tri.Triangle(i).Get()
            pa, pb, pc = nodes[a - 1], nodes[b - 1], nodes[c - 1]
            ab = (pb.X() - pa.X(), pb.Y() - pa.Y(), pb.Z() - pa.Z())
            ac = (pc.X() - pa.X(), pc.Y() - pa.Y(), pc.Z() - pa.Z())
            cross = (ab[1] * ac[2] - ab[2] * ac[1], ab[2] * ac[0] - ab[0] * ac[2], ab[0] * ac[1] - ab[1] * ac[0])
            area = sum(v * v for v in cross)
            pts.append((area, ((pa.X() + pb.X() + pc.X()) / 3, (pa.Y() + pb.Y() + pc.Y()) / 3,
                               (pa.Z() + pb.Z() + pc.Z()) / 3)))
        pts.sort(key=lambda t: -t[0])
        return [p for _, p in pts[:count]]
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    c = props.CentreOfMass()
    return [(c.X(), c.Y(), c.Z())]


class ModifiedMixin:
    """What a modified bought part's builder adds to its process's import builder: the bought part, the faces the
    changes made (DFM checks only those), and what Gusset measures against the bought solid."""

    def _init_modified(self, base: dict[str, Any], bought, regs: list[dict[str, Any]], opts: dict[str, Any]) -> None:
        loc = self._to_part()
        self.bought_solid = loc * bought if loc is not None else bought
        frames = base.get("frames") or {}
        self.base_frames = _transform_frames(frames, loc) if loc is not None else dict(frames)
        prov = base.get("provenance") or {}
        self.bought = {**{k: v for k, v in prov.items() if k not in ("frame_names", "datum_names")},
                       "component": self.part_decl.component, "label": base.get("label") or self.part_decl.component}
        self.base_threads = list(base.get("threads") or []) if loc is None else []
        self._regs = regs
        self._opts = opts
        self._new_faces: list | None = None

    @property
    def part_decl(self):
        return self.part_meta

    def _to_part(self):
        """The location that moved the edited solid into the builder's pose (None: not moved)."""
        return None

    # ------------------------------------------------------------------ faces
    def new_faces(self) -> list:
        """The faces of the finished part that the changes made (not on the bought part's surface)."""
        if self._new_faces is None:
            from OCP.BRepClass3d import BRepClass3d_SolidClassifier
            from OCP.BRepMesh import BRepMesh_IncrementalMesh
            from OCP.gp import gp_Pnt
            from OCP.TopAbs import TopAbs_ON

            from . import geom

            shape = self.part()
            BRepMesh_IncrementalMesh(shape.wrapped, MESH_DEFLECTION, False, 0.5, True)
            base = self.bought_solid.solids()[0].wrapped
            classifier = BRepClass3d_SolidClassifier(base)
            out = []
            for face in geom.faces(shape):
                wrapped = face.wrapped if hasattr(face, "wrapped") else face
                on = True
                for p in _sample_points(wrapped):
                    classifier.Perform(gp_Pnt(*p), ON_BOUNDARY)
                    if classifier.State() != TopAbs_ON:
                        on = False
                        break
                if not on:
                    out.append(wrapped)
            self._new_faces = out
        return self._new_faces

    def _on_changes(self, finding: Finding) -> bool:
        """Whether a finding is about the changes: it names no face or edge (the whole part: its material, maker,
        size), or one of its faces is new, or one of its edges borders a new face."""
        if finding.rule in STOCK_RULES:
            return False
        faces = [f.wrapped if hasattr(f, "wrapped") else f for f in finding.faces]
        edges = [e.wrapped if hasattr(e, "wrapped") else e for e in finding.edges]
        if not faces and not edges:
            return True
        new = self.new_faces()
        if any(f.IsSame(n) for f in faces for n in new):
            return True
        if not edges:
            return False
        from OCP.collections import IndexedDataMap_TopoDS_Shape_List_TopoDS_Shape_TopTools_ShapeMapHasher as EdgeFaces
        from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
        from OCP.TopExp import TopExp

        ancestors = EdgeFaces()
        TopExp.MapShapesAndAncestors_s(self.part().wrapped, TopAbs_EDGE, TopAbs_FACE, ancestors)
        for e in edges:
            if not ancestors.Contains(e):
                continue
            for f in ancestors.FindFromKey(e):
                if any(f.IsSame(n) for n in new):
                    return True
        return False

    def dfm(self) -> list[Finding]:
        return [f for f in super().dfm() if self._on_changes(f)]

    # ---------------------------------------------------------------- summary
    def modified_info(self) -> dict[str, Any]:
        """The bought part, the changes in the agent's words with what Gusset measures for each, the changes no
        listed one explains, the volume removed and how many faces DFM checked."""
        from .. import partdiff

        loc = self._to_part()
        regs = self._regs
        feats = partdiff.feature_changes(partdiff.features(self.bought_solid.wrapped),
                                         partdiff.features(self.part().wrapped))
        if loc is not None:  # the regions were measured before the lathe move: measure again in the part's pose
            regs, _ = partdiff.regions(self.bought_solid.wrapped, self.part().wrapped, self._opts)
        groups = partdiff.group_changes(regs, feats, self._opts)
        changes = list(self.part_decl.changes)
        matched = partdiff.match_notes(groups, regs, [{"what": c} for c in changes]) if groups else {
            "notes": [None] * len(changes), "unexplained": [], "also": {}}
        by_id = {g["id"]: g for g in groups}
        rows = []
        for text, gid in zip(changes, matched["notes"], strict=True):
            extra = [by_id[g]["text"] for g, n in matched.get("also", {}).items() if changes[n] == text]
            measured = by_id[gid]["text"] if gid in by_id else None
            rows.append({"text": text, "measured": " · ".join(filter(None, [measured, *extra])) or None})
        removed = sum(r["volume"] for r in regs if r["kind"] == "removed")
        out = {"bought": dict(self.bought), "changes": rows,
               "unexplained": [by_id[g]["text"] for g in matched["unexplained"] if g in by_id],
               "removed_volume": round(removed, 3), "checked_faces": len(self.new_faces()),
               "faces": len(self.part().faces())}
        if self.part_decl.why:
            out["why"] = self.part_decl.why
        not_checked = [*getattr(self, "not_checked", ()), *(r for r in STOCK_RULES if r.split(".")[0] ==
                                                             self.process.kind)]
        if not_checked:
            from .rules import RULES

            out["not_checked"] = not_checked
            out["not_checked_titles"] = [RULES[r].title for r in not_checked]
        return out

    def summary(self) -> dict[str, Any]:
        out = super().summary()
        out.pop("imported", None)  # its geometry is the bought component's, not a STEP file's
        out["modified"] = self.modified_info()
        return out


class ModifiedMachinedBuilder(ModifiedMixin, ImportedMachinedBuilder):
    """A bought part machined to fit: cut to length, drilled, tapped, a flat milled. ``setups=["+Z", "-Z"]``."""

    def __init__(self, part, shape, source: dict[str, Any], setups=("+Z", "-Z")):
        self.part_meta = part
        super().__init__(part, shape, source, setups=setups)


class ModifiedTurnedBuilder(ModifiedMixin, ImportedTurnedBuilder):
    """A bought part turned to fit (a shaft turned down, a groove, a bore): moved so its turning axis is Z."""

    def __init__(self, part, shape, source: dict[str, Any]):
        self.part_meta = part
        found = turning_axis(shape)
        super().__init__(part, shape, source)
        self._lathe = _to_lathe(shape, *found) if found is not None else None

    def _to_part(self):
        return self._lathe


MODIFIED_BUILDERS = {"machined": ModifiedMachinedBuilder, "turned": ModifiedTurnedBuilder}
