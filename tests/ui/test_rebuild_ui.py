"""Where a STEP import's geometry comes from, in the UI: the process panel's geometry line, the tree's "rebuilt" /
"STEP", the ready card's line and its Use STEP button, and the shortcuts they send (Gusset has no manual edits)."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.pr_ui

REBUILT = {"source": "rebuild", "rebuild": "checked", "passed": True, "max_deviation": 0.0056,
           "spline_faces_rebuild": 1, "spline_faces_step": 2}
OFF = {"source": "step", "rebuild": "checked", "passed": False, "max_deviation": 0.14,
       "reason": "a point on the STEP is 0.140 mm from the other solid at (9, -1.3, 16.8); the limit is 0.02 mm"}
KEPT = {"source": "step", "rebuild": "kept", "chosen": True, "reason": 'switched back to the STEP (use="step")'}


def part(geometry):
    prov = {"kind": "made", "tag": "MADE", "maker": "oshcut", "maker_name": "OSH Cut", "process": "tube",
            "material": "Steel, 1020 DOM tube", "imported": "stay.step", "geometry": geometry["source"]}
    return {"name": "stay", "kind": "part", "ok": True, "provenance": prov,
            "metrics": {"volume": 129310, "bbox": {"size": [118, 32, 558]}, "faces": 19, "valid": True},
            "process_info": {"cut_length": 486, "stock": "1.25 x 0.120 DOM",
                             "imported": {"file": "stay.step", "geometry": geometry}}}


def test_geometry_line_and_tree_label():
    from gusset.app.panels import geometry_html, item_geometry, provenance_detail

    html = geometry_html(item_geometry(part(REBUILT)))
    assert "Rebuilt" in html and "max 0.006 mm from the STEP" in html and "1 spline face (the STEP has 2)" in html
    assert 'href="geometry:step"' in html
    html = geometry_html(item_geometry(part(OFF)))
    assert "rebuild not used" in html and "0.140 mm" in html and 'href="geometry:again"' in html
    assert 'href="geometry:rebuild"' in geometry_html(KEPT)
    no_rebuild = part({"source": "step", "rebuild": None})
    assert "not rebuilt" in geometry_html(item_geometry(no_rebuild))
    assert "href" not in geometry_html(REBUILT, links=False)
    assert provenance_detail(part(REBUILT)["provenance"]).endswith("from stay.step · rebuilt")
    assert provenance_detail(part(OFF)["provenance"]).endswith("from stay.step · STEP")
    bought = {"kind": "bought", "vendor": "own", "geometry": "rebuild"}
    assert provenance_detail(bought) == "own part · STEP · rebuilt"
    assert item_geometry({"ok": True, "provenance": {"kind": "bought", "vendor": "own"}})["rebuild"] is None
    assert item_geometry({"ok": True, "provenance": {"kind": "bought", "library": {"size": "M3"}}}) is None


def test_process_panel_links_ask_for_the_switch(qtbot):
    from gusset.app.panels import DfmPanel

    panel = DfmPanel()
    qtbot.addWidget(panel)
    panel.show_item(part(REBUILT))
    assert "Rebuilt" in panel.header.text() and "Use STEP" in panel.header.text()
    with qtbot.waitSignal(panel.geometryUseRequested) as sig:
        panel._on_link("geometry:step")
    assert sig.args == ["stay", "step"]
    panel.show_item(part(OFF))
    with qtbot.waitSignal(panel.rebuildRequested) as sig:
        panel._on_link("geometry:again")
    assert sig.args == ["stay"]


def test_ready_card_shows_the_geometry_and_its_switch(tmp_path):
    from gusset.app.task_report import ready_card_html

    task = {"id": "T-1", "status": "proposed"}
    row = {"part": "stay", "process": "tube", "maker": "oshcut", "maker_name": "OSH Cut", "materials": [],
           "material": "Steel, 1020 DOM tube"}
    seen = []

    def buttons(ref, acts):
        seen.append((ref, acts))
        return f"[{acts[0][1]}]"

    html = ready_card_html(task, {"parts": [{**row, "geometry": REBUILT}]}, tmp_path, 400, buttons=buttons)
    assert "Rebuilt" in html and "[Use STEP]" in html and seen == [("T-1/stay/0", [("geometry", "Use STEP")])]
    seen.clear()
    html = ready_card_html(task, {"parts": [{**row, "geometry": KEPT}]}, tmp_path, 400, buttons=buttons)
    assert "[Use rebuild]" in html and seen == [("T-1/stay/1", [("geometry", "Use rebuild")])]
    seen.clear()
    html = ready_card_html(task, {"parts": [{**row, "geometry": OFF}]}, tmp_path, 400, buttons=buttons)
    assert "rebuild not used" in html and seen == []


def test_the_switch_is_a_shortcut_to_the_agent(qtbot, demo_project, fake_cli, monkeypatch):
    from tests.ui.helpers import open_window

    w = open_window(qtbot, demo_project)
    sent = []
    monkeypatch.setattr(w, "send_shortcut", lambda *a, **k: sent.append((a, k)) or True)
    w.process_panel.geometryUseRequested.emit("stay", "step")
    assert sent[-1][0] == ("Use the STEP for stay", "set_part_geometry", {"part": "stay", "use": "step"}, "geometry")
    monkeypatch.setattr(w.controller.tasks, "get", lambda tid: {"cards": {}})
    w.card_action("geometry", "T-1/stay/1")
    assert sent[-1][0][1:3] == ("set_part_geometry", {"part": "stay", "use": "rebuild"})
    assert sent[-1][1] == {"task_id": "T-1"}
    w.close()


def test_a_bought_import_starts_a_rebuild_task_when_it_is_on(qtbot, demo_project, fake_cli, monkeypatch):
    from tests.ui.helpers import open_window

    w = open_window(qtbot, demo_project)
    sent = []
    monkeypatch.setattr(w, "_send_task", lambda tid, message, request: sent.append((tid, message, request)) or True)
    monkeypatch.setattr(w, "shortcut_ready", lambda: (True, ""))
    comp = w.controller.service.project.components[0].name
    out = {"component": comp, "file": {"file": f"{comp}.step"}}
    w._on_imported(out)
    assert sent == [] and w.controller.tasks.open_id is None  # off (as open_window sets it): the import acts alone
    w.rebuild_bought = True
    shown = w.agent.current
    w._on_imported(out)
    (tid, message, request), = sent
    assert request == f"Rebuild {comp} from first principles" and f'"component": "{comp}"' in message
    assert "component_rebuild" in message and w.controller.tasks.get(tid)["title"] == request
    assert w.agent.current == shown  # the user's view stays where it was
    w._on_imported({**out, "refetched": True})  # a model fetched again is not a new import
    assert len(sent) == 1
    assert w.tasks_panel.rebuild_bought.text() == "Rebuild bought STEP imports from first principles"
    w.close()
