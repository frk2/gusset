"""A task's report: before/after pictures of each changed part and the card in the chat.

``ReportRenderer`` draws each part alone, before and after, with one camera for both, in a hidden
OCCT view. ``task_card_html`` is the brief task card at the top of the task's conversation (and in the Tasks
tab): each part's picture, process, material and maker, how the parts are joined, and the review buttons.
``part_card_html`` and ``ready_card_html`` are the task agent's cards in its conversation: one per part that needs
a change, with each option's preview, and one for the parts that need none, with their material choices.
"""

from __future__ import annotations

import html
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QUrl

from ..taskdiff import additions_only
from .panels import ANCHOR_HTML
from .showme import pill_html
from .theme import (
    ACCENT,
    ACCENT_TINT,
    BORDER,
    BORDER_SOFT,
    DIFF_ADDED_CSS,
    DIFF_REMOVED_CSS,
    ERROR,
    MUTE,
    NOTICE_BORDER,
    OK,
    ON_ACCENT,
    SURFACE,
    WARN,
)

STATUS_TEXT = {"open": "Staging…", "proposed": "Proposed", "blocked": "Blocked", "changes": "Changes requested", "applied": "Applied",
               "undone": "Undone", "reverted": "Reverted", "rejected": "Rejected", "failed": "Failed"}
STATUS_COLOR = {"open": MUTE, "proposed": ACCENT, "blocked": ERROR, "changes": WARN, "applied": OK, "undone": MUTE, "reverted": MUTE,
                "rejected": MUTE, "failed": ERROR}
PICTURE = (480, 320)  # rendered size; shown at about half that in the chat
ZOOM_PICTURE = (720, 420)  # an option card's zoomed change, displayed as a thumbnail
PART_CARD_WIDTH = 440
OPTION_PREVIEW_WIDTH = 148


class ReportRenderer:
    """Renders parts offscreen for task reports (UI thread; one hidden view, made on first use)."""

    def __init__(self) -> None:
        self.widget = None

    def _core(self):
        if self.widget is None:
            from PySide6.QtCore import Qt

            from .viewer import OCCViewerWidget

            w = OCCViewerWidget()
            w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            w.resize(*PICTURE)
            w.show()
            self.widget = w
            core = w.ensure_core()
            core.context.Erase(core.cube, False)  # no view cube in the report's pictures
        return self.widget.ensure_core()

    def render(self, jobs: list[dict[str, Any]]) -> dict[str, dict[str, bytes | None]]:
        """``jobs``: one part's diff each (``tasks.diff_view``: BREP paths ``before``, ``after``, ``added`` and
        ``removed``, ``pins``, ``provenance``) -> PNG bytes of each side. Both sides come from one camera fitted
        to the part before and after: "before" shows the removed material in red, "after" the added material
        in green, each with the numbered pins. The part is alone, at its own origin. A job with ``zoom`` (an option
        card's) gets its zoomed pictures instead (``_zoomed``)."""
        core = self._core()
        out: dict[str, dict[str, bytes | None]] = {}
        core.set_items([])
        with tempfile.TemporaryDirectory() as tmp:
            for job in jobs:
                sides = [s for s in ("before", "after") if job.get(s) and Path(job[s]).is_file()]
                if not sides:
                    continue
                spec = {k: job.get(k) for k in ("before", "after", "added", "removed", "pins", "provenance", "welds")}
                spec.update(part=job["name"], context=1.0, highlight_hidden=job.get("highlight_hidden", False))
                if job.get("zoom") is not None:
                    out[job["name"]] = self._zoomed(core, job, spec, Path(tmp))
                    continue
                core.set_diff(dict(spec, mode="overlay"), redraw=False)
                core.set_view(job.get("view") or "iso", redraw=False)
                core.fit_diff(redraw=False, margin=0.06)
                pics: dict[str, bytes | None] = {"before": None, "after": None}
                for side in sides:
                    core.set_diff(dict(spec, mode=side), redraw=False)
                    pics[side] = core.render_png(Path(tmp) / f"{side}.png", *PICTURE).read_bytes()
                out[job["name"]] = pics
            core.set_diff(None, redraw=False)
        return out

    @staticmethod
    def _zoomed(core, job: dict[str, Any], spec: dict[str, Any], tmp: Path) -> dict[str, bytes | None]:
        """An option card's pictures (``job["zoom"]``: ``partdiff.focus``): the part after the change with the
        added material green and the removed red, zoomed so each view's change fills ``zoom_fill`` of it
        (``zoom-1``, ``zoom-2``…; no pins: the colours say what changed); with no change, the whole part
        (``after``). The change is drawn on top, so material added or removed behind the part's surface still
        shows."""
        from ..partdiff import settings

        views = (job["zoom"] or {}).get("views") or []
        if not views:
            core.set_diff(dict(spec, mode="after"), redraw=False)
            core.set_view(job.get("view") or "iso", redraw=False)
            core.fit_diff(redraw=False, margin=0.06)
            return {"after": core.render_png(tmp / "after.png", *ZOOM_PICTURE).read_bytes()}
        fill = float(settings()["zoom_fill"])
        pics: dict[str, bytes | None] = {}
        for i, v in enumerate(views, 1):
            core.set_diff(dict(spec, mode="overlay", pins=[], highlight_hidden=True), redraw=False)
            core.set_view(job.get("view") or "iso", redraw=False)
            core.fit_change(v["min"], v["max"], fill, redraw=False)
            pics[f"zoom-{i}"] = core.render_png(tmp / f"zoom-{i}.png", *ZOOM_PICTURE).read_bytes()
        return pics

    def render_diff(self, spec: dict[str, Any], size: tuple[int, int] = (960, 640), view: str = "iso", *,
                    cosmetics: bool = True) -> bytes:
        """One picture of a part diff (``render_view(diff=...)`` without the live viewer)."""
        core = self._core()
        core.set_items([])
        core.show_cosmetics = cosmetics
        try:
            core.set_diff(dict(spec, context=1.0), redraw=False)
            core.set_view(view, redraw=False)
            core.fit_diff(redraw=False, margin=0.06)
            with tempfile.TemporaryDirectory() as tmp:
                return core.render_png(Path(tmp) / "diff.png", *size).read_bytes()
        finally:
            core.set_diff(None, redraw=False)
            core.show_cosmetics = True

    def close(self) -> None:
        if self.widget is not None:
            self.widget.release()
            self.widget.close()
            self.widget.deleteLater()
            self.widget = None


# ------------------------------------------------------------------- card
def _esc(text: Any) -> str:
    return html.escape(str(text))


def _num(v: float | None, unit: str = "") -> str:
    if v is None:
        return "–"
    return f"{v:,.1f}".rstrip("0").rstrip(".") + unit


def _delta(before: float | None, after: float | None, unit: str) -> str:
    if before is None and after is None:
        return ""
    if before is None:
        return _num(after, unit)
    if after is None:
        return f"{_num(before, unit)} → removed"
    d = after - before
    if abs(d) < 0.05:
        return _num(after, unit)
    sign = "+" if d > 0 else "−"
    return f"{_num(before, unit)} → {_num(after, unit)} <b>{sign}{_num(abs(d), unit)}</b>"


def _dfm(s: dict[str, Any] | None) -> str:
    if not s or not s.get("ok"):
        return f'<span style="color:{ERROR}">does not build</span>' if s else "–"
    d = s.get("dfm")
    if not d:
        return "–"
    if d["errors"]:
        return f'<span style="color:{ERROR}">{d["errors"]} error(s)</span>'
    if d["warnings"]:
        return f'<span style="color:{WARN}">{d["warnings"]} warning(s)</span>'
    return f'<span style="color:{OK}">clean</span>'


def _img(task_dir: Path, fname: str | None, width: int) -> str:
    if not fname:
        return f'<span style="color:{MUTE}">–</span>'
    url = QUrl.fromLocalFile(str(task_dir / fname)).toString()
    return f'<img src="{_esc(url)}" width="{width}">'


def _pic(task_dir: Path, fname: str | None, width: int, ref: str) -> str:
    """A report picture; clicking it opens the part's diff for markup (``task:markup:<task>/<part>``)."""
    if not fname:
        return _img(task_dir, fname, width)
    return f'<a href="task:markup:{_esc(ref)}">{_img(task_dir, fname, width)}</a>'


def _pin(n: Any, color: str = ACCENT) -> str:
    return (f'<span style="background:{color}; color:{ON_ACCENT}; font-weight:bold">&nbsp;{_esc(n)}&nbsp;</span>')


def link(action: str, task_id: str, text: str) -> str:
    return f'<a href="task:{action}:{_esc(task_id)}" style="color:{ACCENT}; text-decoration:none">{_esc(text)}</a>'


def _dimensions(m: dict[str, Any], kind: str) -> list[str]:
    def measured(v):
        return f"{v:,.4f}".rstrip("0").rstrip(".")

    def mm(v):
        values = v if isinstance(v, (list, tuple)) else [v]
        return " × ".join(measured(x) for x in values) + " mm"

    rows = []
    if kind == "tube":
        if "size" in m:
            rows.append(f"{m['profile'].title()} · outside {mm(m['size'])} · wall {mm(m['wall'])}")
        for key, label in (("inside_diameter", "Inside Ø"), ("centerline_length", "Centreline length"),
                           ("cut_length", "Cut length")):
            if key in m:
                rows.append(f"{label} {mm(m[key])}")
        if m.get("operations"):
            rows.append("Operations · " + ", ".join(m["operations"]))
    elif kind == "turned":
        rows.extend(f"{label} {mm(m[key])}" for key, label in
                    (("max_diameter", "OD Ø"), ("length", "Length"), ("bar_diameter", "Bar Ø")) if key in m)
        if m.get("bores"):
            rows.append("Bores · " + ", ".join("Ø" + mm(d) for d in m["bores"]))
    elif kind == "machined":
        if m.get("stock"):
            rows.append("Stock envelope · " + mm(m["stock"]))
        if m.get("setups"):
            rows.append("Setups · " + ", ".join(s["approach"] for s in m["setups"]))
        rows.append("Measured holes · " + (", ".join("Ø" + mm(d) for d in m.get("holes", [])) or "none found"))
    elif kind == "sheet_metal":
        if m.get("measured_thickness"):
            rows.append("Thickness · " + mm(m["measured_thickness"]))
        rows.append("Flat size · " + (mm(m["flat_size"]) if m.get("flat_size") else "not measured on this STEP"))
    for i, b in enumerate(m.get("bends") or [], 1):
        rows.append(f"Bend {i} · R{mm(b['radius'] if 'radius' in b else b['inside_radius'])} · {measured(b['angle'])}°")
    return rows


def maker_html(m: dict[str, Any]) -> str:
    """A manufacturer the task adds for the user (``add_maker``): what it makes, its stock and where the numbers
    came from. Approved, it is saved for the user, so every project can use it."""
    procs = ", ".join(p.replace("_", " ") for p in m.get("processes", []))
    facts = [x for x in (procs, m.get("location"), m.get("lead_time"),
                         {"upload": "quotes on its site", "none": "no quote"}.get(m.get("quote", ""), "")) if x]
    if m.get("ships_to"):
        facts.append("ships to " + ", ".join(m["ships_to"]))
    stock = "; ".join(f"{mat}: " + ", ".join(f"{n} {k} row(s)" for k, n in kinds.items())
                      for mat, kinds in (m.get("materials") or {}).items())
    verb = "replaces your maker" if m.get("replaces") else "new manufacturer"
    out = [f'<p style="margin-top:8px"><b>{_esc(m.get("name", m.get("id")))}</b> <span style="color:{MUTE}">{verb}'
           f' · <code>{_esc(m.get("id"))}</code></span></p>',
           f'<p style="font-size:small">{_esc(" · ".join(facts))}</p>']
    if stock:
        out.append(f'<p style="font-size:small">Stock: {_esc(stock)}</p>')
    srcs = m.get("sources") or []
    if srcs:
        out.append(f'<p style="color:{MUTE}; font-size:small">From: ' + ", ".join(
            f'<a href="{_esc(u)}">{_esc(u)}</a>' for u in srcs) + "</p>")
    out.append(f'<p style="color:{MUTE}; font-size:small">Approve saves it for you: every project can use it '
               "(Settings → Manufacturers removes it).</p>")
    return "".join(out)


SKILL_TITLE = {"add": "Add skill", "change": "Change skill", "remove": "Remove skill"}
SKILL_VERB = {"add": "new skill", "change": "changes your skill", "remove": "removes your skill"}
SKILL_FOOT = {"add": "Approve saves it for you: every project's agent can use it (Settings → Skills removes it). "
                     "Gusset's built-in skills take precedence over it.",
              "change": "Approve replaces your skill for every project. Gusset's built-in skills take precedence "
                        "over it.",
              "remove": "Approve removes it from every project."}


def skill_html(s: dict[str, Any]) -> str:
    """One of the user's skills the task adds, changes or removes (``skill_save``, ``skill_remove``): its
    instructions in full, or the lines a change takes out and puts in. Approved, it is the user's in every
    project."""
    action = s.get("action", "add")
    pre = ('<pre style="font-size:small; margin:4px 0; white-space:pre-wrap; background:{bg}">{text}</pre>')
    out = [f'<p style="margin-top:8px"><b>{SKILL_TITLE.get(action, "Skill")}: {_esc(s.get("name"))}</b> '
           f'<span style="color:{MUTE}">{SKILL_VERB.get(action, "")} · <code>{_esc(s.get("skill"))}</code></span></p>']
    if s.get("description"):
        out.append(f'<p style="font-size:small">{_esc(s["description"])}</p>')
    if s.get("old_description"):
        out.append(f'<p style="color:{MUTE}; font-size:small">Was: {_esc(s["old_description"])}</p>')
    if action == "add":
        out.append(pre.format(bg=SURFACE, text=_esc(s.get("body", ""))))
    elif action == "change":
        lines = []
        for line in s.get("diff") or []:
            colour = DIFF_ADDED_CSS if line.startswith("+") else DIFF_REMOVED_CSS if line.startswith("-") else MUTE
            lines.append(f'<span style="color:{colour}">{_esc(line)}</span>')
        out.append(pre.format(bg=SURFACE, text="\n".join(lines) or _esc("(the instructions are unchanged)")))
    out.append(f'<p style="color:{MUTE}; font-size:small">{SKILL_FOOT.get(action, "")}</p>')
    return "".join(out)


def feedback_html(fb: dict[str, Any], task_dir: Path, width: int) -> str:
    out = [f'<p style="margin-top:6px"><b>You asked for changes</b>{": " + _esc(fb["note"]) if fb.get("note") else ""}</p>']
    for m in fb.get("marks", []):
        under = ", ".join(sorted({r.get("component", "?") for r in m.get("refs", [])}))
        out.append(f"<p>{_pin(m['label'])} {_esc(m.get('note') or m['kind'])}"
                   f'{f" <span style=color:{MUTE}>({_esc(under)})</span>" if under else ""}</p>')
    if fb.get("image"):
        out.append(_img(task_dir, fb["image"], max(120, width - 40)))
    return "".join(out)


def _process(kind: str | None) -> str:
    return (kind or "").replace("_", " ").capitalize()


def _maker_name(mid: str | None) -> str:
    if not mid:
        return ""
    try:
        from ..makers import registry

        m = registry.get(mid)
        return m.name if m else mid
    except Exception:  # noqa: BLE001 - registry data unreadable: the id is fine
        return mid


def _part_line(info: dict[str, Any]) -> str:
    bits = [_process(info.get("process")), info.get("material"), _maker_name(info.get("maker"))]
    return " · ".join(_esc(b) for b in bits if b)


def _joins_html(rev: dict[str, Any]) -> str:
    joins = rev.get("joins") or []
    held = [f"{_esc(j['a'])} ↔ {_esc(j['b'])}: {_esc(j['how'])}" for j in joins if j.get("b")]
    loose = [_esc(j["a"]) for j in joins if not j.get("b")]
    rows = []
    if held:
        rows.append("<b>Joined</b> · " + "; ".join(held))
    if loose:
        rows.append(f'<span style="color:{WARN}"><b>Not joined yet</b> · {", ".join(loose)}</span>')
    return f'<p style="font-size:small; margin-top:4px">{"<br>".join(rows)}</p>' if rows else ""


def _why(e: dict[str, Any], by_number: dict[int, dict[str, Any]]) -> str:
    """The one-line reason a part is in the task: its first note's why (or what), or the note that names it."""
    notes = e.get("changes") or [by_number[n] for n in e.get("explained_by") or [] if n in by_number]
    if not notes:
        return ""
    c = notes[0]
    text = c.get("why") or c.get("what") or ""
    return text if len(text) <= 120 else text[:117] + "…"


def brief_html(task: dict[str, Any], rev: dict[str, Any], task_dir: Path, width: int) -> str:
    """The task card's body, kept brief: per part a picture, its process, material and maker and why it is in the
    task; how the parts are joined; one line when Approve is blocked or Gusset found something to check."""
    thumb = max(56, min(96, width // 4))
    by_number = {c["n"]: c for c in (rev.get("assembly") or {}).get("notes") or [] if c.get("n")}
    by_number.update({c["n"]: c for e in rev["parts"] for c in e.get("changes", []) if c.get("n")})
    rows = []
    for e in rev["parts"]:
        info = e.get("after") or e.get("before") or {}
        status = {"added": "new", "deleted": "removed", "modified": "changed"}[e["status"]]
        pics = (rev.get("images") or {}).get(e["name"], {})
        pic = pics.get("after") or pics.get("before")
        ref = f"{task['id']}/{e['name']}"
        img = f'<a href="task:diff:{_esc(ref)}">{_img(task_dir, pic, thumb)}</a>' if pic else ""
        why = _why(e, by_number)
        line = (f'<span style="color:{MUTE}">bought</span>' if e.get("kind") == "component"
                and not info.get("process") else _part_line(info))
        dfm = ""
        if info.get("ok") is False:
            dfm = f' · <span style="color:{ERROR}">does not build</span>'
        elif (info.get("dfm") or {}).get("errors"):
            dfm = f' · <span style="color:{ERROR}">DFM {info["dfm"]["errors"]} error(s)</span>'
        pill = pill_html(f"task:showme:{ref}", "Show me")
        rows.append(
            f'<tr><td valign="top" width="{thumb + 4}">{img}</td><td valign="top"><b>{_esc(e["name"])}</b> '
            f'<span style="color:{MUTE}; font-size:small">{status}</span> {pill}<br>{line}{dfm}'
            + (f'<br><span style="color:{MUTE}; font-size:small">{_esc(why)}</span>' if why else "") + "</td></tr>")
    out = []
    if rows:
        out.append('<table cellspacing="0" cellpadding="2" width="100%">' + "".join(rows) + "</table>")
    out.append(_joins_html(rev))
    asm = rev.get("assembly") or {}
    if not rev["parts"] and asm.get("notes"):
        out.append("<p>" + "<br>".join(_esc(n.get("what", "")) for n in asm["notes"]) + "</p>")
    for m in rev.get("makers") or []:
        out.append(maker_html(m))
    for s in rev.get("skills") or []:
        out.append(skill_html(s))
    errors = rev.get("errors") or []
    if errors:
        first = errors[0]
        more = f" (+{len(errors) - 1} more)" if len(errors) > 1 else ""
        out.append(f'<p style="color:{ERROR}; font-size:small"><b>Cannot be approved yet</b>: '
                   f'{_esc(first["part"])}: {_esc(first.get("message") or first.get("rule") or "")}{more}. '
                   "Its agent's part cards show the fixes.</p>")
    seen = set()
    for a in rev.get("allowed") or []:
        key = tuple(a["components"])
        if key in seen:
            continue
        seen.add(key)
        worst = max(float(x.get("measured") or 0) for x in rev["allowed"] if tuple(x["components"]) == key)
        out.append(f'<p style="color:{WARN}; font-size:small">⚠ Overlap of {_esc(key[0])} and {_esc(key[1])} '
                   f"allowed by you ({worst:.2f} mm³)</p>")
    checks = rev.get("checks") or {}
    loose = len(checks.get("undescribed") or []) + len(checks.get("unexplained") or [])
    if rev.get("auto") or loose:
        out.append(f'<p style="color:{WARN}; font-size:small">{_pin("!", WARN)} Some changes have no note from the '
                   "agent: the Diff shows them.</p>")
    if checks.get("marks_open"):
        out.append(f'<p style="color:{WARN}; font-size:small">Your markup regions not addressed: '
                   f'{_esc(", ".join(checks["marks_open"]))}</p>')
    if rev.get("render_error"):
        out.append(f'<p style="color:{WARN}; font-size:small">No pictures: {_esc(rev["render_error"])}</p>')
    fb = rev.get("feedback")
    if fb:
        out.append(feedback_html(fb, task_dir, width))
    return "".join(out)


PINNED_ACTIONS = ("approve", "reject", "taskdiff")  # on the task conversation's pinned review bar, not in its card


def review_actions(task: dict[str, Any], busy: bool = False, rev_index: int = -1) -> list[tuple[str, str]]:
    """A task's review actions, in order, as (action, label): Approve (proposed, no errors, its agent idle),
    Reject and Diff (an open task's: what it stages; a closed one's Changes, or View additions). There is no
    Change: Mark up (M) on the task's conversation, or a reply to its agent, asks for changes; and no Preview
    (removed at the user's request, 2026-12-09: opening the task's conversation shows its staged model)."""
    status = task["status"]
    revs = task.get("revisions") or []
    rev = revs[rev_index] if revs else None
    actions = []
    if not busy and status in ("proposed", "blocked", "open", "changes"):
        if status in ("proposed", "blocked") and not (rev or {}).get("errors"):
            actions.append(("approve", "Approve"))
        actions.append(("reject", "Reject"))
    if status in ("open", "proposed", "blocked", "changes"):
        actions.append(("taskdiff", "Diff"))
    elif rev is not None and (rev.get("parts") or (rev.get("assembly") or {}).get("changes")):
        actions.append(("taskdiff", "View additions" if additions_only(rev) else "Changes"))
    return actions


def status_label(task: dict[str, Any], rev_index: int = -1) -> str:
    """The task's status as its card heads it: "Proposed · rev 2"."""
    status = task["status"]
    revs = task.get("revisions") or []
    label = STATUS_TEXT.get(status, status)
    if revs and status in ("proposed", "blocked", "changes"):
        label += f" · rev {revs[rev_index]['rev']}"
    return label


def task_card_html(task: dict[str, Any], task_dir: Path, width: int = 340, busy: bool = False,
                   rev_index: int = -1, history: bool = False, *,
                   buttons: Callable[[str, list[tuple[str, str]]], str], pinned: tuple[str, ...] = ()) -> str:
    """The task's card, at the top of its conversation: its latest revision (or ``rev_index``), brief, with
    the review buttons while it waits for the user (but those in ``pinned``: the conversation's review bar has
    them). In the Tasks tab, ``history`` adds the request and earlier revisions and leaves the title and status
    to the surrounding row."""
    status = task["status"]
    revs = task.get("revisions") or []
    rev = revs[rev_index] if revs else None
    color = STATUS_COLOR.get(status, MUTE)
    head = f'<table width="100%" cellspacing="0" cellpadding="6" style="border:1px solid {color}">'
    if not history:
        label = status_label(task, rev_index)
        head += (f'<tr><td style="background:{ACCENT_TINT}"><b>{_esc(task["id"])} · {_esc(task["title"])}</b>'
                 f' &nbsp;<span style="color:{color}; font-weight:bold">{_esc(label)}</span></td></tr>')
    head += "<tr><td>"
    body = []
    if history and task.get("request"):
        body.append(f'<p style="color:{MUTE}">You asked: “{_esc(task["request"])}”</p>')
    if history and task.get("request_markup"):
        body.append(feedback_html(task["request_markup"], task_dir, width))
    if rev is None:
        body.append(f'<p style="color:{MUTE}">Nothing staged yet: the agent works in a copy of the project.</p>')
    else:
        body.append(brief_html(task, rev, task_dir, width))
        if status in ("open", "proposed", "blocked", "changes"):
            body.append(f'<p style="color:{MUTE}; font-size:small">Nothing in the project has changed yet.</p>')
        if history and len(revs) > 1:
            body.append(f'<p style="color:{MUTE}; font-size:small">' + "<br>".join(
                f"Revision {r['rev']} · {_esc(r['when'][11:16])} · {_esc(r['title'])}" for r in reversed(revs[:-1]))
                + "</p>")
    if task.get("versions"):
        vers = " · ".join(f"{_esc(name)} " + (f"v{a} → v{b or '–'}" if a else f"v{b}") + " "
                          + link("diff", task["id"] + "/" + name, "diff" if a else "view")
                          for name, (a, b) in task["versions"].items())
        body.append(f'<p style="font-size:small"><b>Versions</b>: {vers}</p>')
    if task.get("error"):
        body.append(f'<p style="color:{ERROR}">{_esc(task["error"])}</p>')
    footer = ""
    tid = task["id"]
    if status in ("proposed", "blocked") and busy:
        footer = f'<p style="color:{MUTE}">The agent is working; review when it is done.</p>'
    actions = [a for a in review_actions(task, busy, rev_index) if a[0] not in pinned]
    if history:
        actions.append(("chat", "Conversation"))
    if status == "applied":
        makers = (rev or {}).get("makers") or []
        saved = (f" The manufacturer{'s' if len(makers) > 1 else ''} it added {'are' if len(makers) > 1 else 'is'} "
                 "saved for you: Settings → Manufacturers removes it.") if makers else ""
        if (rev or {}).get("skills"):
            saved += " Your skills changed for every project (Settings → Skills); new agents load them."
        if task.get("step") or not (makers or (rev or {}).get("skills")):
            footer = f'<p style="color:{MUTE}">One undoable step: Edit ▸ Undo (Ctrl+Z) takes it back.{saved}</p>'
        else:
            footer = f'<p style="color:{MUTE}">{saved.strip()}</p>'
    elif status == "reverted":
        footer = (f'<p style="color:{MUTE}">A later Revert to took this back; undoing that revert brings it '
                  'back.</p>')
    controls = buttons(tid, actions)
    footer += f'<p style="margin-top:6px;margin-bottom:0">{controls}</p>' if history and controls else controls
    foot = f'</td></tr><tr><td style="border-top:1px solid {BORDER_SOFT}">{footer}' if footer else ""
    return head + "".join(body) + foot + "</td></tr></table>"


# --------------------------------------------------------- conversation cards
def _option_state(o: dict[str, Any]) -> str:
    if not o.get("ok"):
        return f'<span style="color:{ERROR}">does not build</span>'
    if o["dfm"].get("errors"):
        return f'<span style="color:{ERROR}">DFM {o["dfm"]["errors"]} error(s)</span>'
    if o["dfm"].get("warnings"):
        return f'<span style="color:{WARN}">DFM {o["dfm"]["warnings"]} warning(s)</span>'
    return f'<span style="color:{OK}">DFM clean</span>'


def _option_pictures(o: dict[str, Any], d: Path, ref: str, width: int) -> tuple[list[str], str]:
    """Compact, clickable close-ups with a legend. When the shape is unchanged, show the whole part.
    Cards saved before the zoom keep their before/after pair."""
    pics = o.get("images") or {}
    zoom = [pics[k] for k in sorted((k for k in pics if k.startswith("zoom-")), key=lambda k: int(k[5:]))]
    caption = ""
    if zoom:
        kinds = {g.get("kind") for g in (o.get("diff") or {}).get("groups") or []}
        legend = []
        if kinds - {"removed"}:
            legend.append(f'<span style="color:{DIFF_ADDED_CSS}">■</span> added')
        if kinds & {"removed", "mixed", "feature"}:
            legend.append(f'<span style="color:{DIFF_REMOVED_CSS}">■</span> removed')
        focus = (o.get("diff") or {}).get("focus") or {}
        notes = [f"one of {v['places']} equal places shown" for v in focus.get("views") or [] if v.get("places")]
        if focus.get("more"):
            notes.append(f"{focus['more']} more change(s): Show me")
        caption = " · ".join(["zoomed onto the change", *legend, *notes])
    elif pics.get("after") and not pics.get("before"):
        caption = "same shape as drawn"
    names = zoom or [pics[s] for s in ("before", "after") if pics.get(s)]
    if not names:
        return [], ""
    # Keep separate close-ups legible instead of shrinking three into a narrow dock. Qt wraps at the spaces.
    columns = min(len(names), max(1, width // 104))
    thumb = min(OPTION_PREVIEW_WIDTH, max(1, (width - 4 * columns) // columns))
    return [f'<a href="task:optdiff:{_esc(ref)}">{_img(d, name, thumb)}</a>' for name in names], caption


def part_card_html(task: dict[str, Any], card: dict[str, Any], task_dir: Path, width: int, *,
                   buttons: Callable[[str, list[tuple[str, str]]], str] | None, busy: bool = False) -> str:
    """A part card in a task's conversation (not the task card): what keeps the part from being made as drawn and
    each option Gusset built and checked, with a picture zoomed onto its change and a Show me into the viewport."""
    d = task_dir / "cards"
    open_ = task["status"] in ("open", "proposed", "blocked", "changes")
    card_width = min(width, PART_CARD_WIDTH)
    # The transcript is Qt rich text. Asymmetric cell borders draw depth without a CSS box-shadow.
    edge = f"border-left:3px solid {NOTICE_BORDER}; border-right:5px solid {BORDER}"
    out = [f'<table width="{card_width}" cellspacing="0" cellpadding="8" style="margin-top:10px; '
           f'margin-bottom:10px; border-collapse:collapse"><tr>'
           f'<td style="background:{ACCENT_TINT}; border-top:3px solid {NOTICE_BORDER}; '
           f'border-bottom:1px solid {NOTICE_BORDER}; {edge}">'
           f'<b>{_esc(card["part"])}</b> '
           f'<span style="color:{MUTE}; font-size:small">needs a change to be made</span>']
    if card.get("problem"):
        out.append(f"<br>{_esc(card['problem'])}")
    for f in card.get("findings") or []:
        out.append(f'<br><span style="color:{ERROR}; font-size:small">✗ {_esc(f.get("rule") or "")} · '
                   f'{_esc(f.get("message", ""))}</span>')
    out.append(f'</td></tr><tr><td style="background:{SURFACE}; border-bottom:5px solid {BORDER}; {edge}">')
    for k, o in enumerate(card["options"]):
        ref = f"{task['id']}/{card['part']}/{k}"
        staged = o.get("staged")
        border = ACCENT if staged else BORDER_SOFT
        bg = f"background:{ACCENT_TINT}; " if staged else ""
        tag = f' <span style="color:{ACCENT}">· staged</span>' if staged else ""
        pictures, caption = _option_pictures(o, d, ref, card_width - 40)  # allow for both cells' edges and padding
        lines = [x for x in (o.get("what"), o.get("why")) if x]
        if o.get("changes"):
            lines.append("measured: " + "; ".join(o["changes"][:3]))
        if o.get("maker") or o.get("material"):
            lines.append(" · ".join(x for x in (_process(o.get("process")), o.get("material"),
                                                 _maker_name(o.get("maker"))) if x))
        if o.get("error"):
            lines.append(o["error"])
        acts = [("option", f"Use {chr(65 + k)}")] if buttons and open_ and not busy and not staged and o.get("ok") \
            else []
        actions = [buttons(ref, acts)] if acts else []
        if (o.get("diff") or {}).get("after"):
            actions.append(pill_html(f"task:optdiff:{ref}", "Show me"))  # the option's changes in the viewport
        heading = (f'<b>{chr(65 + k)} · {_esc(o["label"])}</b> <span style="font-size:small">'
                   f'{_option_state(o)}{tag}</span>')
        notes = [_esc(x) for x in lines]
        if caption:
            notes.append(caption)
        details = [f'<span style="color:{MUTE}; font-size:small">{"<br>".join(notes)}</span>'] if notes else []
        controls = [" ".join(actions)] if actions else []
        if len(pictures) == 1 and card_width >= 340:
            # Use the space beside the close-up for details and controls in wider conversations.
            cells = (f'<td valign="top" width="{OPTION_PREVIEW_WIDTH + 8}">{pictures[0]}</td>'
                     f'<td valign="top">{"<br>".join([heading, *details, *controls])}</td>')
        else:
            preview = [" ".join(pictures)] if pictures else []
            cells = f'<td>{"<br>".join([heading, *details, *preview, *controls])}</td>'
        out.append(f'<table width="100%" cellspacing="0" cellpadding="5" style="margin-top:{6 if k else 0}px; {bg}'
                   f'border:1px solid {border}"><tr>{cells}</tr></table>')
    out.append("</td></tr></table>")
    return "".join(out)


def _xyz(v: Any) -> str:
    return "(" + ", ".join(f"{float(x):g}" for x in (v or (0, 0, 0))) + ")"


def position_card_html(task: dict[str, Any], card: dict[str, Any], width: int, *,
                       buttons: Callable[[str, list[tuple[str, str]]], str] | None, busy: bool = False) -> str:
    """The agent asks before it holds a component at a position instead of by a joint: where, why no joint can, and
    the user's two answers, Use a joint instead and Allow (only their click answers it)."""
    open_ = task["status"] in ("open", "proposed", "blocked", "changes")
    card_width = min(width, PART_CARD_WIDTH)
    edge = f"border-left:3px solid {NOTICE_BORDER}; border-right:5px solid {BORDER}"
    rotate = card.get("rotate") or [0, 0, 0]
    where = f"at {_xyz(card.get('at'))} mm" + (f", rotate {_xyz(rotate)}°" if any(float(x) for x in rotate) else "")
    out = [f'<table width="{card_width}" cellspacing="0" cellpadding="8" style="margin-top:10px; margin-bottom:10px; '
           f'border-collapse:collapse"><tr><td style="background:{ACCENT_TINT}; border-top:3px solid {NOTICE_BORDER}; '
           f'border-bottom:5px solid {BORDER}; {edge}">'
           f'<b>Place {_esc(card["component"])} by position?</b><br>'
           f'<span style="color:{MUTE}; font-size:small">{ANCHOR_HTML} fixed {_esc(where)}: no joint, 0 DOF. A joint is better '
           f'once something can hold it.</span>']
    if card.get("why"):
        out.append(f"<br>{_esc(card['why'])}")
    answer = card.get("answer")
    if answer == "allow":
        out.append(f'<br><span style="color:{OK}">✓ You allowed it: fixed in place</span>')
    elif answer == "joint":
        out.append(f'<br><span style="color:{MUTE}">You asked for a joint instead</span>')
    elif buttons and open_:
        acts = [("position_joint", "Use a joint instead"), ("position_allow", "Allow: fix in place")]
        ref = f"{task['id']}/{card['component']}"
        out.append("<br>" + buttons(ref, acts) if not busy else
                   f'<br><span style="color:{MUTE}; font-size:small">Answer when the agent\'s turn ends</span>')
    out.append("</td></tr></table>")
    return "".join(out)


def interference_card_html(task: dict[str, Any], card: dict[str, Any], width: int, *,
                           buttons: Callable[[str, list[tuple[str, str]]], str] | None, busy: bool = False) -> str:
    """The agent asks the user to allow an interference its change makes on purpose: the pair, the overlap it found
    (now and over motion), the agent's why, and the user's two answers, Fix the overlap and Allow this overlap (only
    their click answers it)."""
    open_ = task["status"] in ("open", "proposed", "blocked", "changes")
    card_width = min(width, PART_CARD_WIDTH)
    edge = f"border-left:3px solid {NOTICE_BORDER}; border-right:5px solid {BORDER}"
    a, b = card["components"]
    out = [f'<table width="{card_width}" cellspacing="0" cellpadding="8" style="margin-top:10px; margin-bottom:10px; '
           f'border-collapse:collapse"><tr><td style="background:{ACCENT_TINT}; border-top:3px solid {NOTICE_BORDER}; '
           f'border-bottom:5px solid {BORDER}; {edge}">'
           f'<b>Allow {_esc(a)} and {_esc(b)} to overlap?</b><br>'
           f'<span style="color:{MUTE}; font-size:small">Up to {float(card["volume"]):.2f} mm³. Allowed, it stops '
           "blocking this task and shows as ⚠ allowed; a bigger overlap or another pair still blocks.</span>"]
    for found in card.get("found") or []:
        out.append(f'<br><span style="color:{MUTE}; font-size:small">{_esc(found)}</span>')
    if card.get("why"):
        out.append(f"<br>{_esc(card['why'])}")
    answer = card.get("answer")
    if answer == "allow":
        out.append(f'<br><span style="color:{WARN}">⚠ You allowed this overlap</span>')
    elif answer == "fix":
        out.append(f'<br><span style="color:{MUTE}">You asked to fix the overlap</span>')
    elif buttons and open_:
        acts = [("overlap_fix", "Fix the overlap"), ("overlap_allow", "Allow this overlap")]
        ref = f"{task['id']}/{card['pair']}"
        out.append("<br>" + buttons(ref, acts) if not busy else
                   f'<br><span style="color:{MUTE}; font-size:small">Answer when the agent\'s turn ends</span>')
    out.append("</td></tr></table>")
    return "".join(out)


def modify_card_html(task: dict[str, Any], card: dict[str, Any], width: int, *,
                     buttons: Callable[[str, list[tuple[str, str]]], str] | None, busy: bool = False) -> str:
    """The agent asks before it modifies a bought part: what the maker would do, why no made part can, what it tried,
    what it costs, and the user's two answers, Find another way and Allow: modify it (only their click answers it)."""
    open_ = task["status"] in ("open", "proposed", "blocked", "changes")
    card_width = min(width, PART_CARD_WIDTH)
    edge = f"border-left:3px solid {NOTICE_BORDER}; border-right:5px solid {BORDER}"
    how = {"machined": "Machine", "turned": "Turn"}.get(card.get("process") or "", "Modify")
    label = f" ({_esc(card['label'])})" if card.get("label") else ""
    out = [f'<table width="{card_width}" cellspacing="0" cellpadding="8" style="margin-top:10px; margin-bottom:10px; '
           f'border-collapse:collapse"><tr><td style="background:{ACCENT_TINT}; border-top:3px solid {NOTICE_BORDER}; '
           f'border-bottom:5px solid {BORDER}; {edge}">'
           f'<b>Modify a bought part?</b><br>{how} <b>{_esc(card["component"])}</b>{label}'
           + (f' at {_esc(card["maker"])}' if card.get("maker") else "") + ":"]
    for c in card.get("changes") or []:
        out.append(f"<br>&nbsp;&nbsp;· {_esc(c)}")
    if card.get("why"):
        out.append(f'<br><span style="color:{MUTE}; font-size:small">Why: {_esc(card["why"])}</span>')
    if card.get("tried"):
        out.append(f'<br><span style="color:{MUTE}; font-size:small">Tried first: {_esc("; ".join(card["tried"]))}'
                   "</span>")
    out.append(f'<br><span style="color:{MUTE}; font-size:small">Costs a purchase plus a machining job.</span>')
    answer = card.get("answer")
    if answer == "allow":
        out.append(f'<br><span style="color:{OK}">✓ You allowed it</span>')
    elif answer == "other":
        out.append(f'<br><span style="color:{MUTE}">You asked for another way</span>')
    elif buttons and open_:
        acts = [("modify_other", "Find another way"), ("modify_allow", "Allow: modify it")]
        ref = f"{task['id']}/{card['component']}"
        out.append("<br>" + buttons(ref, acts) if not busy else
                   f'<br><span style="color:{MUTE}; font-size:small">Answer when the agent\'s turn ends</span>')
    out.append("</td></tr></table>")
    return "".join(out)


def ready_card_html(task: dict[str, Any], card: dict[str, Any], task_dir: Path, width: int, *,
                    buttons: Callable[[str, list[tuple[str, str]]], str] | None, busy: bool = False) -> str:
    """The one card for the parts that need no change: each part's picture, process, maker, material and stock, and
    every material its maker offers that fits it (a click asks the agent to use it)."""
    d = task_dir / "cards"
    thumb = max(64, min(110, width // 3))
    open_ = task["status"] in ("open", "proposed", "blocked", "changes")
    rows = []
    for r in card["parts"]:
        img = _img(d, r.get("image"), thumb) if r.get("image") else ""
        facts = [_process(r.get("process")), r.get("maker_name") or r.get("maker"), r.get("stock")]
        chips = []
        for j, m in enumerate(r.get("materials") or []):
            ref = f"{task['id']}/{r['part']}/{j}"
            if m.get("current") or m["material"] == r.get("material"):
                chips.append(f'<span style="background:{ACCENT}; color:{ON_ACCENT}">&nbsp;{_esc(m["label"])}'
                             "&nbsp;</span>")
            elif buttons and open_ and not busy:
                chips.append(buttons(ref, [("material", m["label"])]))
            else:
                chips.append(f'<span style="color:{MUTE}">{_esc(m["label"])}</span>')
        if not chips and r.get("material"):
            chips.append(f'<span style="background:{ACCENT}; color:{ON_ACCENT}">&nbsp;{_esc(r["material"])}&nbsp;</span>')
        geometry = ""
        if r.get("geometry"):
            from .panels import geometry_html

            g = r["geometry"]
            switch = {"rebuild": (0, "Use STEP"), "step": (1, "Use rebuild")}.get(g.get("source"))
            if g.get("source") == "step" and g.get("rebuild") != "kept":
                switch = None  # nothing to switch to: no rebuild, or one that does not match
            act = ""
            if switch and buttons and open_ and not busy:
                act = " " + buttons(f"{task['id']}/{r['part']}/{switch[0]}", [("geometry", switch[1])])
            geometry = f'<br><span style="font-size:small">{geometry_html(g, links=False)}</span>{act}'
        rows.append(f'<tr><td valign="top" width="{thumb + 4}">{img}</td><td valign="top"><b>{_esc(r["part"])}</b><br>'
                    f'<span style="color:{MUTE}; font-size:small">{_esc(" · ".join(x for x in facts if x))}</span>'
                    f'{geometry}<br>' + " ".join(chips) + "</td></tr>")
    return (f'<table width="100%" cellspacing="0" cellpadding="6" style="margin-top:8px; border:1px solid {BORDER}; '
            f'border-left:3px solid {OK}"><tr><td><b>Ready as drawn</b> <span style="color:{MUTE}; font-size:small">'
            f'{len(card["parts"])} part(s) · no change needed · materials their maker offers</span>'
            f'<table width="100%" cellspacing="0" cellpadding="3">{"".join(rows)}</table></td></tr></table>')
