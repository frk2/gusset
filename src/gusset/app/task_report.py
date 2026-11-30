"""A task's report: before/after pictures of each changed part and the card in the chat.

``ReportRenderer`` draws each part alone, before and after, with one camera for both, in a hidden
OCCT view. ``task_card_html`` is the card the agent panel and the Tasks tab show: the revision's
parts with their pictures and the agent's notes, the numbers that changed, Gusset's checks and the
review links (``task:<action>:<id>``).
"""

from __future__ import annotations

import html
import tempfile
from pathlib import Path
from typing import Any

from PySide6.QtCore import QUrl

from .theme import ACCENT, ACCENT_TINT, BORDER_SOFT, ERROR, MUTE, OK, ON_ACCENT, WARN

STATUS_TEXT = {"open": "Staging…", "proposed": "Proposed", "changes": "Changes requested", "applied": "Applied",
               "undone": "Undone", "rejected": "Rejected", "failed": "Failed"}
STATUS_COLOR = {"open": MUTE, "proposed": ACCENT, "changes": WARN, "applied": OK, "undone": MUTE, "rejected": MUTE,
                "failed": ERROR}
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
        """``jobs``: [{"name", "before": build item | None, "after": build item | None}] -> PNG bytes of
        each side, both from the same camera (fitted to the two together), the part at its own origin."""
        from OCP.gp import gp_Trsf

        from ..geometry import read_brep
        from .scene import SceneItem

        core = self._core()
        out: dict[str, dict[str, bytes | None]] = {}

        def item(name: str, build: dict[str, Any] | None) -> SceneItem | None:
            if not build or not build.get("ok") or not build.get("brep") or not Path(build["brep"]).is_file():
                return None
            prov = build.get("provenance") or {}
            return SceneItem(name=name, kind=build.get("kind", "part"), tag=prov.get("tag", "BOUGHT"),
                             shape=read_brep(build["brep"]), provenance=prov, placement=gp_Trsf())

        with tempfile.TemporaryDirectory() as tmp:
            for job in jobs:
                sides = {"before": item(job["name"] + "@before", job.get("before")),
                         "after": item(job["name"] + "@after", job.get("after"))}
                shown = [i for i in sides.values() if i is not None]
                if not shown:
                    continue
                core.set_items(shown)
                core.set_view("iso", redraw=False)
                core.view.FitAll(0.04, False)
                core.view.ZFitAll()
                pics: dict[str, bytes | None] = {}
                for side, it in sides.items():
                    if it is None:
                        pics[side] = None
                        continue
                    core.set_items([it])
                    pics[side] = core.render_png(Path(tmp) / f"{side}.png", *PICTURE).read_bytes()
                out[job["name"]] = pics
            core.set_items([])
        return out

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


def _pin(n: Any, color: str = ACCENT) -> str:
    return (f'<span style="background:{color}; color:{ON_ACCENT}; font-weight:bold">&nbsp;{_esc(n)}&nbsp;</span>')


def link(action: str, task_id: str, text: str, primary: bool = False) -> str:
    style = (f"background:{ACCENT}; color:{ON_ACCENT}; text-decoration:none; font-weight:bold" if primary
             else f"color:{ACCENT}; text-decoration:none")
    return f'<a href="task:{action}:{_esc(task_id)}" style="{style}">&nbsp;{_esc(text)}&nbsp;</a>'


def revision_html(task: dict[str, Any], rev: dict[str, Any], task_dir: Path, width: int) -> str:
    """One revision: per part its pictures, the agent's numbered notes, mass, size and DFM; the
    assembly; the checks Gusset made on the agent's notes; the user's feedback on it."""
    img_w = max(110, min(200, (width - 40) // 2))
    out = []
    if rev.get("summary"):
        out.append(f"<p>{_esc(rev['summary'])}</p>")
    n = 0
    for e in rev["parts"]:
        a, b = e.get("before"), e.get("after")
        info = b or a or {}
        what = " · ".join(_esc(x) for x in (info.get("tag"), info.get("maker"), info.get("material")) if x)
        status = {"added": "new", "deleted": "removed", "modified": "changed"}[e["status"]]
        out.append(f'<p style="margin-top:8px"><b>{_esc(e["name"])}</b> <span style="color:{MUTE}">{status}'
                   f'{" · " + what if what else ""}</span></p>')
        pics = (rev.get("images") or {}).get(e["name"], {})
        if pics:
            out.append('<table cellspacing="0" cellpadding="2"><tr>'
                       f'<td align="center">{_img(task_dir, pics.get("before"), img_w)}</td>'
                       f'<td align="center">{_img(task_dir, pics.get("after"), img_w)}</td></tr>'
                       f'<tr><td align="center" style="color:{MUTE}; font-size:11px">before</td>'
                       f'<td align="center" style="color:{MUTE}; font-size:11px">after</td></tr></table>')
        rows = []
        for c in e.get("changes", []):
            n += 1
            why = f' <span style="color:{MUTE}">({_esc(c["why"])})</span>' if c.get("why") else ""
            mark = f' <span style="color:{MUTE}">· mark {_esc(c["mark"])}</span>' if c.get("mark") else ""
            rows.append(f"<tr><td valign=\"top\">{_pin(n)}</td><td>{_esc(c['what'])}{why}{mark}</td></tr>")
        if rows:
            out.append('<table cellspacing="0" cellpadding="2">' + "".join(rows) + "</table>")
        facts = []
        mass = _delta((a or {}).get("mass_g"), (b or {}).get("mass_g"), " g")
        if mass:
            facts.append(f"mass {mass}")
        if (a or {}).get("size") != (b or {}).get("size") and (b or {}).get("size"):
            facts.append("size " + " × ".join(_num(v) for v in b["size"]) + " mm")
        facts.append(f"DFM {_dfm(b)}" + (f" (was {_dfm(a)})" if a and _dfm(a) != _dfm(b) else ""))
        out.append(f'<p style="color:{MUTE}; font-size:11px">' + " · ".join(facts) + "</p>")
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
    for note in rev.get("assembly_notes") or []:
        n += 1
        out.append(f"<p>{_pin(n)} {_esc(note)}</p>")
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
                   rev_index: int = -1, history: bool = False) -> str:
    """The task's card: its latest revision (or ``rev_index``) with the review links while it waits for the
    user; ``history`` lists every revision (the Tasks tab)."""
    status = task["status"]
    revs = task.get("revisions") or []
    rev = revs[rev_index] if revs else None
    label = STATUS_TEXT.get(status, status)
    if rev and status in ("proposed", "changes"):
        label += f" · rev {rev['rev']}"
    color = STATUS_COLOR.get(status, MUTE)
    head = (f'<table width="100%" cellspacing="0" cellpadding="6" style="margin-top:8px; border:1px solid {color}">'
            f'<tr><td style="background:{ACCENT_TINT}"><b>{_esc(task["id"])} · {_esc(task["title"])}</b>'
            f' &nbsp;<span style="color:{color}; font-weight:bold">{_esc(label)}</span></td></tr><tr><td>')
    body = []
    if history and task.get("request"):
        body.append(f'<p style="color:{MUTE}">You asked: “{_esc(task["request"])}”</p>')
    if history and task.get("request_markup"):
        body.append(feedback_html(task["request_markup"], task_dir, width))
    if rev is None:
        body.append(f'<p style="color:{MUTE}">The agent is staging changes in a copy of the project.</p>')
    elif history and len(revs) > 1:
        for r in reversed(revs):
            body.append(f'<p style="margin-top:8px; color:{MUTE}"><b>Revision {r["rev"]}</b> · {_esc(r["when"][11:16])}</p>')
            body.append(revision_html(task, r, task_dir, width))
    else:
        files = rev.get("files") or []
        parts = rev.get("parts") or []
        scope = f"{len(parts)} part(s) · {len(files)} file(s)"
        if status in ("open", "proposed", "changes"):
            scope += " · nothing in the project has changed yet"
        body.append(f'<p style="color:{MUTE}; font-size:11px">{scope}</p>')
        body.append(revision_html(task, rev, task_dir, width))
    if task.get("error"):
        body.append(f'<p style="color:{ERROR}">{_esc(task["error"])}</p>')
    links = []
    tid = task["id"]
    if status == "proposed":
        if busy:
            links.append(f'<span style="color:{MUTE}">The agent is working; review when it is done.</span>')
        else:
            links += [link("approve", tid, "Approve & apply", primary=True), link("changes", tid, "Request changes…"),
                      link("reject", tid, "Reject")]
    if status in ("open", "proposed", "changes"):
        links.append(link("preview", tid, "Preview"))
    elif status == "applied":
        links.append(f'<span style="color:{MUTE}">One undoable step: Edit ▸ Undo (Ctrl+Z) takes it back.</span>')
    if not history:
        links.append(link("show", tid, "Tasks tab"))
    foot = (f'</td></tr><tr><td style="border-top:1px solid {BORDER_SOFT}">' + " &nbsp; ".join(links)) if links else ""
    return head + "".join(body) + foot + "</td></tr></table>"
