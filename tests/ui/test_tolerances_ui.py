"""The Process tab's Tolerances: a press-fit seat's class, range and fit, the bought part's tolerance and where it came
from, whether the maker holds it (and the plan when not), and the part's second operations."""

import pytest

SEAT = {"joint": "bushing_in_tube", "pressed": "bushing", "into": "pivot_tube", "d": 32.0, "length": 25.0,
        "fit": "H7/s7", "interference": [0.018, 0.068],
        "bought": {"instance": "bushing", "surface": "od", "text": "s7", "lo": 0.043, "hi": 0.068,
                   "source": "ISO 2795"}}


def _made(held: bool) -> dict:
    plan = {"class": "H7", "d": 32.0, "lo": 0.0, "hi": 0.025, "band": 0.025, "op": "tube_id", "held": held,
            "cost": None, "how": "the tube's ID as drawn by OSH Cut, then bore to Ø32 H7 by Homegrown" if held else
            "the tube's ID as drawn by OSH Cut holds -0.127/+0",
            "plans": [] if held else ["bore to Ø32 H7 (Homegrown)"]}
    return {"instance": "pivot_tube", "source": "pivot_tube", "role": "hole", "class": "H7", "lo": 0.0, "hi": 0.025,
            "plan": plan, "hint": 'tb.bore(d, "H7", end=..., depth=...)'}


@pytest.mark.pr_ui
def test_process_tab_lists_tolerances_plan_and_second_ops(qtbot):
    from gusset.app.panels import DfmPanel

    panel = DfmPanel()
    qtbot.addWidget(panel)
    item = {"name": "pivot_tube", "ok": True, "dfm": [], "dfm_summary": {"errors": 0, "warnings": 0, "info": 0},
            "provenance": {"kind": "made", "maker": "oshcut", "process": "tube"}}

    panel.fits = [{**SEAT, "made": [_made(False)]}]
    panel.show_item(item)
    text = panel.toPlainText()
    assert "Tolerances" in text and "Ø32 H7" in text and "32.000–32.025" in text
    assert "s7" in text and "ISO 2795" in text and "0.018–0.068" in text
    assert "⚠" in text and "bore to Ø32 H7 (Homegrown)" in text

    bore = {"kind": "bore", "diameter": 32.0, "class": "H7", "by": "homegrown", "by_name": "Homegrown", "count": 2,
            "before": None, "before_range": [31.877, 32.004], "depth": 25.0, "feature": "bore Ø32 at the start"}
    panel.fits = [{**SEAT, "made": [_made(True)]}]
    panel.show_item({**item, "process_info": {"second_ops": [bore], "toleranced": []}})
    text = panel.toPlainText()
    assert "✓" in text and "then bore to Ø32 H7 by Homegrown" in text
    assert "Second operations" in text and "Homegrown" in text and "× 2" in text

    panel.fits = []
    panel.show_item(item)
    assert "Tolerances" not in panel.toPlainText()
