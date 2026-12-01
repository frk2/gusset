"""The catalog: every generator builds with provenance and frames, search ranks the expected
entries first, drop in adds the component and the suggested joint as one history step, STEP
import (mm, inch, several solids, frames and spec), My library (refuses McMaster), frame edits,
and no McMaster network access outside the in-app browser and the API client."""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path

import pytest

from gusset.catalog import index as ix
from gusset.catalog import library
from gusset.catalog.search import search
from gusset.kernel.client import KernelClient
from gusset.provenance import parse_bought
from gusset.service import ProjectService, ServiceError
from gusset.vendors import mcmaster
from tests.conftest import REPO

# one representative size per family (bd_warehouse and Gusset's own), with frames it must have
REPRESENTATIVE = {
    "bearing_deep_groove/M10-26-8": ("bore", "outer", "top", "bottom"),
    "bearing_deep_groove/M8-22-7": ("bore", "outer"),
    "deep_groove/6205": ("bore", "outer", "top", "bottom", "center"),
    "deep_groove/623": ("bore", "outer", "top", "bottom"),
    "bearing_angular/M12-32-10": ("bore", "outer"),
    "bearing_roller/M15-35-11": ("bore", "outer"),
    "bearing_tapered/M15-42-14.25": ("bore", "outer"),
    "shcs/M4-0.7": ("axis", "head", "tip"),
    "button_head/M4-0.7": ("axis", "head", "tip"),
    "countersunk/M5-0.8": ("axis", "head", "tip"),
    "hex_bolt/M6-1": ("axis", "head", "tip"),
    "pan_head/M3-0.5": ("axis", "head", "tip"),
    "set_screw/M3-0.5": ("axis", "top", "bottom"),
    "shoulder_screw/M6-1": ("axis", "head"),
    "hex_nut/M4-0.7": ("axis", "top", "bottom"),
    "flange_nut/M5-0.8": ("axis",),
    "square_nut/M5-0.8": ("axis",),
    "cap_nut/M6-1": ("axis",),
    "washer/M5": ("axis", "top", "bottom"),
    "lock_washer/M5": ("axis",),
    "heat_set/M3-0.5-5.7": ("axis", "top", "bottom"),
    "o_ring/012": ("axis",),
    "external_snap_ring/8": ("axis",),
    "internal_snap_ring/22": ("axis",),
    "shaft_key/10": ("bottom",),
    "spur_gear/m1-z20": ("bore_a", "bore_b", "center"),
    "sprocket/25-15": ("bore_a",),
    "flexible_coupler/8mm": ("bore_a", "bore_b"),
    "lock_collar/8mm": ("bore_a",),
    "eccentric_bushing/5-6": ("bore_a",),
    "pipe/1/2": ("axis", "end_a", "end_b"),
    "slip_on_flange/1": ("bore_a",),
    "iso_thread/M8": ("axis",),
    "v_slot/20x20": ("axis", "end_a", "end_b", "side_px"),
    "t_slot/2020": ("axis", "end_a", "end_b", "side_px", "slot_px_1"),
    "t_slot/4040": ("slot_px_1",),
    "nema_stepper/17-48": ("face", "shaft", "shaft_tip", "pilot", "hole_1", "hole_4"),
    "nema_stepper/23-56": ("face", "shaft_tip", "pilot"),
    "shaft_round/8": ("axis", "end_a", "end_b", "tip"),
    "shaft_dcut/5": ("axis", "flat"),
    "rigid_coupler/5-8": ("bore_a", "bore_b", "center"),
    "pem/CLS-M4-1": ("axis", "seat", "top"),
    "pem/FH-M4": ("axis", "seat"),
    "pem/SO-M3": ("axis", "seat"),
}

# query -> the id that must come first (and, optionally, the choices search reads from it)
QUERIES = [
    ("deep groove bearing 10 mm bore sealed", "deep_groove/6000", {"seal": "2RS"}),
    ("6000-2RS", "deep_groove/6000", {"seal": "2RS"}),
    ("608 bearing", "deep_groove/608", {}),
    ("6205", "deep_groove/6205", {}),
    ("6205-2RS bearing 25 mm bore", "deep_groove/6205", {"seal": "2RS"}),
    ("6001 bearing 12 mm bore", "deep_groove/6001", {}),
    ("6804 2z", "deep_groove/6804", {"seal": "2Z"}),
    ("7201", "bearing_angular/M12-32-10", {}),
    ("7201 bearing", "bearing_angular/M12-32-10", {}),
    ("M4 x 12 socket head", "shcs/M4-0.7", {"length": 12}),
    ("M4x12 button head", "button_head/M4-0.7", {"length": 12}),
    ("flat head M5 x 16", "countersunk/M5-0.8", {"length": 16}),
    ("nema 17", "nema_stepper/17-48", {}),
    ("nema 23 stepper", "nema_stepper/23-56", {}),
    ("5 mm shaft coupler", None, {}),  # a coupling with a 5 mm bore (checked below)
    ("M3 heat set insert", None, {}),
    ("2020 extrusion", "t_slot/2020", {}),
    ("v-slot 20x40", "v_slot/20x40", {}),
    ("M4 nut", "hex_nut/M4-0.7", {}),
    ("M5 washer", "washer/M5", {}),
    ("8 mm shaft", None, {}),
    ("d-cut shaft 5 mm", "shaft_dcut/5", {}),
    ("CLS-M4-1", "pem/CLS-M4-1", {}),
    ("external retaining ring 8 mm shaft", "external_snap_ring/8", {}),
    ("M3 set screw", "set_screw/M3-0.5", {}),
    ("spur gear module 1 20 teeth", "spur_gear/m1-z20", {}),
    ("lock collar 8mm", "lock_collar/8mm", {}),
]


def _save(evidence_dir, name, obj):
    (evidence_dir / name).write_text(json.dumps(obj, indent=1, default=str), encoding="utf-8")


def test_index_is_current():
    """data/catalog_index.json matches what scripts/catalog_index.py makes from bd_warehouse."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("catalog_index", REPO / "scripts" / "catalog_index.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.dump(mod.generate()) == (REPO / "src/gusset/data/catalog_index.json").read_text(encoding="utf-8"), \
        "run scripts/catalog_index.py"


def test_every_family_has_entries_and_order_terms():
    fams = ix.families()
    ids = {e.family for e in ix.entries()}
    assert set(fams) == ids, set(fams) ^ ids
    assert {f["id"] for f in fams.values()} >= {fid.split("/")[0] for fid in REPRESENTATIVE}
    for e in ix.entries():
        s = e.summary()
        assert s["title"] and s["description"] and s["order_as"]["search"], e.id
        assert "mcmaster.com" not in s["order_as"]["search"]  # a search term, not a fetched page


@pytest.mark.parametrize("entry_id", sorted(REPRESENTATIVE))
def test_generator_builds_with_provenance_and_frames(entry_id, tmp_path, evidence_dir):
    from gusset.catalog.build import generate
    from gusset.geometry import metrics

    e = ix.entry(entry_id)
    text = e.component_toml()
    src = parse_bought(tomllib.loads(text), where=f"{entry_id} component.toml")
    assert src.vendor == "library" and src.cad_origin == "parametric" and src.library.family == e.family
    assert src.library.order_as["vendor"] == "mcmaster" and src.library.order_as["search"]
    shape, frames, cached = generate(src.library, tmp_path)
    m = metrics(shape)
    assert m["valid"] and m["volume"] > 0, (entry_id, m)
    missing = [f for f in REPRESENTATIVE[entry_id] if f not in frames]
    assert not missing, (entry_id, missing, sorted(frames))
    for name, fr in frames.items():
        assert len(fr["origin"]) == 3 and len(fr["z"]) == 3, (entry_id, name)
    # the second build comes from the project's cache
    shape2, frames2, cached2 = generate(src.library, tmp_path)
    assert cached2 and not cached and frames2 == json.loads(json.dumps(frames))
    path = evidence_dir / "catalog-generators.json"
    rows = json.loads(path.read_text()) if path.exists() else {}
    rows[entry_id] = {"title": e.title(), "valid": m["valid"], "solids": m["solids"], "bbox": m["bbox"]["size"],
                      "frames": sorted(frames), "order_as": e.order_search()}
    path.write_text(json.dumps(rows, indent=1, sort_keys=True))


def test_search_ranks_the_expected_entries(evidence_dir):
    out = {}
    for query, want, choices in QUERIES:
        res = search(query, limit=3)
        assert res, query
        top = res[0]
        out[query] = [{"id": r["id"], "title": r["title"], "score": r["score"], "unmatched": r.get("unmatched")}
                      for r in res]
        if want:
            assert top["id"] == want, (query, out[query])
        for k, v in choices.items():
            assert top["choices_used"].get(k) == v, (query, top["choices_used"])
        assert not top.get("unmatched"), (query, top)
    # the open questions above
    coupler = search("5 mm shaft coupler", limit=3)
    assert all(r["category"] == "coupler" and 5 in (r["specs"].get("bore_a"), r["specs"].get("bore")) for r in coupler)
    insert = search("M3 heat set insert", limit=3)
    assert all(r["category"] == "insert" and r["specs"]["thread"] == "M3" for r in insert)
    shaft = search("8 mm shaft", limit=2)
    assert {r["family"] for r in shaft} == {"shaft_round", "shaft_dcut"} and all(r["specs"]["diameter"] == 8 for r in shaft)
    # something the built-in catalog does not have: the nearest come back marked unmatched
    miss = search("6215-2RS bearing 75 mm bore", limit=4)
    assert miss[0].get("unmatched")
    # nothing near a 75 mm bore (ISO 15 stops at 50): the nearest bore first, marked far
    assert [r["specs"]["bore"] for r in miss] == [50, 50, 50, 50], miss
    assert all(r["far"] == "bore 75 mm (the nearest here is 50 mm)" for r in miss)
    near = search("bearing 26 mm bore", limit=2)  # 1 mm off: nearest first, not far
    assert near[0]["specs"]["bore"] == 25 and not near[0].get("far")
    od = search("bearing 33 mm od", limit=1)
    assert od[0]["specs"]["od"] in (32, 35) and not od[0].get("far")
    out["6215-2RS bearing 75 mm bore"] = [{"id": r["id"], "unmatched": r.get("unmatched")} for r in miss]
    _save(evidence_dir, "catalog-search.json", out)


# --------------------------------------------------------------------------- service


@pytest.fixture
def service(plate_project, my_library):
    kernel = KernelClient()
    s = ProjectService(plate_project, kernel)
    s.regen()
    yield s
    kernel.close()


def _snapshot(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*")
            if p.is_file() and ".gusset" not in p.parts and "exports" not in p.parts}


def _face(service, inst, kind, **want):
    """A face of an instance by type and radius or normal."""
    faces = service.joint_frames(inst)["faces"]
    for f in faces:
        if f["type"] != kind:
            continue
        if "radius" in want and abs(f.get("radius", 0) - want["radius"]) > 1e-3:
            continue
        if "normal" in want and f.get("normal") != want["normal"]:
            continue
        if "center" in want and any(abs(a - b) > 1e-3 for a, b in zip(f["center"], want["center"], strict=True)):
            continue
        return f["ref"]
    raise AssertionError(f"no {kind} face {want} on {inst}")


def _world(service, inst, point=(0, 0, 0)):
    from OCP.gp import gp_Pnt

    from gusset.assembly import pose

    i = next(i for i in service.assembly["instances"] if i["name"] == inst)
    p = gp_Pnt(*point).Transformed(pose.from_list(i["placement"]))
    return [round(p.X(), 4), round(p.Y(), 4), round(p.Z(), 4)]


def test_drop_in_suggests_the_joint(service, plate_project, evidence_dir):
    root = plate_project
    before = _snapshot(root)
    steps0 = service.history.summary()["count"]
    # a bearing into the selected 26 mm bore: rigid on the bore axis, outer ring in the bore
    bore = _face(service, "plate", "cylinder", radius=13)
    out = service.place("bearing_deep_groove/M10-26-8", choices={"seal": "2RS"}, target=bore)
    assert out["new_component"] and out["component"] == "bearing_6000_2rs" and out["placed"] == "bearing"
    assert out["joint"]["type"] == "rigid" and 'frame("bearing", "outer")' in out["joint"]["b"]
    assert out["joint"]["join"] == {"kind": "pressed"} and "join=pressed()" in out["code"][1]
    assert out["assembly"]["floating"] == [] and out["assembly"]["dof"] == 0
    assert _world(service, "bearing") == [-30.0, 0.0, 0.0]  # on the bore's axis
    toml = (root / "components/bearing_6000_2rs/component.toml").read_text(encoding="utf-8")
    assert 'order_as = { vendor = "mcmaster", search = "6000-2RS bearing" }' in toml and "[spec]" in toml
    assert service.history.summary()["count"] == steps0 + 1  # component + instance + joint: one step
    # a NEMA 17 onto the plate's underside: its face on the face, its pilot on the 22.5 mm hole
    bottom = _face(service, "plate", "plane", normal=[0.0, 0.0, -1.0])
    out = service.place("nema_stepper/17-48", target=bottom)
    assert out["joint"]["type"] == "rigid" and "pilot is centred" in out["joint"]["why"]
    assert out["joint"]["join"] == {"kind": "fastened", "screws": []}  # its screws join it as they go in
    assert _world(service, "stepper") == [30.0, 0.0, 0.0]
    assert _world(service, "stepper", (0, 0, 24)) == [30.0, 0.0, 24.0]  # the shaft goes up through the hole
    # a coupling onto its shaft (the shaft face): it slides on from the tip
    shaft = _face(service, "stepper", "cylinder", radius=2.5)
    out = service.place("flexible_coupler/8mm", target=shaft)
    assert 'frame("stepper", "shaft_tip")' in out["joint"]["a"] and "offset=-12.5" in out["code"][1]
    assert out["joint"]["join"] == {"kind": "clamped", "clamps": ["coupler"]}  # a coupler clamps itself
    assert _world(service, "coupler") == [30.0, 0.0, 11.5]
    # a screw into an M4 hole: fasten
    hole = _face(service, "plate", "cylinder", radius=2.25)
    out = service.place("shcs/M4-0.7", choices={"length": 12}, target=hole)
    assert out["joint"]["type"] == "fasten" and out["component"] == "shcs_m4x12"
    assert out["joint"]["holds"] == "stepper_on_plate"  # the one fastened joint on the plate
    # the same entry again reuses its component (a second instance)
    hole2 = [f["ref"] for f in service.joint_frames("plate")["faces"]
             if f["type"] == "cylinder" and abs(f.get("radius", 0) - 2.25) < 1e-3][1]
    out = service.place("shcs/M4-0.7", choices={"length": 12}, target=hole2)
    assert not out["new_component"] and out["component"] == "shcs_m4x12" and out["placed"] == "screw_1"
    check = service.check_assembly()
    assert check["floating"] == [] and check["interference"] == [], check
    # the plate's M4 holes are not the motor's: the screws hold nothing, and the check says so
    assert [e["message"] for e in check["errors"]] == [
        f"rigid joint 'stepper_on_plate': screw {s} ends in neither a nut nor a tapped thread: tap the hole in "
        "stepper for it, or put a nut on it" for s in ("screw", "screw_1")], check
    bom = {r["name"]: r for r in service.export_bom("csv")["rows"]}
    assert bom["shcs_m4x12"]["qty"] == 2 and "M4 x 12 mm socket head cap screw" in bom["shcs_m4x12"]["order_ref"]
    _save(evidence_dir, "catalog-drop-in.json", {"assembly": (root / "assembly.py").read_text(encoding="utf-8"),
                                                 "check": check, "bom": list(bom.values())})
    # undo every drop in: the project is back byte for byte
    for _ in range(5):
        service.undo()
    assert _snapshot(root) == before


def test_drop_in_without_a_target_and_errors(service):
    out = service.place("t_slot/2020", choices={"length": 120})
    assert out["placed"] == "rail" and out["assembly"]["floating"] == ["rail"] and "floating" in out["note"]
    with pytest.raises(ServiceError, match="not a stock length"):
        service.place("shcs/M4-0.7", choices={"length": 13})
    with pytest.raises(ServiceError, match="no catalog entry|has no size"):
        service.place("bearing_deep_groove/M99")
    with pytest.raises(ServiceError, match="already used"):
        service.place("hex_nut/M4-0.7", target="rail/frame/end_a", name="rail")
    with pytest.raises(ServiceError, match="no frame"):
        service.place("hex_nut/M4-0.7", target="rail/frame/end_a", frame="nope")


def test_step_import_units_solids_frames_and_spec(service, plate_project, step_files, evidence_dir):
    root = plate_project
    mm = service.import_step(str(step_files["bushing_mm"]), name="bushing_mm", vendor="own",
                             description="flanged bushing (mm file)")
    inch = service.import_step(str(step_files["bushing_in"]), name="bushing_in", vendor="own",
                               description="flanged bushing (inch file)")
    assert mm["file"]["file_units"] == ["millimetre"] and inch["file"]["file_units"] == ["INCH"]
    assert mm["metrics"]["bbox"]["size"] == pytest.approx([26, 26, 7], abs=1e-3)
    assert inch["metrics"]["bbox"]["size"] == pytest.approx([26, 26, 7], abs=1e-3)  # converted to mm
    for out in (mm, inch):
        assert {"bore", "outer", "bottom", "top"} <= set(out["frames"])
        assert out["spec"]["bore"] == pytest.approx(8) and out["spec"]["od"] == pytest.approx(26)
        assert out["spec"]["width"] == pytest.approx(7)
    two = service.import_step(str(step_files["two_solids"]), vendor="own", description="two bushings")
    assert two["file"]["solids"] == 2 and service.results[two["component"]]["metrics"]["solids"] == 2
    plate = service.import_step(str(step_files["plate"]), vendor="misumi", part_number="PLT-60",
                                description="mounting plate")
    assert {"bottom", "top", "hole_1"} <= set(plate["frames"]) and "M4 tapped" in plate["spec"]["thread"]
    assert plate["provenance"]["cad_origin"] == "user_download"
    # a McMaster download: the part number from the file name, the product page as text
    mc = service.import_step(str(step_files["mcmaster_named"]))
    prov = mc["provenance"]
    assert prov["vendor"] == "mcmaster" and prov["part_number"] == "12345A678"
    assert prov["url"] == "https://www.mcmaster.com/12345A678/" and prov["cad_origin"] == "user_download"
    assert prov["description"] == "Flanged Bushing" and mc["component"] == "mcmaster_12345a678"
    doc = tomllib.loads((root / "components" / mc["component"] / "component.toml").read_text(encoding="utf-8"))
    assert doc["frames"]["bore"]["kind"] == "axis" and doc["spec"]["bore"] == pytest.approx(8)
    assert (root / "components" / mc["component"] / "model.step").read_bytes() == step_files["mcmaster_named"].read_bytes()
    # frames survive rebuilds and drive joints: the bushing into the plate's bore
    service.regen()
    assert {"bore", "outer"} <= set(service.results["bushing_mm"]["frames"])
    out = service.place("bushing_mm", target=_face(service, "plate", "cylinder", radius=13))
    assert out["joint"] and 'frame("bushing_mm", "outer")' in out["joint"]["b"]
    # refusals: a URL, a McMaster file without a part number
    with pytest.raises(ServiceError, match="Never fetch a vendor.s site yourself"):
        service.import_step("https://www.mcmaster.com/12345A678/")
    with pytest.raises(ServiceError, match="part number"):
        service.import_step(str(step_files["bushing_mm"]), vendor="mcmaster")
    _save(evidence_dir, "catalog-step-import.json", {"mm": mm, "inch": inch, "two_solids": two, "plate": plate,
                                                     "mcmaster": mc})


def test_component_frames_edit_and_propose(service, step_files):
    service.import_step(str(step_files["end_cap"]), name="cap", vendor="own", description="end cap")
    shown = service.component_frames("cap")
    assert "bottom" in shown["frames"] and "hole_1" in shown["frames"]
    face = next(f["ref"] for f in service.joint_frames("cap")["faces"] if f["type"] == "cylinder")
    out = service.component_frames("cap", frames={"center_hole": face.split("/", 1)[1] + "@mid",
                                                  "custom": {"origin": [0, 0, 4], "z": [0, 0, 1], "kind": "plane"}},
                                   spec={"material": "PA12", "length": None}, remove=["top"])
    assert {"center_hole", "custom", "bottom"} <= set(out["frames"]) and "top" not in out["frames"]
    assert out["spec"]["material"] == "PA12" and "length" not in out["spec"]
    assert out["frames"]["center_hole"]["origin"][2] == pytest.approx(2.0)
    service.regen()
    assert "center_hole" in service.results["cap"]["frames"]  # stored in component.toml: survives rebuilds
    again = service.component_frames("cap", propose=True)
    assert "top" in again["frames"] and again["spec"]["material"] == "PA12"
    with pytest.raises(ServiceError, match="made part"):
        service.component_frames("plate", spec={"x": 1})


def test_my_library_refuses_mcmaster_and_copies_into_projects(service, plate_project, my_library, step_files,
                                                                tmp_path, evidence_dir):
    mc = service.import_step(str(step_files["mcmaster_named"]))
    with pytest.raises(ServiceError, match="McMaster's terms"):
        service.my_library("add", mc["component"])
    assert not my_library.exists() or not any(my_library.iterdir())  # nothing was written
    own = service.import_step(str(step_files["end_cap"]), name="rail_cap", vendor="own", description="2020 rail end cap")
    added = service.my_library("add", own["component"])
    assert added["id"] == "lib:rail_cap" and (my_library / "rail_cap" / "model.step").is_file()
    doc = tomllib.loads((my_library / "rail_cap" / "component.toml").read_text(encoding="utf-8"))
    assert doc["source"]["vendor"] == "own" and doc["source"]["cad_origin"] == "user_step"
    assert doc["frames"] and doc["library_entry"]["added"]
    other = service.import_step(str(step_files["plate"]), name="misumi_plate", vendor="misumi", part_number="PLT-60",
                                description="mounting plate")
    assert service.my_library("add", other["component"])["vendor"] == "misumi"
    with pytest.raises(ServiceError, match="built-in catalog"):
        service.place("hex_nut/M4-0.7")
        service.my_library("add", "hex_nut_m4")
    listed = service.my_library("list")
    assert {e["name"] for e in listed["entries"]} == {"rail_cap", "misumi_plate"}
    # another project: drop in from My library copies the files (and its frames come along)
    other_root = tmp_path / "other"
    (other_root / "parts").mkdir(parents=True)
    (other_root / "gusset.toml").write_text('[project]\nname = "Other"\n', encoding="utf-8")
    kernel = KernelClient()
    try:
        s2 = ProjectService(other_root, kernel)
        s2.regen()
        out = s2.place("lib:rail_cap")
        assert out["component"] == "rail_cap" and out["new_component"]
        assert (other_root / "components/rail_cap/model.step").read_bytes() == (my_library / "rail_cap/model.step").read_bytes()
        assert "library_entry" not in (other_root / "components/rail_cap/component.toml").read_text(encoding="utf-8")
        assert {"bottom", "top"} <= set(s2.results["rail_cap"]["frames"])
    finally:
        kernel.close()
    # search finds library entries too
    assert any(e["id"] == "lib:rail_cap" for e in service.catalog_search("rail end cap")["my_library"])
    _save(evidence_dir, "catalog-my-library.json", {"entries": listed["entries"], "refused": "mcmaster"})


def test_catalog_search_tool_gives_the_vendor_paths(service):
    hit = service.catalog_search("deep groove bearing 10 mm bore sealed")
    assert hit["exact"] and hit["results"][0]["title"] == "6000-2RS"
    mc = {v["vendor"]: v for v in hit["vendors"]}["mcmaster"]
    assert mc["search_term"] == "6000-2RS bearing" and mc["available"] == ["browse"]
    miss = service.catalog_search("6215-2RS bearing 75 mm bore")
    assert not miss["exact"] and "Never browse or fetch a vendor's website yourself" in miss["note"]
    assert "vendor_browse" in miss["note"] and "vendor_fetch_cad" in miss["note"]
    mc = {v["vendor"]: v for v in miss["vendors"]}["mcmaster"]
    assert mc["browse_url_text"] == "https://www.mcmaster.com/6215-2RS%20bearing%2075%20mm%20bore/"
    assert mc["api"].startswith("API not configured") and "results" not in mc
    assert miss["not_in_catalog"] == "Not in the built-in catalog: nothing near bore 75 mm (the nearest here is 50 mm)."
    assert miss["note"].startswith(miss["not_in_catalog"])


def test_mcmaster_helpers_build_text_only():
    assert mcmaster.search_url("6000-2RS bearing") == "https://www.mcmaster.com/6000-2RS%20bearing/"
    assert mcmaster.product_url("91290a115") == "https://www.mcmaster.com/91290A115/"
    assert mcmaster.from_filename("91290A115_Black-Oxide Alloy Steel Socket Head Screw.STEP") == {
        "part_number": "91290A115", "description": "Black Oxide Alloy Steel Socket Head Screw"}
    assert mcmaster.from_filename("bracket_v2.step")["part_number"] is None


def test_library_folder_per_platform(monkeypatch):
    monkeypatch.delenv("GUSSET_LIBRARY", raising=False)
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", "/data")
    assert library.library_dir() == Path("/data/gusset/library")
    monkeypatch.setattr("sys.platform", "win32")
    monkeypatch.setenv("APPDATA", "C:/Users/me/AppData/Roaming")
    assert library.library_dir() == Path("C:/Users/me/AppData/Roaming/Gusset/library")


# --------------------------------------------------------------------------- never McMaster


def test_no_code_path_requests_mcmaster(service, step_files, no_mcmaster, my_library):
    """Search, drop in, import, library and the search link run with a guard that fails on any
    lookup of or connection to mcmaster.com, and no external host is looked up at all."""
    service.catalog_search("6215-2RS bearing")
    service.place("deep_groove/6000", target=_face(service, "plate", "cylinder", radius=13))
    mc = service.import_step(str(step_files["mcmaster_named"]))
    with pytest.raises(ServiceError):
        service.my_library("add", mc["component"])
    mcmaster.search_url("anything")
    hosts = {c[1] for c in no_mcmaster if c[0] == "getaddrinfo"}
    assert hosts <= {None, "localhost", "127.0.0.1", "::1"}, hosts


NETWORK = re.compile(r"^\s*(?:import|from)\s+(urllib\.request|http\.client|requests|httpx|aiohttp|urllib3|socket)\b",
                     re.M)
WEBENGINE = re.compile(r"QtWebEngine")
PAGE_SCRIPTING = re.compile(r"runJavaScript|QWebEngineScript|scripts\(\)|toHtml|toPlainText|findText|"
                            r"QWebChannel|setHtml|triggerAction|sendEvent|postEvent|QTest")


def test_grep_mcmaster_network_only_in_the_api_client_and_the_browser():
    """Over the source: the McMaster API client (vendors/mcmaster_api.py) and the control channel
    (localhost) are the only modules with a network client, besides the makers' stock client
    (makers/stock/http.py), the live makers' one request (makers/live.py, after the user allowed it for the
    project; tests/makers guards both) and the agentic catalogs' background browser (catalog/browser_server.py:
    robots.txt of the catalog's own hosts) and the one image download of the panel's result images (catalog/images.py:
    the catalog's hosts only, never a vendor whose policy keeps its images out); Qt WebEngine is in the in-app browser (app/vendor_browser.py, which
    never scripts or reads the page the user drives) and the background browser of agentic catalogs, which reads
    pages for a search agent and keeps to the catalog's hosts; McMaster's URLs are data (data/vendors.toml), not
    code."""
    src = REPO / "src" / "gusset"
    sockets, engines = [], []
    for path in src.rglob("*.py"):
        rel = path.relative_to(src).as_posix()
        text = path.read_text(encoding="utf-8")
        nets = NETWORK.findall(text)
        if nets:
            sockets.append(rel)
        if WEBENGINE.search(text):
            engines.append(rel)
    # besides: the makers' public stock data (makers/stock/http.py), the live makers' one request
    # (makers/live.py, after the user allowed it for the project) and the installed-build smoke test, which loads
    # a page it serves on 127.0.0.1 and chrome://sandbox in Qt WebEngine (smoke.py); none of them names McMaster
    assert sorted(sockets) == ["agent/control.py", "catalog/browser_server.py", "catalog/images.py", "makers/live.py",
                               "makers/stock/http.py", "vendors/mcmaster_api.py"], sockets
    assert sorted(engines) == ["app/vendor_browser.py", "catalog/browser_server.py", "smoke.py", "webguard.py"], engines
    for other in ("makers/live.py", "makers/stock/http.py", "makers/stock/oshcut.py", "smoke.py",
                  "catalog/browser_server.py", "catalog/agentic.py", "catalog/images.py", "catalog/thumbnail.py"):
        assert "mcmaster" not in (src / other).read_text(encoding="utf-8").lower(), other
    browser = (src / "app" / "vendor_browser.py").read_text(encoding="utf-8")
    code = re.sub(r'"""[\s\S]*?"""', "", browser)  # the docstrings may name what it does not do
    assert PAGE_SCRIPTING.findall(code) == []
    assert code.count(".setUrl(") == 1 and "def open(self, url: str)" in code  # the one navigation: open()
    urls = []
    for path in src.rglob("*"):
        if path.suffix not in (".py", ".toml"):
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            for url in re.findall(r"https?://[^\s\"'`]*mcmaster[^\s\"'`]*", line, re.I):
                urls.append((path.relative_to(src).as_posix(), url))
    code_urls = [u for u in urls if u[0] != "data/vendors.toml"]
    assert [(f, u.rstrip("),.")) for f, u in code_urls] == [("vendors/mcmaster_api.py", "https://www.mcmaster.com/help/api/")], code_urls
