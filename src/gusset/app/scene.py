"""Scene content shared by the live viewer and offscreen renders: colours and layout."""

from __future__ import annotations

import hashlib
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # OCCT's bindings load when a shape is read or laid out, not with the window (app/viewport.py)
    from OCP.gp import gp_Trsf
    from OCP.TopoDS import TopoDS_Shape

# Tag colours follow the design mockups (Scratchpad "Gusset — design & mockups").
TAG_COLORS = {
    "SHEET": "#5b6b86",
    "TUBE": "#46748c",
    "MACHINED": "#6c5a8a",
    "TURNED": "#3d7a6a",
    "PRINTED": "#8a6a2e",
    "CAST": "#7a5a4a",
    "BOUGHT": "#6b6860",
    "MOCK": "#5c5f9e",  # a mock part: its source is not decided yet
}
# Body colours in the viewport: lighter versions of the tag colours.
BODY_COLORS = {
    "SHEET": (0.55, 0.65, 0.82),
    "TUBE": (0.50, 0.72, 0.84),
    "MACHINED": (0.70, 0.64, 0.84),
    "TURNED": (0.50, 0.76, 0.66),
    "PRINTED": (0.93, 0.68, 0.35),
    "CAST": (0.80, 0.64, 0.56),
    "BOUGHT": (0.62, 0.61, 0.58),
    "MOCK": (0.62, 0.64, 0.82),
}
LAYOUT_GAP = 15.0
SHAPE_CACHE_BYTES = 192 * 2**20  # BREP files' bytes whose shapes ``read_shape`` keeps (the newest always)


def tag_group(tag: str) -> str:
    return tag if tag in ("SHEET", "TUBE", "MACHINED", "TURNED", "PRINTED", "CAST", "MOCK") else "BOUGHT"


@dataclass
class SceneItem:
    """One body in the viewport: a component instance of the assembly (``placement`` from the
    solved joints) or, without one, a part or component laid out beside the assembly."""

    name: str  # instance name (= the part/component name when it is not an instance)
    kind: str  # "part" | "component"
    tag: str
    shape: TopoDS_Shape
    provenance: dict[str, Any] = field(default_factory=dict)
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    flat: bool = False  # showing a sheet metal part's flat pattern instead of the folded part
    overlay: TopoDS_Shape | None = None  # extra lines drawn on top (the flat pattern's bend lines)
    source: str = ""  # the part or component it is an instance of
    placement: gp_Trsf | None = None  # assembly placement; None = laid out by ``arrange``
    datums: dict[str, dict[str, Any]] = field(default_factory=dict)  # the source's datums (own coordinates)
    threads: list[dict[str, Any]] = field(default_factory=list)  # cosmetic threads (gusset/threads.py; own coordinates)

    def __post_init__(self) -> None:
        self.source = self.source or self.name

    @property
    def instance(self) -> bool:
        return self.placement is not None

    def trsf(self) -> gp_Trsf:
        if self.placement is not None:
            return self.placement
        from OCP.gp import gp_Trsf, gp_Vec

        t = gp_Trsf()
        t.SetTranslation(gp_Vec(*self.offset))
        return t


_shapes: OrderedDict[str, tuple[TopoDS_Shape, int]] = OrderedDict()  # content hash -> (shape, file size)
_shapes_lock = threading.Lock()


def read_shape(path: str | Path) -> TopoDS_Shape:
    """A BREP file's shape: the same object for the same bytes. A rebuild that leaves a part as it was, or a task's
    sandbox copy of it, then gives the viewer the shape it shows already, which it keeps showing as it is
    (``ViewerCore.set_items``) instead of reading, meshing and presenting it again: a big component took a quarter
    of a second to read, with the GIL held. Any thread."""
    from ..geometry import read_brep

    path = Path(path)
    before = os.stat(path)
    data = path.read_bytes()
    key = hashlib.blake2b(data, digest_size=20).hexdigest()
    with _shapes_lock:
        hit = _shapes.get(key)
        if hit is not None:
            _shapes.move_to_end(key)
            return hit[0]
    shape = read_brep(path)
    after = os.stat(path)
    if (before.st_ino, before.st_mtime_ns, before.st_size) != (after.st_ino, after.st_mtime_ns, after.st_size):
        return shape  # replaced while it was read: not known to be those bytes
    with _shapes_lock:
        _shapes[key] = (shape, len(data))
        total = sum(size for _shape, size in _shapes.values())
        while total > SHAPE_CACHE_BYTES and len(_shapes) > 1:
            _key, (_shape, size) = _shapes.popitem(last=False)
            total -= size
    return shape


def arrange(items: list[SceneItem]) -> None:
    """Lay the items that have no assembly placement out in a row along X, sitting on Z = 0,
    beside the placed ones (display only; references stay in each component's own coordinates)."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.TopLoc import TopLoc_Location

    from ..geometry import bbox

    placed = Bnd_Box()
    for item in items:
        if item.placement is not None:
            BRepBndLib.Add_s(item.shape.Moved(TopLoc_Location(item.placement)), placed)
    cursor = 0.0
    if not placed.IsVoid():
        cursor = placed.CornerMax().X() + 3 * LAYOUT_GAP
    for item in items:
        if item.placement is not None:
            continue
        b = bbox(item.shape)
        (x0, y0, z0), (x1, y1, _z1) = b["min"], b["max"]
        item.offset = (cursor - x0, -(y0 + y1) / 2, -z0)
        cursor += (x1 - x0) + LAYOUT_GAP


def loose_names(results: list[dict[str, Any]], assembly: dict[str, Any] | None) -> list[str]:
    """Parts and components that are not instanced in a (solved) assembly."""
    if not assembly or not assembly.get("ok"):
        return []
    used = {i["source"] for i in assembly.get("instances", [])}
    return [r["name"] for r in results if r["name"] not in used]


def items_from_results(results: list[dict[str, Any]], assembly: dict[str, Any] | None = None,
                       loose: bool | set[str] | None = True) -> list[SceneItem]:
    """Scene items: the assembly's instances at their placements, then the built parts and
    components that have no instance, laid out beside it (reads the BREP files; instances share
    their source's shape). With a solved assembly, ``loose`` says which of those to show: all
    (True), none (None/False) or the named ones; without one, every part is shown."""
    from ..assembly.pose import from_list

    by_name = {r["name"]: r for r in results if r.get("ok") and r.get("brep")}
    shapes: dict[str, TopoDS_Shape] = {}

    def shape(name: str) -> TopoDS_Shape:
        if name not in shapes:
            shapes[name] = read_shape(by_name[name]["brep"])
        return shapes[name]

    out = []
    instanced: set[str] = set()
    if assembly and assembly.get("ok"):
        for inst in assembly.get("instances", []):
            src = inst["source"]
            if src not in by_name or not inst.get("placement"):
                continue
            instanced.add(src)
            prov = by_name[src].get("provenance") or {}
            out.append(SceneItem(name=inst["name"], kind=by_name[src]["kind"], tag=prov.get("tag", "BOUGHT"),
                                 shape=shape(src), provenance=prov, source=src,
                                 placement=from_list(inst["placement"]), datums=_datums(by_name[src]),
                                 threads=list(by_name[src].get("threads") or [])))
    has_assembly = bool(assembly and assembly.get("ok"))
    for r in results:
        if r["name"] not in by_name or r["name"] in instanced:
            continue
        if has_assembly and loose is not True and r["name"] not in (loose or set()):
            continue  # not in the assembly: listed in the tree, hidden from the assembly view
        prov = r.get("provenance") or {}
        out.append(SceneItem(name=r["name"], kind=r["kind"], tag=prov.get("tag", "BOUGHT"), shape=shape(r["name"]),
                             provenance=prov, datums=_datums(r), threads=list(r.get("threads") or [])))
    return out


def prepare_scene(items: list[SceneItem], assembly: dict[str, Any] | None = None) -> None:
    """Do ahead, on the thread that read the shapes, what the viewer would otherwise do on the UI thread: load the
    items' finishes and build their threads' and the assembly's weld beads' triangle meshes (``cosmetics``). Short
    calls only: OCP holds the GIL, so one long call here would stall the UI thread all the same."""
    from . import cosmetics, look

    look.forget_finishes()  # this build's: the UI thread finds them worked out
    for item in items:
        try:
            look.finish(item.provenance)
            for spec in item.threads:
                cosmetics.thread_arrays(spec, item.provenance)
        except Exception:  # noqa: BLE001 - only drawn: the viewer meets the same error and skips it
            continue
    if assembly and assembly.get("ok"):
        cosmetics.prepare(assembly.get("cosmetics"), {i.name: i.provenance for i in items})


def _datums(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {k: v for k, v in (result.get("frames") or {}).items() if isinstance(v, dict) and v.get("datum")}


def flat_variant(item: SceneItem, result: dict[str, Any]) -> SceneItem:
    """The flat-pattern view of a sheet metal part (its blank and bend lines), or the item itself."""
    flat = result.get("flat") or {}
    if not flat.get("brep"):
        return item
    overlay = read_shape(flat["bend_lines"]) if flat.get("bend_lines") else None
    return SceneItem(name=item.name, kind=item.kind, tag=item.tag, shape=read_shape(flat["brep"]),
                     provenance=item.provenance, flat=True, overlay=overlay, source=item.source,
                     placement=item.placement)
