"""The guided assembly (decided with Faraz on 2026-12-09, Scratchpad mockup "Guided assembly — mockup", answers A, A,
A): in a task the viewport previews, each group with one purpose takes its turn. It hovers beside the assembly in a bubble
with its plain-English name and what it does; its joint zooms the camera in where it goes, slides it in slowly from just
off its place, and zooms out to the whole assembly before the next part. A part added meanwhile waits its turn, not
shown. The agent must give each part a ``title`` and ``use``. The files never see any of it."""

from __future__ import annotations

import math
import os
import shutil
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer

from gusset.app.capture import capture_window
from gusset.app.incoming import JOIN_PHASES, JOIN_SEEN, total_ms
from gusset.service import ServiceError
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


def _on_screen(core, box) -> tuple[float, float, float, float]:
    """Where a box (lo, hi) is in the view now: x0, y0, x1, y1 in the view's pixels."""
    from OCP.gp import gp_Pnt

    cam, (width, height) = core.view.Camera(), core.window.Size()
    lo, hi = box
    pts = []
    for x in (lo[0], hi[0]):
        for y in (lo[1], hi[1]):
            for z in (lo[2], hi[2]):
                q = cam.Project(gp_Pnt(x, y, z))
                pts.append(((q.X() + 1) * width / 2, (1 - q.Y()) * height / 2))
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


def _point_on_screen(core, p) -> tuple[float, float]:
    from OCP.gp import gp_Pnt

    q = core.view.Camera().Project(gp_Pnt(*p))
    width, height = core.window.Size()
    return (q.X() + 1) * width / 2, (1 - q.Y()) * height / 2


def _centred_and_seen(core, samples) -> None:
    """Asked for by Faraz on 2026-12-11: while the camera is in (the part waiting just off its place, sliding in and
    landing) the joint is in the middle of the view, and once the part is in at least half of it is in view (then
    asked for 80 %: ``JOIN_SEEN``)."""
    width, height = core.window.Size()
    still = [s for s in samples if s[4] in ("hold", "join", "landed")]
    assert still, [s[4] for s in samples]
    for s in still:
        x, y = s[6]
        assert abs(x - width / 2) <= 2 and abs(y - height / 2) <= 2, (s[4], s[6], width, height)
    landed = [s for s in samples if s[4] == "landed"]
    assert landed, [s[4] for s in samples]
    for s in landed:
        x0, y0, x1, y1 = s[5]
        inside = max(0.0, min(x1, width) - max(x0, 0.0)) * max(0.0, min(y1, height) - max(y0, 0.0))
        assert inside >= (JOIN_SEEN - 0.03) * (x1 - x0) * (y1 - y0), (s[5], width, height)


def _call(qtbot, w, tool: str, **args):
    """A task agent's tool call, from another thread as the control server makes it; waits for its result."""
    out: dict = {}

    def run() -> None:
        try:
            out["result"] = w.controller.call_tool(tool, {**args, "_agent": "T-1"})
        except Exception as exc:  # noqa: BLE001 - re-raised on the test's thread
            out["error"] = exc

    t = threading.Thread(target=run)
    t.start()
    qtbot.waitUntil(lambda: not t.is_alive(), timeout=120000)
    qtbot.wait(30)  # its signals (the ticker's line) are queued for this thread: let them in
    if "error" in out:
        raise out["error"]
    return out["result"]


def _idle(w):
    return lambda: w.live.anim is None and not w.live.queue and not (w.assembly or {}).get("pending")


def _key(trsf):
    return tuple(round(trsf.Value(r, c), 4) for r in (1, 2, 3) for c in (1, 2, 3, 4))


class _Film:
    """What the guide shows while it plays: the bubble at each change and the camera's scale at each frame it draws
    (``samples``), and window captures every ``every`` ms (the evidence's recording). A capture is slow on a
    software renderer (Windows' llvmpipe: a few a second), so the bubbles and scales are taken from the view itself, not
    at the captures, or a short phase (the 800 ms ✓ Joined) falls between two."""

    def __init__(self, w, folder, prefix: str, every: int = 100, most: int = 120):
        self.w, self.folder, self.prefix, self.most = w, folder, prefix, most
        self.frames: list = []
        self.samples = 0
        self.bubbles: list = []  # every bubble the guide showed
        self.scales: list[float] = []  # the camera's scale at each frame (smaller: closer)
        self.timer = QTimer(w)
        self.timer.setInterval(every)
        self.timer.timeout.connect(self.grab)

    def grab(self) -> None:
        # GUSSET_GUIDE_VIDEO: the screen is being recorded (smoother without captures in between)
        if len(self.frames) < self.most and not os.environ.get("GUSSET_GUIDE_VIDEO"):
            path = self.folder / f"{self.prefix}-{len(self.frames):03d}.png"
            capture_window(self.w, self.w.viewer, path)
            self.frames.append(path)

    def __enter__(self):
        core = self.w.viewer.core
        set_bubble, guide_frame = core.set_bubble, core.guide_frame

        def bubble(b, *a, **k):
            self.bubbles.append(dict(b or {}))
            return set_bubble(b, *a, **k)

        def frame(*a, **k):
            out = guide_frame(*a, **k)
            self.samples += 1
            self.scales.append(core.view.Camera().Scale())
            return out
        core.set_bubble, core.guide_frame = bubble, frame  # this view's own, until the film ends
        self.timer.start()
        return self

    def __exit__(self, *exc) -> None:
        self.timer.stop()
        core = self.w.viewer.core
        del core.set_bubble, core.guide_frame


@pytest.mark.pr_ui
def test_unrelated_parts_take_separate_turns_in_a_guided_assembly(qtbot, demo_project, evidence_dir, monkeypatch):
    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")  # the tests' default is reduced motion: here the parts move
    w = open_window(qtbot, demo_project)
    w.resize(1500, 950)
    core = w.viewer.core
    tasks = w.controller.tasks
    task = tasks.start("Add a second bearing and a spare knob")
    assert task["id"] == "T-1"

    # 0. a part without its plain-English name and use is refused, so the agent gives them
    with pytest.raises(ServiceError, match="`title`"):
        _call(qtbot, w, "add_component", source="knob", name="knob_2", use="a spare knob")
    assert "knob_2" not in (tasks.sandbox_root("T-1") / "assembly.py").read_text(encoding="utf-8")

    # 1. the agent drops in a bearing, not joined yet: it drops in beside the assembly and hovers in its bubble
    _call(qtbot, w, "place", component="bearing_6000", name="bearing_2", title="Shaft end bearing",
          use="holds the shaft's far end so it spins true")
    qtbot.waitUntil(lambda: w.controller.preview_id == "T-1" and w.live.hover is not None, timeout=60000)
    qtbot.waitUntil(_idle(w), timeout=60000)
    assert w.live.hover["name"] == "bearing_2" and tasks.uses("T-1")["bearing_2"]["title"] == "Shaft end bearing"
    bubble = core.guide_overlay.bubble
    assert (bubble["step"], bubble["title"], bubble["use"], bubble["to"]) == (
        1, "Shaft end bearing · 6000-2RS, 10 × 26 × 8", "holds the shaft's far end so it spins true",
        "Waits for its joint")  # its sizes in its name: bore × OD × width
    assert bubble["by"] == "Catalog part · from McMaster-Carr"  # who it is ordered from
    # drawn only: assembly.py has no position for it, the scene's item keeps where it floats, and nothing to drag
    scene_bearing = next(i for i in w.scene_items if i.name == "bearing_2")
    assert "bearing_2" in core.drawn_at and _key(scene_bearing.trsf()) != _key(core.drawn_at["bearing_2"])
    assert core.component_at(*core.project("bearing_2", (0, 0, 0))) is None
    assert not hasattr(core, "row_trsf")  # no Incoming row any more
    assert core.guide_overlay.ticker[-1] == "T-1 dropped in bearing_2"
    w.statusBar().clearMessage()
    capture_window(w, w.viewer, evidence_dir / "guide-hover.png")
    fit_scale = core.view.Camera().Scale()

    # 2. its joint plays its turn: zoom in, hover just off its place, slide in slowly, land, zoom out
    with _Film(w, evidence_dir, "join") as film:
        t0 = time.monotonic()
        _call(qtbot, w, "add_joint", type="rigid", name="bearing_2_on_plate", a="base_plate/face/12",
              b="bearing_2/frame/outer", offset=75, join="pressed", comes_from="above", intent="Seat the end bearing")
        qtbot.waitUntil(lambda: w.live.step is not None and w.live.step["name"] == "bearing_2", timeout=60000)
        # 3. a knob the agent adds meanwhile waits its turn, not shown
        _call(qtbot, w, "add_component", source="knob", name="knob_2", title="Spare knob",
              use="a second knob for the far end")
        qtbot.waitUntil(lambda: "knob_2" in core.items, timeout=60000)
        assert w.live.step["name"] == "bearing_2" and [q["name"] for q in w.live.queue] == ["knob_2"]
        assert core.drawn_at["knob_2"] is None and not core.context.IsDisplayed(core.ais["knob_2"])
        qtbot.waitUntil(lambda: w.live.step is not None and w.live.step["name"] == "knob_2", timeout=60000)
        took = time.monotonic() - t0
        qtbot.waitUntil(_idle(w), timeout=60000)
    assert took >= total_ms(JOIN_PHASES) / 1000 - 0.3, took  # slow: the whole turn, not a jump
    end = core.items["bearing_2"].trsf()
    assert _key(core.ais["bearing_2"].LocalTransformation()) == _key(end)  # landed where it is placed
    # the turn zoomed in (a smaller scale) with the bubble saying where it goes, then said it joined
    joining = [b for b in film.bubbles if b.get("title", "").startswith("Shaft end bearing")]
    assert any(b["to"] == "→ onto Base plate" for b in joining), joining[:3]
    assert any(b.get("done") and b["to"] == "✓ Joined to Base plate" for b in joining)
    assert min(film.scales) < 0.7 * fit_scale, (min(film.scales), fit_scale)
    # the knob's turn came after: it hovers in its bubble, step 2
    assert w.live.hover["name"] == "knob_2"
    assert (core.guide_overlay.bubble["step"], core.guide_overlay.bubble["title"]) == (2, "Spare knob")
    assert film.samples >= 30, film.samples
    capture_window(w, w.viewer, evidence_dir / "guide-next.png")

    # 4. the project view has no guide and no ticker; previewing the task again shows the parts where they are
    w.controller.set_preview(None)
    qtbot.waitUntil(lambda: not core.drawn_at and core.guide_overlay.bubble is None
                    and not core.guide_overlay.ticker, timeout=30000)
    w.controller.set_preview("T-1")
    qtbot.waitUntil(lambda: "knob_2" in core.items, timeout=30000)
    assert w.live.hover is None and not core.drawn_at
    w.close()


MOCK_DEMO = Path(__file__).resolve().parents[2] / "examples" / "mock_demo"


@pytest.mark.pr_ui
def test_a_bought_part_flies_into_the_mocks_place_it_replaces(qtbot, tmp_path, step_files, evidence_dir, monkeypatch):
    """The user's case (2026-12-10): "replace the McMaster part" on a mock. The agent fetches the bought part's STEP
    and locks the mock down to it. The STEP's part hovers in its bubble with the agent's words (never its part
    number), and the lock-down is its join: the camera flies in to the joint's target, marked, and the part slides
    from where it hovered into the mock's place. It comes in the way the agent says (``lock_mock``'s ``comes_from``,
    decided by Faraz on 2026-12-11), kept by the joint that places it, as every other join's."""
    from gusset.app.incoming import WHY_AGENT

    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")
    project = tmp_path / "mock_demo"
    shutil.copytree(MOCK_DEMO, project, ignore=shutil.ignore_patterns(".gusset", "exports"))
    w = open_window(qtbot, project, count=5)
    w.resize(1500, 950)
    core = w.viewer.core
    tasks = w.controller.tasks
    assert tasks.start("Replace the pump mock with the bought pump")["id"] == "T-1"
    step = str(step_files["bushing_mm"])

    # 0. a bought STEP is a part the agent adds: it needs its plain-English name and use too
    with pytest.raises(ServiceError, match="`title`"):
        _call(qtbot, w, "import_step", path=step, name="pump_body", part_number="91201A033")

    # 1. imported: it hovers beside the assembly in its bubble, with the agent's words
    _call(qtbot, w, "import_step", path=step, name="pump_body", part_number="91201A033", title="Coolant pump",
          use="pumps coolant through the spindle, driven by the coupler")
    qtbot.waitUntil(lambda: w.controller.preview_id == "T-1" and w.live.hover is not None, timeout=60000)
    qtbot.waitUntil(_idle(w), timeout=60000)
    assert w.live.hover["name"] == "pump_body"
    assert (core.guide_overlay.bubble["title"], core.guide_overlay.bubble["to"]) == ("Coolant pump · 26 × 26 × 7",
                                                                                    "Waits for its joint")
    hovered = core.drawn_at["pump_body"].TranslationPart()
    w.statusBar().clearMessage()
    capture_window(w, w.viewer, evidence_dir / "guide-replace-hover.png")
    fit_scale = core.view.Camera().Scale()

    # 2. the mock locked down to it: the instance keeps its name, so it is the task's new part and it joins
    with _Film(w, evidence_dir, "replace") as film:
        marks: list[int] = []
        film.timer.timeout.connect(lambda: marks.append(len(core.target_marks)))
        held: list = []  # the pump's place while the agent's way in holds it (just off its place, sliding in)

        def sample() -> None:
            s = w.live.step
            if s is not None and s["name"] == "pump" and s.get("why") and "pump" in core.drawn_at:
                at = core.drawn_at["pump"].TranslationPart()
                held.append((s["why"], s.get("phase"), (at.X(), at.Y(), at.Z())))

        film.timer.timeout.connect(sample)
        lock = {"part": "pump", "component": "pump_body", "frame_map": {"mount": "bottom", "shaft": "bore"}}
        with pytest.raises(ServiceError, match="`comes_from`"):  # a lock-down without its way in is refused
            _call(qtbot, w, "lock_mock", **lock)
        assert (tasks.sandbox_root("T-1") / "parts" / "pump.py").exists()  # nothing changed
        # Let the UI process every result already sent by the worker before it writes ways.json.
        # Even on a slow disk the join must not start with the fallback direction.
        save_way = tasks.note_way

        def slow_save(*args):
            w.controller.run_on_main(lambda: None)
            save_way(*args)

        monkeypatch.setattr(tasks, "note_way", slow_save)
        # the agent works it out from the part: a pump onto its mount from above
        _call(qtbot, w, "lock_mock", **lock, comes_from="above", intent="Drive the coolant pump")
        assert tasks.ways("T-1") == {"pump_on_rail": [0.0, 0.0, 1.0]}  # by the joint that places it
        qtbot.waitUntil(lambda: w.live.step is not None and w.live.step["name"] == "pump", timeout=60000)
        first = core.guide_overlay.bubble
        start = core.drawn_at["pump"].TranslationPart()
        qtbot.waitUntil(_idle(w), timeout=60000)
    assert first["title"] == "Coolant pump · 26 × 26 × 7" and first["to"] == "→ in place of the Pump mock", first
    assert start.Subtracted(hovered).Modulus() < 5  # it flies from where it hovered (it bobs), not from nowhere
    assert w.live.hover is None and "pump_body" not in core.drawn_at
    assert any(b.get("done") and b.get("to") == "✓ Replaced the Pump mock" for b in film.bubbles)
    assert max(marks) >= 1 and not core.target_marks  # the target was marked while it joined, then cleared
    assert min(film.scales) < 0.7 * fit_scale, (min(film.scales), fit_scale)  # the camera flew in to it
    assert _key(core.ais["pump"].LocalTransformation()) == _key(core.items["pump"].trsf())  # landed in place
    # it came the agent's way: just off its place it is above it, and it slides straight down into it
    final = core.items["pump"].trsf().TranslationPart()
    final = (final.X(), final.Y(), final.Z())
    assert held and {h[0] for h in held} == {WHY_AGENT}, held[:3]
    off = [tuple(p[i] - final[i] for i in range(3)) for _why, phase, p in held if phase in ("hold", "join")]
    assert off and max(o[2] for o in off) > 20, off[::5]
    assert all(o[2] > -0.5 and math.hypot(o[0], o[1]) < 0.5 for o in off), off[::5]
    w.close()


SWINGARM = Path(__file__).resolve().parents[2] / "examples" / "swingarm"


def _pivot_bushing(folder: Path) -> Path:
    """A plain sleeve that fits the swing arm's pivot tube (19.05 mm bore): 19 mm outside, 12.7 mm bore, 40 long."""
    from build123d import Align, Cylinder, export_step

    a = (Align.CENTER, Align.CENTER, Align.MIN)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "pivot_bushing.step"
    export_step(Cylinder(9.5, 40, align=a) - Cylinder(6.35, 40, align=a), str(path))
    return path


@pytest.mark.pr_ui
def test_a_part_joins_seen_iso_to_its_face_through_what_is_in_its_way(qtbot, tmp_path, evidence_dir, monkeypatch):
    """Asked for by Faraz on 2026-12-10: while a part joins, the parts in its way turn see-through, and the camera is
    isometric to the face it joins. A pivot bushing slides into the middle of the swing arm's pivot tube: the tube is
    in its way and fades, the camera looks along neither the tube's axis nor across it but at the iso angle from it,
    and the tube's own finish comes back once the bushing is in."""
    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")
    project = tmp_path / "swingarm"
    shutil.copytree(SWINGARM, project, ignore=shutil.ignore_patterns(".gusset", "exports"))
    w = open_window(qtbot, project, count=2)
    w.resize(1500, 950)
    core = w.viewer.core
    tasks = w.controller.tasks
    assert tasks.start("Add a pivot bushing")["id"] == "T-1"
    step = str(_pivot_bushing(tmp_path / "steps"))
    _call(qtbot, w, "import_step", path=step, name="pivot_bushing", part_number="6389K631", title="Pivot bushing",
          use="a bronze sleeve the swing arm turns on")
    _call(qtbot, w, "add_component", source="pivot_bushing", name="bushing", title="Pivot bushing",
          use="a bronze sleeve the swing arm turns on")
    qtbot.waitUntil(lambda: w.controller.preview_id == "T-1" and w.live.hover is not None, timeout=60000)
    qtbot.waitUntil(_idle(w), timeout=60000)
    assert not core.guide_faded  # hovering beside the assembly: nothing in its way
    w.statusBar().clearMessage()
    capture_window(w, w.viewer, evidence_dir / "iso-hover.png")
    tube = core.ais["swingarm"]

    def finish():
        m = tube.Attributes().ShadingAspect().Material().PBRMaterial()
        return float(tube.Transparency()), round(m.Metallic(), 3), round(m.Roughness(), 3)

    own = finish()

    with _Film(w, evidence_dir, "iso") as film:
        seen: list = []  # (faded, the camera's direction, its scale, the turn's phase) at each sample

        def sample() -> None:
            if w.live.step is not None and w.live.step["kind"] == "join" and w.live.step.get("phase"):
                d = core.view.Camera().Direction()
                phase = w.live.step["phase"]  # the drawn frame's, not the clock's: a busy machine draws late
                seen.append((dict(core.guide_faded), (-d.X(), -d.Y(), -d.Z()), core.view.Camera().Scale(), phase))

        film.timer.timeout.connect(sample)
        _call(qtbot, w, "add_joint", type="revolute", name="pivot_bushing_in_tube", a="swingarm/datum/pivot",
              b="bushing/frame/bore", offset=-20, comes_from="+y", intent="Support the pivot")  # in along the pivot (the world's Y)
        qtbot.waitUntil(lambda: w.live.step is not None and w.live.step["name"] == "bushing", timeout=60000)
        qtbot.waitUntil(_idle(w), timeout=60000)
    # the tube was in its way: it turned see-through while the bushing went in
    faded = [f for f, _d, _s, _p in seen if f]
    assert faded and all(set(f) == {"swingarm"} for f in faded), seen[:3]
    assert max(f["swingarm"] for f in faded) >= 0.7
    # zoomed in (the camera still while the bushing waits, slides in and lands; not a frame of the zoom, which a busy
    # machine can catch at a smaller scale), the camera looked at the joint face isometrically: 54.7° from the pivot's
    # axis (the world's Y: the swing arm is turned in its assembly)
    iso = math.degrees(math.acos(1 / math.sqrt(3)))
    still = [s for s in seen if s[3] in ("hold", "join", "landed")]
    assert still, [s[3] for s in seen]
    close = min(still, key=lambda s: s[2])
    assert all(abs(math.degrees(math.acos(abs(s[1][1]))) - iso) < 1.0 for s in still), close
    assert close[1][2] > 0  # from above
    # in: the tube's own finish again
    assert not core.guide_faded
    assert finish() == own
    assert _key(core.ais["bushing"].LocalTransformation()) == _key(core.items["bushing"].trsf())
    capture_window(w, w.viewer, evidence_dir / "iso-after.png")
    assert film.samples >= 30
    w.close()


BOLT = """[source]
kind = "bought"
vendor = "library"
description = "Hex head screw M12 x 30, ISO 4017"
cad_origin = "parametric"
retrieved = "2026-12-10"

[library]
generator = "bd_warehouse.fastener.HexHeadScrew"
size = "M12-1.75"
params = { length = 30, fastener_type = "iso4017" }
"""


@pytest.mark.pr_ui
def test_a_rearranged_part_joins_again_and_a_bolt_goes_in_shank_first(qtbot, tmp_path, evidence_dir, monkeypatch):
    """Asked for by Faraz on 2026-12-10: the join turn plays for every joint the agent makes, not only a new part's: a
    part it re-arranges flies from where it was into its new place. And the way a part comes in is the agent's to say
    (``comes_from``), from what the part is: a bolt from its head's side, never head first. On the swing arm the agent
    moves the axle up into the pivot tube (its joint changed: it joins again from where it was), then puts an M12 bolt
    through the arm's axle hole, its head inside the U, where Gusset's own rule (the side away from the assembly) would
    bring it in head first."""
    from gusset.app import flyin
    from gusset.app.incoming import WHY_AGENT

    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")
    project = tmp_path / "swingarm"
    shutil.copytree(SWINGARM, project, ignore=shutil.ignore_patterns(".gusset", "exports"))
    (project / "components" / "bolt_m12x30").mkdir()
    (project / "components" / "bolt_m12x30" / "component.toml").write_text(BOLT, encoding="utf-8")
    w = open_window(qtbot, project, count=3)
    w.resize(1500, 950)
    core = w.viewer.core
    tasks = w.controller.tasks
    assert tasks.start("Move the axle into the pivot tube and bolt the arm's axle hole")["id"] == "T-1"
    _call(qtbot, w, "remove", name="axle_on_axis")  # the axle leaves the axle holes: their constraint goes
    qtbot.waitUntil(lambda: w.controller.preview_id == "T-1", timeout=60000)
    qtbot.waitUntil(_idle(w), timeout=60000)
    was = _key(core.items["axle"].trsf())

    def sampler(film, name, seen):
        def sample() -> None:
            step = w.live.step
            if step is not None and step["name"] == name and step["kind"] == "join" and name in core.drawn_at:
                at = core.drawn_at[name].TranslationPart()
                box = core.guide_overlay.box
                phase = step.get("phase")  # the drawn frame's, not the clock's: a busy machine draws late
                seen.append((dict(step), (at.X(), at.Y(), at.Z()), dict(core.guide_overlay.bubble or {}),
                             box and tuple(round(box[k]) for k in ("x", "y", "w", "h")), phase,
                             _on_screen(core, core.box_of([name], at={name: core.drawn_at[name]})),
                             _point_on_screen(core, step["aim"]) if step.get("aim") else None))

        film.timer.timeout.connect(sample)

    # 1. the agent re-arranges the axle: its joint now goes to the pivot. It joins again, from where it was.
    axle: list = []
    with _Film(w, evidence_dir, "moved") as film:
        sampler(film, "axle", axle)
        with pytest.raises(ServiceError, match="`comes_from`"):  # a move without its way in is refused
            _call(qtbot, w, "edit_joint", name="axle_spin", a="swingarm/datum/pivot")
        assert "swingarm/datum/pivot" not in (tasks.sandbox_root("T-1") / "assembly.py").read_text(encoding="utf-8")
        # a shaft slides in from the end of its tube: along the pivot (the world's Y)
        _call(qtbot, w, "edit_joint", name="axle_spin", a="swingarm/datum/pivot", comes_from="+y", intent="Move the axle to the pivot")
        qtbot.waitUntil(lambda: w.live.step is not None and w.live.step["name"] == "axle", timeout=60000)
        assert _key(w.live.step["from"]) == was  # its turn starts where it was
        qtbot.waitUntil(_idle(w), timeout=60000)
    assert axle and all(s[0].get("moves") for s in axle)
    end_at = core.items["axle"].trsf().TranslationPart()
    start_at, end_at = (was[3], was[7], was[11]), (end_at.X(), end_at.Y(), end_at.Z())
    assert math.dist(start_at, end_at) > 300  # from the axle holes up to the pivot tube, 420 mm
    # it flew from where it was (no jump to its new place) and slid into its new place
    assert math.dist(axle[0][1], start_at) < 50, (axle[0][1], start_at)
    assert min(math.dist(s[1], end_at) for s in axle) < 5
    assert any(s[2].get("to", "").startswith("→ moves onto Swingarm") for s in axle), axle[0][2]
    assert any(s[2].get("done") and s[2]["to"].startswith("✓ Moved onto") for s in axle)
    _centred_and_seen(core, axle)
    # its bubble stayed still in the view's lower left, as tall as the busy gears and level with them, while the axle
    # flew across the view (asked for by Faraz on 2026-12-11)
    from gusset.app.busy_gear import band

    boxes = {s[3] for s in axle if s[3]}
    assert len(boxes) == 1, boxes
    (bx, by, bw, bh), = boxes
    vw, vh = core.window.Size()
    low, high = band()
    assert abs(bx - 14 * core.scale) <= 1 and abs(by - (vh - high * core.scale)) <= 1, (boxes, vw, vh)
    assert abs(bh - (high - low) * core.scale) <= 1 and bx + bw < vw - 300 * core.scale, (boxes, vw, vh)
    end = core.items["axle"].trsf()
    assert _key(end) != was and _key(core.ais["axle"].LocalTransformation()) == _key(end)
    assert not core.drawn_at

    # 2. a bolt through the arm's axle hole, its head inside the U (+X), its shank out through the arm (-X)
    _call(qtbot, w, "add_component", source="bolt_m12x30", name="arm_bolt", title="Arm bolt",
          use="closes the old axle hole")
    qtbot.waitUntil(lambda: w.live.hover is not None and w.live.hover["name"] == "arm_bolt", timeout=60000)
    qtbot.waitUntil(_idle(w), timeout=60000)
    bubble = core.guide_overlay.bubble  # its sizes in its name, and who makes or sells it
    assert (bubble["title"], bubble["by"]) == ("Arm bolt · M12 × 30", "Catalog part")
    w.statusBar().clearMessage()
    capture_window(w, w.viewer, evidence_dir / "bolt-hover.png")
    bolt: list = []
    with _Film(w, evidence_dir, "bolt") as film:
        sampler(film, "arm_bolt", bolt)
        # the agent works out the bolt's way in: its head points along the axle datum, so from that side
        arm = next(i for i in w.assembly["instances"] if i["name"] == "swingarm")["placement"]
        heads = [arm[0], arm[4], arm[8]]  # the datum's +x (the swing arm's own x) in the world
        with pytest.raises(ServiceError, match="`comes_from`"):  # a joint without its way in is refused
            _call(qtbot, w, "add_joint", type="rigid", name="arm_bolt_in_hole", a="swingarm/datum/axle",
                  b="arm_bolt/frame/axis", offset=-163.5)
        _call(qtbot, w, "add_joint", type="rigid", name="arm_bolt_in_hole", a="swingarm/datum/axle",
              b="arm_bolt/frame/axis", offset=-163.5, comes_from=heads, intent="Secure the arm")
        assert tasks.ways("T-1")["arm_bolt_in_hole"] == pytest.approx(heads)
        assert "comes_from" not in (tasks.sandbox_root("T-1") / "assembly.py").read_text(encoding="utf-8")
        qtbot.waitUntil(lambda: w.live.step is not None and w.live.step["name"] == "arm_bolt", timeout=60000)
        qtbot.waitUntil(_idle(w), timeout=60000)
    placed = core.items["arm_bolt"].trsf()
    final = (placed.TranslationPart().X(), placed.TranslationPart().Y(), placed.TranslationPart().Z())
    head = (placed.Value(1, 3), placed.Value(2, 3), placed.Value(3, 3))  # its own +z: from its tip toward its head
    held = [s for s in bolt if s[0].get("why")]
    assert held and held[0][0]["why"] == WHY_AGENT
    assert sum(heads[i] * head[i] for i in range(3)) > 0.99  # the agent's way: the bolt's head side
    # just off its place and sliding in, it is on its head's side and moves toward its tip: shank first
    along = [sum((p[i] - final[i]) * head[i] for i in range(3)) for _st, p, *_ in held]
    _centred_and_seen(core, bolt)
    assert max(along) > 20, along[::5]
    assert all(a > -0.5 for a in along), along  # never on its tip's side: never driven head first
    # Gusset's own rule (along the joint's axis, the side away from the rest) came from its tip's side: head first
    side = flyin.joint_side(w.assembly, "arm_bolt_in_hole")
    old = flyin.approach(core.box_of(["arm_bolt"]), side["axis"], core.box_of(skip={"arm_bolt"}))
    assert sum(old[i] * head[i] for i in range(3)) < 0, (old, head)
    assert _key(core.ais["arm_bolt"].LocalTransformation()) == _key(core.items["arm_bolt"].trsf())
    capture_window(w, w.viewer, evidence_dir / "bolt-in.png")
    w.close()


@pytest.mark.pr_ui
def test_one_flight_per_intent_and_one_row_in_review(qtbot, tmp_path, evidence_dir, monkeypatch):
    """Four mounting screws on the demo plate and a separate through bolt with a washer and nut."""
    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")
    demo = MOCK_DEMO.parent / "demo_bracket"
    project = tmp_path / "mounting_plate"
    (project / "parts").mkdir(parents=True)
    shutil.copy(demo / "gusset.toml", project)
    plate = (demo / "parts/base_plate.py").read_text()
    plate = plate.replace('top.tap("M5", depth=8, through=True, at=[(-30, y) for y in (-20, 20)])',
                          'top.drill(5.5, through=True, at=[(-30, -20), (-30, 20), (0, -21)])')
    (project / "parts/base_plate.py").write_text(plate)
    (project / "assembly.py").write_text((demo / "assembly.py").read_text().split('ASSEMBLY.add("bearing"')[0])
    w = open_window(qtbot, project, count=1)
    w.resize(1600, 950)
    core = w.viewer.core
    tasks = w.controller.tasks
    tasks.start("Fit the mounting hardware")
    qtbot.waitUntil(lambda: w.controller.preview_id == "T-1", timeout=60000)
    faces = _call(qtbot, w, "joint_frames", component="base_plate")["faces"]
    holes = {tuple(round(v) for v in f["center"][:2]): f["ref"] for f in faces
             if f.get("radius") == 2.75 and f["type"] == "cylinder"}
    bolts = [f"mount_{i}" for i in range(1, 5)]
    mount = dict(intent="Secure the plate at all four corners", together=bolts)
    screw = dict(component="shcs/M5-0.8", choices={"length": 16}, title="Socket screw",
                 use="holds the plate down", comes_from="above")
    with pytest.raises(ServiceError, match="intent"):
        _call(qtbot, w, "place", **screw, name=bolts[0], target=holes[-30, -20])
    for n, hole in zip(bolts, [(-30, -20), (-30, 20), (30, -20), (30, 20)], strict=True):
        if n == bolts[-1]:
            with pytest.raises(ServiceError, match="intent"):
                _call(qtbot, w, "place", **screw, name=n, target=holes[hole],
                      together=bolts, intent="Support the shaft")
        _call(qtbot, w, "place", **screw, **mount, name=n, target=holes[hole])
        if n != bolts[-1]:
            assert not w.live.step and core.drawn_at[n] is None
            assert not core.context.IsDisplayed(core.ais[n])
    qtbot.waitUntil(lambda: (w.live.step or {}).get("phase") == "join", timeout=15000)
    bubble = core.guide_overlay.bubble
    assert bubble["title"] == mount["intent"] and "4 × Socket screw · M5 × 16" in bubble["use"], bubble
    assert all(core.drawn_at[n].Value(3, 4) > core.placed(n).Value(3, 4) for n in bolts)
    if not os.environ.get("GUSSET_GUIDE_VIDEO"):
        capture_window(w, w.viewer, evidence_dir / "mount-group.png")
    qtbot.waitUntil(_idle(w), timeout=15000)
    assert not core.drawn_at and not w.live.collecting

    stack = dict(intent="Clamp the front edge", together=["bolt", "washer", "nut"])
    _call(qtbot, w, "place", **screw, **stack, name="bolt", target=holes[0, -21])
    _call(qtbot, w, "place", **stack, component="washer/M5", name="washer", title="Washer",
          target="bolt/frame/axis", frame="top", offset=-8, use="spreads the load", comes_from="below")
    assert not w.live.step and set(w.live.collecting) == {"bolt", "washer"}
    _call(qtbot, w, "place", **stack, component="hex_nut/M5-0.8", name="nut", title="Hex nut",
          target="washer/frame/axis", frame="top", use="locks the bolt", comes_from="below")
    qtbot.waitUntil(lambda: (w.live.step or {}).get("phase") == "join", timeout=15000)
    bubble = core.guide_overlay.bubble
    assert bubble["title"] == stack["intent"] and all(t in bubble["use"] for t in ("Socket screw", "Washer", "Hex nut"))
    for n in stack["together"]:
        assert (core.drawn_at[n].Value(3, 4) > core.placed(n).Value(3, 4)) == (n == "bolt")
    if not os.environ.get("GUSSET_GUIDE_VIDEO"):
        capture_window(w, w.viewer, evidence_dir / "stack-group.png")
    qtbot.waitUntil(_idle(w), timeout=15000)
    assert not core.drawn_at and not w.live.collecting
    _call(qtbot, w, "show_me", title="Mounting hardware",
          views=[{"id": "corners", "parts": ["mount_2"]}, {"id": "clamp", "parts": ["nut"]}])
    w.show_scratchpad("T-1")
    qtbot.waitUntil(lambda: w.diff is not None and w.diff_list.isVisible(), timeout=30000)
    rows = w.diff_list.items
    assert [(r["label"], r["subjects"]) for r in rows] == [("1", bolts), ("2", stack["together"])]
    for group, key in [(mount, "corners"), (stack, "clamp")]:
        row = next(it for it in rows if group["intent"] in it["text"])
        assert set(row["subjects"]) == set(group["together"])
        w.diff_list.picked.emit(row["key"])
        assert set(core.diff_focus_about) == set(group["together"])
        if os.environ.get("GUSSET_GUIDE_VIDEO"):
            qtbot.wait(1600)
        w.diff_list.picked.emit("view:" + key)
        assert set(core.show_me_state["keep"]) == set(group["together"])
        if os.environ.get("GUSSET_GUIDE_VIDEO"):
            qtbot.wait(1200)
    w.close()


@pytest.mark.pr_ui
def test_loose_group_waits_and_unrelated_bearing_is_separate(qtbot, demo_project, monkeypatch):
    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "1")
    w = open_window(qtbot, demo_project)
    core = w.viewer.core
    w.controller.tasks.start("Secure the base and support the shaft")
    qtbot.waitUntil(lambda: w.controller.preview_id == "T-1", timeout=60000)
    pair = ["foot_1", "foot_2"]
    plan = dict(intent="Anchor the base", together=pair)
    _call(qtbot, w, "add_component", source="screw_m5x12", name="foot", count=2, title="Foot screw",
          use="secures one corner", **plan)
    assert not w.live.step and not w.live.hover and set(w.live.collecting) == set(pair)
    holes = [f["ref"] for f in _call(qtbot, w, "joint_frames", component="base_plate")["faces"]
             if f["type"] == "cylinder" and f.get("radius") == 2.75]
    _call(qtbot, w, "fasten", screw=pair[0], hole=holes[0], comes_from="above", **plan)
    with pytest.raises(ServiceError, match="foot_2"):
        _call(qtbot, w, "propose_task", title="Half finished")
    with pytest.raises(ServiceError, match="same host"):
        _call(qtbot, w, "fasten", screw=pair[1], hole="bracket/face/10", comes_from="above", **plan)
    _call(qtbot, w, "place", component="bearing_6000", name="shaft_support", target="base_plate/face/12",
          offset=75, title="End bearing", use="guides the shaft", intent="Support the shaft", comes_from="above")
    assert w.live.step["name"] == "shaft_support" and not w.live.anim
    assert all(core.drawn_at[n] is None for n in pair)
    _call(qtbot, w, "fasten", screw=pair[1], hole=holes[1], comes_from="above", **plan)
    qtbot.waitUntil(lambda: (core.guide_overlay.bubble or {}).get("title") == plan["intent"], timeout=10000)
    assert core.guide_overlay.bubble["done"] and "2 × Foot screw" in core.guide_overlay.bubble["use"]
    assert all(core.context.IsDisplayed(core.ais[n]) for n in pair)
    assert not w.live.anim and not core.drawn_at

    # An unrelated purpose on a group member has its own joint row, even with the same endpoint.
    _call(qtbot, w, "place", component="washer/M5", name="spacer", title="Spacer", use="sets the gap",
          target="foot_1/frame/axis", frame="top", offset=-8, intent="Space the cover", comes_from="below")
    w.show_scratchpad("T-1")
    qtbot.waitUntil(lambda: w.diff is not None and w.diff_list.isVisible(), timeout=30000)
    assert any("spacer_on_foot_1" in it["text"] or "foot_1↔spacer" in it["text"] for it in w.diff_list.items)
    w.close()


@pytest.mark.pr_ui
def test_agent_collects_then_replaces_a_stack(qtbot, tmp_path, fake_cli, mcmaster_standin, monkeypatch):
    from tests.conftest import read_log
    from tests.fixtures.mcmaster_standin import calls
    from tests.ui.helpers import wait_agents

    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")
    project = tmp_path / "bearings"
    (project / "parts").mkdir(parents=True)
    shutil.copy(MOCK_DEMO / "gusset.toml", project)
    shutil.copytree(MOCK_DEMO / "components/rail_2020x300", project / "components/rail_2020x300")
    for part in ("sleeve", "collar"):
        (project / f"parts/{part}.py").write_text('''from build123d import *
from gusset import mock
PART = mock("Bearing hardware", becomes="bought")
result = Cylinder(13, 7)
FRAMES = {"seat": Location((0, 0, 0))}
''')
    (project / "assembly.py").write_text('''from gusset.assembly import *
ASSEMBLY = Assembly("Support")
ASSEMBLY.add("rail", "rail_2020x300", ground=True)
ASSEMBLY.add("east", "sleeve")
ASSEMBLY.add("west", "sleeve")
ASSEMBLY.add("ring", "collar")
ASSEMBLY.rigid("east_seat", frame("rail", "side_nx"), frame("east", "seat"), offset=-42)
ASSEMBLY.rigid("west_seat", frame("rail", "side_nx"), frame("west", "seat"), offset=42)
ASSEMBLY.rigid("ring_seat", frame("rail", "side_nx"), frame("ring", "seat"), offset=-60)
''')
    w = open_window(qtbot, project, count=3)
    w.resize(1500, 950)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    core = w.viewer.core
    steps = []
    play = w.live._next

    def record():
        play()
        if w.live.step:
            steps.append(w.live.step)

    monkeypatch.setattr(w.live, "_next", record)
    w.agent.input.setPlainText("Replace the sleeve bearings and collar")
    w.agent._on_send()
    wait_agents(qtbot, w)
    log = next(r for r in read_log(fake_cli) if "place_group" in r["tools"])
    skill, failed, blocked, retry, incomplete, bad_frame, fit = log["tool_calls"]
    assert "place_group" in skill["result"]["body"]
    assert list(failed["result"]["failed"]) == ["collar"] and blocked["is_error"]
    assert not retry["result"]["failed"] and incomplete["is_error"] and bad_frame["is_error"]
    assert not fit["is_error"], fit
    assert [c["part_number"] for c in calls(mcmaster_standin) if c["call"] == "download_cad"] == [
        "12345A678", "99999Z999", "12345A679"]
    names = {"east", "west", "ring", "backing"}
    assert set(fit["result"]["placed_by"]) == names
    assert [(s["kind"], s["name"]) for s in steps] == [("join", "east")]
    qtbot.waitUntil(lambda: (w.live.step or {}).get("phase") == "join", timeout=10000)
    assert set(w.live.waiting) == names and not w.live.collecting
    for n in names:
        move = [core.drawn_at[n].Value(i, 4) - core.placed(n).Value(i, 4) for i in (1, 2, 3)]
        assert (move[0] < 0 if n in {"west", "backing"} else move[0] > 0) and math.hypot(*move[1:]) < 1e-5
    bubble = core.guide_overlay.bubble
    assert bubble["step"] == 1
    assert "3 × Flanged bronze sleeve bearing" in bubble["use"] and "Hardened axial thrust collar" in bubble["use"]
    for width in (640, 1100):
        runs = core.guide_overlay.layout(None, width, 720, 1)["runs"]
        words = " ".join(r[0] for r in runs if r[4] == "text")
        assert words == " ".join((bubble["title"] + " " + bubble["use"]).split())
    qtbot.waitUntil(_idle(w), timeout=15000)
    assert not core.drawn_at and not w.live.hover
    # A follow-up adjustment on just one joint keeps the shared purpose for both review views.
    _call(qtbot, w, "edit_joint", name="ring_seat", offset=65, comes_from="+x", intent=bubble["title"])
    qtbot.waitUntil(_idle(w), timeout=15000)
    _call(qtbot, w, "show_me", title="Supports", views=[{"id": "seat", "parts": ["west"]}])
    w.show_scratchpad("T-1")
    qtbot.waitUntil(lambda: w.diff is not None and w.diff_list.isVisible(), timeout=30000)
    rows = w.diff_list.items
    assert len(rows) == 1 and set(rows[0]["subjects"]) == names, rows
    w.diff_list.picked.emit(rows[0]["key"])
    assert set(core.diff_focus_about) == names
    w.diff_list.picked.emit("view:seat")
    assert set(core.show_me_state["keep"]) == names
    w.close()
