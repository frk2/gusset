"""Render snapshots of a whole task's diff: ``python -m gusset.render PROJECT --task T-n`` (what the standalone MCP
server's ``render_view(diff="T-1")`` runs) draws every part the task touched in place, added material green and
removed red, the shaft the task turned, the screw it removed, a pin on each change and the rest of the assembly
dimmed. gusset-verify keeps the pictures as evidence."""

import base64

import pytest
from PySide6.QtGui import QImage

from gusset.agent.mcp_server import StandaloneBackend
from gusset.service import ProjectService
from gusset.tasks import TaskManager
from tests.gl.test_diff_render import share

pytestmark = pytest.mark.gl


def test_task_diff_render_snapshots(kernel, demo_project, evidence_dir):
    service = ProjectService(demo_project, kernel)
    service.regen()
    tasks = TaskManager(service)
    tasks.turn_active = True
    sb = tasks.ensure_open()
    sb.edit_part("bracket", find="sm.hole(8.5, at=(0, 18)", replace="sm.hole(12.5, at=(0, 18)")
    sb.edit_part("knob", find="radius=3)", replace="radius=1.5)")
    sb.set_joint_value("shaft_spin", 90)
    sb.remove("screw_2")
    tasks.propose(title="Gland, grip and knob", changes=[
        {"part": "bracket", "what": "Cable hole Ø8.5 → Ø12.5"}, {"part": "knob", "what": "Top fillet R3 → R1.5"},
        {"part": "assembly", "what": "Knob turned to 90° on shaft_spin"}, {"part": "assembly", "what": "Dropped screw_2", "why": "one screw holds the bracket"}])

    backend = StandaloneBackend(demo_project)  # no app: the task's record is read from the project's folder
    out = backend.call("render_view", diff="T-1", view="iso", width=1000, height=700)
    assert [(c["n"], c["part"]) for c in out["changes"]] == [(1, "bracket"), (2, "knob"), (3, "assembly"),
                                                            (4, "assembly")]
    overlay = evidence_dir / "render-task-diff-overlay.png"
    overlay.write_bytes(base64.b64decode(out["png_base64"]))
    assert (QImage(str(overlay)).width(), QImage(str(overlay)).height()) == (1000, 700)
    assert share(overlay, "added") > 0.004  # the knob's fuller top edge
    assert share(overlay, "removed") > 0.0006  # the bracket's bigger hole, see-through red, and the removed screw

    from gusset.render import main

    for mode in ("before", "after"):
        path = evidence_dir / f"render-task-diff-{mode}.png"
        assert main([str(demo_project), "--task", "T-1", "--mode", mode, "--out", str(path),
                     "--width", "1000", "--height", "700"]) == 0
    before, after = evidence_dir / "render-task-diff-before.png", evidence_dir / "render-task-diff-after.png"
    assert share(before, "removed") > share(overlay, "removed")  # solid red where it goes: the hole's ring, screw_2
    assert share(before, "added") < 0.0005 and share(after, "removed") < 0.0005
    assert share(after, "added") > 0.004
