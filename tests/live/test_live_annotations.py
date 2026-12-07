"""Opt-in (``--live``): the real agent adds datums, a dimension and a constraint through its tools, and names datums
without being asked when it imports a STEP as made parts. Screenshots of both go to the evidence folder."""

import json
import re
import shutil

import pytest

from gusset.app.capture import capture_window
from tests.conftest import REPO
from tests.ui.helpers import approve_if_open, open_window, wait_agents

pytestmark = [pytest.mark.live, pytest.mark.gl]

ASSEMBLY = '''from gusset.assembly import *

ASSEMBLY = Assembly("Swingarm")

ASSEMBLY.add("swingarm", ground=True, rotate=(0, -90, 90))
'''

PROMPT = ("On the swingarm, name its pivot axis (the cross tube's centreline) and its axle axis (through the Ø12.5 "
          "holes near the ends of the arms) as datums, dimension the pivot to the axle at 420 ±0.5 mm, and "
          "constrain the axle to stay parallel to the pivot.")


def _bare_swingarm(tmp_path):
    """The swingarm example without its datums, axle, dimensions or constraints."""
    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports",
                                                                                         "components"))
    part = root / "parts" / "swingarm.py"
    text = part.read_text(encoding="utf-8")
    part.write_text(text[:text.index("R = 76.2")], encoding="utf-8")
    (root / "assembly.py").write_text(ASSEMBLY, encoding="utf-8")
    return root


def _session(qtbot, w, monkeypatch):
    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=60000)
    assert w.session.status.ok, w.session.status.message


def test_live_agent_adds_datums_dimension_and_constraint(qtbot, tmp_path, evidence_dir, monkeypatch):
    root = _bare_swingarm(tmp_path)
    w = open_window(qtbot, root, count=1)
    _session(qtbot, w, monkeypatch)
    w.agent.input.setPlainText(PROMPT)
    w.agent._on_send()
    wait_agents(qtbot, w, timeout=1200000)
    task = approve_if_open(qtbot, w, timeout=600000)
    qtbot.waitUntil(lambda: bool((w.assembly or {}).get("annotations", {}).get("dimensions")), timeout=120000)
    qtbot.wait(1500)
    w.viewer.core.set_view("iso")
    qtbot.wait(500)
    capture_window(w, w.viewer, evidence_dir / "agent-live-annotations.png")
    ann = w.assembly["annotations"]
    (evidence_dir / "agent-live-annotations.json").write_text(json.dumps({"task": task, "annotations": ann},
                                                                         indent=1, default=str), encoding="utf-8")
    (evidence_dir / "agent-live-annotations-assembly.py").write_text((root / "assembly.py").read_text("utf-8"),
                                                                     encoding="utf-8")
    (evidence_dir / "agent-live-annotations-part.py").write_text((root / "parts" / "swingarm.py").read_text("utf-8"),
                                                                 encoding="utf-8")
    transcript = w.agent.transcript_text("*")  # the main agent's and the task agent's conversations
    (evidence_dir / "agent-live-annotations-transcript.txt").write_text(transcript, encoding="utf-8")
    datums = {d["name"] for d in ann["datums"]}
    assert len(datums) >= 2, ann
    dims = [d for d in ann["dimensions"] if d.get("target") == pytest.approx(420)]
    assert dims and dims[0]["status"] == "ok" and dims[0]["value"] == pytest.approx(420, abs=0.5), ann
    assert any(c["kind"] == "parallel" and c["status"] == "ok" for c in ann["constraints"]), ann
    text = (root / "assembly.py").read_text("utf-8")
    assert "ASSEMBLY.dimension(" in text and "ASSEMBLY.constrain(" in text  # written by add_dimension / add_constraint
    assert w.viewer.core.annotations.drawn["dimensions"] and w.viewer.core.annotations.drawn["constraints"]
    w.close()


def test_live_made_step_import_names_datums(qtbot, tmp_path, kernel, evidence_dir, monkeypatch):
    """A STEP of the swing arm imported as made parts: the agent names its datums without being asked."""
    from gusset.geometry import read_brep, write_step

    src = tmp_path / "src"
    shutil.copytree(REPO / "examples" / "swingarm", src, ignore=shutil.ignore_patterns(".gusset", "exports"))
    built = {i["name"]: i for i in kernel.build(src)["items"]}["swingarm"]
    step = tmp_path / "swing_arm.step"
    write_step(read_brep(built["brep"]), step)

    root = tmp_path / "imported"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports",
                                                                                         "components", "parts"))
    (root / "parts").mkdir()
    (root / "assembly.py").write_text('from gusset.assembly import *\n\nASSEMBLY = Assembly("Imported")\n',
                                      encoding="utf-8")
    from gusset.app.window import MainWindow

    w = MainWindow()  # an empty project: nothing to draw yet, so not open_window
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w.open_project(root)
    qtbot.waitUntil(lambda: w.viewer.core is not None and w.assembly is not None, timeout=60000)
    _session(qtbot, w, monkeypatch)
    w.import_step_file(str(step), values={"kind": "made", "rebuild": False})
    wait_agents(qtbot, w, timeout=1800000)
    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: not tasks.turn_active and tasks.open_id is not None
                    and tasks.get(tasks.open_id)["status"] == "proposed", timeout=900000)
    tid = tasks.open_id

    # Nobody said what the part is for: generic names, and three guesses to confirm
    staged = tasks.get(tid)
    datums = _staged_datums(w, tid)
    asked = w.agent.transcript_text(tid)
    w.viewer.core.set_view("iso")
    qtbot.wait(500)
    capture_window(w, w.viewer, evidence_dir / "agent-live-import-generic.png")
    (evidence_dir / "agent-live-import-ask.txt").write_text(asked, encoding="utf-8")
    assert datums and all(re.fullmatch(r"(axis|plane|point)_\d+", d) for d in datums), datums
    reply = asked.rsplit("assistant:", 1)[-1]
    guesses = re.findall(r"(?<![A-Za-z])\**([ABC])\**[.):]\**\s", reply)
    assert len(set(guesses)) >= 3, f"three lettered guesses expected:\n{asked[-3000:]}"

    # The user says what it is: the agent renames the datums and dimensions for that job
    w.agent.show_conversation(tid)
    w.send_message("It's a motorcycle rear swing arm: the cross tube turns on the frame's pivot bolt and the rear "
                   "wheel's axle goes through the two holes.")
    wait_agents(qtbot, w, timeout=1800000)
    approve_if_open(qtbot, w, timeout=900000)
    qtbot.waitUntil(lambda: bool(w.items), timeout=120000)
    qtbot.wait(1500)
    parts = sorted((root / "parts").glob("*.py"))
    assert parts, "nothing imported"
    code = {p.name: p.read_text(encoding="utf-8") for p in parts}
    (evidence_dir / "agent-live-import-parts.json").write_text(json.dumps({"code": code, "staged": staged,
                                                                             "assembly": (root / "assembly.py").read_text("utf-8")},
                                                                            indent=1, default=str), encoding="utf-8")
    (evidence_dir / "agent-live-import-transcript.txt").write_text(w.agent.transcript_text("*"), encoding="utf-8")
    w.viewer.core.set_view("iso")
    qtbot.wait(500)
    capture_window(w, w.viewer, evidence_dir / "agent-live-import-datums.png")
    assert any(re.search(r"^DATUMS\s*=", text, re.M) for text in code.values()), code
    named = [k for i in w.items.values() for k, v in (i.get("frames") or {}).items() if v.get("datum")]
    # renamed for the job; only the datums something uses exist (the pivot may be measured to the cross tube's face)
    assert named and any("pivot" in n or "axle" in n for n in named), named
    assert not any(re.fullmatch(r"(axis|plane|point)_\d+", n) for n in named), named
    dims = [d["name"] for d in (w.assembly.get("annotations") or {}).get("dimensions", [])]
    assert not any(re.fullmatch(r"distance_\d+", d) for d in dims), dims
    # what it added on its own is the fewest that define the part: nothing the kernel finds redundant
    assert not (w.assembly.get("annotations") or {}).get("redundant"), w.assembly["annotations"]["redundant"]
    assert w.viewer.core.annotations.drawn["datums"]
    w.close()


def _staged_datums(w, tid):
    """The datum names of the task's staged parts (its preview)."""
    import ast

    root = w.controller.tasks.sandbox_root(tid)
    names = []
    for path in root.glob("parts/*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "DATUMS" for t in node.targets):
                names += [k.value for k in node.value.keys if isinstance(k, ast.Constant)]
    return names
