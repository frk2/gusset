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


def deflection(part_brep: str, fixed: list[Any], loaded: list[Any], force: float, direction, E: float, nu: float,
               size: float, max_nodes: int = 30000, contact: float = 0.05) -> dict[str, Any]:
    """Deflection of a part in its own coordinates. ``fixed`` and ``loaded`` are shapes in the
    part's coordinates; ``direction`` is the load direction in the part's coordinates; ``E``
    in MPa. Returns mm."""
    import numpy as np
    from skfem import Basis, ElementTetP2, ElementVector, FacetBasis, Functional, LinearForm, MeshTet, asm, condense
    from skfem import solve as fe_solve
    from skfem.models.elasticity import lame_parameters, linear_elasticity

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
    d = np.asarray(direction, dtype=float)
    d = d / (np.linalg.norm(d) or 1.0)
    # the supported part pushes on the facets that face it against the load (a seat's floor, not
    # its wall); when none do (a load across the faces), on every facet it touches
    normals = _outward_normals(mesh, touching)
    pushing = touching[normals @ d < -0.3]
    loaded_f = pushing if len(pushing) else touching

    element = ElementVector(ElementTetP2())
    basis = Basis(mesh, element, intorder=2)  # exact for P2 stiffness on straight tetrahedra
    lam, mu = lame_parameters(E, nu)
    K = asm(linear_elasticity(lam, mu), basis)
    fb = FacetBasis(mesh, element, facets=loaded_f)

    @Functional
    def area(w):
        return 1.0 + 0.0 * w.x[0]

    loaded_area = float(area.assemble(fb))
    traction = d * (force / loaded_area)

    @LinearForm
    def load(v, w):
        return traction[0] * v[0] + traction[1] * v[1] + traction[2] * v[2]

    f = asm(load, fb)
    fixed_dofs = basis.get_dofs(facets=fixed_f).all()
    t2 = time.perf_counter()
    u = fe_solve(*condense(K, f, D=fixed_dofs))
    t3 = time.perf_counter()

    @Functional
    def along(w):
        return w["u"][0] * d[0] + w["u"][1] * d[1] + w["u"][2] * d[2]

    mean = float(along.assemble(fb, u=fb.interpolate(u))) / loaded_area
    nodal = u[basis.nodal_dofs].T
    fixed_area = float(area.assemble(FacetBasis(mesh, element, facets=fixed_f)))
    return {
        "deflection": round(abs(mean), 6),
        "max_displacement": round(float(np.sqrt((nodal ** 2).sum(axis=1)).max()), 6),
        "force": round(float(force), 4),
        "direction": [round(float(v), 6) for v in d],
        "E_mpa": round(float(E), 1),
        "nu": nu,
        "tets": int(t.shape[1]),
        "nodes": int(p.shape[1]),
        "dofs": int(K.shape[0]),
        "mesh_size": round(used_size, 3),
        "fixed_area": round(fixed_area, 2),
        "loaded_area": round(loaded_area, 2),
        "load_on": "facets facing the load" if len(pushing) else "every touching facet",
        "seconds": {"mesh": round(t1 - t0, 3), "assemble": round(t2 - t1, 3), "solve": round(t3 - t2, 3)},
        "method": METHOD,
        "estimate": True,
    }


def solve_request(req: dict[str, Any]) -> dict[str, Any]:
    """Kernel op ``stiffness``: the part and the touching components with their placements in
    the solved assembly; the load in world coordinates."""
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
    dx, dy, dz = req.get("direction") or (0.0, 0.0, -1.0)
    from OCP.gp import gp_Vec

    v = gp_Vec(dx, dy, dz).Transformed(rot)
    direction = (v.X(), v.Y(), v.Z())
    if not Path(part).is_file():
        raise StiffnessError(f"{part} does not exist")
    E = float(req["E"]) * 1000.0  # GPa -> MPa (N/mm²)
    out = deflection(part, located(req["fixed"]), located(req["loaded"]), float(req["force"]), direction, E,
                     float(req.get("nu", 0.3)), float(req.get("size", 3.0)), int(req.get("max_nodes", 30000)),
                     float(req.get("contact", 0.05)))
    out["direction_world"] = [round(float(c), 6) for c in (dx, dy, dz)]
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

