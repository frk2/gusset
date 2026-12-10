"""How bodies look in the viewer: physically based finishes, the studio lighting, edges and outlines, and the ground.

Each body gets a finish from ``data/appearance.toml`` (metal by its material, a bought part by
its catalog family). The view shades with OCCT's PBR model and image-based lighting from a smooth studio made here
(``environment_path``): a bright sky overhead that falls off to a mid-grey floor, a little brighter towards the
front left. A metal's shading is what it reflects, so a face that looks up reflects the sky and a face that looks
sideways the darker horizon: the top, front and side of a box read as three tones and a tube shades from light to dark
across its diameter. The studio has no softboxes or walls, so nothing sweeps across a part as hard bands while the
view turns. A camera-relative key light adds a highlight on top. The environment only lights the scene: the
background stays the plain gradient (the theme's). Where the driver has no PBR (very old GL), the same finishes map to
Phong materials.

Every body traces its edges in the theme's edge colour (a lighter one on a near-black finish, where dark lines would
vanish), and on a hardware GPU also its outline (``body_edges``): OCCT's silhouette pass, which draws each closed solid
a second time.

The view has two quality tiers (``quality``). On a hardware GPU ("high") an overhead light casts
a shadow map onto a ground under the scene: a disc that fades into the background, so the
parts sit on something. Software OpenGL (Mesa llvmpipe: CI, virtual displays, a Windows VM)
gets "low": the same lighting and edges without the ground, shadow and outline, which would cost it frames.
``GUSSET_VIEW_QUALITY=high|low`` overrides the choice.
"""

from __future__ import annotations

import atexit
import functools
import json
import math
import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from OCP.Graphic3d import (
    Graphic3d_AlphaMode,
    Graphic3d_CubeMapPacked,
    Graphic3d_MaterialAspect,
    Graphic3d_NameOfMaterial,
    Graphic3d_PBRMaterial,
    Graphic3d_TypeOfLimit,
    Graphic3d_TypeOfMaterial,
    Graphic3d_TypeOfShadingModel,
)
from OCP.Quantity import Quantity_Color, Quantity_ColorRGBA, Quantity_TOC_RGB
from OCP.TCollection import TCollection_AsciiString

from ..geometry import VIEW_DEVIATION
from ..processes import data
from .theme import CURRENT

MSAA_SAMPLES = 8
# The studio (``environment_path``), in linear radiance by the direction's height z (-1 down, 1 up):
# ENV_FLOOR + ENV_SKY * ((1 + z) / 2) ** 2, plus up to ENV_SIDE towards the front left at the horizon.
ENV_FLOOR = 0.34
ENV_SKY = 0.72
ENV_SIDE = 0.16
ENV_FACE = 128  # each cube face's size in texels: the studio is smooth, so a small map loses nothing
ENV_POW2 = {"high": 9, "low": 7}  # baked IBL map size (2^n): sharper reflections on a GPU; small for software GL
KEY_LIGHT = {"high": 1.1, "low": 1.1}  # camera-relative key light, on top of the environment
SUN = 1.0  # the overhead light that casts the ground shadow ("high" only)
SUN_DIR = (0.06, 0.1, -1.0)  # nearly straight down: shadows fall under the parts, as under a softbox
SHADOW_MAP = 4096
IBL = 0.8  # under PBR the ambient light scales the image-based lighting
# Tessellation of curved faces (angle, chordal deviation relative to the body's size). A GPU draws the finer mesh
# at full rate (tubes and bores read round); software GL keeps OCCT's defaults, as the triangles cost it frames.
DEVIATION = VIEW_DEVIATION  # each tier's tessellation (the kernel meshes a body's BREP to it: geometry.py)
EDGE_WIDTH = 1.6  # px, a body's edges
OUTLINE_WIDTH = 2.2  # px, its silhouette ("high" only)
DARK_FINISH = 0.15  # a finish whose brightest channel is below this traces its edges in the theme's edge_on_dark
SOFTWARE_GL = ("llvmpipe", "softpipe", "swrast", "gdi generic", "microsoft basic", "lavapipe")


def _rgb(c) -> Quantity_Color:
    return Quantity_Color(float(c[0]), float(c[1]), float(c[2]), Quantity_TOC_RGB)


# ------------------------------------------------------------------ finishes
# Finishes worked out, by what of a provenance decides them: kept until ``forget_finishes`` (each build's scene
# preparation, on its reading thread). Working one out asks the data loader, which checks the maker data files on
# disk each time: a big model's first view spent a twentieth of a second of its UI thread there.
_appearance: dict[str, Any] = {}
_finish_names: dict[str, str] = {}


def forget_finishes() -> None:
    """Work finishes out afresh: a maker's stock, the makers the user added or the project's materials may have
    changed (``scene.prepare_scene`` calls this for each build)."""
    _appearance.clear()
    _finish_names.clear()


def _look() -> dict[str, Any]:
    if "look" not in _appearance:
        _appearance["look"] = data.load("appearance")
    return _appearance["look"]


def finishes() -> dict[str, dict[str, Any]]:
    return _look()["finish"]


def finish_name(provenance: dict[str, Any] | None) -> str:
    """The finish a body with this provenance gets (see appearance.toml): by process and family (a casting),
    by material, by family, by catalog family, else the default."""
    prov = provenance or {}
    bought = (prov.get("modified") or {}).get("bought")
    if bought:  # a modified bought part looks like the part it is bought as
        return finish_name(bought)
    lib = prov.get("library") or {}
    key = json.dumps([prov.get("kind"), prov.get("material"), prov.get("process"), lib.get("family"),
                      lib.get("generator"), lib.get("params")], sort_keys=True, default=str)
    name = _finish_names.get(key)
    if name is None:
        name = _finish_names[key] = _finish_name(prov)
    return name


def _finish_name(prov: dict[str, Any]) -> str:
    look = _look()
    if prov.get("kind") == "mock":
        return look.get("mock", look["default"])
    if prov.get("material"):
        canonical, info = data.material(str(prov["material"]))
        by_process = look.get("process", {}).get(str(prov.get("process") or ""), {})
        if info.get("family") in by_process:
            return by_process[info["family"]]
        if canonical in look.get("material", {}):
            return look["material"][canonical]
        fam = info.get("family")
        if fam in look.get("family", {}):
            return look["family"][fam]
    lib = prov.get("library") or {}
    if lib.get("family") or lib.get("generator"):
        from ..catalog.index import families, family_for_generator

        fam = families().get(lib.get("family") or "")
        if fam is None and lib.get("generator"):
            fam = family_for_generator(lib["generator"], lib.get("params"))
        by_catalog = look.get("catalog", {})
        for key in ((fam or {}).get("id"), (fam or {}).get("category")):
            if key in by_catalog:
                return by_catalog[key]
    return look["default"]


def finish(provenance: dict[str, Any] | None) -> dict[str, Any]:
    return finishes()[finish_name(provenance)]


def material(spec: dict[str, Any]) -> Graphic3d_MaterialAspect:
    """An OCCT material for a finish: PBR parameters, plus Phong colours for drivers without PBR."""
    base = [float(c) for c in spec["color"]]
    metallic = float(spec["metallic"])
    rough = float(spec["roughness"])
    m = Graphic3d_MaterialAspect(Graphic3d_NameOfMaterial.Graphic3d_NameOfMaterial_UserDefined)
    m.SetMaterialType(Graphic3d_TypeOfMaterial.Graphic3d_MATERIAL_PHYSIC)
    diffuse = [c * (1.0 - 0.75 * metallic) for c in base]
    specular = [0.25 * (1 - metallic) + c * metallic for c in base]
    m.SetAmbientColor(_rgb([0.25 * c for c in base]))
    m.SetDiffuseColor(_rgb(diffuse))
    m.SetSpecularColor(_rgb(specular))
    m.SetShininess(max(0.05, min(1.0, 1.0 - rough)))
    pbr = Graphic3d_PBRMaterial()
    pbr.SetColor(Quantity_ColorRGBA(base[0], base[1], base[2], 1.0))
    pbr.SetMetallic(metallic)
    pbr.SetRoughness(rough)
    if spec.get("emission"):  # light of its own (linear), on top of what the scene's light gives
        from OCP.collections import Vec3_float

        e = float(spec["emission"])
        pbr.SetEmission(Vec3_float(e, e, e))
    m.SetPBRMaterial(pbr)
    return m


def edge_color(spec: dict[str, Any]) -> tuple[float, float, float]:
    """The colour a body with this finish traces its edges in: the theme's, or its lighter one on a near-black finish."""
    return CURRENT.edge_on_dark if max(float(c) for c in spec["color"]) < DARK_FINISH else CURRENT.edge


def body_edges(drawer, spec: dict[str, Any], tier: str = "low") -> None:
    """Trace a body's edges (``EDGE_WIDTH``) in its finish's edge colour; on "high", also its outline. A see-through
    body (a mock) gets no outline: OCCT draws a silhouette only round closed, opaque solids. Call it after the body's
    SetMaterial, which gives it its own shading aspect (else the outline would go on the shared default)."""
    from OCP.Aspect import Aspect_TOL_SOLID
    from OCP.Prs3d import Prs3d_LineAspect

    color = _rgb(edge_color(spec))
    drawer.SetFaceBoundaryDraw(True)
    drawer.SetFaceBoundaryAspect(Prs3d_LineAspect(color, Aspect_TOL_SOLID, EDGE_WIDTH))
    if tier == "high" and not spec.get("transparency") and drawer.HasOwnShadingAspect():  # set by SetMaterial
        aspect = drawer.ShadingAspect().Aspect()
        aspect.SetDrawSilhouette(True)
        aspect.SetEdgeColor(color)
        aspect.SetEdgeWidth(OUTLINE_WIDTH)


# --------------------------------------------------------------- environment
def studio(face: int = ENV_FACE):
    """The studio's linear radiance as a packed cubemap strip (face, 6 * face, 3) of floats, in OCCT's face order.

    OCCT samples a cubemap in GL convention, which is world (x, y, z) = GL (z, x, y) for Gusset's Z-up views."""
    import numpy as np

    s = (np.arange(face) + 0.5) / face * 2 - 1
    sc, tc = np.meshgrid(s, s)
    one = np.ones_like(sc)
    gl_faces = [(one, -tc, -sc), (-one, -tc, sc), (sc, one, tc), (sc, -one, -tc), (sc, -tc, one), (-sc, -tc, -one)]
    tiles = []
    for gx, gy, gz in gl_faces:
        d = np.stack([gz, gx, gy], axis=-1)
        d /= np.linalg.norm(d, axis=-1, keepdims=True)
        x, y, z = d[..., 0], d[..., 1], d[..., 2]
        lum = ENV_FLOOR + ENV_SKY * ((1 + z) / 2) ** 2
        lum = lum + ENV_SIDE * (-(x + y) / math.sqrt(2)) * (1 - np.abs(z))  # the front left (iso camera's) side
        lum = np.clip(lum, 0.0, 1.0)
        tiles.append(np.stack([lum, lum * 0.99, lum * 0.97], axis=-1))  # a touch warm
    return np.concatenate(tiles, axis=1)


@functools.cache
def environment_path() -> Path:
    """The studio (``studio``) as an sRGB PNG: what the view bakes its image-based lighting from."""

    def make(path: Path) -> None:
        import numpy as np
        from PySide6.QtGui import QImage

        lin = studio()
        out = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * lin ** (1 / 2.4) - 0.055)
        rgb = np.ascontiguousarray((out * 255 + 0.5).astype(np.uint8))
        h, w = rgb.shape[:2]
        if not QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy().save(str(path), "PNG"):
            raise OSError(f"cannot write {path}")

    return _texture("studio", (make, studio, ENV_FLOOR, ENV_SKY, ENV_SIDE, ENV_FACE), make)


def _texture(name: str, recipe: tuple, make) -> Path:
    """A PNG that ``make(path)`` writes, kept in Gusset's cache folder under what it is made from (``recipe``: the
    functions and numbers): a later start finds it and costs the UI thread nothing (making one imports numpy and
    encodes a PNG: a sixth of a second as the window opened). Without a writable cache folder, the work folder."""
    import hashlib

    from ..catalog.images import cache_dir

    digest = hashlib.sha256(repr(_recipe_key(recipe)).encode()).hexdigest()[:16]
    folder = cache_dir() / "look"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        folder = _workdir()
    path = folder / f"{name}-{digest}.png"
    if path.is_file():
        return path
    tmp = path.with_name(f"{path.stem}-{os.getpid()}.part")
    try:
        make(tmp)
        os.replace(tmp, path)  # whole or not at all: another Gusset may be reading it
    except OSError:
        tmp.unlink(missing_ok=True)
        path = _workdir() / f"{name}.png"
        make(path)
    return path


def _recipe_key(value: Any) -> Any:
    """``value`` with each function replaced by its bytecode and constants: a change to how a texture is made is a
    new texture."""
    if callable(value) and hasattr(value, "__code__"):
        value = value.__code__
    if hasattr(value, "co_code"):
        return (value.co_code, tuple(_recipe_key(c) for c in value.co_consts))
    if isinstance(value, tuple):
        return tuple(_recipe_key(v) for v in value)
    return value


@functools.cache
def _workdir() -> Path:
    path = Path(tempfile.mkdtemp(prefix="gusset-look-"))
    atexit.register(shutil.rmtree, path, True)
    return path


# --------------------------------------------------------------------- view
def has_pbr(driver) -> bool:
    try:
        return bool(driver.InquireLimit(Graphic3d_TypeOfLimit.Graphic3d_TypeOfLimit_HasPBR))
    except Exception:  # noqa: BLE001 - an old binding or driver: treat as no PBR
        return False


def gl_device(view) -> str:
    """The OpenGL renderer and vendor strings of ``view``'s context, lower case."""
    from OCP.collections import IndexedDataMap_TCollection_AsciiString_TCollection_AsciiString as Info
    from OCP.Graphic3d import Graphic3d_DiagnosticInfo

    info = Info()
    view.DiagnosticInformation(info, Graphic3d_DiagnosticInfo.Graphic3d_DiagnosticInfo_Basic)
    out = {info.FindKey(i).ToCString(): info.FindFromIndex(i).ToCString() for i in range(1, info.Extent() + 1)}
    return f"{out.get('GLdevice', '')} {out.get('GLvendor', '')}".lower()


def quality(view) -> str:
    """"high" on a hardware GPU (ground and shadow), "low" on software OpenGL; ``GUSSET_VIEW_QUALITY`` overrides."""
    forced = os.environ.get("GUSSET_VIEW_QUALITY", "").strip().lower()
    if forced in ("high", "low"):
        return forced
    device = gl_device(view)
    return "low" if not device.strip() or any(s in device for s in SOFTWARE_GL) else "high"


def setup_meshing(drawer, tier: str = "low") -> None:
    """The tier's tessellation of curved faces (``DEVIATION``), meshed on all cores."""
    from OCP.BRepMesh import BRepMesh_IncrementalMesh

    BRepMesh_IncrementalMesh.SetParallelDefault_s(True)
    angle, coefficient = DEVIATION[tier]
    drawer.SetDeviationAngle(angle)
    drawer.SetDeviationCoefficient(coefficient)


def setup_lights(viewer, tier: str = "low") -> None:
    """A camera-relative key light over the viewer's shoulder and a soft ambient fill (the environment does most
    of the lighting under PBR). On "high", also a world-fixed overhead light that casts the ground shadow."""
    from OCP.gp import gp_Dir
    from OCP.V3d import V3d_AmbientLight, V3d_DirectionalLight

    for light in list(_lights(viewer)):
        viewer.DelLight(light)
    # The shadow-casting light goes first: OCCT's shader reads the shadow map at the light's index, so one
    # behind another light reads past its one shadow map and the shader fails to compile.
    if tier == "high":
        sun = V3d_DirectionalLight(gp_Dir(*SUN_DIR), Quantity_Color(1.0, 0.99, 0.97, Quantity_TOC_RGB), False)
        sun.SetIntensity(SUN)
        sun.SetCastShadows(True)
        viewer.AddLight(sun)
        viewer.SetLightOn(sun)
    key = V3d_DirectionalLight(gp_Dir(-0.35, 0.55, -1.0), Quantity_Color(1.0, 0.98, 0.95, Quantity_TOC_RGB), True)
    key.SetIntensity(KEY_LIGHT[tier])
    viewer.AddLight(key)
    viewer.SetLightOn(key)
    fill = V3d_AmbientLight(Quantity_Color(1.0, 1.0, 1.0, Quantity_TOC_RGB))
    fill.SetIntensity(IBL)
    viewer.AddLight(fill)
    viewer.SetLightOn(fill)


def _lights(viewer):
    viewer.InitDefinedLights()
    while viewer.MoreDefinedLights():
        yield viewer.DefinedLight()
        viewer.NextDefinedLights()


def setup_view(view, driver, restore_background, tier: str = "low") -> bool:
    """PBR shading, anti-aliasing, the studio environment and (on "high") shadow maps for ``view``.
    ``restore_background`` puts the plain background back once the environment is baked. True when PBR is on."""
    params = view.ChangeRenderingParams()
    params.NbMsaaSamples = MSAA_SAMPLES
    if tier == "high":
        params.ShadowMapResolution = SHADOW_MAP
        params.ShadowMapBias = 0.004
    if not has_pbr(driver):
        view.SetShadingModel(Graphic3d_TypeOfShadingModel.Graphic3d_TypeOfShadingModel_Phong)
        return False
    params.PbrEnvPow2Size = ENV_POW2[tier]
    params.PbrEnvSpecMapNbLevels = 6
    params.PbrEnvBakingDiffNbSamples = 512
    params.PbrEnvBakingSpecNbSamples = 1024
    view.SetShadingModel(Graphic3d_TypeOfShadingModel.Graphic3d_TypeOfShadingModel_Pbr)
    cubemap = Graphic3d_CubeMapPacked(TCollection_AsciiString(str(environment_path())))
    # The environment is baked into IBL maps on the next redraw; afterwards the background can
    # go back to the gradient and the baked lighting stays.
    view.SetBackgroundCubeMap(cubemap, True, False)
    view.Redraw()
    restore_background()
    return True


# -------------------------------------------------------------------- ground
GROUND_TEXTURE = 256
# The ground's brightness is mostly emission, with less of it lit: OCCT multiplies the lit part of a blended
# surface by its alpha twice (the emission once), so a lit-only floor darkens into a grey ring where it fades out.
# The lit part is what the shadow takes away. Each theme tunes both (``Theme.ground``) so the open floor meets its
# background.
GROUND_RAMP = 0.7  # the outer share of the disc's radius over which it fades out
GROUND_REACH = 1.6  # the disc's radius, in multiples of the scene's horizontal half-diagonal
GROUND_GAP = 0.002  # below the lowest point, in multiples of the scene's diagonal (no z-fighting with a base face)


@functools.cache
def ground_texture() -> Path:
    """A radial alpha ramp (opaque centre, transparent rim) for the ground disc, as a PNG."""

    def make(path: Path) -> None:
        import numpy as np
        from PySide6.QtGui import QImage

        n = GROUND_TEXTURE
        s = (np.arange(n) + 0.5) / n * 2 - 1
        x, y = np.meshgrid(s, s)
        r = np.sqrt(x * x + y * y)
        t = np.clip((1.0 - r) / GROUND_RAMP, 0.0, 1.0)
        alpha = t * t * (3 - 2 * t)  # smoothstep: no visible rim
        rgba = np.empty((n, n, 4), dtype=np.uint8)
        rgba[..., :3] = 255
        rgba[..., 3] = (alpha * 255 + 0.5).astype(np.uint8)
        image = QImage(np.ascontiguousarray(rgba).data, n, n, 4 * n, QImage.Format.Format_RGBA8888).copy()
        if not image.save(str(path), "PNG"):
            raise OSError(f"cannot write {path}")

    return _texture("ground", (make, GROUND_TEXTURE, GROUND_RAMP), make)


class Ground:
    """A ground under the scene that catches the overhead light's shadow and fades into the background.

    A textured square face with a radial alpha ramp, under the scene's bounding box, placed on each ``update``
    (the view's redraw). When the scene's bounds change it is made again in place (two triangles): OCCT draws no
    shaded faces of a textured shape that has a location or a replaced shape. It is not selectable, is hidden when
    the camera looks from the horizon or below, and stays out of the scene's bounds: ``aside`` marks it infinite
    while a fit or ``update`` measures them (OCCT never draws an infinite structure, so only meanwhile)."""

    def __init__(self, context):
        self.context = context
        self.ais = None
        self.placed: tuple[float, float, float, float] | None = None
        self.shown = False

    @staticmethod
    def _make(x: float, y: float, z: float, half: float):
        from OCP.AIS import AIS_TexturedShape
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
        from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

        face = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(x, y, z), gp_Dir(0, 0, 1)), -half, half, -half, half).Face()
        ais = AIS_TexturedShape(face)
        ais.SetTextureFileName(TCollection_AsciiString(str(ground_texture())))
        ais.SetTextureRepeat(False, 1.0, 1.0)
        ais.SetTextureMapOn()
        ais.EnableTextureModulate()
        color, emission = CURRENT.ground
        ais.SetMaterial(material({"color": color, "metallic": 0.0, "roughness": 0.95, "emission": emission}))
        drawer = ais.Attributes()
        drawer.SetFaceBoundaryDraw(False)
        drawer.SetFreeBoundaryDraw(False)
        drawer.ShadingAspect().Aspect().SetAlphaMode(Graphic3d_AlphaMode.Graphic3d_AlphaMode_Blend, 0.5)
        return ais

    @contextmanager
    def aside(self, view) -> Iterator[None]:
        """Leave the ground out of ``view``'s bounds (``FitAll``, ``MinMaxValues``) inside: infinite meanwhile, with
        OCCT's cached bounds dropped before and after."""
        ais = self.ais if self.shown else None
        if ais is None:
            yield
            return
        from OCP.Graphic3d import Graphic3d_ZLayerId_Default

        ais.SetInfiniteState(True)
        view.View().InvalidateZLayerBoundingBox(Graphic3d_ZLayerId_Default)
        try:
            yield
        finally:
            ais.SetInfiniteState(False)
            view.View().InvalidateZLayerBoundingBox(Graphic3d_ZLayerId_Default)

    def update(self, view) -> None:
        """Put the ground under what ``view`` shows (cheap when nothing moved)."""
        with self.aside(view):
            box = view.View().MinMaxValues(False)
        if box.IsVoid() or -view.Camera().Direction().Z() < 0.08:  # from the horizon or below
            self._show(False)
            return
        lo, hi = box.CornerMin(), box.CornerMax()
        diag = math.dist((lo.X(), lo.Y(), lo.Z()), (hi.X(), hi.Y(), hi.Z())) or 1.0
        reach = GROUND_REACH * max(math.hypot(hi.X() - lo.X(), hi.Y() - lo.Y()) / 2, 0.25 * diag)
        placed = ((lo.X() + hi.X()) / 2, (lo.Y() + hi.Y()) / 2, lo.Z() - GROUND_GAP * diag, reach)
        if self.placed is None or any(abs(a - b) > 1e-6 * diag for a, b in zip(placed, self.placed, strict=True)):
            self._show(False)
            self.placed = placed
            self.ais = self._make(*placed)
        self._show(True)

    def _show(self, on: bool) -> None:
        if on == self.shown or self.ais is None:
            return
        if on:
            self.context.Display(self.ais, 3, -1, False)  # 3: AIS_TexturedShape's textured shading
        else:
            self.context.Remove(self.ais, False)
        self.shown = on
