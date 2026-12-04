"""Compare welded parts through the real task and version review surfaces."""

import shutil
from pathlib import Path

import pytest
from OCP.collections import List_int

from gusset.app.capture import capture_window
from gusset.assembly.pose import to_list
from tests.conftest import REPO
from tests.ui.helpers import approve_task, open_window

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_welded_part_review(qtbot, tmp_path, fake_cli, evidence_dir):
    root = tmp_path / "joints_zoo"
    shutil.copytree(REPO / "examples" / root.name, root, ignore=shutil.ignore_patterns(".gusset"))
    w = open_window(qtbot, root, count=6)
    w.resize(1500, 925)
    w.cosmetics_button.setChecked(True)
    core = w.viewer.core
    call = w.controller.call_tool
    tasks = w.controller.tasks
    draft = tasks.start("Widen the welded stop block")["id"]
    code = (root / "parts" / "stop_block.py").read_text(encoding="utf-8")
    new = code.replace("stock=(22,", "stock=(26,").replace("Rectangle(20,", "Rectangle(24,")

    # A real option overlay, not the staged build: its weld must be solved against the wider solid.
    tasks.part_card(draft, "stop_block", options=[{"label": "Wider block", "why": "A wider stop face", "code": new}])
    opt = tasks.get(draft)["cards"]["parts"]["stop_block"]["options"][0]
    img = next(v for k, v in opt["images"].items() if k.startswith("zoom-"))
    shutil.copyfile(tasks.task_dir(draft) / "cards" / img, evidence_dir / "weld-zoom-card.png")
    w.task_action("chat", draft)
    qtbot.waitUntil(lambda: "Wider block" in w.agent.transcript.toPlainText(), timeout=5000)
    capture_window(w, w.viewer, evidence_dir / "weld-change-card.png")
    opt_spec = tasks.option_spec(draft, "stop_block", 0)
    assert opt_spec["welds"]["after"][0]["length"] > opt_spec["welds"]["before"][0]["length"]
    assert all(Path(s[0]["mesh"]).is_file() for s in opt_spec["welds"].values())

    # The option's viewport diff uses the same comparison as its thumbnail.
    w.card_action("optdiff", f"{draft}/stop_block/0")
    assert core.diff_spec["part"] == "stop_block"
    assert len(core.diff_weld_ais) == 1
    capture_window(w, w.viewer, evidence_dir / "weld-option-diff.png")
    w.exit_diff()

    call("edit_part", {"name": "stop_block", "code": new})
    call("propose_task", {"title": "Widen the welded stop block",
                         "changes": [{"part": "stop_block", "what": "Widen the stop by 4 mm"}]})
    revision = tasks.get(draft)["revisions"][-1]
    for side, image in revision["images"]["stop_block"].items():
        shutil.copyfile(tasks.task_dir(draft) / image, evidence_dir / f"weld-report-{side}.png")

    w.show_task_diff(draft)
    capture_window(w, w.viewer, evidence_dir / "weld-task-diff.png")
    assert not core.cosmetic_ais and len(core.diff_weld_ais) == 1
    modes = List_int()
    core.context.ActivatedModes(core.diff_weld_ais[0], modes)
    assert modes.IsEmpty()
    expected = core.diff_spec["welds"]["after"][0]["placement"]
    assert to_list(core.diff_welds[0][1]) == pytest.approx(expected)
    w.cosmetics_button.click()
    assert not core.diff_weld_ais
    w.cosmetics_button.click()
    assert len(core.diff_weld_ais) == 1
    w.set_diff_mode("before")
    assert core.diff_welds[0][0]["length"] < opt_spec["welds"]["after"][0]["length"]
    w.set_diff_mode("overlay")

    w.task_action("diff", f"{draft}/stop_block")
    capture_window(w, w.viewer, evidence_dir / "weld-part-diff.png")
    assert len(core.diff_weld_ais) == 1
    w.set_diff_mode("side")
    capture_window(w, w.viewer, evidence_dir / "weld-part-side.png")
    assert len(core.diff_weld_ais) == 2
    assert [to_list(t) for _, t, _ in core.diff_welds] == [
        pytest.approx(to_list(where)) for _, _, where, _, _, _ in core.diff_bodies
    ]
    w.exit_diff()
    assert not core.diff_weld_ais and len(core.cosmetic_ais) == 3

    approve_task(qtbot, w)
    # The applied task no longer needs its build cache, and Versions can reuse its own saved weld meshes.
    assert not tasks.sandbox_root(draft).exists()
    w.show_part_diff("stop_block", a=1, b=2)
    qtbot.waitUntil(lambda: w.diff is not None and w.diff.get("b") == 2, timeout=10000)
    capture_window(w, w.viewer, evidence_dir / "weld-versions.png")
    assert len(core.diff_weld_ais) == 1
    assert tasks.diff_spec(draft, "stop_block")["welds"]["after"][0]["length"] == core.diff_welds[0][0]["length"]

    # An assembly-only task can remove a weld even though it hasn't changed a single part solid.
    call("remove", {"name": "block_on_base"})
    call("propose_task", {"title": "Remove the block weld",
                         "changes": [{"part": "assembly", "what": "Remove block_on_base"}]})
    w.show_task_diff("T-2")
    assert len(core.diff_weld_ais) == 1 and core.diff_welds[0][2]
    w.set_diff_mode("before")
    assert len(core.diff_weld_ais) == 1 and not core.diff_welds[0][2]
    w.set_diff_mode("after")
    assert not core.diff_weld_ais
    w.close()
