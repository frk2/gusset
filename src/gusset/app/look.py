"""How bodies look in the viewer: physically based finishes and the studio lighting.

Each body gets a finish from ``data/appearance.toml`` (metal by its material, a bought part by
its catalog family). The view shades with OCCT's PBR model and image-based lighting from a
generated studio environment (soft overhead light, two strip lights, a darker floor), so metals
reflect something and read as metal. The environment only lights the scene: the background
stays the plain gradient. Where the driver has no PBR (very old GL), the same finishes map to
Phong materials.
"""

from __future__ import annotations

import atexit
import functools
import math
import shutil
import tempfile
from pathlib import Path
from typing import Any

from OCP.Graphic3d import (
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

from ..processes import data

MSAA_SAMPLES = 8
ENV_FACE = 128  # cubemap face size in pixels; the lighting is soft, so it needs little detail
ENV_POW2 = 7  # baked IBL map size (2^7): small, so software GL (CI) bakes it fast
KEY_LIGHT = 1.0  # camera-relative key light, on top of the environment
IBL = 1.0  # under PBR the ambient light scales the image-based lighting
STUDIO_VERSION = 1


def _rgb(c) -> Quantity_Color:
    return Quantity_Color(float(c[0]), float(c[1]), float(c[2]), Quantity_TOC_RGB)


# ------------------------------------------------------------------ finishes
def finishes() -> dict[str, dict[str, Any]]:
    return data.load("appearance")["finish"]


def finish_name(provenance: dict[str, Any] | None) -> str:
    """The finish a body with this provenance gets (see appearance.toml)."""
    look = data.load("appearance")
    prov = provenance or {}
    if prov.get("kind") == "mock":
        return look.get("mock", look["default"])
    if prov.get("material"):
        canonical, info = data.material(str(prov["material"]))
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
    m.SetPBRMaterial(pbr)
    return m


# --------------------------------------------------------------- environment
def _studio(d):
    """Linear radiance (0..1) of the studio environment in world direction(s) ``d`` (Z up)."""
    import numpy as np

    x, y, z = d[..., 0], d[..., 1], d[..., 2]
    up = np.clip(z, 0.0, 1.0)
    down = np.clip(-z, 0.0, 1.0)
    az = np.arctan2(y, x)
    # A light studio: bright sky, a light floor that is brighter towards the front-left
    # (azimuth -135 deg, where the default iso camera stands) than the back-right, so faces
    # turned different ways read as different tones.
    toward_front_left = 0.5 + 0.5 * np.cos(az + math.radians(135))
    floor = 0.40 + 0.30 * toward_front_left - 0.15 * down
    sky = 0.64 + 0.18 * up
    v = np.where(z >= 0, sky, floor)

    def soft(axis, inner_deg, outer_deg):
        a = np.asarray(axis, dtype=float)
        a /= np.linalg.norm(a)
        c = x * a[0] + y * a[1] + z * a[2]
        ci, co = math.cos(math.radians(inner_deg)), math.cos(math.radians(outer_deg))
        return np.clip((c - co) / (ci - co), 0.0, 1.0)

    # an overhead softbox and two dark flags beside it: highlights and contrast on curved faces
    v = v + 0.45 * soft((-0.35, 0.45, 1.0), 22, 36)
    v = v - 0.45 * soft((0.9, 0.2, 0.35), 10, 22) - 0.35 * soft((-0.2, -0.95, 0.3), 8, 18)
    # two vertical strip lights near the horizon (rim highlights on cylinders and edges)
    for centre, width in ((math.radians(-20), math.radians(6)), (math.radians(150), math.radians(8))):
        da = np.abs((az - centre + math.pi) % (2 * math.pi) - math.pi)
        strip = np.clip((width - da) / (0.4 * width), 0.0, 1.0) * np.clip((0.75 - np.abs(z - 0.25)) / 0.2, 0.0, 1.0)
        v = v + 0.4 * strip
    v = np.clip(v, 0.0, 1.0)
    warm = np.stack([v * 1.0, v * 0.99, v * 0.97], axis=-1)  # a touch warm, like studio lamps
    return np.clip(warm, 0.0, 1.0)


def studio_image(face: int = ENV_FACE):
    """The studio environment as a packed cubemap strip (6 faces in a row) in OCCT's order.

    OCCT samples a cubemap in GL convention, which is world (x, y, z) = GL (z, x, y) for Gusset's
    Z-up views (checked with a direction-coded map)."""
    import numpy as np
    from PySide6.QtGui import QImage

    s = (np.arange(face) + 0.5) / face * 2 - 1
    sc, tc = np.meshgrid(s, s)  # sc across, tc down
    one = np.ones_like(sc)
    gl_faces = [  # +X -X +Y -Y +Z -Z, standard GL face directions
        (one, -tc, -sc), (-one, -tc, sc), (sc, one, tc), (sc, -one, -tc), (sc, -tc, one), (-sc, -tc, -one),
    ]
    tiles = []
    for gx, gy, gz in gl_faces:
        d = np.stack([gz, gx, gy], axis=-1)
        d /= np.linalg.norm(d, axis=-1, keepdims=True)
        lin = _studio(d)
        srgb = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * np.power(lin, 1 / 2.4) - 0.055)
        tiles.append((np.clip(srgb, 0, 1) * 255 + 0.5).astype(np.uint8))
    strip = np.ascontiguousarray(np.concatenate(tiles, axis=1))
    h, w = strip.shape[:2]
    return QImage(strip.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()


@functools.cache
def _workdir() -> Path:
    path = Path(tempfile.mkdtemp(prefix="gusset-look-"))
    atexit.register(shutil.rmtree, path, True)
    return path


@functools.cache
def studio_path() -> Path:
    """The studio cubemap as a PNG in a private temporary folder (OCCT loads textures from files)."""
    path = _workdir() / f"studio-v{STUDIO_VERSION}.png"
    if not studio_image().save(str(path)):
        raise OSError(f"cannot write {path}")
    return path


# --------------------------------------------------------------------- view
def has_pbr(driver) -> bool:
    try:
        return bool(driver.InquireLimit(Graphic3d_TypeOfLimit.Graphic3d_TypeOfLimit_HasPBR))
    except Exception:  # noqa: BLE001 - an old binding or driver: treat as no PBR
        return False


def setup_lights(viewer) -> None:
    """A camera-relative key light over the viewer's shoulder and a soft ambient fill (the
    environment does most of the lighting under PBR)."""
    from OCP.gp import gp_Dir
    from OCP.V3d import V3d_AmbientLight, V3d_DirectionalLight

    for light in list(_lights(viewer)):
        viewer.DelLight(light)
    key = V3d_DirectionalLight(gp_Dir(-0.35, 0.55, -1.0), Quantity_Color(1.0, 0.98, 0.95, Quantity_TOC_RGB), True)
    key.SetIntensity(KEY_LIGHT)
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


def setup_view(view, driver, restore_background) -> bool:
    """PBR shading, anti-aliasing and the studio environment for ``view``. ``restore_background``
    puts the plain background back once the environment is baked. True when PBR is on."""
    params = view.ChangeRenderingParams()
    params.NbMsaaSamples = MSAA_SAMPLES
    if not has_pbr(driver):
        view.SetShadingModel(Graphic3d_TypeOfShadingModel.Graphic3d_TypeOfShadingModel_Phong)
        return False
    params.PbrEnvPow2Size = ENV_POW2
    params.PbrEnvSpecMapNbLevels = 6
    params.PbrEnvBakingDiffNbSamples = 512
    params.PbrEnvBakingSpecNbSamples = 1024
    view.SetShadingModel(Graphic3d_TypeOfShadingModel.Graphic3d_TypeOfShadingModel_Pbr)
    cubemap = Graphic3d_CubeMapPacked(TCollection_AsciiString(str(studio_path())))
    # The environment is baked into IBL maps on the next redraw; afterwards the background can
    # go back to the gradient and the baked lighting stays.
    view.SetBackgroundCubeMap(cubemap, True, False)
    view.Redraw()
    restore_background()
    return True
