"""Modified bought parts as agent tools: a bought component machined or turned to fit, only when the user allowed it.

A modified bought part (``PART = modified("<component>", by=..., process=..., changes=[...])``, see
``processes/modified.py``) costs a purchase plus a machining job, so the agent never chooses one by itself: it changes
the made parts first, and when modifying a bought part is the only way it asks the user (``ask_modify_bought``: a card
with **Find another way** and **Allow: modify it**). The user can also start one: **Modify…** on a bought component's
process panel counts as their Allow. Until then ``modify_bought``, ``new_part`` and ``edit_part`` refuse a file that
modifies that component (``modify_grants``, set only by the user's click). Without the Gusset app (the MCP server
alone) there is no card: the agent asks in chat and waits for the user's yes.

Mixed into ``gusset.service.ProjectService``. ``modify_bought`` is one history step: the part file, and every instance
of the bought component in assembly.py made an instance of the new part (its frames are the component's, so the joints
on frames hold).
"""

from __future__ import annotations

import ast
from typing import Any

from .assembly import ASSEMBLY_FILE
from .assembly import source as src
from .project import ProjectError, check_name, modified_component

MODIFY_TEMPLATE_HINT = (
    "A modified bought part file names the bought component, the maker, the process and the changes, and edits the "
    "bought part's solid:\n\n"
    "from build123d import *\n"
    "from gusset import Machined, modified\n\n"
    'PART = modified("rail_2020", by="homegrown", process=Machined(material="6063-T5"),\n'
    '                changes=["Two 5.5 mm holes through, 40 mm from each end"],\n'
    '                why="the motor plate must bolt through the rail; no made part can reach")\n\n'
    "def machine(rail):\n"
    "    holes = [Pos(0, 0, z) * Rot(0, 90, 0) * Cylinder(2.75, 40) for z in (40, 260)]\n"
    "    return rail - holes\n\n"
    "result = PART.builder(modify=machine).part()\n"
)

REFUSED = ("modifying a bought part costs a purchase plus a machining job, so Gusset needs the user's yes first. Change "
           "the made parts instead (a bracket, an adapter, a different catalog part); if no made part can do it, ask "
           "the user with ask_modify_bought(component, changes, why, tried) and end your turn")


class ModifyToolsMixin:
    """Needs ``ProjectService`` (history, regen, results, ``_part_path``) and ``AssemblyToolsMixin`` (``_write``,
    ``_source_text``)."""

    modify_grants: Any = None  # a task's sandbox: () -> {component: grant} the user allowed (None: no app, no check)

    def _guard_modified(self, code: str, name: str, old: str | None = None) -> str | None:
        """Refuse a part file that modifies a bought component the user has not allowed. Editing a part that already
        modifies the same component is allowed (the user allowed it when it was made). Returns the component."""
        comp = modified_component(code)
        if comp is None:
            return None
        if old is not None and modified_component(old) == comp:
            return comp
        grants = self.modify_grants() if callable(self.modify_grants) else None
        if grants is not None and comp not in grants:
            raise self._error(f"parts/{name}.py modifies the bought component {comp}, which the user has not allowed: "
                              + REFUSED)
        return comp

    def modify_bought(self, component: str, name: str, code: str, instances: list[str] | None = None
                      ) -> dict[str, Any]:
        """Make a modified bought part of ``component`` (the user allowed it: their Allow on the card, or Modify…) and
        put it in place of the bought part, as one history step: ``parts/<name>.py`` (``PART = modified(component,
        ...)``), then every instance of ``component`` in assembly.py (or only ``instances``) becomes an instance of the
        new part. Its frames are the component's, so joints on frames hold; joints on the instance's faces or edges
        are listed to check (their numbers can change with the cuts)."""
        try:
            name = check_name(name)
        except ProjectError as exc:
            raise self._error(str(exc)) from exc
        comp = next((c for c in self.project.components if c.name == component), None)
        if comp is None or comp.source is None:
            raise self._error(f"no bought component {component!r} in components/ (list_project lists them)")
        path = self._part_path(name, must_exist=False)
        if path.exists():
            raise self._error(f"part {name!r} already exists; edit it with edit_part")
        if modified_component(code) != component:
            raise self._error(f"modify_bought needs a part file whose header is PART = modified({component!r}, ...)."
                              f"\n\n{MODIFY_TEMPLATE_HINT}")
        self._check(code, name)
        self._guard_modified(code, name)
        with self._lock:
            text = self._source_text() if self.has_assembly() else ""
            adds = [s for s in src.statements(text) if s.kind == "add" and _add_source(s) == component]
            chosen = [s for s in adds if instances is None or s.name in instances]
            if instances is not None:
                unknown = sorted(set(instances) - {s.name for s in adds})
                if unknown:
                    raise self._error(f"{', '.join(unknown)} are not instances of {component} "
                                      f"({', '.join(s.name for s in adds) or 'it has none'})")
            tx = self.history.transaction(f"modify bought {component} -> {name}", kind="part",
                                          info={"modified": name, "component": component})
            try:
                tx.write(f"parts/{name}.py", code)
                self.regen([name], motion=False)
                item = self.results.get(name) or {}
                if not item.get("ok"):
                    raise self._error(f"parts/{name}.py does not build: {item.get('error', 'not built')}")
                if chosen:
                    self._write(_swap_sources(text, chosen, name), f"modify bought {component}", tx=tx)
                else:
                    tx.commit()
            except Exception:
                if not tx.done:
                    tx.rollback()
                    self._rebuild_paths([f"parts/{name}.py", ASSEMBLY_FILE])
                raise
            step = tx.step
        swapped = [s.name for s in chosen]
        item = self.results.get(name) or {}
        info = (item.get("process_info") or {}).get("modified") or {}
        out: dict[str, Any] = {
            "part": name, "component": component, "instances": swapped,
            "bought": info.get("bought"), "changes": info.get("changes"), "unexplained": info.get("unexplained"),
            "dfm": item.get("dfm_summary"), "checked_faces": info.get("checked_faces"),
            "history_step": step and {"id": step["id"], "title": step["title"]},
        }
        check = _face_refs(self._source_text() if self.has_assembly() else "", swapped)
        if check:
            out["check_joints"] = check
            out["note"] = ("these joints use faces or edges of the modified part; the cuts can renumber them: check "
                           "them (joint_frames) or move them to the part's frames")
        if info.get("unexplained"):
            out.setdefault("note", "")
            out["note"] = (out["note"] + " " if out["note"] else "") + (
                "Gusset measures changes the list does not name: add them to changes=[...]")
        asm = self.assembly or {}
        if asm.get("ok"):
            out["assembly"] = {"dof": asm["dof"]["total"], "floating": asm["floating"], "summary": asm["summary"],
                               "problems": [f["message"] for f in asm["findings"] if f["severity"] == "error"][:8]}
        return out


def _add_source(stmt) -> str:
    args = stmt.call.args
    if len(args) >= 2 and isinstance(args[1], ast.Constant):
        return args[1].value
    kw = {k.arg: k.value for k in stmt.call.keywords}
    if isinstance(kw.get("source"), ast.Constant):
        return kw["source"].value
    return stmt.name


def _swap_sources(text: str, adds: list, new: str) -> str:
    """assembly.py with each ``ASSEMBLY.add(name, source)`` in ``adds`` made an instance of ``new``."""
    starts = src._offsets(text)
    edits = []
    for s in adds:
        call = s.call
        kw = {k.arg: k for k in call.keywords}
        if len(call.args) >= 2:
            a = call.args[1]
        elif "source" in kw:
            a = kw["source"].value
        else:
            a = call.args[0]
            end = src._abs(starts, a.end_lineno, a.end_col_offset, text)
            edits.append((end, end, f", {src.q(new)}"))
            continue
        edits.append((src._abs(starts, a.lineno, a.col_offset, text),
                      src._abs(starts, a.end_lineno, a.end_col_offset, text), src.q(new)))
    for start, end, value in sorted(edits, reverse=True):
        text = text[:start] + value + text[end:]
    return text


def _face_refs(text: str, instances: list[str]) -> list[str]:
    """The joints in assembly.py that use a face or edge of one of ``instances``."""
    if not text or not instances:
        return []
    out = []
    for s in src.statements(text):
        if s.kind == "add":
            continue
        for node in ast.walk(s.call):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("face", "edge")
                    and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value in instances):
                out.append(s.name)
                break
    return out
