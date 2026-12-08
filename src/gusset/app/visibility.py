"""What the user hid in the viewport, one thing at a time: a part, a joint's glyph, a datum, a reference (the
Origin and the primary planes too), a dimension or a constraint, and the PARTS section as a whole.

Hiding is a view setting, never a change to the project: it is kept in the project's local ``.gusset/view.json``
(git-ignored, not a project file, so no undo step), written as it changes and read when the project opens.

Keys are the viewport's: ``part:<instance or part>``, ``joint:<name>``, ``datum:<instance>/<name>``,
``reference:<name>`` (``reference:top``, ``reference:origin``), ``dimension:<name>``, ``constraint:<name>``, and
``section:parts``, the PARTS section's eye (the other sections' eyes are their view-bar pills). A view-bar pill is the
big switch for its kind: each thing hidden under it stays hidden when the pill comes on again."""

from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)

VIEW_FILE = Path(".gusset") / "view.json"
PARTS = "section:parts"  # the PARTS section's eye: every part hidden, each keeping its own state under it


def load(root: Path | None) -> set[str]:
    """The keys hidden in the project at ``root`` (none for no project, a missing or unreadable file)."""
    if root is None:
        return set()
    try:
        data = json.loads((Path(root) / VIEW_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    hidden = data.get("hidden") if isinstance(data, dict) else None
    return {k for k in hidden if isinstance(k, str) and k} if isinstance(hidden, list) else set()


def save(root: Path | None, hidden: set[str]) -> None:
    """Write the hidden keys to the project's ``.gusset/view.json`` (a view setting: never through history)."""
    if root is None:
        return
    path = Path(root) / VIEW_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"version": 1, "hidden": sorted(hidden)}, indent=1) + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError:  # a read-only project: the view still hides them, for this session
        log.warning("cannot save %s", path, exc_info=True)


def part_hidden(hidden: set[str], name: str) -> bool:
    """Whether the part (instance) ``name`` is hidden: its own eye, or the PARTS section's."""
    return PARTS in hidden or f"part:{name}" in hidden
