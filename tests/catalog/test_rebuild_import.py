"""Rebuilding a STEP import from first principles, through the service and the kernel: a made part's
``PART.imported(path, rebuild=...)`` and a bought component's ``rebuild.py``, the comparison on every build, the
switch back to the STEP (``set_part_geometry``), the faces the agent reads (``step_faces``) and undo. Synthetic
geometry only: a block whose STEP faces are all B-splines."""

from __future__ import annotations

import pytest
from build123d import Box, Cylinder, Pos, Solid, export_step

from gusset.kernel.client import KernelClient
from gusset.service import ProjectService, ServiceError

REBUILD = '''

def rebuild():
    from build123d import Box, Cylinder, Pos

    return Box(40, 30, 10) + Pos(0, 0, 10) * Cylinder({r}, 10)
'''


def block():
    return Box(40, 30, 10) + Pos(0, 0, 10) * Cylinder(6, 10)


@pytest.fixture
def spline_step(tmp_path):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert

    path = tmp_path / "foot.step"
    export_step(Solid(BRepBuilderAPI_NurbsConvert(block().wrapped, True).Shape()), str(path))
    return path


@pytest.fixture
def service(plate_project, my_library):
    kernel = KernelClient()
    s = ProjectService(plate_project, kernel)
    s.regen()
    yield s
    kernel.close()


def geometry(service, name):
    item = service.results[name]
    return item.get("geometry") or item["process_info"]["imported"]["geometry"]


def test_a_made_part_uses_its_rebuild_when_it_matches(service, spline_step):
    out = service.import_part_step(str(spline_step), "investment casting", maker="digitalmetal")
    name = out["part"]
    assert geometry(service, name) == {"source": "step", "rebuild": None}
    assert service.results[name]["provenance"]["geometry"] == "step"
    faces = service.step_faces(name)
    assert faces["part"] == name and faces["face_kinds"] == {"BSplineSurface": len(faces["faces"])}
    assert {f["kind"] for f in faces["faces"]} == {"BSplineSurface"} and faces["volume"] > 0

    path = service.root / "parts" / f"{name}.py"
    code = path.read_text(encoding="utf-8")
    code = code.replace(f'PART.imported("{name}.step")', f'PART.imported("{name}.step", rebuild=rebuild)')
    code = code.replace("\npart = ", REBUILD.format(r=6) + "\n\npart = ", 1)
    tried = service.try_part(name, code)
    assert tried["ok"] and tried["geometry"]["source"] == "rebuild" and tried["geometry"]["passed"]
    off = service.try_part(name, code.replace("Cylinder(6, 10)", "Cylinder(6.5, 10)"))
    assert off["ok"] and off["geometry"]["source"] == "step" and "0.500 mm" in off["geometry"]["reason"]

    service.edit_part(name, code)
    g = geometry(service, name)
    assert g["source"] == "rebuild" and g["spline_faces_rebuild"] == 0 and g["max_deviation"] < 0.02
    assert service.results[name]["provenance"]["geometry"] == "rebuild"
    assert (service.root / "parts" / f"{name}.step").read_bytes() == spline_step.read_bytes()

    out = service.set_part_geometry(name, "step")
    assert out["changed"] and out["geometry"]["source"] == "step" and out["geometry"]["rebuild"] == "kept"
    assert 'rebuild=rebuild, use="step")' in path.read_text(encoding="utf-8")
    assert service.set_part_geometry(name, "step")["changed"] is False
    out = service.set_part_geometry(name, "rebuild")
    assert out["geometry"]["source"] == "rebuild" and path.read_text(encoding="utf-8") == code
    service.undo()
    assert geometry(service, name)["rebuild"] == "kept"
    service.undo()
    assert geometry(service, name)["source"] == "rebuild"


def test_a_bought_component_uses_its_rebuild_py(service, spline_step):
    out = service.import_step(str(spline_step), "foot", vendor="own", description="a foot")
    comp = out["component"]
    assert service.results[comp].get("geometry") is None
    faces = service.step_faces(comp)
    assert faces["component"] == comp and faces["solids"] == 1

    with pytest.raises(ServiceError, match="must define rebuild"):
        service.component_rebuild(comp, "x = 1\n")
    out = service.component_rebuild(comp, REBUILD.format(r=6).lstrip())
    assert out["ok"] and out["geometry"]["source"] == "rebuild"
    assert service.results[comp]["provenance"]["geometry"] == "rebuild"
    assert (service.root / "components" / comp / "rebuild.py").is_file()

    out = service.set_part_geometry(comp, "step")
    assert out["geometry"]["rebuild"] == "kept"
    assert "[geometry]" in (service.root / "components" / comp / "component.toml").read_text(encoding="utf-8")
    out = service.set_part_geometry(comp, "rebuild")
    assert out["geometry"]["source"] == "rebuild"
    assert "[geometry]" not in (service.root / "components" / comp / "component.toml").read_text(encoding="utf-8")

    out = service.component_rebuild(comp, REBUILD.format(r=7).lstrip())  # off by 1 mm: the STEP stays
    assert out["geometry"]["source"] == "step" and out["geometry"]["rebuild"] == "checked"
    service.component_rebuild(comp, None)
    assert not (service.root / "components" / comp / "rebuild.py").exists()
    assert service.results[comp].get("geometry") is None
    service.undo()
    assert (service.root / "components" / comp / "rebuild.py").is_file()
    with pytest.raises(ServiceError, match="catalog component|no part or bought component"):
        service.step_faces("nothing_here")
