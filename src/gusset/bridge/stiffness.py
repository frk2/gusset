"""Stiffness estimate of a bridge part: linear-elastic FE on a tetrahedral mesh.

Runs in the kernel worker. The part (a BREP in its own coordinates) is meshed with gmsh into
quadratic (P2) tetrahedra and solved with scikit-fem:

* the boundary facets that touch the *supporting* components (within ``contact`` mm) are
  fixed (all three displacements zero): the mounting faces are treated as clamped, which
  overstates the stiffness of a bolted joint a little;
* the load (``force`` N along ``direction``, world coordinates) is spread as a uniform
  traction over the facets that touch the *supported* components;
* the result is the area-weighted mean displacement of the loaded facets along the load, in
  mm: how far the supported component moves under that load.

It is an estimate (linear elastic, small strain, isotropic material, no fastener or contact
compliance), labelled as such wherever it is shown. ``tests/bridge`` checks it against a
hand-computed cantilever, PL³/3EI, within 10 %.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

METHOD = "linear FE estimate: gmsh P2 tetrahedra + scikit-fem; faces on the support fixed, load on the seat"


class StiffnessError(RuntimeError):
    pass


def _shape(brep: str):
    from ..geometry import read_brep

    return read_brep(brep)


def _local(placement_part, placement_other):
    """Transform from another component's coordinates into the part's own."""
    from ..assembly import pose

    return pose.mul(pose.inv(pose.from_list(placement_part)), pose.from_list(placement_other))


class _Toucher:
    """Distance from points to one shape (faces prefiltered by their bounding boxes)."""

    def __init__(self, shape, tol: float):
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        from OCP.TopAbs import TopAbs_FACE

        from ..geometry import indexed_map

        self.tol = tol
        self.faces = []
        m = indexed_map(shape, TopAbs_FACE)
        for i in range(1, m.Extent() + 1):
            f = m.FindKey(i)
            box = Bnd_Box()
            BRepBndLib.Add_s(f, box, False)
            box.Enlarge(tol * 2 + 1e-3)
            self.faces.append((f, box))

    def near(self, xyz) -> bool:
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
        from OCP.BRepExtrema import BRepExtrema_DistShapeShape
        from OCP.gp import gp_Pnt

        p = gp_Pnt(*xyz)
        vertex = None
        for f, box in self.faces:
            if box.IsOut(p):
                continue
            if vertex is None:
                vertex = BRepBuilderAPI_MakeVertex(p).Vertex()
            d = BRepExtrema_DistShapeShape(vertex, f)
            if d.IsDone() and d.Value() <= self.tol:
                return True
        return False


def _mesh(brep: str, size: float, max_nodes: int):
    """Tetrahedral mesh of a BREP: (points 3xN, tets 4xM, size used)."""
    import gmsh
    import numpy as np

    for _attempt in range(6):
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.option.setNumber("General.Verbosity", 1)
            gmsh.model.add("part")
            gmsh.model.occ.importShapes(brep)
            gmsh.model.occ.synchronize()
            if not gmsh.model.getEntities(3):
                raise StiffnessError("the part has no solid to mesh")
            gmsh.option.setNumber("Mesh.MeshSizeMax", size)
            gmsh.option.setNumber("Mesh.MeshSizeMin", size / 4)
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 12)
            gmsh.option.setNumber("Mesh.Algorithm3D", 1)
            gmsh.model.mesh.generate(3)
            tags, xyz, _ = gmsh.model.mesh.getNodes()
            types, _etags, enodes = gmsh.model.mesh.getElements(3)
        finally:
            gmsh.finalize()
        tets = [n for t, n in zip(types, enodes, strict=True) if t == 4]
        if not tets:
            raise StiffnessError("gmsh made no tetrahedra")
        if len(tags) <= max_nodes:
            break
        size *= 1.35
    else:
        raise StiffnessError(f"the mesh stays above {max_nodes} nodes")
    pts = xyz.reshape(-1, 3)
    inv = np.zeros(int(tags.max()) + 1, dtype=np.int64)
    inv[tags.astype(np.int64)] = np.arange(len(tags))
    t = inv[np.concatenate(tets).astype(np.int64)].reshape(-1, 4)
    used = np.unique(t)
    remap = np.full(len(pts), -1, dtype=np.int64)
    remap[used] = np.arange(len(used))
    return pts[used].T.copy(), remap[t].T.copy(), size


def _outward_normals(mesh, facets):
    """Unit outward normals of boundary facets."""
    import numpy as np

    p = mesh.p
    tri = mesh.facets[:, facets]
    a, b, c = p[:, tri[0]], p[:, tri[1]], p[:, tri[2]]
    n = np.cross((b - a).T, (c - a).T)
    elems = mesh.f2t[0, facets]
    other = []
    for k, e in enumerate(elems):
        verts = set(mesh.t[:, e].tolist()) - set(tri[:, k].tolist())
        other.append(verts.pop())
    inward = (p[:, other] - a).T
    flip = np.einsum("ij,ij->i", n, inward) > 0
    n[flip] *= -1
    return n / np.linalg.norm(n, axis=1)[:, None]


def deflection(part_brep: str, fixed: list[Any], loaded: list[Any], force: float, direction=None, E: float = 0.0,
               nu: float = 0.3, size: float = 3.0, max_nodes: int = 30000, contact: float = 0.05,
               cases: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Deflection of a part in its own coordinates. ``fixed`` and ``loaded`` are shapes in the
    part's coordinates; the load is ``force`` N along ``direction``, or along each of ``cases``
    (``{"name", "label", "direction"}``, part coordinates): the part is meshed and the stiffness
    factorized once, then each case is one more solve. ``E`` in MPa. Returns mm: the first case's
    numbers at the top level, every case under ``cases`` and the worst one under ``worst``."""
    import numpy as np
    from scipy.sparse.linalg import splu
    from skfem import Basis, ElementTetP2, ElementVector, FacetBasis, Functional, LinearForm, MeshTet, asm
    from skfem.models.elasticity import lame_parameters, linear_elasticity

    if cases is None:
        cases = [{"name": "load", "label": "along the load", "direction": direction if direction is not None
                  else (0.0, 0.0, -1.0)}]
    if not cases:
        raise StiffnessError("no load case")
    t0 = time.perf_counter()
    p, t, used_size = _mesh(part_brep, size, max_nodes)
    mesh = MeshTet(p, t)
    t1 = time.perf_counter()
    boundary = mesh.boundary_facets()
    centroids = mesh.p[:, mesh.facets[:, boundary]].mean(axis=1).T
    fixers = [_Toucher(s, contact) for s in fixed]
    loaders = [_Toucher(s, contact) for s in loaded]
    fixed_f = np.array([f for f, c in zip(boundary, centroids, strict=True) if any(x.near(c) for x in fixers)],
                       dtype=np.int64)
    held = set(fixed_f.tolist())
    touching = np.array([f for f, c in zip(boundary, centroids, strict=True)
                         if f not in held and any(x.near(c) for x in loaders)], dtype=np.int64)
    if len(fixed_f) == 0:
        raise StiffnessError("no face of the part touches the supporting component (nothing to fix)")
    if len(touching) == 0:
        raise StiffnessError("no face of the part touches the supported component (nowhere to put the load)")
    normals = _outward_normals(mesh, touching)

    element = ElementVector(ElementTetP2())
    basis = Basis(mesh, element, intorder=2)  # exact for P2 stiffness on straight tetrahedra
    lam, mu = lame_parameters(E, nu)
    K = asm(linear_elasticity(lam, mu), basis).tocsr()
    fixed_dofs = basis.get_dofs(facets=fixed_f).all()
    free = np.setdiff1d(np.arange(K.shape[0]), fixed_dofs)
    lu = splu(K[free][:, free].tocsc())
    t2 = time.perf_counter()

    @Functional
    def area(w):
        return 1.0 + 0.0 * w.x[0]

    @Functional
    def ux(w):
        return w["u"][0]

    @Functional
    def uy(w):
        return w["u"][1]

    @Functional
    def uz(w):
        return w["u"][2]

    results = []
    for case in cases:
        d = np.asarray(case["direction"], dtype=float)
        d = d / (np.linalg.norm(d) or 1.0)
        # the supported part pushes on the facets that face it against the load (a seat's floor, not
        # its wall); when none do (a load across the faces), on every facet it touches
        pushing = touching[normals @ d < -0.3]
        loaded_f = pushing if len(pushing) else touching
        fb = FacetBasis(mesh, element, facets=loaded_f)
        loaded_area = float(area.assemble(fb))
        traction = d * (force / loaded_area)

        @LinearForm
        def load(v, w, traction=traction):
            return traction[0] * v[0] + traction[1] * v[1] + traction[2] * v[2]

        f = asm(load, fb)
        u = np.zeros(K.shape[0])
        u[free] = lu.solve(f[free])
        uf = fb.interpolate(u)
        mean = np.array([ux.assemble(fb, u=uf), uy.assemble(fb, u=uf), uz.assemble(fb, u=uf)]) / loaded_area
        nodal = u[basis.nodal_dofs].T
        results.append({
            "name": case.get("name", "load"),
            "label": case.get("label", case.get("name", "load")),
            "direction": [round(float(v), 6) for v in d],
            "deflection": round(abs(float(mean @ d)), 6),
            "displacement": [round(float(v), 6) for v in mean],
            "max_displacement": round(float(np.sqrt((nodal ** 2).sum(axis=1)).max()), 6),
            "loaded_area": round(loaded_area, 2),
            "load_on": "facets facing the load" if len(pushing) else "every touching facet",
        })
    t3 = time.perf_counter()
    fixed_area = float(area.assemble(FacetBasis(mesh, element, facets=fixed_f)))
    first = results[0]
    worst = max(results, key=lambda r: r["deflection"])
    return {
        "deflection": first["deflection"],
        "max_displacement": first["max_displacement"],
        "force": round(float(force), 4),
        "direction": first["direction"],
        "cases": results,
        "worst": worst["name"],
        "E_mpa": round(float(E), 1),
        "nu": nu,
        "tets": int(t.shape[1]),
        "nodes": int(p.shape[1]),
        "dofs": int(K.shape[0]),
        "mesh_size": round(used_size, 3),
        "fixed_area": round(fixed_area, 2),
        "loaded_area": first["loaded_area"],
        "load_on": first["load_on"],
        "seconds": {"mesh": round(t1 - t0, 3), "assemble": round(t2 - t1, 3), "solve": round(t3 - t2, 3)},
        "method": METHOD,
        "estimate": True,
    }


def weakest_horizontal(cases: list[dict[str, Any]], force: float) -> dict[str, Any] | None:
    """The horizontal direction the part gives most in, from the X and Y cases: the largest
    eigenvalue of the (symmetrized) 2x2 compliance their mean displacements span. None without
    both cases."""
    import numpy as np

    by_dir = {}
    for c in cases:
        d = np.asarray(c["direction"], dtype=float)
        if abs(d[2]) < 1e-9 and abs(abs(d[0]) - 1) < 1e-9:
            by_dir["x"] = np.asarray(c["displacement"][:2]) * np.sign(d[0])
        elif abs(d[2]) < 1e-9 and abs(abs(d[1]) - 1) < 1e-9:
            by_dir["y"] = np.asarray(c["displacement"][:2]) * np.sign(d[1])
    if set(by_dir) != {"x", "y"} or force <= 0:
        return None
    C = np.column_stack([by_dir["x"], by_dir["y"]]) / force
    C = (C + C.T) / 2
    vals, vecs = np.linalg.eigh(C)
    k = int(np.argmax(vals))
    v = vecs[:, k]
    if v[0] < 0 or (abs(v[0]) < 1e-12 and v[1] < 0):
        v = -v
    angle = round(float(np.degrees(np.arctan2(v[1], v[0]))), 1) + 0.0
    if abs(angle) < 0.5:
        angle = 0.0  # no "-0°"
    return {"name": "side_weakest", "label": f"sideways, weakest direction ({angle:.0f}° from X)",
            "direction": [round(float(v[0]), 6), round(float(v[1]), 6), 0.0],
            "deflection": round(float(abs(vals[k]) * force), 6), "angle_deg": round(angle, 1),
            "from": "the X and Y cases (2x2 compliance)"}


def solve_request(req: dict[str, Any]) -> dict[str, Any]:
    """Kernel op ``stiffness``: the part and the touching components with their placements in
    the solved assembly; the load in world coordinates (``direction``, or ``cases`` each with a
    world ``direction``)."""
    from OCP.gp import gp_Vec
    from OCP.TopLoc import TopLoc_Location

    from ..assembly import pose

    part = req["part"]
    placement = req.get("placement") or pose.to_list(pose.identity())

    def located(entries: list[dict[str, Any]]) -> list[Any]:
        out = []
        for e in entries:
            shape = _shape(e["brep"])
            out.append(shape.Moved(TopLoc_Location(_local(placement, e.get("placement") or placement))))
        return out

    rot = pose.inv(pose.from_list(placement))

    def local(direction) -> tuple[float, float, float]:
        dx, dy, dz = direction
        v = gp_Vec(dx, dy, dz).Transformed(rot)
        return (v.X(), v.Y(), v.Z())

    world_cases = req.get("cases") or [{"name": "load", "label": "along the load",
                                        "direction": req.get("direction") or (0.0, 0.0, -1.0)}]
    cases = [dict(c, direction=local(c["direction"])) for c in world_cases]
    if not Path(part).is_file():
        raise StiffnessError(f"{part} does not exist")
    E = float(req["E"]) * 1000.0  # GPa -> MPa (N/mm²)
    out = deflection(part, located(req["fixed"]), located(req["loaded"]), float(req["force"]), None, E,
                     float(req.get("nu", 0.3)), float(req.get("size", 3.0)), int(req.get("max_nodes", 30000)),
                     float(req.get("contact", 0.05)), cases=cases)
    # report every case's direction and displacement in world coordinates
    fwd = pose.from_list(placement)
    for c, wc in zip(out["cases"], world_cases, strict=True):
        c["direction"] = [round(float(v), 6) for v in wc["direction"]]
        v = gp_Vec(*c["displacement"]).Transformed(fwd)
        c["displacement"] = [round(v.X(), 6), round(v.Y(), 6), round(v.Z(), 6)]
    out["direction_world"] = out["cases"][0]["direction"]
    out["direction"] = out["direction_world"]
    if req.get("weakest_horizontal"):
        weak = weakest_horizontal(out["cases"], float(req["force"]))
        if weak is not None:
            out["weakest_horizontal"] = weak
    return out


def cantilever(force: float, length: float, width: float, height: float, E: float) -> float:
    """Tip deflection of an end-loaded cantilever, PL³ / 3EI (E in MPa, mm)."""
    inertia = width * height ** 3 / 12
    return force * length ** 3 / (3 * E * inertia)


def mesh_size(bbox_size: list[float], thickness: float | None, data: dict[str, Any]) -> float:
    """Starting mesh size: the thinnest section times the factor, clamped."""
    thin = thickness if thickness else min(v for v in bbox_size if v > 0)
    s = thin * float(data["size_factor"])
    return max(float(data["min_size"]), min(float(data["max_size"]), s, max(bbox_size) / 6 if bbox_size else s))

