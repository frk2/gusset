"""A task's report: before/after pictures of each changed part and the card in the chat.

``ReportRenderer`` draws each part alone, before and after, with one camera for both, in a hidden
OCCT view. ``task_card_html`` is the card the agent panel and the Tasks tab show: the revision's
parts with their pictures and the agent's notes, the numbers that changed, Gusset's checks and the
review links (``task:<action>:<id>``), and View task diff (the whole task in the viewer).
"""

from __future__ import annotations

import html
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QUrl

from ..taskdiff import additions_only
from .theme import ACCENT, ACCENT_TINT, BORDER_SOFT, ERROR, MUTE, OK, ON_ACCENT, WARN

STATUS_TEXT = {"open": "Staging…", "proposed": "Proposed", "blocked": "Blocked", "changes": "Changes requested", "applied": "Applied",
               "undone": "Undone", "reverted": "Reverted", "rejected": "Rejected", "failed": "Failed"}
STATUS_COLOR = {"open": MUTE, "proposed": ACCENT, "blocked": ERROR, "changes": WARN, "applied": OK, "undone": MUTE, "reverted": MUTE,
                "rejected": MUTE, "failed": ERROR}
PICTURE = (480, 320)  # rendered size; shown at about half that in the chat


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
        in green, each with the numbered pins. The part is alone, at its own origin."""
        core = self._core()
        out: dict[str, dict[str, bytes | None]] = {}
        core.set_items([])
        with tempfile.TemporaryDirectory() as tmp:
            for job in jobs:
                sides = [s for s in ("before", "after") if job.get(s) and Path(job[s]).is_file()]
                if not sides:
                    continue
                spec = {k: job.get(k) for k in ("before", "after", "added", "removed", "pins", "provenance")}
                spec.update(part=job["name"], context=1.0, highlight_hidden=job.get("highlight_hidden", False))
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

    def render_diff(self, spec: dict[str, Any], size: tuple[int, int] = (960, 640), view: str = "iso") -> bytes:
        """One picture of a part diff (``render_view(diff=...)`` without the live viewer)."""
        core = self._core()
        core.set_items([])
        try:
            core.set_diff(dict(spec, context=1.0), redraw=False)
            core.set_view(view, redraw=False)
            core.fit_diff(redraw=False, margin=0.06)
            with tempfile.TemporaryDirectory() as tmp:
                return core.render_png(Path(tmp) / "diff.png", *size).read_bytes()
        finally:
            core.set_diff(None, redraw=False)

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


def _stock_text(stock: dict[str, Any] | None, *, show_code: bool = True) -> str:
    if not stock:
        return "No matched stock row"
    text = stock["label"]
    if stock.get("source") and stock["source"] != text:
        text += f" · {stock['source']}"
    if show_code and stock.get("code"):
        text += f" · {stock['code']}"
    if stock.get("bend_radii"):
        text += " · tooling " + ", ".join(f"R{r:g} mm" for r in stock["bend_radii"])
    return text


def _import_html(review: dict[str, Any]) -> str:
    kind = review["process"]
    details = _dimensions(review["measurements"], kind)
    reason = f"<br>{_esc(review['reason'])}" if review.get("reason") else ""
    unchecked = ", ".join(review["not_checked"])
    material = review.get("material_label") or review["material"]
    if review.get("material_code"):
        material += f" · {review['material_code']}"
    return (f'<p><b>{_esc(kind.replace("_", " ").title())} · {_esc(review["maker_name"])}</b><br>'
            f'Material · <b>{_esc(material)}</b> ({_esc(review["material_status"])})<br>'
            f'Stock · {_esc(_stock_text(review["stock"], show_code=False))}{reason}</p>'
            + (f'<p>{"<br>".join(_esc(r) for r in details)}</p>' if details else "")
            + (f'<p style="color:{MUTE}">DFM not checked on STEP · {_esc(unchecked)}</p>' if unchecked else ""))


def revision_html(task: dict[str, Any], rev: dict[str, Any], task_dir: Path, width: int,
                  buttons: Callable[[str, list[tuple[str, str]]], str] | None = None) -> str:
    """One revision: per part its pictures, the agent's numbered notes, mass, size and DFM; the
    assembly; the checks Gusset made on the agent's notes; the user's feedback on it."""
    img_w = max(110, min(200, (width - 40) // 2))
    out = []
    errors = rev.get("errors") or []
    options = rev.get("review_options") or []
    if errors:
        out.append(f'<p style="color:{ERROR}"><b>Cannot be approved: this change adds {len(errors)} error(s).</b></p>'
                   f'<p style="color:{MUTE}">Choose a fix below, ask for a Change, or Reject.</p>')

    def option_html(i: int, option: dict) -> str:
        label = option["label"]
        if option.get("maker_name"):
            label += f" · {option['maker_name']}"
        action = buttons(f"{task['id']}/{rev['rev']}/{i}", [("choice", label)]) if buttons else f"<b>{_esc(label)}</b>"
        detail = [option.get("what"), option["why"]]
        if "edits_geometry" in option:
            detail.append("Edits imported geometry" if option["edits_geometry"] else "Does not edit imported geometry")
        if option.get("refs"):
            detail.append("Refs · " + ", ".join(option["refs"]))
        if option.get("stock") and option["kind"] != "confirm":
            detail.append(_stock_text(option["stock"]))
        preview = option.get("preview") or {}
        images = " ".join(_img(task_dir, preview[side], img_w) for side in ("before", "after") if side in preview)
        if option["kind"] == "repair":
            detail.append(f"Verified local preview · +{_num(option['added_volume'])} mm³")
        return f'<p>{action}<br><span style="color:{MUTE}">' + "<br>".join(_esc(s) for s in detail if s) + (
            f"</span><br>{images}</p>" if images else "</span></p>")

    def blockers(part: str) -> None:
        for i, error in enumerate(errors):
            if error["part"] != part:
                continue
            out.append(f'<p style="color:{ERROR}"><b>{_esc(error["rule"])}</b> · {_esc(error["message"])}</p>')
            if error.get("refs"):
                out.append(f'<p style="color:{MUTE}">Refs · {_esc(", ".join(error["refs"]))}</p>')
            out.extend(option_html(j, c) for j, c in enumerate(options) if c.get("blocker") == i)
    if rev.get("summary"):
        out.append(f"<p>{_esc(rev['summary'])}</p>")
    n = 0
    by_number = {c["n"]: c for c in (rev.get("assembly") or {}).get("notes") or [] if c.get("n")}
    by_number.update({c["n"]: c for e in rev["parts"] for c in e.get("changes", []) if c.get("n")})
    for e in rev["parts"]:
        a, b = e.get("before"), e.get("after")
        new = e["status"] == "added"
        info = b or a or {}
        review = e.get("import_review")
        what = "" if review else " · ".join(_esc(x) for x in (info.get("tag"), info.get("maker"), info.get("material")) if x)
        status = {"added": "new", "deleted": "removed", "modified": "changed"}[e["status"]]
        out.append(f'<p style="margin-top:8px"><b>{_esc(e["name"])}</b> <span style="color:{MUTE}">{status}'
                   f'{" · " + what if what else ""}</span></p>')
        if review:
            out.append(_import_html(review))
        pics = (rev.get("images") or {}).get(e["name"], {})
        ref = f"{task['id']}/{e['name']}"
        if new:
            if pics.get("after"):
                out.append(f'<p>{_pic(task_dir, pics["after"], max(110, min(280, width - 40)), ref)}</p>')
        elif pics:
            out.append('<table cellspacing="0" cellpadding="2"><tr>'
                       f'<td align="center">{_pic(task_dir, pics.get("before"), img_w, ref)}</td>'
                       f'<td align="center">{_pic(task_dir, pics.get("after"), img_w, ref)}</td></tr>'
                       f'<tr><td align="center" style="color:{MUTE}; font-size:11px">before'
                       f'{" · removed in red" if (e.get("diff") or {}).get("removed") else ""}</td>'
                       f'<td align="center" style="color:{MUTE}; font-size:11px">after'
                       f'{" · added in green" if (e.get("diff") or {}).get("added") else ""}</td></tr></table>')
        diff = e.get("diff") or {}
        groups = {} if new else {g["id"]: g for g in diff.get("groups", [])}
        rows = []
        for c in e.get("changes", []):
            n += 1
            num = c.get("n", n)
            why = f' <span style="color:{MUTE}">({_esc(c["why"])})</span>' if c.get("why") else ""
            mark = f' <span style="color:{MUTE}">· mark {_esc(c["mark"])}</span>' if c.get("mark") else ""
            g = groups.get(c.get("group") or "")
            seen = (f'<br><span style="color:{MUTE}; font-size:11px">measured: {_esc(g["text"])}</span>'
                    if g and g.get("text") else "")
            rows.append(f"<tr><td valign=\"top\">{_pin(num)}</td><td>{_esc(c['what'])}{why}{mark}{seen}</td></tr>")
        for num in e.get("explained_by") or []:
            c = by_number.get(num)
            if c:
                why = f' <span style="color:{MUTE}">({_esc(c["why"])})</span>' if c.get("why") else ""
                rows.append(f"<tr><td valign=\"top\">{_pin(num)}</td><td>{_esc(c.get('what', ''))}{why}</td></tr>")
        for g in groups.values():
            if g.get("pin") == "?":
                lead = "Unexplained" if e.get("changes") else "Found"
                rows.append(f'<tr><td valign="top">{_pin("?", WARN)}</td><td style="color:{WARN}">{lead}: '
                            f'{_esc(g["text"])}</td></tr>')
        if not new and diff.get("error"):
            rows.append(f'<tr><td></td><td style="color:{MUTE}; font-size:11px">No geometric diff: '
                        f'{_esc(diff["error"])}</td></tr>')
        if rows:
            out.append('<table cellspacing="0" cellpadding="2">' + "".join(rows) + "</table>")
        facts = []
        mass = _delta((a or {}).get("mass_g"), (b or {}).get("mass_g"), " g")
        if mass:
            facts.append(f"mass {mass}")
        if (a or {}).get("size") != (b or {}).get("size") and (b or {}).get("size"):
            facts.append("size " + " × ".join(_num(v) for v in b["size"]) + " mm")
        facts.append(f"DFM {_dfm(b)}" + (f" (was {_dfm(a)})" if a and _dfm(a) != _dfm(b) else ""))
        if diff.get("before") or diff.get("after"):
            facts.append(link("diff", ref, "View part" if new else "View diff"))
        out.append(f'<p style="color:{MUTE}; font-size:11px">' + " · ".join(facts) + "</p>")
        blockers(e["name"])
        material = [option_html(i, c) for i, c in enumerate(options)
                    if c["part"] == e["name"] and c["kind"] in ("material", "confirm")]
        if material:
            out.extend(['<p><b>Material choices</b></p>', *material])
    asm = rev.get("assembly") or {}
    ab, aa = asm.get("before"), asm.get("after")
    if aa:
        if aa.get("ok"):
            bits = [f"DOF {(ab or {}).get('dof', '–')} → {aa['dof']}" if ab and ab.get("dof") != aa["dof"] else f"DOF {aa['dof']}",
                    f"{aa['errors']} error(s)" + (f" (was {ab['errors']})" if ab and ab.get("errors") != aa["errors"] else ""),
                    "nothing floating" if not aa["floating"] else "floating: " + ", ".join(aa["floating"])]
            out.append(f'<p style="font-size:11px"><b>Assembly</b>{" changed" if asm.get("changed") else ""}: '
                       + " · ".join(_esc(x) if "<" not in x else x for x in bits) + "</p>")
        else:
            out.append(f'<p style="color:{ERROR}">assembly.py fails: {_esc(aa.get("error"))}</p>')
    changes = {c["id"]: c for c in asm.get("changes") or []}
    new_only = additions_only(rev)
    notes = asm.get("notes") or [{"what": w} for w in rev.get("assembly_notes") or []]
    rows = []
    for note in notes:
        n += 1
        num = note.get("n", n)
        why = f' <span style="color:{MUTE}">({_esc(note["why"])})</span>' if note.get("why") else ""
        found = [changes[i]["text"] for i in note.get("changes", []) if i in changes]
        seen = (f'<br><span style="color:{MUTE}; font-size:11px">found: {_esc("; ".join(found))}</span>'
                if found else "")
        rows.append(f'<tr><td valign="top">{_pin(num)}</td><td>{_esc(note.get("what", ""))}{why}{seen}</td></tr>')
    for c in changes.values():
        if c.get("pin") == "?":
            lead = "Unexplained" if notes else "Found"
            badge = "" if new_only else _pin("?", WARN)
            rows.append(f'<tr><td valign="top">{badge}</td><td style="color:{WARN}">{lead}: '
                        f'{_esc(c["text"])}</td></tr>')
    if rows:
        out.append('<table cellspacing="0" cellpadding="2">' + "".join(rows) + "</table>")
    blockers("assembly")
    for m in rev.get("makers") or []:
        out.append(maker_html(m))
    if rev.get("other"):
        out.append(f'<p style="color:{MUTE}; font-size:11px">Also: {_esc(", ".join(rev["other"]))}</p>')
    checks = rev.get("checks") or {}
    warn = []
    if rev.get("auto"):
        warn.append("The agent did not describe these changes; Gusset listed what it staged.")
    if checks.get("undescribed"):
        warn.append("Changed but not described by the agent: " + ", ".join(checks["undescribed"]))
    for c in checks.get("unmatched") or []:
        warn.append(f"The agent noted a change to {c.get('part')} ({c.get('what', '')}), but that part did not change.")
    new_names = {e["name"] for e in rev["parts"] if e["status"] == "added"}
    for u in checks.get("unexplained") or []:
        if u["part"] in new_names:
            continue  # older revisions treated every feature of a new part as a change
        found = "the assembly" if u["part"] == "assembly" else "the geometric diff"
        warn.append(f"Unexplained change in {u['part']}: {u['text']}. The agent did not list it; Gusset found it "
                    f"in {found}.")
    for c in checks.get("no_change") or []:
        if c["part"] in new_names:
            continue
        warn.append(f"Note {c.get('n', '')} on {c['part']} ({c.get('what', '')}): no geometric change where the agent "
                    "said.")
    if checks.get("marks_open"):
        warn.append("Your marks not addressed: " + ", ".join(checks["marks_open"]))
    if rev.get("render_error"):
        warn.append(f"No pictures: {rev['render_error']}")
    for w in warn:
        out.append(f'<p style="color:{WARN}">{_pin("!", WARN)} {_esc(w)}</p>')
    fb = rev.get("feedback")
    if fb:
        out.append(feedback_html(fb, task_dir, width))
    return "".join(out)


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
           f'<p style="font-size:11px">{_esc(" · ".join(facts))}</p>']
    if stock:
        out.append(f'<p style="font-size:11px">Stock: {_esc(stock)}</p>')
    srcs = m.get("sources") or []
    if srcs:
        out.append(f'<p style="color:{MUTE}; font-size:11px">From: ' + ", ".join(
            f'<a href="{_esc(u)}">{_esc(u)}</a>' for u in srcs) + "</p>")
    out.append(f'<p style="color:{MUTE}; font-size:11px">Approve saves it for you: every project can use it '
               "(Settings → Manufacturers removes it).</p>")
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


def task_card_html(task: dict[str, Any], task_dir: Path, width: int = 340, busy: bool = False,
                   rev_index: int = -1, history: bool = False, *,
                   buttons: Callable[[str, list[tuple[str, str]]], str]) -> str:
    """The task's card: its latest revision (or ``rev_index``) with the review buttons while it waits for the
    user; ``history`` lists every revision (the Tasks tab)."""
    status = task["status"]
    revs = task.get("revisions") or []
    rev = revs[rev_index] if revs else None
    label = STATUS_TEXT.get(status, status)
    if rev and status in ("proposed", "blocked", "changes"):
        label += f" · rev {rev['rev']}"
    color = STATUS_COLOR.get(status, MUTE)
    head = (f'<table width="100%" cellspacing="0" cellpadding="6" style="margin-top:8px; border:1px solid {color}">'
            f'<tr><td style="background:{ACCENT_TINT}"><b>{_esc(task["id"])} · {_esc(task["title"])}</b>'
            f' &nbsp;<span style="color:{color}; font-weight:bold">{_esc(label)}</span></td></tr><tr><td>')
    body = []
    choice_buttons = buttons if not busy and status in ("proposed", "blocked") and rev is revs[-1] else None
    if history and task.get("request"):
        body.append(f'<p style="color:{MUTE}">You asked: “{_esc(task["request"])}”</p>')
    if history and task.get("request_markup"):
        body.append(feedback_html(task["request_markup"], task_dir, width))
    if task.get("versions"):
        vers = " · ".join(f"{_esc(name)} " + (f"v{a} → v{b or '–'}" if a else f"v{b}") + " "
                          + link("diff", task["id"] + "/" + name, "diff" if a else "view")
                          for name, (a, b) in task["versions"].items())
        body.append(f'<p style="font-size:11px"><b>Versions</b>: {vers}</p>')
    if rev is None:
        body.append(f'<p style="color:{MUTE}">The agent is staging changes in a copy of the project.</p>')
    elif history and len(revs) > 1:
        for r in reversed(revs):
            body.append(f'<p style="margin-top:8px; color:{MUTE}"><b>Revision {r["rev"]}</b> · {_esc(r["when"][11:16])}</p>')
            body.append(revision_html(task, r, task_dir, width, choice_buttons if r is revs[-1] else None))
    else:
        files = rev.get("files") or []
        parts = rev.get("parts") or []
        scope = f"{len(parts)} part(s) · {len(files)} file(s)"
        if rev.get("makers"):
            scope += f" · {len(rev['makers'])} manufacturer(s)"
        if status in ("open", "proposed", "blocked", "changes"):
            scope += " · nothing in the project has changed yet"
        body.append(f'<p style="color:{MUTE}; font-size:11px">{scope}</p>')
        body.append(revision_html(task, rev, task_dir, width, choice_buttons))
    if task.get("error"):
        body.append(f'<p style="color:{ERROR}">{_esc(task["error"])}</p>')
    actions = []
    footer = ""
    tid = task["id"]
    if status in ("proposed", "blocked"):
        if busy:
            footer = f'<p style="color:{MUTE}">The agent is working; review when it is done.</p>'
        else:
            if not (rev or {}).get("errors"):
                actions.append(("approve", "Approve"))
            actions += [("changes", "Change"), ("reject", "Reject")]
    if rev is not None and (rev.get("parts") or (rev.get("assembly") or {}).get("changes")):
        actions.append(("taskdiff", "View additions" if additions_only(rev) else "Diff"))
    if status in ("open", "proposed", "blocked", "changes"):
        actions.append(("preview", "Preview"))
    elif status == "applied":
        makers = (rev or {}).get("makers") or []
        saved = (f" The manufacturer{'s' if len(makers) > 1 else ''} it added {'are' if len(makers) > 1 else 'is'} "
                 "saved for you: Settings → Manufacturers removes it.") if makers else ""
        if task.get("step") or not makers:
            footer = f'<p style="color:{MUTE}">One undoable step: Edit ▸ Undo (Ctrl+Z) takes it back.{saved}</p>'
        else:
            footer = f'<p style="color:{MUTE}">{saved.strip()}</p>'
    elif status == "reverted":
        footer = (f'<p style="color:{MUTE}">A later Revert to took this back; undoing that revert brings it '
                  'back.</p>')
    footer += buttons(tid, actions)
    foot = f'</td></tr><tr><td style="border-top:1px solid {BORDER_SOFT}">{footer}' if footer else ""
    return head + "".join(body) + foot + "</td></tr></table>"
