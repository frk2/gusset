"""Gusset's own component generators, for what bd_warehouse lacks: ISO 15 deep groove bearings
(bd_warehouse's stop at a 10 mm bore), NEMA stepper motors, round and D-profile shafts, rigid
shaft couplings, PEM-style self-clinching hardware and T-slot extrusions.

Runs in the kernel worker (build123d). Dimensions come from ``data/catalog.toml`` (and PEM holes
from ``data/pem.toml``), never from code. Each generator returns a build123d ``Part`` with a
``frames`` attribute: named joint frames in the part's own coordinates (``make_frame``), which
``catalog.build`` hands to the assembly like a part file's ``FRAMES``.

Conventions: a body that has an axis is built along +Z; frames that are axes have their origin on
the face where something enters, z pointing into or out of the part as named.
"""

from __future__ import annotations

from typing import Any

from ..assembly.frames import make_frame
from .index import CatalogError, catalog_data


def _part(shape, frames: dict[str, dict[str, Any]], label: str, threads: list[dict[str, Any]] | None = None):
    """The generator's Part with its frames and, for the viewer, its threads (``gusset/threads.py``'s hints:
    spec, origin, axis, the surface's radius, internal and optionally length)."""
    from build123d import Part

    part = shape if isinstance(shape, Part) else Part(shape.wrapped if hasattr(shape, "wrapped") else shape)
    part.label = label
    part.frames = frames
    part.threads = list(threads or [])
    return part


# --------------------------------------------------------------------------- stepper


def NemaStepper(size: str, **_: Any):  # noqa: N802 - named like the generator classes it stands beside
    """A NEMA stepper: square body below z = 0, the mounting face at z = 0 with the pilot boss and
    the shaft (with its D-flat) along +Z, four mounting holes on the hole pitch.

    Frames: ``face`` (the mounting face, z out = along the shaft, origin on the axis), ``shaft``
    (axis, origin on the mounting face, z along the shaft), ``shaft_tip`` (axis at the tip, z out),
    ``pilot`` (axis at the pilot's top), ``back`` (the rear face, z out), ``hole_1..4`` (axes of the
    mounting holes, origin on the face, z out of the motor)."""
    from build123d import Align, Axis, Box, Cylinder, Pos, chamfer

    frame, _, length = str(size).partition("-")
    data = catalog_data()["nema"].get(frame)
    if data is None:
        raise CatalogError(f"NEMA frame {frame!r} is not in the catalog; frames: {', '.join(catalog_data()['nema'])}")
    L = float(length or data["default"])
    f = data["flange"]
    body = Box(f, f, L, align=(Align.CENTER, Align.CENTER, Align.MAX))
    body = chamfer(body.edges().filter_by(Axis.Z), data["corner"])
    pilot = Pos(0, 0, 0) * Cylinder(data["pilot"] / 2, data["pilot_height"], align=(Align.CENTER, Align.CENTER, Align.MIN))
    shaft_len = data["shaft_length"]
    r = data["shaft"] / 2
    shaft = Cylinder(r, shaft_len, align=(Align.CENTER, Align.CENTER, Align.MIN))
    flat = data["flat_depth"]
    if flat:
        cut = Pos(r - flat + r, 0, shaft_len) * Box(2 * r, 2 * r + 1, data["flat_length"],
                                                     align=(Align.CENTER, Align.CENTER, Align.MAX))
        shaft = shaft - cut
    shape = body + pilot + shaft
    p = data["hole_pitch"] / 2
    centers = [(p, p), (-p, p), (-p, -p), (p, -p)]
    depth = data.get("hole_depth") if data["holes"] == "tapped" else data.get("flange_thickness", 5.0)
    for x, y in centers:
        shape -= Pos(x, y, 0) * Cylinder(data["hole"] / 2, depth, align=(Align.CENTER, Align.CENTER, Align.MAX))
    threads = [{"spec": data["hole_thread"], "origin": (x, y, 0), "axis": (0, 0, -1), "radius": data["hole"] / 2,
                "internal": True} for x, y in centers] if data["holes"] == "tapped" and data.get("hole_thread") else []
    src = f"NEMA {frame}"
    frames = {
        "face": make_frame((0, 0, 0), (0, 0, 1), "plane", x=(1, 0, 0), source=f"{src} mounting face, z along the shaft"),
        "shaft": make_frame((0, 0, 0), (0, 0, 1), "axis", x=(1, 0, 0), source=f"{src} shaft axis, origin on the face"),
        "shaft_tip": make_frame((0, 0, shaft_len), (0, 0, 1), "axis", x=(1, 0, 0), source=f"{src} shaft tip, z out"),
        "pilot": make_frame((0, 0, data["pilot_height"]), (0, 0, 1), "axis", x=(1, 0, 0),
                            source=f"{src} pilot boss Ø{data['pilot']:g}, origin on its top"),
        "back": make_frame((0, 0, -L), (0, 0, -1), "plane", source=f"{src} rear face"),
    }
    for i, (x, y) in enumerate(centers, 1):
        frames[f"hole_{i}"] = make_frame((x, y, 0), (0, 0, 1), "axis", x=(1, 0, 0),
                                         source=f"{src} mounting hole {i} ({data['hole_thread']})")
    return _part(shape, frames, f"NEMA {frame} x {L:g}", threads)


# --------------------------------------------------------------------------- bearings


def _iso15(designation: str) -> list[float]:
    for rows in catalog_data()["bearing_iso15"]["series"].values():
        if str(designation) in rows:
            return rows[str(designation)]
    names = [d for rows in catalog_data()["bearing_iso15"]["series"].values() for d in rows]
    raise CatalogError(f"no ISO 15 deep groove bearing {designation!r}; designations: {', '.join(names)}")


def DeepGrooveBearing(size: str, seal: str = "2RS", **_: Any):  # noqa: N802
    """An ISO 15 deep groove ball bearing along +Z from z = 0 (bore d, OD D, width B and the edge
    chamfer from ``data/catalog.toml`` ``[bearing_iso15]``). One solid: the inner and outer rings
    with seals (2RS) or shields (2Z) recessed between them, or for an open bearing the balls
    bridging the rings. The envelope is the standard's; the ring sections are representative.

    Frames: ``bore`` and ``outer`` (the axis, origin on the bottom face, z up), ``bottom`` (the z = 0
    face, z out = -Z), ``top`` (the far face, z out), ``center`` (the axis at mid-width)."""
    import math

    from build123d import Align, Cylinder, GeomType, Pos, Sphere, chamfer

    d, D, B, r = (float(v) for v in _iso15(size))
    if seal not in ("2RS", "2Z", "open"):
        raise CatalogError(f"seal must be 2RS, 2Z or open, got {seal!r}")
    a = (Align.CENTER, Align.CENTER, Align.MIN)
    section = (D - d) / 2
    wall = 0.3 * section
    inner_od, outer_id = d + 2 * wall, D - 2 * wall
    outer = Cylinder(D / 2, B, align=a) - Cylinder(outer_id / 2, B, align=a)
    inner = Cylinder(inner_od / 2, B, align=a) - Cylinder(d / 2, B, align=a)
    c = min(r, 0.4 * wall, 0.2 * B)

    def rim(shape, radius):
        return [e for e in shape.edges().filter_by(GeomType.CIRCLE) if abs(e.radius - radius) < 1e-6]

    outer = chamfer(rim(outer, D / 2), c)
    inner = chamfer(rim(inner, d / 2), c)
    shape = outer + inner
    if seal == "open":
        gap = (outer_id - inner_od) / 2
        ball = gap * 1.12  # the balls overlap both rings a little, so the bearing is one solid
        pitch = (inner_od + outer_id) / 4
        n = max(6, int(2 * math.pi * pitch / (ball * 1.45)))
        for i in range(n):
            ang = 2 * math.pi * i / n
            shape += Pos(pitch * math.cos(ang), pitch * math.sin(ang), B / 2) * Sphere(ball / 2)
    else:
        recess = min(0.5, 0.08 * B) if seal == "2RS" else min(0.35, 0.06 * B)
        web = Cylinder(outer_id / 2, B - 2 * recess, align=a) - Cylinder(inner_od / 2, B - 2 * recess, align=a)
        shape += Pos(0, 0, recess) * web
    text = {"2RS": "sealed", "2Z": "shielded", "open": "open"}[seal]
    frames = {
        "bore": make_frame((0, 0, 0), (0, 0, 1), "axis", x=(1, 0, 0), source=f"bore Ø{d:g} axis, origin on the bottom face"),
        "outer": make_frame((0, 0, 0), (0, 0, 1), "axis", x=(1, 0, 0), source=f"outer ring Ø{D:g} axis, origin on the bottom face"),
        "bottom": make_frame((0, 0, 0), (0, 0, -1), "plane", source="bearing bottom face"),
        "top": make_frame((0, 0, B), (0, 0, 1), "plane", source="bearing top face"),
        "center": make_frame((0, 0, B / 2), (0, 0, 1), "axis", x=(1, 0, 0), source="bearing axis at mid-width"),
    }
    return _part(shape, frames, f"bearing {size} {text}")


# --------------------------------------------------------------------------- shafts


def Shaft(size: str, length: float = 100.0, dcut: bool = False, flat_length: float | None = None, **_: Any):  # noqa: N802
    """A round (h6) or D-profile shaft along +Z from z = 0. Frames: ``axis`` (origin at z = 0),
    ``end_a`` (z = 0 face, z out = -Z), ``end_b`` (the far end, z out = +Z), ``tip`` (axis at the
    far end), ``mid`` (axis at mid-length) and for a D shaft ``flat`` (the flat's plane)."""
    from build123d import Align, Box, Cylinder, Pos

    d = float(size)
    L = float(length)
    if L <= 0:
        raise CatalogError("shaft length must be positive")
    shape = Cylinder(d / 2, L, align=(Align.CENTER, Align.CENTER, Align.MIN))
    frames = {
        "axis": make_frame((0, 0, 0), (0, 0, 1), "axis", x=(1, 0, 0), source=f"Ø{d:g} shaft axis, origin at end a"),
        "end_a": make_frame((0, 0, 0), (0, 0, -1), "plane", source="shaft end a"),
        "end_b": make_frame((0, 0, L), (0, 0, 1), "plane", source="shaft end b"),
        "tip": make_frame((0, 0, L), (0, 0, 1), "axis", x=(1, 0, 0), source="shaft axis at end b, z out"),
        "mid": make_frame((0, 0, L / 2), (0, 0, 1), "axis", x=(1, 0, 0), source="shaft axis at mid-length"),
    }
    if dcut:
        table = catalog_data()["shaft_dcut"]
        flats = dict(zip(table["diameters"], table["flat"], strict=True))
        flat = flats.get(int(d) if d.is_integer() else d)
        if flat is None:
            raise CatalogError(f"no D-profile shaft of {d:g} mm; diameters: {', '.join(map(str, table['diameters']))}")
        fl = float(flat_length or L)
        shape = shape - Pos(d / 2 - flat + d / 2, 0, L) * Box(d, d + 1, fl, align=(Align.CENTER, Align.CENTER, Align.MAX))
        frames["flat"] = make_frame((d / 2 - flat, 0, L - fl / 2), (1, 0, 0), "plane", source="D-flat")
    return _part(shape, frames, f"shaft Ø{d:g} x {L:g}")


# --------------------------------------------------------------------------- couplers


def ShaftCoupler(size: str, **_: Any):  # noqa: N802
    """A rigid set screw coupling along +Z: bore a from z = 0, bore b from the far end, each half
    the length, with an M3 set screw hole (tap drill) over each bore. Frames: ``bore_a`` (axis,
    origin on the z = 0 face, z into the coupling), ``bore_b`` (axis on the far face, z into it),
    ``center`` (axis at mid-length), ``end_a``, ``end_b`` (the faces, z out)."""
    from build123d import Align, Cylinder, Pos, Rot

    row = next((r for r in catalog_data()["coupler"] if r["size"] == str(size)), None)
    if row is None:
        raise CatalogError(f"no rigid coupling {size!r}; sizes: {', '.join(r['size'] for r in catalog_data()['coupler'])}")
    L, od = row["length"], row["od"]
    shape = Cylinder(od / 2, L, align=(Align.CENTER, Align.CENTER, Align.MIN))
    shape -= Cylinder(row["bore_a"] / 2, L / 2, align=(Align.CENTER, Align.CENTER, Align.MIN))
    shape -= Pos(0, 0, L) * Cylinder(row["bore_b"] / 2, L / 2, align=(Align.CENTER, Align.CENTER, Align.MAX))
    for z in (L / 4, 3 * L / 4):
        shape -= Pos(0, 0, z) * Rot(0, 90, 0) * Cylinder(1.25, od / 2 + 1, align=(Align.CENTER, Align.CENTER, Align.MIN))
    frames = {
        "bore_a": make_frame((0, 0, 0), (0, 0, 1), "axis", x=(1, 0, 0), source=f"bore a Ø{row['bore_a']:g}, z into the coupling"),
        "bore_b": make_frame((0, 0, L), (0, 0, -1), "axis", source=f"bore b Ø{row['bore_b']:g}, z into the coupling"),
        "center": make_frame((0, 0, L / 2), (0, 0, 1), "axis", x=(1, 0, 0), source="coupling axis at mid-length"),
        "end_a": make_frame((0, 0, 0), (0, 0, -1), "plane", source="end a"),
        "end_b": make_frame((0, 0, L), (0, 0, 1), "plane", source="end b"),
    }
    return _part(shape, frames, f"rigid coupling {size}")


# --------------------------------------------------------------------------- PEM


def PemHardware(size: str, length: float | None = None, **_: Any):  # noqa: N802
    """PEM-style self-clinching hardware (approximate geometry) with the sheet's far face at z = 0
    and the collar on top (the side it is pressed from is z < 0 for a nut). Nut (CLS): a collar
    above z = 0 with the thread (tap drill) through, a shank down into the sheet. Stud (FH): a head
    in the sheet's countersink and the threaded shank along +Z. Standoff (SO): a body along +Z with
    a tapped bore. Frames: ``axis`` (origin at z = 0, z up), ``seat`` (the face that sits on the
    sheet, z toward the sheet), ``top``."""
    from build123d import Align, Cylinder, Pos

    from ..processes import data as pdata

    found = pdata.pem(str(size))
    if found is None:
        raise CatalogError(f"no PEM part {size!r} in pem.toml")
    pn, row = found
    kind, thread = row["kind"], row["thread"]
    geo = catalog_data()["pem_geometry"][kind].get(thread)
    if geo is None:
        raise CatalogError(f"no geometry for {kind} {thread}")
    major = float(thread[1:])
    tap = round(major - 1.0825 * {"M3": 0.5, "M4": 0.7, "M5": 0.8, "M6": 1.0}.get(thread, major * 0.15), 2)
    sheet = row["min_sheet"]
    if kind == "nut":
        collar = Cylinder(geo["head"] / 2, geo["height"], align=(Align.CENTER, Align.CENTER, Align.MIN))
        shank = Pos(0, 0, 0) * Cylinder(row["hole"] / 2 - 0.02, sheet, align=(Align.CENTER, Align.CENTER, Align.MAX))
        shape = collar + shank
        shape -= Pos(0, 0, -sheet) * Cylinder(tap / 2, sheet + geo["height"], align=(Align.CENTER, Align.CENTER, Align.MIN))
        top = geo["height"]
        seat = make_frame((0, 0, 0), (0, 0, -1), "plane", source="collar underside (on the sheet)")
        threads = [{"spec": thread, "origin": (0, 0, -sheet), "axis": (0, 0, 1), "radius": tap / 2, "internal": True}]
    else:
        L = float(length or geo["length"])
        if kind == "stud":
            head = Cylinder(geo["head"] / 2, geo["height"], align=(Align.CENTER, Align.CENTER, Align.MAX))
            shank = Cylinder(major / 2, L, align=(Align.CENTER, Align.CENTER, Align.MIN))
            shape = head + shank
            seat = make_frame((0, 0, 0), (0, 0, -1), "plane", source="stud head face (flush in the sheet)")
            threads = [{"spec": thread, "origin": (0, 0, 0), "axis": (0, 0, 1), "radius": major / 2, "internal": False}]
        else:
            head = Cylinder(geo["head"] / 2, geo["height"], align=(Align.CENTER, Align.CENTER, Align.MAX))
            body = Cylinder(geo["body"] / 2, L, align=(Align.CENTER, Align.CENTER, Align.MIN))
            shape = head + body
            shape -= Pos(0, 0, -geo["height"]) * Cylinder(tap / 2, L + geo["height"], align=(Align.CENTER, Align.CENTER, Align.MIN))
            seat = make_frame((0, 0, 0), (0, 0, -1), "plane", source="standoff shoulder (on the sheet)")
            threads = [{"spec": thread, "origin": (0, 0, -geo["height"]), "axis": (0, 0, 1), "radius": tap / 2,
                        "internal": True}]
        top = L
    frames = {
        "axis": make_frame((0, 0, 0), (0, 0, 1), "axis", x=(1, 0, 0), source=f"{pn} axis, origin on the sheet face"),
        "seat": seat,
        "top": make_frame((0, 0, top), (0, 0, 1), "plane", source="top face"),
    }
    return _part(shape, frames, str(size), threads)


# --------------------------------------------------------------------------- T-slot


def TSlotExtrusion(size: str, length: float = 250.0, **_: Any):  # noqa: N802
    """A T-slot extrusion along +Z from z = 0: the outside rectangle with a T-slot centred on each
    pitch of every face and a centre bore per module (simplified for clearance and mating).
    Frames: ``axis`` (origin at end a), ``end_a`` (z = 0 face, z out = -Z), ``end_b`` (far end, z
    out), ``side_px``/``side_nx``/``side_py``/``side_ny`` (each face at mid-length, z out of the
    face) and ``slot_<side>_<n>`` (the n-th slot's opening on that face, at mid-length)."""
    from build123d import BuildSketch, Circle, Locations, Mode, Polygon, Rectangle, extrude

    row = next((r for r in catalog_data()["tslot"] if r["size"] == str(size)), None)
    if row is None:
        raise CatalogError(f"no T-slot profile {size!r}; sizes: {', '.join(r['size'] for r in catalog_data()['tslot'])}")
    L = float(length)
    w, h, pitch = row["width"], row["height"], row["pitch"]
    slot, lip, cavity, depth = row["slot"], row["lip"], row["cavity"], row["depth"]
    nx, ny = round(w / pitch), round(h / pitch)
    # one slot in face coordinates: u along the face, v inward from it (the opening between the
    # lips, then the cavity tapering back to the slot width so the corner webs stay whole)
    slot_uv = [(-slot / 2, -0.01), (slot / 2, -0.01), (slot / 2, lip), (cavity / 2, lip), (slot / 2, depth),
               (-slot / 2, depth), (-cavity / 2, lip), (-slot / 2, lip)]
    with BuildSketch() as sk:
        Rectangle(w, h)
        for i in range(nx):
            x = -w / 2 + pitch * (i + 0.5)
            Polygon(*[(x + u, h / 2 - v) for u, v in slot_uv], align=None, mode=Mode.SUBTRACT)
            Polygon(*[(x + u, -h / 2 + v) for u, v in slot_uv], align=None, mode=Mode.SUBTRACT)
        for j in range(ny):
            y = -h / 2 + pitch * (j + 0.5)
            Polygon(*[(w / 2 - v, y + u) for u, v in slot_uv], align=None, mode=Mode.SUBTRACT)
            Polygon(*[(-w / 2 + v, y + u) for u, v in slot_uv], align=None, mode=Mode.SUBTRACT)
        for i in range(nx):
            for j in range(ny):
                with Locations((-w / 2 + pitch * (i + 0.5), -h / 2 + pitch * (j + 0.5))):
                    Circle(row["bore"] / 2, mode=Mode.SUBTRACT)
    shape = extrude(sk.sketch, amount=L)
    frames = {
        "axis": make_frame((0, 0, 0), (0, 0, 1), "axis", x=(1, 0, 0), source="extrusion axis, origin at end a"),
        "end_a": make_frame((0, 0, 0), (0, 0, -1), "plane", x=(1, 0, 0), source="end a"),
        "end_b": make_frame((0, 0, L), (0, 0, 1), "plane", x=(1, 0, 0), source="end b"),
        "side_px": make_frame((w / 2, 0, L / 2), (1, 0, 0), "plane", x=(0, 0, 1), source="+X face at mid-length"),
        "side_nx": make_frame((-w / 2, 0, L / 2), (-1, 0, 0), "plane", x=(0, 0, 1), source="-X face at mid-length"),
        "side_py": make_frame((0, h / 2, L / 2), (0, 1, 0), "plane", x=(0, 0, 1), source="+Y face at mid-length"),
        "side_ny": make_frame((0, -h / 2, L / 2), (0, -1, 0), "plane", x=(0, 0, 1), source="-Y face at mid-length"),
    }
    for i in range(nx):
        x = -w / 2 + pitch * (i + 0.5)
        frames[f"slot_py_{i + 1}"] = make_frame((x, h / 2, L / 2), (0, 1, 0), "plane", x=(0, 0, 1), source=f"+Y slot {i + 1}")
        frames[f"slot_ny_{i + 1}"] = make_frame((x, -h / 2, L / 2), (0, -1, 0), "plane", x=(0, 0, 1), source=f"-Y slot {i + 1}")
    for j in range(ny):
        y = -h / 2 + pitch * (j + 0.5)
        frames[f"slot_px_{j + 1}"] = make_frame((w / 2, y, L / 2), (1, 0, 0), "plane", x=(0, 0, 1), source=f"+X slot {j + 1}")
        frames[f"slot_nx_{j + 1}"] = make_frame((-w / 2, y, L / 2), (-1, 0, 0), "plane", x=(0, 0, 1), source=f"-X slot {j + 1}")
    return _part(shape, frames, f"T-slot {row['size_text']} x {L:g}")
