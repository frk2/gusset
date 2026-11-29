"""The stiffness estimate against hand-computed cantilevers (PL³/3EI), within 10 %."""

import json

import pytest

from gusset.bridge.stiffness import cantilever


def _write(shape, path):
    from build123d import export_brep

    export_brep(shape, str(path))
    return str(path)


@pytest.mark.parametrize("case", [
    {"name": "aluminium bar 100 x 10 x 10", "L": 100.0, "W": 10.0, "H": 10.0, "E": 69.0, "nu": 0.33, "F": 100.0,
     "size": 4.0},
    {"name": "5052 sheet strip 100 x 20 x 2", "L": 100.0, "W": 20.0, "H": 2.0, "E": 70.3, "nu": 0.33, "F": 1.0,
     "size": 3.0},
    {"name": "PETG beam 60 x 12 x 6", "L": 60.0, "W": 12.0, "H": 6.0, "E": 2.1, "nu": 0.38, "F": 2.0, "size": 3.0},
])
def test_fe_matches_hand_cantilever(kernel, tmp_path, evidence_dir, case):
    """A beam fixed at x = 0 by a wall it touches, loaded at x = L by a pad it touches: the
    kernel's FE deflection is PL³/3EI within 10 %."""
    from build123d import Box

    L, W, H = case["L"], case["W"], case["H"]
    beam = _write(Box(L, W, H).translate((L / 2, 0, H / 2)), tmp_path / "beam.brep")
    wall = _write(Box(5, 3 * W, 3 * H).translate((-2.5, 0, H / 2)), tmp_path / "wall.brep")
    pad = _write(Box(5, 3 * W, 3 * H).translate((L + 2.5, 0, H / 2)), tmp_path / "pad.brep")
    identity = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
    out = kernel.stiffness(part=beam, placement=identity, fixed=[{"brep": wall, "placement": identity}],
                           loaded=[{"brep": pad, "placement": identity}], force=case["F"], direction=[0, 0, -1],
                           E=case["E"], nu=case["nu"], size=case["size"])
    hand = cantilever(case["F"], L, W, H, case["E"] * 1000)
    ratio = out["deflection"] / hand
    record = {**case, "hand_mm": round(hand, 6), "fe_mm": out["deflection"], "ratio": round(ratio, 4),
              "tets": out["tets"], "dofs": out["dofs"], "method": out["method"], "seconds": out["seconds"]}
    path = evidence_dir / "bridge-stiffness-cantilever.json"
    rows = json.loads(path.read_text()) if path.exists() else []
    rows = [r for r in rows if r["name"] != case["name"]] + [record]
    path.write_text(json.dumps(rows, indent=1))
    assert out["estimate"] is True and "FE" in out["method"]
    assert out["fixed_area"] == pytest.approx(W * H, rel=1e-3) and out["loaded_area"] == pytest.approx(W * H, rel=1e-3)
    assert abs(ratio - 1) < 0.10, record


def test_nothing_touching_is_an_error(kernel, tmp_path):
    from build123d import Box

    beam = _write(Box(50, 10, 10), tmp_path / "beam.brep")
    far = _write(Box(5, 5, 5).translate((200, 0, 0)), tmp_path / "far.brep")
    identity = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
    from gusset.kernel.client import KernelError

    with pytest.raises(KernelError, match="touches the supporting component"):
        kernel.stiffness(part=beam, placement=identity, fixed=[{"brep": far, "placement": identity}],
                         loaded=[{"brep": far, "placement": identity}], force=1, direction=[0, 0, -1], E=69, nu=0.33)


CASES = [{"name": "down", "label": "down (-Z)", "direction": [0, 0, -1]},
         {"name": "side_x", "label": "sideways (+X)", "direction": [1, 0, 0]},
         {"name": "side_y", "label": "sideways (+Y)", "direction": [0, 1, 0]}]


def test_tall_column_flexes_most_sideways(kernel, tmp_path, evidence_dir):
    """A 10 x 20 x 100 column standing on a base, loaded by a cap on its top: under a load along
    -Z it barely shortens (PL/EA), sideways it bends as a cantilever (PL³/3EI about each axis).
    One mesh, every case; the worst is sideways along the thin side, and the weakest horizontal
    direction is X."""
    from build123d import Box

    from gusset.bridge.stiffness import weakest_horizontal

    L, W, D, E, F = 100.0, 10.0, 20.0, 69.0, 20.0  # x thickness 10, y depth 20
    column = _write(Box(W, D, L).translate((0, 0, L / 2)), tmp_path / "column.brep")
    base = _write(Box(3 * W, 3 * D, 5).translate((0, 0, -2.5)), tmp_path / "base.brep")
    cap = _write(Box(3 * W, 3 * D, 5).translate((0, 0, L + 2.5)), tmp_path / "cap.brep")
    identity = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
    out = kernel.stiffness(part=column, placement=identity, fixed=[{"brep": base, "placement": identity}],
                           loaded=[{"brep": cap, "placement": identity}], force=F, cases=CASES,
                           weakest_horizontal=True, E=E, nu=0.33, size=4.0)
    by = {c["name"]: c for c in out["cases"]}
    axial = F * L / (E * 1000 * W * D)
    # the cap's load spreads over the top face: a sideways push loads every touching facet
    bend_x = cantilever(F, L, D, W, E * 1000)  # bending about Y: thickness W along X
    bend_y = cantilever(F, L, W, D, E * 1000)
    record = {"axial_hand_mm": axial, "bend_x_hand_mm": bend_x, "bend_y_hand_mm": bend_y,
              "fe": {k: v["deflection"] for k, v in by.items()}, "weakest": out.get("weakest_horizontal"),
              "worst": out["worst"]}
    (evidence_dir / "bridge-stiffness-load-cases.json").write_text(json.dumps(record, indent=1, default=str))
    assert by["down"]["deflection"] == pytest.approx(axial, rel=0.15), record
    assert abs(by["side_x"]["deflection"] / bend_x - 1) < 0.10, record
    assert abs(by["side_y"]["deflection"] / bend_y - 1) < 0.10, record
    assert by["side_x"]["deflection"] > 100 * by["down"]["deflection"]
    assert out["worst"] == "side_x" and out["deflection"] == by["down"]["deflection"]  # first case on top
    weak = out["weakest_horizontal"]
    assert weak["deflection"] == pytest.approx(by["side_x"]["deflection"], rel=0.02)
    assert abs(weak["direction"][0]) == pytest.approx(1, abs=0.02)
    # the helper on its own
    again = weakest_horizontal(out["cases"], F)
    assert again["deflection"] == weak["deflection"]


def test_cantilever_load_cases_on_one_mesh(kernel, tmp_path):
    """The cantilever loaded down and sideways on one mesh: down is PL³/3EI about the thin side,
    sideways about the wide one."""
    from build123d import Box

    L, W, H, E, F = 100.0, 10.0, 10.0, 69.0, 100.0
    beam = _write(Box(L, W, H).translate((L / 2, 0, H / 2)), tmp_path / "beam.brep")
    wall = _write(Box(5, 3 * W, 3 * H).translate((-2.5, 0, H / 2)), tmp_path / "wall.brep")
    pad = _write(Box(5, 3 * W, 3 * H).translate((L + 2.5, 0, H / 2)), tmp_path / "pad.brep")
    identity = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
    out = kernel.stiffness(part=beam, placement=identity, fixed=[{"brep": wall, "placement": identity}],
                           loaded=[{"brep": pad, "placement": identity}], force=F, cases=CASES, E=E, nu=0.33,
                           size=4.0)
    by = {c["name"]: c for c in out["cases"]}
    hand = cantilever(F, L, W, H, E * 1000)
    assert abs(by["down"]["deflection"] / hand - 1) < 0.10
    assert abs(by["side_y"]["deflection"] / hand - 1) < 0.10  # square section: the same about both axes
    assert by["side_x"]["deflection"] < by["down"]["deflection"] / 50  # axial: stiff
