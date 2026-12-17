"""Model tree (with provenance tags) and the process/DFM panel."""

from __future__ import annotations

import html
import sys
import time
from typing import Any

from PySide6.QtCore import QModelIndex, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPixmap, QTextDocument
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QGraphicsOpacityEffect,
    QHeaderView,
    QLabel,
    QStyle,
    QStyleOptionViewItem,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from ..assembly.holds import hold_words
from ..assembly.references import on_label
from .icons import action_icon
from .scene import TAG_COLORS, tag_group
from .showme import PILL_ROW, SHOW_ME_COLUMN, add_show_me
from .theme import (
    ACCENT,
    ACCENT_HOVER,
    ACCENT_SOFT,
    ACCENT_TINT,
    BORDER_SOFT,
    DISABLED,
    ERROR,
    MUTE,
    OK,
    RELATED,
    RELATED_TINT,
    WARN,
)
from .tree_thumbs import TreeThumbs
from .turns import next_turn

ERROR_COLOR = ERROR
AMBER = WARN
ANCHOR = "⚓"  # a component held at a position (the grounded one, or fixed=True): as the viewport's tag draws it
# The anchor in rich text, in the row's colour. On Windows Qt draws U+2693 from Segoe UI Emoji (a blue anchor) unless
# both the font is Segoe UI Symbol (as the viewport's tags use) and U+FE0E asks for the text glyph; either alone is not
# enough (checked in the Windows VM).
ANCHOR_HTML = (f'<span style="font-family:\'Segoe UI Symbol\'">{ANCHOR}\ufe0e</span>' if sys.platform == "win32"
               else ANCHOR)
MISSING_MODEL = "model not downloaded"  # git-ignored vendor CAD on a clone: Re-fetch in the Components panel


def provenance_detail(prov: dict[str, Any]) -> str:
    """One line describing where a part comes from, as the tree shows it."""
    if not prov:
        return ""
    if prov.get("kind") == "mock":
        return "undecided · " + mock_becomes_text(prov.get("becomes"))
    if prov.get("modified"):
        return modified_detail(prov)
    if prov.get("kind") == "bought":
        lib = prov.get("library")
        if lib:
            order = lib.get("order_as") or {}
            hint = order.get("part_number") or order.get("search")
            text = f"catalog · {_catalog_title(lib)}"
            vendor = {"mcmaster": "McMaster"}.get(order.get("vendor", ""), order.get("vendor", ""))
            return f"{text} · order: {vendor} \"{hint}\"" if hint else text
        pn = prov.get("part_number")
        rebuilt = " · rebuilt" if prov.get("geometry") == "rebuild" else ""
        if prov.get("vendor") == "mcmaster":
            how = "fetched" if prov.get("cad_origin") == "vendor_api" else "your download"
            return f"McMaster {pn} · {how}, this project only{rebuilt}"
        if prov.get("vendor") == "own":
            return f"own part · STEP{rebuilt}"
        return (f"{prov.get('vendor')} {pn} · STEP" if pn else f"{prov.get('vendor')} · STEP") + rebuilt
    maker = prov.get("maker_name") or prov.get("maker")
    text = _made_detail(prov)
    return f"{maker} · {text}" if maker else text


def _catalog_title(lib: dict[str, Any]) -> str:
    """A library component's catalog title (its family and choices), else its size."""
    title = lib.get("size")
    try:
        from ..catalog.index import entry_for_library

        e = entry_for_library(lib)
        if e is not None:
            choice = dict(lib.get("options") or {})
            if "length" in (lib.get("params") or {}):
                choice["length"] = lib["params"]["length"]
            title = e.title({k: v for k, v in choice.items() if k in e.variable or k in e.defaults})
    except Exception:  # noqa: BLE001 - an old or unknown generator: show its size
        pass
    return str(title)


VENDOR_NAMES = {"mcmaster": "McMaster", "library": "catalog", "own": "own part"}
MODIFY_WORDS = {"machined": "machined", "turned": "turned"}


def bought_short(bought: dict[str, Any] | None) -> str:
    """What a modified bought part is bought as, in a few words: "McMaster 47065T101", "catalog T-slot 2020 x 300"."""
    b = bought or {}
    if b.get("library"):
        return f"catalog {_catalog_title(b['library'])}"
    vendor = VENDOR_NAMES.get(b.get("vendor", ""), b.get("vendor") or "bought")
    return f"{vendor} {b['part_number']}" if b.get("part_number") else (vendor or b.get("component") or "bought")


def modified_detail(prov: dict[str, Any]) -> str:
    """A modified bought part's line in the tree: what it is bought as, who modifies it and how many changes."""
    mod = prov.get("modified") or {}
    n = len(mod.get("changes") or [])
    maker = prov.get("maker_name") or prov.get("maker") or "?"
    how = MODIFY_WORDS.get(prov.get("process", ""), "modified")
    return f"{bought_short(mod.get('bought') or {'component': mod.get('component')})} · {how} by {maker} · " \
           f"{n} change{'' if n == 1 else 's'}"


def modified_badge_html(prov: dict[str, Any]) -> str:
    """A modified bought part's badges: BOUGHT, then a pill in its process's colour, ``✎ MACHINED`` (decided with
    Faraz on 2026-12-09, Scratchpad "Modified bought parts", Q1 B)."""
    color = TAG_COLORS[tag_group(prov.get("tag", ""))]
    pill = (f'<span style="color:{color}; border:1px solid {color}; border-radius:7px; font-size:small; '
            f'font-weight:700; letter-spacing:1px">&nbsp;✎ {html.escape(prov.get("tag", ""))}&nbsp;</span>')
    return f"{tag_html('BOUGHT')}&nbsp;&nbsp;{pill}"


def modified_tip(prov: dict[str, Any]) -> str:
    """A modified bought part's tooltip lines: what it is bought as, then its changes, numbered."""
    mod = prov.get("modified") or {}
    b = mod.get("bought") or {}
    lines = [f"bought as {bought_short(b)}" + (f": {b['description']}" if b.get("description") else "")]
    lines += [f"{i}. {c}" for i, c in enumerate(mod.get("changes") or [], 1)]
    return "\n".join(lines)


def badge_html(prov: dict[str, Any], tag: str | None = None) -> str:
    """The tag a row shows: a modified bought part's two badges, else its tag."""
    if prov.get("modified"):
        return modified_badge_html(prov)
    tag = tag or prov.get("tag")
    return tag_html(tag) if tag else ""


def maker_chip_html(prov: dict[str, Any], link: bool = False) -> str:
    """The maker of a made part as a plain chip; ``link`` adds "Compare makers →", which opens the Manufacturers
    tab for the part."""
    name = prov.get("maker_name") or prov.get("maker")
    if not name:
        return ""
    body = html.escape(name)
    from . import theme

    style = (f"border:1px solid {theme.BORDER}; border-radius:8px; padding:0 5px; color:{theme.TEXT}; "
             f"text-decoration:none; background:{theme.SURFACE}")
    if link:
        return f'<span style="{style}">{body}</span>&nbsp;&nbsp;<a href="maker:change">Compare makers →</a>'
    return f'<span style="{style}">{body}</span>'


def _made_detail(prov: dict[str, Any]) -> str:
    text = _made_process_detail(prov)
    if not prov.get("imported"):
        return text
    how = "rebuilt" if prov.get("geometry") == "rebuild" else "STEP"
    return f"{text} · from {prov['imported']} · {how}"


def item_geometry(item: dict[str, Any] | None) -> dict[str, Any] | None:
    """A STEP-imported part's or component's geometry record (``processes/rebuild.choose``), or None."""
    if not item:
        return None
    imp = (item.get("process_info") or {}).get("imported")
    if isinstance(imp, dict):
        return imp.get("geometry") or {"source": "step", "rebuild": None}
    if item.get("geometry"):
        return item["geometry"]
    prov = item.get("provenance") or {}
    if prov.get("kind") == "bought" and not prov.get("library") and item.get("ok"):
        return {"source": "step", "rebuild": None}
    return None


def geometry_html(geometry: dict[str, Any] | None, links: bool = True) -> str:
    """One line on where an imported part's geometry comes from: its rebuild (how far from the STEP, how many
    spline faces it kept) or the STEP (and why), with the switch back (``geometry:step`` / ``geometry:rebuild``)
    or ``geometry:again`` to ask the agent for a rebuild."""
    if not geometry:
        return ""

    def link(href: str, text: str) -> str:
        return f'&nbsp;&nbsp;<a href="{href}">{html.escape(text)}</a>' if links else ""

    g = geometry
    if g.get("source") == "rebuild":
        splines = g.get("spline_faces_rebuild", 0)
        text = (f'<span style="color:{OK}; font-weight:700">Rebuilt</span> · max {g.get("max_deviation", 0):.3f} mm '
                f'from the STEP · {splines} spline face{"" if splines == 1 else "s"} '
                f'(the STEP has {g.get("spline_faces_step", 0)})')
        return text + link("geometry:step", "Use STEP")
    head = f'<span style="color:{MUTE}; font-weight:700">STEP</span>'
    if g.get("rebuild") == "kept":
        return f"{head} · chosen; the rebuild stays in the file" + link("geometry:rebuild", "Use rebuild")
    if g.get("rebuild") in ("checked", "failed"):
        why = html.escape(g.get("reason") or "the rebuild does not match")
        return f'{head} · <span style="color:{AMBER}">rebuild not used: {why}</span>' + link("geometry:again",
                                                                                              "Rebuild again")
    return f"{head} · not rebuilt" + link("geometry:again", "Rebuild from first principles")


def _made_process_detail(prov: dict[str, Any]) -> str:
    process = prov.get("process")
    mat = prov.get("material", "")
    if process == "sheet_metal":
        text = f"{mat} · {prov.get('thickness')} mm"
        return text + (f" · r{prov['bend_radius']}" if prov.get("bend_radius") else "")
    if process == "tube":
        size = prov.get("size")
        if prov.get("profile") == "round":
            dims = f"Ø{size:g}"
        elif isinstance(size, list):
            dims = " × ".join(f"{v:g}" for v in size)
        else:
            dims = f"{size:g} sq" if size else "custom"
        wall = f" × {prov['wall']:g} wall" if prov.get("wall") else ""
        return f"{mat} · {prov.get('profile')} tube {dims}{wall}"
    if process == "machined":
        text = f"{mat} · {prov.get('axes', 3)}-axis · Ø{prov.get('min_tool_diameter')} tool"
        return text
    if process == "turned":
        return f"{mat} · Ø{prov.get('bar_diameter')} bar"
    if process == "printed":
        return f"{mat} · {prov.get('technology')} · {prov.get('layer_height')} mm layers"
    if process == "cast":
        return f"{mat} · investment cast"
    return mat


def mock_becomes_text(becomes: str | None) -> str:
    """What a mock part becomes when it is locked down, as the tree and panel say it."""
    from ..assembly.bom import PROCESS_NAMES

    if becomes in (None, "either"):
        return "bought or made"
    if becomes == "bought":
        return "becomes bought"
    return f"becomes {PROCESS_NAMES.get(becomes, becomes)}"


def mock_chip_html() -> str:
    """A mock's "Undecided ▾" chip: the process panel's link to Lock down."""
    from . import theme

    style = (f"border:1px dashed {TAG_COLORS['MOCK']}; border-radius:8px; padding:0 5px; "
             f"color:{TAG_COLORS['MOCK']}; text-decoration:none; background:{theme.SURFACE}")
    return f'<a href="mock:lock" style="{style}">Undecided ▾</a>'


def modified_lines(info: dict[str, Any]) -> list[str]:
    """The process panel's lines on a modified bought part (``process_info["modified"]``): the bought part, the changes
    in the agent's words with what Gusset measures for each, what the list does not name, why no made part could,
    and what DFM checked (decided with Faraz on 2026-12-09, Scratchpad "Modified bought parts", Q2 A)."""
    from . import theme

    b = info.get("bought") or {}
    head = f'<span style="color:{MUTE}; font-size:small; font-weight:700; letter-spacing:1px">'
    links = []
    if b.get("url"):
        links.append(f'<a href="{html.escape(b["url"])}">Product page</a>')
    if b.get("component"):
        links.append(f'<a href="bought:show:{html.escape(b["component"])}">Show the bought part</a>')
    what = html.escape(bought_short(b)) + (f' · {html.escape(b["description"])}' if b.get("description") else "")
    rows = [f'{head}BOUGHT PART</span>&nbsp;&nbsp;{what}' + "".join(f"&nbsp;&nbsp;{x}" for x in links)]
    rows.append(f'{head}CHANGES</span>&nbsp;&nbsp;<span style="color:{MUTE}">the agent\'s words · what Gusset '
                'measures</span>')
    for i, c in enumerate(info.get("changes") or [], 1):
        measured = (f' <span style="color:{MUTE}">· {html.escape(c["measured"])}</span>' if c.get("measured") else
                    f' <span style="color:{WARN}">· no change measured for it</span>')
        rows.append(f'&nbsp;&nbsp;{i}. {html.escape(c["text"])}{measured}')
    for text in info.get("unexplained") or []:
        rows.append(f'&nbsp;&nbsp;<span style="color:{WARN}">⚠ not in the list: {html.escape(text)}</span>')
    if info.get("why"):
        rows.append(f'<span style="color:{MUTE}">Why not a made part: {html.escape(info["why"])}</span>')
    checked = info.get("checked_faces")
    if checked is not None:
        rows.append(f'<span style="color:{theme.MUTE}">DFM checks only the {checked} face{"" if checked == 1 else "s"} '
                    f'the changes made (of {info.get("faces", "?")}); the rest is the bought part</span>')
    return rows


def tag_html(tag: str) -> str:
    color = TAG_COLORS[tag_group(tag)]
    return f'<span style="color:{color}; font-size:small; font-weight:700; letter-spacing:1px">{html.escape(tag)}</span>'


JOINT_LABELS = {"rigid": "RIGID", "revolute": "REVOLUTE", "linear": "LINEAR", "cylindrical": "CYLINDRICAL",
                "ball": "BALL"}


HOLD_TIPS = {"full": "its dimensions and constraints hold it fully: 0 DOF",
             "floating": "nothing holds it: no joint, dimension or constraint (6 DOF)",
             "on_floating": "joined to {on}, which nothing holds: {free} DOF with it",
             "constrained": "its dimensions and constraints hold some of its freedom: {free} DOF left",
             "joint": "its {joint} joint leaves it {free} DOF",
             "on": "rigid on {on}, so it moves with it: {free} DOF"}


def hold_parts(hold: dict[str, Any]) -> tuple[str, str]:
    """A component's mark in the model tree, as its words and its DOF (empty when it shows none): what holds it and the
    DOF it has left (the kernel's ``hold``; decided with Faraz on 2026-12-09, Scratchpad mockup "DOF on every held
    component's row"). Red for floating (nothing holds it), dull yellow for what is partly held, green for fully
    constrained; a joint's type in the joints' accent."""
    kind = hold["kind"]
    words, free = hold_words(hold)
    words = html.escape(words)
    dof = f'<span style="color:{WARN}">{free}</span>' if free else ""
    if kind == "full":
        return f'<span style="color:{OK}; font-weight:700">✓ {words}</span>', ""
    if kind in ("floating", "on_floating"):
        return f'<span style="color:{ERROR_COLOR}; font-weight:700">⚠ {words}</span>', dof
    if kind == "joint":
        return f'<span style="color:{ACCENT}; font-weight:700">{words}</span>', dof
    return f'<span style="color:{WARN}">{words}</span>', dof


def hold_html(hold: dict[str, Any]) -> str:
    """A component's mark on one line: ``revolute · 1 DOF``."""
    words, dof = hold_parts(hold)
    return words + (f'<span style="color:{WARN}"> · </span>{dof}' if dof else "")


def joint_value_text(j: dict[str, Any]) -> str:
    v = j.get("values") or {}
    t = j.get("type")
    if j.get("fasten"):
        return "fastened"
    if t == "revolute":
        return f"{v.get('angle', 0):g}°"
    if t == "linear":
        return f"{v.get('position', 0):g} mm"
    if t == "cylindrical":
        return f"{v.get('angle', 0):g}°, {v.get('position', 0):g} mm"
    if t == "ball":
        return f"({v.get('rx', 0):g}°, {v.get('ry', 0):g}°, {v.get('rz', 0):g}°)"
    return "fixed"


def joint_sides_text(j: dict[str, Any]) -> str:
    a, b = j.get("a") or {}, j.get("b") or {}
    return f"{a.get('instance') or a.get('label', '?')} ↔ {b.get('instance') or b.get('label', '?')}"


_SECTION_ICON_SIZE = 24
_SECTION_ARROW = 16
ATTACH_SLICE = 0.02  # seconds of the model tree's labels put in per turn of the event loop
_SECTION_GLYPHS = {
    "JOINTS": "M10 10l4 4 M11 8a3 3 0 1 1-6 0 3 3 0 0 1 6 0z M19 16a3 3 0 1 1-6 0 3 3 0 0 1 6 0z",
    "PARTS": "M12 4l7 4v8l-7 4-7-4V8z M5 8l7 4 7-4 M12 12v8",
    "REFERENCES": "M3 17l4-9h14l-4 9z M13.5 12.5a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0z",
    "DIMENSIONS": "M4 8v8 M20 8v8 M4 12h16 M7 10l-3 2 3 2 M17 10l3 2-3 2",
    "CONSTRAINTS": "M9 5L5 19 M15 5l-4 14 M14 13h6 M14 17h6",
}


THUMB_KINDS = ("instance", "part")  # rows with a thumbnail of the part beside the name (``app/tree_thumbs.py``)
ISOLATE_COLUMN = 1  # only while a part is isolated
EYE_COLUMN = 2  # the model tree's eye: shown or hidden in the viewport (``app/visibility.py``)
EYE_WIDTH = 30
HIDDEN_OPACITY = 0.45  # a hidden row's label
THUMB_GAP = 6  # between a part's thumbnail and its name
_EYE = "M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0z"
_EYE_OFF = _EYE + " M4 4l16 16"
# Each section's eye: PARTS its own (``visibility.PARTS``); the others are their view-bar pills
SECTION_KEYS = {"PARTS": "section:parts", "JOINTS": "section:joints", "REFERENCES": "section:references",
                "DIMENSIONS": "section:dimensions", "CONSTRAINTS": "section:constraints"}
_eye_icons: dict[tuple[bool, str], QIcon] = {}


def eye_icon(shown: bool, color: str) -> QIcon:
    """The tree's eye (``shown``) or crossed-out eye, in ``color``."""
    key = (shown, color)
    if key not in _eye_icons:
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{_EYE if shown else _EYE_OFF}" '
               f'fill="none" stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>')
        icon = QIcon()
        renderer = QSvgRenderer(svg.encode())
        for ratio in (1, 2):
            pixmap = QPixmap(16 * ratio, 16 * ratio)
            pixmap.fill(Qt.GlobalColor.transparent)
            with QPainter(pixmap) as painter:
                renderer.render(painter)
            pixmap.setDevicePixelRatio(ratio)
            icon.addPixmap(pixmap)
        _eye_icons[key] = icon
    return _eye_icons[key]


def _section_icon(glyph: str) -> QIcon:
    # Keep the arrow in the heading itself. Qt would otherwise reserve its width on every child as well.
    icon = QIcon()
    width = _SECTION_ARROW + _SECTION_ICON_SIZE
    for state, arrow in ((QIcon.State.On, "M-14 10h9l-4.5 5z"), (QIcon.State.Off, "M-11 7v10l5-5z")):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-{_SECTION_ARROW} 0 {width} 24">'
               f'<path d="{arrow}" fill="{MUTE}"/>'
               f'<rect x="1" y="1" width="22" height="22" rx="5" fill="{ACCENT_SOFT}"/>'
               f'<path d="{glyph}" fill="none" stroke="{ACCENT_HOVER}" stroke-width="1.65" '
               f'stroke-linecap="round" stroke-linejoin="round"/></svg>')
        pixmap = QPixmap(width * 2, _SECTION_ICON_SIZE * 2)
        pixmap.fill(Qt.GlobalColor.transparent)
        with QPainter(pixmap) as painter:
            QSvgRenderer(svg.encode()).render(painter)
        pixmap.setDevicePixelRatio(2)
        icon.addPixmap(pixmap, QIcon.Mode.Normal, state)
    return icon


class ModelTree(QTreeWidget):
    """Placed and unplaced parts, with no extra source row for a placed part, plus joints."""

    itemActivated_ = Signal(str)  # part or component name
    instanceActivated = Signal(str)  # instance name
    jointActivated = Signal(str)  # joint name
    annotationActivated = Signal(str)  # "datum:<instance>/<name>", "reference:<name>", "dimension:<name>" or
    # "constraint:<name>"
    annotationMenuRequested = Signal(str, object)  # the same key and the global position of a right-click
    annotationDeleteRequested = Signal(str)  # Delete (or Backspace) on a dimension's or constraint's row: its key
    sceneMenuRequested = Signal(str, object)  # right-click on a part's or joint's row: its key, the global position
    unisolateRequested = Signal()
    visibilityToggled = Signal(str)  # a click on a row's eye: its key (``part:<name>``, ``joint:<name>``, an
    # annotation's, ``section:<section>``)
    rowFocused = Signal(str, str)  # a double-click on a row (not its eye): its kind ("part", "instance", "joint",
    # "annotation") and its name (an annotation's key)
    pressed = Signal()  # any mouse press in the tree (before it selects, folds or toggles anything)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setColumnCount(3)
        header = self.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (ISOLATE_COLUMN, EYE_COLUMN):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            header.resizeSection(column, EYE_WIDTH)
        self.setColumnHidden(ISOLATE_COLUMN, True)
        self._isolated: str | None = None
        self.setRootIsDecorated(False)
        self.setIndentation(8)
        self.setIconSize(QSize(_SECTION_ARROW + _SECTION_ICON_SIZE, _SECTION_ICON_SIZE))
        self.setMouseTracking(True)
        self.setObjectName("modelTree")
        self.parts_root = QTreeWidgetItem(["PARTS"])
        self.joints_root = QTreeWidgetItem(["JOINTS"])
        self.dims_root = QTreeWidgetItem(["REFERENCES"])  # datums and reference geometry
        self.measures_root = QTreeWidgetItem(["DIMENSIONS"])
        self.constraints_root = QTreeWidgetItem(["CONSTRAINTS"])
        heading = QFont()
        heading.setBold(True)
        heading.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.7)
        for root in self._roots():
            root.setFlags(Qt.ItemFlag.ItemIsEnabled)
            root.setFont(0, heading)
            root.setIcon(0, _section_icon(_SECTION_GLYPHS[root.text(0)]))
            root.setData(EYE_COLUMN, Qt.ItemDataRole.UserRole, SECTION_KEYS[root.text(0)])
            root.setSizeHint(0, QSize(0, 34))
            self.addTopLevelItem(root)
            root.setExpanded(True)
        self.joints_root.setHidden(True)
        for root in self._annotation_roots():
            root.setHidden(True)
        self.rows: dict[str, QTreeWidgetItem] = {}
        self.labels: dict[str, QLabel] = {}
        self.instance_rows: dict[str, QTreeWidgetItem] = {}
        self.instance_labels: dict[str, QLabel] = {}
        # an instance row with a mark (what holds it, its DOF): its layouts, the mark after the name, on its own line,
        # its DOF on the next, for a name's column too narrow for the one before (``_fit``)
        self.instance_fit: dict[str, list[tuple[str, str]]] = {}  # the row's layouts, widest first: (probe, text)
        self.joint_rows: dict[str, QTreeWidgetItem] = {}
        self.joint_labels: dict[str, QLabel] = {}
        self.dim_labels: dict[str, QLabel] = {}  # "datum:<instance>/<name>", "dimension:<name>", "constraint:<name>"
        self.chain_rows: dict[str, str] = {}  # a chain's other lines' keys -> its row's key (its first line's)
        # rows whose label is made but not yet in the tree (``_attach_labels``)
        self._unattached: list[tuple[QTreeWidgetItem, QLabel]] = []
        # each row's eye: "shown", "hidden" (its own eye) or "off" (shown, but its view-bar pill or kind is off), and
        # "hidden off"; set by the window (``set_eye``) after every model
        self.eyes: dict[str, str] = {}
        # the rows (their keys) of what relates to the selected component: light blue (``set_related``)
        self.related: set[str] = set()
        # each part's and component's image beside its name (``app/tree_thumbs.py``): a row's key -> its image's key,
        # and the images in, as pixmaps
        self.thumbs = TreeThumbs(self)
        self.thumbs.ready.connect(self._thumb_ready)
        self.row_thumbs: dict[str, str | None] = {}
        self.thumb_pixmaps: dict[str, QPixmap] = {}
        self.itemSelectionChanged.connect(self._on_selection)
        # A vertical scrollbar can shrink the viewport before the header updates its
        # stretched name column. Fit against the final section width after layout.
        header.sectionResized.connect(self._fit, Qt.ConnectionType.QueuedConnection)

    def _roots(self) -> tuple[QTreeWidgetItem, ...]:
        return (self.parts_root, self.joints_root, *self._annotation_roots())

    def _annotation_roots(self) -> tuple[QTreeWidgetItem, ...]:
        """The sections of design intent: REFERENCES (datums, reference geometry), DIMENSIONS and CONSTRAINTS."""
        return (self.dims_root, self.measures_root, self.constraints_root)

    def drawRow(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        # Paint across the viewport, including the branch gutter. The rich-text labels
        # sit over this paint and stay transparent so both lines share the same highlight.
        rect = option.rect
        state = QStyle.StateFlag
        if not index.parent().isValid():
            band = rect.adjusted(0, 2, 0, -2)
            painter.fillRect(band, QColor(ACCENT_TINT))
            painter.fillRect(band.x(), band.bottom(), band.width(), 1, QColor(BORDER_SOFT))
        elif self.selectionModel().isSelected(index):
            painter.fillRect(rect, QColor(ACCENT_SOFT))
            painter.fillRect(rect.x(), rect.y(), 3, rect.height(), QColor(ACCENT))
        elif self.related and index.siblingAtColumn(0).data(Qt.ItemDataRole.UserRole) in self.related:
            painter.fillRect(rect, QColor(RELATED_TINT))
            painter.fillRect(rect.x(), rect.y(), 3, rect.height(), QColor(RELATED))
        elif option.state & state.State_MouseOver:
            painter.fillRect(rect, QColor(ACCENT_TINT))
        super().drawRow(painter, option, index)
        if index.parent().isValid() and index.siblingAtColumn(0).data(Qt.ItemDataRole.UserRole + 1) in THUMB_KINDS:
            self._draw_thumb(painter, index.siblingAtColumn(0))

    def _draw_thumb(self, painter: QPainter, index: QModelIndex) -> None:
        """A part's thumbnail at the left of its name's cell, beneath its label (transparent); an empty slot until
        its image is in (none for a row with no image to show: one that did not build)."""
        name = index.data(Qt.ItemDataRole.UserRole)
        if name not in self.row_thumbs:
            return
        cell = self.visualRect(index)
        size = self.thumbs.size
        box = QRectF(cell.x(), cell.y() + (cell.height() - size) / 2, size, size)
        key = self.row_thumbs[name]
        pixmap = self.thumb_pixmaps.get(key) if key else None
        painter.save()
        if self.eyes.get(f"part:{name}", "").startswith("hidden"):
            painter.setOpacity(HIDDEN_OPACITY)
        if pixmap is not None:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(box, pixmap, QRectF(pixmap.rect()))
        elif key is not None and key not in self.thumbs.failed:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QColor(BORDER_SOFT))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(2.5, 2.5, -2.5, -2.5), 4, 4)
        painter.restore()

    def _want_thumb(self, name: str, item: dict[str, Any], prov: dict[str, Any]) -> None:
        """Ask for a row's thumbnail: its source's BREP (the one the viewer shows) in the finish the viewer gives it."""
        brep = item.get("brep") if item.get("ok") else None
        if not brep:
            self.row_thumbs[name] = None
            return
        from . import look  # OCP: never at import, the window shows before OCCT loads (``test_startup_ui``)

        key, img = self.thumbs.request(item.get("brep_hash"), brep, look.finish(prov or item.get("provenance")))
        self.row_thumbs[name] = key
        if img is not None and key not in self.thumb_pixmaps:
            self.thumb_pixmaps[key] = QPixmap.fromImage(img)

    def _thumb_ready(self, key: str, img: QImage) -> None:
        self.thumb_pixmaps[key] = QPixmap.fromImage(img)
        if key in self.row_thumbs.values():
            self.viewport().update()

    @property
    def thumb_room(self) -> int:
        """The width a part's thumbnail and its gap take from the name's column (logical pixels)."""
        return self.thumbs.size + THUMB_GAP

    def thumbnail_of(self, name: str) -> QPixmap | None:
        """The image a part's or instance's row shows, once it is in."""
        key = self.row_thumbs.get(name)
        return self.thumb_pixmaps.get(key) if key else None

    def _add_row(self, parent: QTreeWidgetItem, name: str, kind: str, html_text: str,
                 tip: str) -> tuple[QTreeWidgetItem, QLabel]:
        """A row and its rich-text label. The label goes into the tree a moment later (``_attach_labels``)."""
        row = QTreeWidgetItem([""])
        row.setData(0, Qt.ItemDataRole.UserRole, name)
        row.setData(0, Qt.ItemDataRole.UserRole + 1, kind)
        eye = {"instance": f"part:{name}", "part": f"part:{name}", "joint": f"joint:{name}",
               "annotation": name}.get(kind) if name else None
        if eye:
            row.setData(EYE_COLUMN, Qt.ItemDataRole.UserRole, eye)
        parent.addChild(row)
        label = QLabel(html_text)
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setContentsMargins(self.thumb_room if kind in THUMB_KINDS else 0, 1, 4, 1)
        if kind in THUMB_KINDS:
            label.setMinimumHeight(self.thumbs.size)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.setToolTip(0, f"{name}\n{tip}" if kind in THUMB_KINDS else tip)
        if not self._unattached:
            next_turn(self._attach_labels)
        self._unattached.append((row, label))
        return row, label

    def _attach_labels(self) -> None:
        """Put the labels made for new rows into the tree, a few at a time. A label in the tree costs most of a
        millisecond (made a widget there, styled and shown): the swing arm's 65 rows took 50 ms, in the same turn of the
        event loop as its first view. The rows, their labels' text and their selection are all there meanwhile."""
        deadline = time.monotonic() + ATTACH_SLICE
        while self._unattached and time.monotonic() < deadline:
            row, label = self._unattached.pop(0)
            self.setItemWidget(row, 0, label)
            name = row.data(0, Qt.ItemDataRole.UserRole)
            if row.data(0, Qt.ItemDataRole.UserRole + 1) == "instance" and name in self.instance_fit:
                self._fit_row(name, row, label)  # its lines final as it goes in: no row grows a moment later
            row.setSizeHint(0, label.sizeHint())
        if self._unattached:
            next_turn(self._attach_labels)
        else:
            self._fit()

    def refit_text(self) -> None:
        """Rows cache their labels' heights, even when the column width stays the same."""
        self._fit()
        for root in self._roots():
            for i in range(root.childCount()):
                row = root.child(i)
                label = self.itemWidget(row, 0)
                if label is not None:
                    row.setSizeHint(0, label.sizeHint())

    def _fit(self) -> None:
        """Each marked instance row as it fits the name's column: the mark (``revolute · 1 DOF``) after the name when
        the first line has room for it, else on a line of its own under the name, else its DOF on the next line too,
        so the DOF is never cut off."""
        for name in self.instance_fit:
            label, row = self.instance_labels.get(name), self.instance_rows.get(name)
            if label is None or row is None or self.itemWidget(row, 0) is not label:
                continue
            if self._fit_row(name, row, label):
                row.setSizeHint(0, label.sizeHint())  # the wrapped mark adds a line

    def _fit_row(self, name: str, row: QTreeWidgetItem, label: QLabel) -> bool:
        """Set an instance row's label to the widest of its layouts that fits the name's column; did it change?"""
        room = self.visualRect(self.indexFromItem(row, 0)).width()  # the name's column, not the eye's
        if room <= 0:
            return False
        label.ensurePolished()  # the tree's style sheet's font, not the default one, even before it is shown
        m = label.contentsMargins()
        room -= m.left() + m.right() + 2 * label.margin() + 2
        doc = QTextDocument()
        doc.setDefaultFont(label.font())
        doc.setDocumentMargin(0)
        fits = self.instance_fit[name]
        text = fits[-1][1]
        for probe, fit in fits:
            doc.setHtml(probe)
            if doc.idealWidth() <= room:
                text = fit
                break
        if label.text() == text:
            return False
        label.setText(text)
        return True

    def set_model(self, items: list[dict[str, Any]], asm: dict[str, Any] | None) -> None:
        """Show each placed instance, then any sources not used by those instances."""
        for _row, label in self._unattached:
            label.deleteLater()
        self._unattached.clear()
        for root in self._roots():
            root.takeChildren()
        self._isolated = None
        self.dim_labels.clear()
        self.chain_rows.clear()
        self.rows.clear()
        self.labels.clear()
        self.instance_rows.clear()
        self.instance_labels.clear()
        self.instance_fit.clear()
        self.joint_rows.clear()
        self.joint_labels.clear()
        self.row_thumbs.clear()
        if len(self.thumb_pixmaps) > 600:
            self.thumb_pixmaps.clear()
        solved = asm is not None and asm.get("ok")
        self.joints_root.setHidden(not solved)
        if asm and not solved:
            err = html.escape((asm.get("error") or "assembly.py failed").splitlines()[0])
            self._add_row(self.parts_root, "", "error", f'<span style="color:{ERROR_COLOR}">✗ {err}</span>',
                          asm.get("error") or "")
        sources = {item["name"]: item for item in items}
        stock: dict[str, list[str]] = {}  # bought components a modified part starts from: their stock
        for item in items:
            base = ((item.get("provenance") or {}).get("modified") or {}).get("component")
            if base in sources:
                stock.setdefault(base, []).append(item["name"])
        sources = {k: ({**v, "stock_for": stock[k]} if k in stock else v) for k, v in sources.items()}
        instances = asm["instances"] if solved else []
        used = {inst["source"] for inst in instances}
        for inst in instances:
            self._add_instance(inst, sources.get(inst["source"], {}))
        for name, item in sources.items():
            if name in used:
                continue
            prov = item.get("provenance") or {}
            tip = item.get("error") or provenance_detail(prov)
            if prov.get("modified") and not item.get("error"):
                tip += "\n" + modified_tip(prov)
            self._want_thumb(name, item, prov)
            row, label = self._add_row(self.parts_root, name, "part", self._row_html(item, loose=solved), tip)
            self.rows[name] = row
            self.labels[name] = label
        summary = [str(len(self.instance_rows) + len(self.rows))]
        if solved:
            summary.append(f"{asm['dof']['total']} DOF")
            mocks = sum(1 for i in instances if (i.get("provenance") or {}).get("kind") == "mock")
            if mocks:
                summary.append(f"{mocks} mock")
        elif asm:
            summary.append("assembly error")
        self.parts_root.setText(0, f"PARTS  ({' · '.join(summary)})")
        self._set_joints(asm["joints"] if solved else [])
        self._set_dimensions(asm.get("annotations") if solved else None, items)

    def _set_dimensions(self, ann: dict[str, Any] | None, items: list[dict[str, Any]]) -> None:
        """Datums (each instance's, or each part's without an assembly), dimensions with their measured value, and
        constraints, held or not."""
        ann = ann or {}
        self._primary_rows()
        datums = [(d["instance"], d["name"], d.get("kind")) for d in ann.get("datums") or []]
        if not ann:
            datums = [(i["name"], k, v.get("kind")) for i in items for k, v in sorted((i.get("frames") or {}).items())
                      if isinstance(v, dict) and v.get("datum")]
        for inst, name, kind in datums:
            head = (f'<b>{html.escape(name)}</b>&nbsp;&nbsp;<span style="color:{MUTE}; font-size:small; '
                    f'font-weight:700; letter-spacing:1px">DATUM · {html.escape(str(kind or "").upper())}</span>')
            self._dim_row(f"datum:{inst}/{name}", f'{head}<br><span style="color:{MUTE}">{html.escape(inst)}</span>',
                          f"{inst}'s datum {name} ({kind})")
        from ..assembly.model import constraint_named
        from ..assembly.references import named, title

        refs = ann.get("references") or []
        by_name = {r["name"]: r for r in refs}
        shown = 0
        for r in refs:
            chain = [by_name[n] for n in r.get("chain") or [] if n in by_name]
            if chain and chain[0]["name"] != r["name"]:
                self.chain_rows[f"reference:{r['name']}"] = f"reference:{chain[0]['name']}"
                continue  # one row for the chain, its first line's
            group = chain or [r]
            shown += 1
            on = on_label(r.get("on"))  # Top, a part's face, a datum or a reference plane
            kind = r.get("kind")
            if kind == "axis" and r.get("on") is None:  # made from geometry: its constraints hold it
                where = ["from geometry"]
            elif kind == "axis":
                where = [f"square to {on}" if r.get("along") in (None, "normal") else f"in {on}"]
            elif kind == "plane":
                where = [f"parallel to {on}" if not r.get("about") else
                         f"on {on}, tilts about {str(r['about']).upper()}"]
            else:
                where = [f"on {on}"]
            if len(group) > 1:
                where.append(f"{len(group)} segments · length "
                             f"{sum(float(g.get('length') or 0.0) for g in group):.4g}")
            elif r.get("length") is not None:
                where.append(f"length {r['length']:.4g}")
            free = int((r.get("chain_free", r.get("free")) if len(group) > 1 else r.get("free")) or 0)
            driven = [d for g in group for d in g.get("driven_by") or []]
            if not free and all(g.get("status") == "fixed" for g in group):
                where.append("fixed by " + ", ".join(dict.fromkeys(driven)) if driven else "fixed")
            elif any(g.get("free") is not None for g in group):
                where.append(f"{free} DOF free")
            name = next((g["name"] for g in group if named(g["name"])), None)
            what = f"{len(group)} SEGMENTS" if len(group) > 1 else str(kind).upper()
            shown_name = (f"<b>{html.escape(name)}</b>" if name else
                          f'<b style="color:{MUTE}">{html.escape(title(kind))}</b>')
            head = (f'{shown_name}&nbsp;&nbsp;<span style="color:{MUTE}; font-size:small; '
                    f'font-weight:700; letter-spacing:1px">REFERENCE · {html.escape(what)}</span>')
            ids = ", ".join(g["name"] for g in group)
            self._dim_row(f"reference:{r['name']}", f'{head}<br><span style="color:{MUTE}">'
                          f'{html.escape(" · ".join(where))}</span>', f"the assembly's reference {kind} "
                          f"{name or '(unnamed)'} ({ids}): " + ", ".join(where))
        for d in ann.get("dimensions") or []:
            status = d.get("status")
            color = ERROR_COLOR if status in ("off", "error") else OK if status == "ok" else MUTE
            value = d.get("text") or "?"
            if status == "off":
                unit = "°" if d.get("unit") == "deg" else ""
                value += f" ≠ {d['target']:g}{unit}"
            elif status == "ok":
                value += f" ✓ {d['target']:g} ±{d['tol']:g}"
            elif status == "reference":
                value = f"({value})  variable"
            head = (f'<b>{html.escape(d["name"])}</b>&nbsp;&nbsp;<span style="color:{color}; font-weight:700">'
                    f'{html.escape(value)}</span>')
            tail = d.get("error") or " → ".join(d.get("refs") or [])
            self._dim_row(f"dimension:{d['name']}", f'{head}<br><span style="color:{MUTE}">{html.escape(tail[:90])}'
                          '</span>', d.get("error") or f"{d['kind']}: " + " to ".join(d.get("refs") or []))
        hidden = 0
        for c in ann.get("constraints") or []:
            held = c.get("status") == "ok"
            if held and c.get("joins_chain"):  # a chain's own joint: the chain's row stands for it
                hidden += 1
                continue
            mark = "✓ holds" if held else "✗ " + ("error" if c.get("status") == "error" else "off")
            symbol = html.escape(c.get("symbol", ""))
            # one nobody named: its symbol and kind in words, muted, as an unnamed reference's row says its kind
            shown_name = (f"<b>{symbol} {html.escape(c['name'])}</b>" if constraint_named(c["name"]) else
                          f'<b>{symbol}</b> <b style="color:{MUTE}">{html.escape(str(c["kind"]).capitalize())}</b>')
            head = (f'{shown_name}&nbsp;&nbsp;'
                    f'<span style="color:{OK if held else ERROR_COLOR}; font-weight:700">{c["kind"]} {mark}</span>')
            tail = c.get("error") or " ↔ ".join(c.get("refs") or [])
            self._dim_row(f"constraint:{c['name']}", f'{head}<br><span style="color:{MUTE}">{html.escape(tail[:90])}'
                          '</span>', c.get("error") or f"{c['kind']}: " + " and ".join(c.get("refs") or []))
        dims, cons = len(ann.get("dimensions") or []), len(ann.get("constraints") or []) - hidden
        parts = [f"{n} {what}{'s' if n != 1 else ''}" for n, what in ((shown, "reference"), (len(datums), "datum"))
                 if n]
        self.dims_root.setHidden(False)  # the Origin and the primary planes are always there
        self.dims_root.setText(0, f"REFERENCES  ({' · '.join(parts)})" if parts else "REFERENCES")
        self.measures_root.setHidden(not dims)
        self.measures_root.setText(0, f"DIMENSIONS  ({dims})")
        # a chain's own joints are hidden: a section of only those stays hidden too
        self.constraints_root.setHidden(not cons)
        self.constraints_root.setText(0, f"CONSTRAINTS  ({cons})")

    def _primary_rows(self) -> None:
        """The Origin and the three primary planes, first in REFERENCES: built in, each with its eye."""
        from ..assembly.references import PRIMARY

        tag = f'<span style="color:{MUTE}; font-size:small; font-weight:700; letter-spacing:1px">'
        self._dim_row("reference:origin", f"<b>Origin</b>&nbsp;&nbsp;{tag}POINT</span><br>"
                      f'<span style="color:{MUTE}">where the primary planes meet</span>', "the origin, (0, 0, 0)")
        for on, p in PRIMARY.items():
            self._dim_row(f"reference:{on}", f"<b>{p['label']}</b>&nbsp;&nbsp;{tag}PRIMARY PLANE</span><br>"
                          f'<span style="color:{MUTE}">{p["plane"]} through the origin</span>',
                          f"the primary plane {p['label']} ({p['plane']})")

    def _dim_row(self, key: str, text: str, tip: str) -> None:
        """A datum's or reference's row in REFERENCES, a dimension's in DIMENSIONS, a constraint's in CONSTRAINTS."""
        kind = key.split(":", 1)[0]
        root = {"dimension": self.measures_root, "constraint": self.constraints_root}.get(kind, self.dims_root)
        self.dim_labels[key] = self._add_row(root, key, "annotation", text, tip)[1]

    # ------------------------------------------------------------------ eyes
    def set_isolated(self, name: str | None) -> None:
        """A clickable Isolate icon beside the isolated part's eye. Leave the eye itself usable."""
        previous = self.instance_rows.get(self._isolated) or self.rows.get(self._isolated)
        row = self.instance_rows.get(name) or self.rows.get(name)
        if previous is not None and previous is not row:
            previous.setIcon(ISOLATE_COLUMN, QIcon())
            previous.setToolTip(ISOLATE_COLUMN, "")
        if row is not None and row is not previous:
            icon = action_icon("isolate", checked=True)
            row.setIcon(ISOLATE_COLUMN, QIcon(icon.pixmap(18, 18, QIcon.Mode.Normal, QIcon.State.On)))
            row.setToolTip(ISOLATE_COLUMN, f"Unisolate {name}")
        self._isolated = name
        if self.isColumnHidden(ISOLATE_COLUMN) != (row is None):
            self.setColumnHidden(ISOLATE_COLUMN, row is None)
            self._fit()

    def eye_rows(self) -> dict[str, QTreeWidgetItem]:
        """Every row with an eye, sections included, by its key."""
        out: dict[str, QTreeWidgetItem] = {}
        for root in self._roots():
            out[root.data(EYE_COLUMN, Qt.ItemDataRole.UserRole)] = root
            for i in range(root.childCount()):
                key = root.child(i).data(EYE_COLUMN, Qt.ItemDataRole.UserRole)
                if key:
                    out[key] = root.child(i)
        return out

    def set_eye(self, key: str, hidden: bool, off: bool, tip: str) -> None:
        """A row's eye: crossed out when the row is ``hidden`` (its own eye), greyed when it is ``off`` (its section's
        view-bar pill, or its kind in Reference ▾, hides all of them); a hidden row's label is dimmed."""
        row = self.eye_rows().get(key)
        if row is None:
            return
        self.eyes[key] = ("hidden" if hidden else "shown") + (" off" if off else "")
        row.setIcon(EYE_COLUMN, eye_icon(not hidden, DISABLED if off else ACCENT if hidden else MUTE))
        if key.startswith("part:"):
            self.viewport().update(self.visualItemRect(row))  # a hidden part's thumbnail is dimmed with its label
        row.setToolTip(EYE_COLUMN, tip)
        label = next((lb for r, lb in self._unattached if r is row), None) or self.itemWidget(row, 0)
        if isinstance(label, QLabel):
            if hidden:
                effect = QGraphicsOpacityEffect(label)
                effect.setOpacity(HIDDEN_OPACITY)
                label.setGraphicsEffect(effect)
            elif label.graphicsEffect() is not None:
                label.setGraphicsEffect(None)

    def eye_at(self, pos) -> str | None:
        """The key of the eye under ``pos`` (viewport coordinates), if any."""
        index = self.indexAt(pos)
        if not index.isValid() or index.column() != EYE_COLUMN:
            return None
        row = self.itemFromIndex(index)
        return row.data(EYE_COLUMN, Qt.ItemDataRole.UserRole) if row is not None else None

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.pressed.emit()
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position().toPoint()
        index = self.indexAt(pos)
        if (index.column() == ISOLATE_COLUMN and self._isolated is not None
                and index.siblingAtColumn(EYE_COLUMN).data(Qt.ItemDataRole.UserRole) == f"part:{self._isolated}"):
            self.unisolateRequested.emit()
            event.accept()
            return
        key = self.eye_at(pos)
        if key:  # the eye shows or hides; it neither selects the row nor folds its section
            self.visibilityToggled.emit(key)
            event.accept()
            return
        # The whole section icon toggles the branch, independently of the child indentation.
        if index.column() == 0 and not index.parent().isValid() and pos.x() < self.iconSize().width():
            self.setExpanded(index, not self.isExpanded(index))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self.eye_at(event.position().toPoint()):  # a quick second click on an eye: toggle again, never fold
            self.mousePressEvent(event)
            return
        row = self.itemAt(event.position().toPoint())
        name = row.data(0, Qt.ItemDataRole.UserRole) if row is not None else None
        kind = row.data(0, Qt.ItemDataRole.UserRole + 1) if row is not None else None
        if event.button() == Qt.MouseButton.LeftButton and name and kind in ("part", "instance", "joint", "annotation"):
            # the first click selected the row (``_on_selection``): the second flies to it
            self.rowFocused.emit(kind, name)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802 - Qt API
        row = self.itemAt(event.pos())
        key = row.data(0, Qt.ItemDataRole.UserRole) if row else None
        if key and row.data(0, Qt.ItemDataRole.UserRole + 1) == "annotation":
            self.annotationMenuRequested.emit(key, event.globalPos())
            return
        if row is not None and row.data(0, Qt.ItemDataRole.UserRole + 1) in ("instance", "part", "joint"):
            self.sceneMenuRequested.emit(row.data(EYE_COLUMN, Qt.ItemDataRole.UserRole), event.globalPos())
            return
        super().contextMenuEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        row = self.currentItem()
        key = row.data(0, Qt.ItemDataRole.UserRole) if row else None
        if (event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and key
                and row.data(0, Qt.ItemDataRole.UserRole + 1) == "annotation"):
            self.annotationDeleteRequested.emit(key)
            return
        super().keyPressEvent(event)

    def select_annotation(self, key: str) -> None:
        """Select (and scroll to) the row of a datum, reference, dimension or constraint, or of a joint
        (``joint:<name>``), without activating it again."""
        kind, _, name = key.partition(":")
        row = self.joint_rows.get(name) if kind == "joint" else self.dims_row(key)
        if row is not None:
            self.blockSignals(True)
            self.setCurrentItem(row)
            self.blockSignals(False)
            self.scrollToItem(row)
            self.viewport().update()

    def set_related(self, keys: list[str]) -> None:
        """Tint the rows of what relates to the selected component (``annotations.related_keys``; none: the empty
        list) light blue, with a light blue bar: decided with Faraz on 2026-12-08 (Scratchpad mockup "Related items
        for a clicked component", Q2 A in light blue)."""
        rows = {row.data(0, Qt.ItemDataRole.UserRole) for row in map(self.dims_row, keys) if row is not None}
        if rows != self.related:
            self.related = rows
            self.viewport().update()

    def related_rows(self) -> list[str]:
        """The keys of the rows tinted as related, in the tree's order (for tests)."""
        return [root.child(i).data(0, Qt.ItemDataRole.UserRole) for root in self._annotation_roots()
                for i in range(root.childCount()) if root.child(i).data(0, Qt.ItemDataRole.UserRole) in self.related]

    def dims_row(self, key: str) -> QTreeWidgetItem | None:
        """The row of a datum, reference, dimension or constraint (its key), in its section; a line of a chain and a
        line's end: the chain's, the line's."""
        key = key.split("/", 1)[0] if key.startswith("reference:") else key
        key = self.chain_rows.get(key, key)
        return next((root.child(i) for root in self._annotation_roots() for i in range(root.childCount())
                     if root.child(i).data(0, Qt.ItemDataRole.UserRole) == key), None)

    def dimension_text(self, key: str) -> str:
        label = self.dim_labels.get(key)
        return label.text() if label else ""

    def _add_instance(self, inst: dict[str, Any], item: dict[str, Any]) -> None:
        name, source = inst["name"], inst["source"]
        prov = inst.get("provenance") or {}
        tag = inst.get("tag") or prov.get("tag", "")
        mark = ""
        if inst.get("ground"):
            mark = f'&nbsp;&nbsp;<span style="color:{OK}">{ANCHOR_HTML} grounded</span>'
        elif inst.get("fixed"):
            mark = f'&nbsp;&nbsp;<span style="color:{WARN}">{ANCHOR_HTML} fixed by position</span>'
        elif inst.get("hold"):
            mark = f"&nbsp;&nbsp;{hold_html(inst['hold'])}"
        title = f"<b>{html.escape(name)}</b>&nbsp;&nbsp;{badge_html(prov, tag)}"
        badge = ""
        detail = html.escape(" · ".join(filter(None, (source if name != source else "", provenance_detail(prov)))))
        tip = f"instance of {source}" + (f", placed by {inst['placed_by']}" if inst.get("placed_by") else "")
        if inst.get("hold"):
            tip += f"\n{HOLD_TIPS[inst['hold']['kind']].format(**inst['hold'])}"
        if prov.get("modified"):
            tip += "\n" + modified_tip(prov)
        if inst.get("moved"):
            tip += (f"\nits dimensions and constraints move it {inst['moved']['mm']:.4g} mm"
                    + (f", turned {inst['moved']['deg']:.4g}°" if inst["moved"]["deg"] > 1e-3 else "")
                    + " from where assembly.py starts it")
        if inst.get("fixed"):
            tip += "\nheld at its position in assembly.py (fixed=True), not by a joint: the user allowed it"
        if inst.get("missing_model"):
            pn = html.escape(prov.get("part_number") or "")
            detail = (f'<span style="color:{AMBER}">⚠ {MISSING_MODEL}'
                      f'{" · " + pn if pn else ""} · Re-fetch in Components</span>')
        elif not inst.get("ok"):
            error = item.get("error") or f"{source} does not build"
            detail = self._error_html(error)
            tip += f"\n{error}"
        else:
            if dfm := dfm_badge_html(item.get("dfm_summary")):
                badge = f"&nbsp;&nbsp;{dfm}"
            detail = f'<span style="color:{MUTE}">{detail}</span>'
        head = f"{title}{mark}{badge}"
        self._want_thumb(name, item if inst.get("ok") else {}, prov)
        self.instance_rows[name], self.instance_labels[name] = self._add_row(self.parts_root, name, "instance",
                                                                             f"{head}<br>{detail}", tip)
        if mark:  # too narrow for the mark after the name: it has the second line to itself, or, narrower still,
            # its DOF the third, so the DOF is never cut off
            tail = f"<br>{detail}" if detail else ""
            fits = [(head, f"{head}{tail}")]
            words, dof = hold_parts(inst["hold"]) if inst.get("hold") else (mark.removeprefix("&nbsp;&nbsp;"), "")
            alone = mark.removeprefix("&nbsp;&nbsp;")
            if badge:  # a narrow panel can fit the DFM badge beside the mark instead of the name
                fits.append((alone + badge, f"{title}<br>{alone}{badge}{tail}"))
            fits.append((alone, f"{title}{badge}<br>{alone}{tail}"))
            if dof:
                fits.append((words, f"{title}{badge}<br>{words}<br>{dof}{tail}"))
            self.instance_fit[name] = fits

    def _set_joints(self, joints: list[dict[str, Any]]) -> None:
        for j in joints:
            kind = "FASTEN" if j.get("fasten") else JOINT_LABELS.get(j["type"], j["type"].upper())
            join, join_error, join_warning = j.get("join"), j.get("join_error"), j.get("join_warning")
            if j["type"] == "rigid" and not j.get("fasten"):
                kind += f" · {join['kind'].upper()}" if join else " · NOT HELD" if join_error else ""
            color = ERROR_COLOR if join_error else WARN if join_warning else ACCENT if j.get("dof") else MUTE
            head = (f'<b>{html.escape(j["name"])}</b>&nbsp;&nbsp;<span style="color:{color}; font-size:small; '
                    f'font-weight:700; letter-spacing:1px">{kind}</span>')
            if j.get("dof"):
                head += f'&nbsp;<span style="color:{MUTE}; font-size:small">{j["dof"]} DOF</span>'
            status = j.get("status")
            if status == "error" or j.get("error"):
                tail = f'<span style="color:{ERROR_COLOR}">✗ {html.escape((j.get("error") or "error")[:60])}</span>'
            elif join_error:
                tail = f'<span style="color:{ERROR_COLOR}">✗ {html.escape(join_error[:90])}</span>'
            elif join_warning:
                tail = f'<span style="color:{WARN}">⚠ {html.escape(join_warning[:90])}</span>'
            else:
                note = {"loop": " · ✗ loop mismatch", "loop_ok": " · closes a loop", "unreached": " · not grounded"}
                tail = (f'<span style="color:{MUTE}">{html.escape(joint_sides_text(j))} · '
                        f'{html.escape(joint_value_text(j))}{note.get(status, "")}</span>')
            tip = f"{j['a'].get('label')} ↔ {j['b'].get('label')}"
            if j.get("join_label"):
                tip += f"\n{j['join_label']}"
            if join_error:
                tip += f"\n✗ {join_error}"
            elif join_warning:
                tip += f"\n⚠ {join_warning}"
            self.joint_rows[j["name"]], self.joint_labels[j["name"]] = self._add_row(
                self.joints_root, j["name"], "joint", f"{head}<br>{tail}", tip)
        self.joints_root.setText(0, f"JOINTS  ({len(joints)})")

    def instance_text(self, name: str) -> str:
        label = self.instance_labels.get(name)
        return label.text() if label else ""

    def joint_text(self, name: str) -> str:
        label = self.joint_labels.get(name)
        return label.text() if label else ""

    @staticmethod
    def _error_html(error: str) -> str:
        first = error.splitlines()[0]
        if len(first) > 70:
            first = first[:67] + "…"
        return f'<span style="color:{ERROR_COLOR}">✗ {html.escape(first)}</span>'

    @staticmethod
    def _row_html(item: dict[str, Any], loose: bool = False) -> str:
        prov = item.get("provenance") or {}
        name = html.escape(item["name"])
        head = f"<b>{name}</b>&nbsp;&nbsp;{badge_html(prov)}"
        stock_for = item.get("stock_for")
        loose_label = (f'<span style="color:{MUTE}">Bought as stock for {html.escape(", ".join(stock_for))}</span>'
                       if stock_for else f'<span style="color:{MUTE}">Not in assembly</span>' if loose else "")
        loose = loose or bool(stock_for)
        if item.get("missing_model"):
            pn = prov.get("part_number") or ""
            detail = (f'<span style="color:{AMBER}">⚠ {MISSING_MODEL}'
                      f'{" · " + html.escape(pn) if pn else ""} · Re-fetch in Components</span>')
        elif not item.get("ok"):
            detail = ModelTree._error_html(item.get("error") or "error")
        else:
            detail = f'<span style="color:{MUTE}">{html.escape(provenance_detail(prov))}</span>'
            if badge := dfm_badge_html(item.get("dfm_summary")):
                head += f"&nbsp;&nbsp;{badge}"
        return f"{head}<br>" + (f"{loose_label} · " if loose else "") + detail

    def tag_of(self, name: str) -> str:
        label = self.labels.get(name)
        return label.text() if label else self.instance_text(name)

    def select_name(self, name: str) -> None:
        row = self.instance_rows.get(name) or self.rows.get(name)
        if row is not None:
            self.blockSignals(True)
            self.setCurrentItem(row)
            self.blockSignals(False)

    def clear_pick(self) -> None:
        """Deselect without activating anything, so clicking the same row again activates it again."""
        self.blockSignals(True)
        self.clearSelection()
        self.blockSignals(False)

    def _on_selection(self) -> None:
        # the selected row, not the current one: a click selects its row before it makes it current, so after a click
        # on a section's heading (or the tree taking the focus) the current row is still the one before
        picked = self.selectedItems()
        row = picked[0] if picked else None
        name = row.data(0, Qt.ItemDataRole.UserRole) if row else None
        kind = row.data(0, Qt.ItemDataRole.UserRole + 1) if row else None
        if not name:
            return
        if kind == "annotation":
            self.annotationActivated.emit(name)
            return
        if kind == "instance":
            self.instanceActivated.emit(name)
        elif kind == "joint":
            self.jointActivated.emit(name)
        else:
            self.itemActivated_.emit(name)


SEVERITY_STYLE = {
    "error": ("✗", ERROR_COLOR),
    "warning": ("⚠", WARN),
    "info": ("ℹ", ACCENT),
}


def dfm_badge_html(summary: dict[str, int] | None) -> str:
    """Error / warning counts as the tree shows them, or a check mark when clean."""
    if not summary:
        return ""
    bits = []
    if summary.get("errors"):
        bits.append(f'<span style="color:{ERROR_COLOR}; font-weight:700">✗ {summary["errors"]}</span>')
    if summary.get("warnings"):
        bits.append(f'<span style="color:{WARN}; font-weight:700">⚠ {summary["warnings"]}</span>')
    if not bits:
        bits.append(f'<span style="color:{OK}; font-weight:700">✓ DFM</span>')
    return "&nbsp;&nbsp;".join(bits)


def tolerance_lines(item: dict[str, Any], fit_records: list[dict[str, Any]]) -> list[str]:
    """The Process tab's Tolerances: each press-fit seat on this part (the class, its range, the fit and the bought
    part's tolerance), whether its maker holds it and the plan when not, the toleranced features (tol=) and the
    second operations (a ream or bore after the part's own process). HTML lines; [] when there are none."""
    from .. import fits

    name = item.get("name")
    info = item.get("process_info") or {}
    lines: list[str] = []
    for rec in fit_records or []:
        for m in rec.get("made") or []:
            if m.get("source") != name:
                continue
            d, plan = rec["d"], m["plan"]
            other = rec["pressed"] if m["role"] == "hole" else rec["into"]
            what = "seat" if m["role"] == "hole" else "shaft"
            fit = rec.get("fit_text") or rec.get("fit") or m["class"]
            interference = rec.get("interference")
            spread = (f", {interference[0]:.3f}–{interference[1]:.3f} mm interference" if interference
                      and interference[0] >= 0 else "")
            bought = rec.get("bought")
            source = (f" · {html.escape(bought['instance'])} {'OD' if bought['surface'] == 'od' else 'bore'} "
                      f"{html.escape(bought['text'])}"
                      + ("" if bought["source"] == bought["text"] else f" ({html.escape(str(bought['source']))})")
                      if bought else "")
            lines.append(f'<b>Ø{d:g} {html.escape(m["class"])}</b> {what} '
                         f'({fits.range_text(d, m["lo"], m["hi"])}, {fits.fmt_um(m["hi"] - m["lo"])}) for '
                         f'{html.escape(other)} · press fit {html.escape(fit)}{spread}'
                         f'<span style="color:{MUTE}">{source}</span>')
            if plan["held"]:
                lines.append(f'&nbsp;&nbsp;<span style="color:{OK}">✓ {html.escape(plan["how"])}'
                             + (" (extra cost)" if plan.get("cost") and "extra" not in plan["how"] else "")
                             + "</span>")
            else:
                lines.append(f'&nbsp;&nbsp;<span style="color:{WARN}">⚠ {html.escape(plan["how"])}</span>')
                for i, step in enumerate(plan.get("plans") or [], 1):
                    lines.append(f'&nbsp;&nbsp;&nbsp;&nbsp;<span style="color:{MUTE}">Plan {i}:</span> '
                                 f'{html.escape(step)}')
    for t in info.get("toleranced") or []:
        d = t["diameter"]
        lo, hi = fits.limits(t["class"], d)
        lines.append(f'<b>Ø{d:g} {html.escape(t["class"])}</b> ({fits.range_text(d, lo, hi)}) '
                     f'{html.escape(t["feature"])}' + (f' × {t["count"]}' if t.get("count", 1) > 1 else "")
                     + f'<span style="color:{MUTE}"> · asked of the maker (tol=)</span>')
    ops = info.get("second_ops") or []
    if ops:
        lines.append("<b>Second operations</b>")
        for op in ops:
            d = op["diameter"]
            lo, hi = fits.limits(op["class"], d)
            before = op.get("before_range") or ([op["before"]] if op.get("before") is not None else [])
            frm = (f" from Ø{before[0]:g}" if len(before) == 1 else
                   f" from Ø{before[0]:.3f}–{before[1]:.3f}" if before else "")
            lines.append(f'&nbsp;&nbsp;then {html.escape(op["kind"])} Ø{d:g} {html.escape(op["class"])} '
                         f'({fits.range_text(d, lo, hi)})' + (f' × {op["count"]}' if op.get("count", 1) > 1 else "")
                         + f' by <b>{html.escape(op.get("by_name") or op["by"])}</b>'
                         + f'<span style="color:{MUTE}">{frm} · {html.escape(op["feature"])}</span>')
    if lines:
        lines.insert(0, f'<b style="color:{ACCENT}">Tolerances</b>')
    return lines


def process_info_line(prov: dict[str, Any], info: dict[str, Any]) -> str:
    """One line of process facts from the builder: flat size, setups, bar, orientation; for a part
    imported from STEP, what DFM could not check on the file."""
    text = _process_facts(prov, info)
    imp = (info or {}).get("imported") or {}
    if imp.get("not_checked_titles"):
        text += f" · not checked on the file: {', '.join(imp['not_checked_titles']).lower()}"
    return text


def _process_facts(prov: dict[str, Any], info: dict[str, Any]) -> str:
    if not info:
        return ""
    kind = prov.get("process")
    if kind == "sheet_metal":
        hw = info.get("hardware") or []
        if info.get("flat_size"):
            w, h = info["flat_size"]
            text = f"flat {w:.2f} × {h:.2f} mm · {len(info.get('bends', []))} bend(s) · K {info.get('k_factor', 0):g}"
        else:  # an imported bent part: the maker unfolds it
            text = f"{len(info.get('bends', []))} bend(s) found in the file, unfolded by the maker"
        if info.get("gauge"):
            text += f" · gauge {info['gauge']}"
        if hw:
            text += " · " + ", ".join(f"{x['quantity']}× {x['part_number']}" for x in hw)
        return text
    if kind == "tube":
        stock = info.get("stock") or "not a stock tube"
        if info.get("imported"):
            if "cut_length" in info:
                measured = f"axial span {info['cut_length']:g} mm"
            else:
                measured = f"{len(info['bends'])} bend(s) measured"
                if "centerline_length" in info:
                    measured += f" · {info['centerline_length']:g} mm centerline"
            return f"{measured} · {stock}"
        return (f"cut length {info.get('cut_length', 0):.1f} mm · {len(info.get('bends', []))} bend(s) · "
                f"{len(info.get('features', []))} laser cut(s) · {stock}")
    if kind == "machined":
        setups = ", ".join(f"{s['name']} {s['approach']}" for s in info.get("setups", []))
        stock = " × ".join(f"{v:g}" for v in info.get("stock", []))
        return f"stock {stock} mm · setups: {setups or 'none'} · {len(info.get('tools', []))} tool(s)"
    if kind == "turned":
        return (f"Ø{info.get('max_diameter', 0):g} max × {info.get('length', 0):g} long from Ø{info.get('bar_diameter', 0):g} "
                f"bar · {len(info.get('grooves', []))} groove(s) · {len(info.get('cross_holes', []))} cross hole(s)")
    if kind == "printed":
        size = " × ".join(f"{v:g}" for v in info.get("print_size", []))
        up = ", ".join(f"{v:g}" for v in info.get("build_direction", []))
        return (f"build direction ({up}) · {size} mm on {info.get('printer', '')} · "
                f"supports {'on' if info.get('supports') else 'off'}")
    if kind == "cast":
        size = " × ".join(f"{v:g}" for v in info.get("size", []))
        return (f"{size} mm · {info.get('mass_g', 0):g} g · as cast ±{info.get('tolerance', 0):g} mm · "
                f"Ra {info.get('surface_ra', 0):g} µm")
    return ""


class DfmPanel(QWidget):
    """The active part's process and its DFM results, by severity.

    Clicking a result emits ``findingActivated`` with it, and the window highlights its
    faces and edges in the viewer.
    """

    findingActivated = Signal(object)  # the finding dict (with refs)
    makerChangeRequested = Signal(str)  # "Compare makers →": the Manufacturers tab for this part
    mockLockRequested = Signal(str)  # a mock part to lock down (to a bought component or a made part)
    mockReviseRequested = Signal(str)  # a mock part to ask the agent to change
    stockRefreshRequested = Signal(str)  # a maker whose stock is not downloaded: Refresh
    geometryUseRequested = Signal(str, str)  # an imported part or component, "step" or "rebuild"
    rebuildRequested = Signal(str)  # an imported part or component to rebuild from first principles
    modifyRequested = Signal(str)  # Modify… on a bought component: the user chooses to have it machined to fit
    boughtShowRequested = Signal(str)  # Show the bought part: the component a modified bought part starts from
    urlRequested = Signal(str)  # a product page, opened in the user's browser

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        from PySide6.QtWidgets import QVBoxLayout

        self.setObjectName("processPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 4)
        layout.setSpacing(4)
        self.header = QLabel()
        self.header.setObjectName("dfmHeader")
        self.header.setTextFormat(Qt.TextFormat.RichText)
        self.header.setWordWrap(True)
        self.header.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                            | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.header.setOpenExternalLinks(False)
        self.header.linkActivated.connect(self._on_link)
        layout.addWidget(self.header)
        self.findings = QTreeWidget()
        self.findings.setObjectName("dfmFindings")
        self.findings.setColumnCount(4)
        self.findings.setHeaderLabels([*["Rule", "Result", "Measured / limit"], ""])
        self.findings.setRootIsDecorated(False)
        self.findings.setUniformRowHeights(True)
        self.findings.setAlternatingRowColors(False)
        self.findings.setColumnWidth(0, 210)
        self.findings.header().setStretchLastSection(False)
        from PySide6.QtWidgets import QHeaderView

        self.findings.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.findings.header().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.findings.header().setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.findings.setColumnWidth(3, SHOW_ME_COLUMN)
        self.findings.itemClicked.connect(self._on_clicked)
        self.findings.itemActivated.connect(self._on_clicked)
        layout.addWidget(self.findings, 1)
        self.item: dict[str, Any] | None = None
        self.rows: list[dict[str, Any]] = []
        self.stock_notes: dict[str, str] = {}  # part -> a maker stock change it rebuilt with
        self.fits: list[dict[str, Any]] = []  # the assembly's press fits (solve's "fits"): the Tolerances lines
        self.show_item(None)

    def show_item(self, item: dict[str, Any] | None) -> None:
        self.item = item
        self.findings.clear()
        self.rows = []
        if item is None:
            self.header.setText(f'<span style="color:{MUTE}">Select a part to see its process and DFM results.</span>')
            self.findings.hide()
            return
        prov = item.get("provenance") or {}
        tag = prov.get("tag", "")
        made = prov.get("kind") == "made" and prov.get("maker")
        mock = prov.get("kind") == "mock"
        detail = _made_detail(prov) if made else provenance_detail(prov)
        chip = f"&nbsp;&nbsp;{maker_chip_html(prov, link=item.get('kind') == 'part')}" if made else ""
        if mock:
            detail = mock_becomes_text(prov.get("becomes")) + (f" · {prov['mass']:g} kg" if prov.get("mass") else "")
            chip = f"&nbsp;&nbsp;{mock_chip_html()}" if item.get("ok") else ""
        head = (f'<b>{html.escape(item["name"])}</b>&nbsp;&nbsp;{badge_html(prov, tag)}'
                f'{chip}&nbsp;&nbsp;<span style="color:{MUTE}">{html.escape(detail)}</span>')
        lines = [head]
        modified = (item.get("process_info") or {}).get("modified") if prov.get("modified") else None
        if mock and prov.get("description"):
            lines.append(f'<span style="color:{MUTE}">{html.escape(prov["description"])}</span>')
        if item.get("ok"):
            m = item.get("metrics") or {}
            size = " × ".join(f"{v:g}" for v in (m.get("bbox") or {}).get("size", []))
            facts = (f'volume {m.get("volume", 0) / 1000:.2f} cm³ · bbox {size} mm · {m.get("faces")} faces'
                     + ("" if m.get("valid") else " · <b>not a valid solid</b>"))
            info = process_info_line(prov, item.get("process_info") or {})
            lines.append(f'<span style="color:{MUTE}">{html.escape(info + " · ") if info else ""}{facts}</span>')
            geometry = geometry_html(item_geometry(item))
            if geometry:
                lines.append(geometry)
            if modified:
                lines += modified_lines(modified)
            elif prov.get("kind") == "bought" and item.get("kind") == "component":
                lines.append(f'<span style="color:{MUTE}">Only when no made part can do it:</span>&nbsp;&nbsp;'
                             '<a href="modify:bought">Modify…</a>')
            summary = item.get("dfm_summary")
            if summary is not None:
                lines.append(self._summary_html(summary))
            try:
                lines += tolerance_lines(item, self.fits)
            except Exception:  # noqa: BLE001 - a stale fit record must not hide the part
                pass
        elif item.get("missing_model"):
            lines.append(f'<span style="color:{AMBER}">⚠ {MISSING_MODEL}: {html.escape(item.get("error") or "")}</span>')
        else:
            kind = item.get("error_kind", "build")
            label = {"provenance": "provenance error", "builder": "builder error",
                     "mock": "mock part error"}.get(kind, "build error")
            err = html.escape(item.get("error") or "").replace("\n", "<br>")
            lines.append(f'<span style="color:{ERROR_COLOR}">✗ {label}: {err}</span>')
            if item.get("traceback"):
                lines.append(f'<span style="color:{ERROR_COLOR}; font-family:monospace">'
                             f'{html.escape(item["traceback"]).replace(chr(10), "<br>")}</span>')
        if mock and item.get("ok"):
            attach = ", ".join(item.get("frames") or {})
            lines.append(f'<span style="color:{MUTE}">attach points: {html.escape(attach)}</span>&nbsp;&nbsp;'
                         '<a href="mock:lock">Lock down…</a>&nbsp;&nbsp;<a href="mock:revise">Ask agent to revise</a>')
        for warning in item.get("warnings", []):
            lines.append(f'<span style="color:{WARN}">⚠ {html.escape(warning)}</span>')
        if item.get("dfm_error"):
            lines.append(f'<span style="color:{ERROR_COLOR}">✗ {html.escape(item["dfm_error"])}</span>')
        if self.stock_notes.get(item["name"]):
            lines.append(f'<span style="color:{WARN}">⚠ stock changed: {html.escape(self.stock_notes[item["name"]])}'
                         '</span>')
        findings = item.get("dfm") or []
        for action in dict.fromkeys(f["action"] for f in findings if f.get("action")):
            if action.startswith("refresh_stock:"):
                maker = action.split(":", 1)[1]
                name = prov.get("maker_name") if prov.get("maker") == maker else maker
                lines.append(f'<span style="color:{AMBER}">⚠ {html.escape(name or maker)}: catalog not downloaded'
                             f'</span>&nbsp;&nbsp;<a href="stock:refresh:{html.escape(maker)}">Refresh</a>')
        self.header.setText("<br>".join(lines))
        self.findings.setVisible(bool(item.get("ok")))
        from PySide6.QtGui import QBrush, QColor

        for f in findings:
            mark, color = SEVERITY_STYLE[f["severity"]]
            row = QTreeWidgetItem([f"{mark}  {f['rule']}", f["message"], self._measure(f)])
            row.setForeground(0, QBrush(QColor(color)))
            refs = len(f.get("refs") or [])
            row.setToolTip(1, f"{f.get('title', '')}: {f['message']}" + (f"\n{refs} face(s)/edge(s): click to show"
                                                                          if refs else ""))
            row.setData(0, Qt.ItemDataRole.UserRole, len(self.rows))
            row.setSizeHint(3, PILL_ROW)  # every row as tall as a pill: the table's rows are one height
            self.findings.addTopLevelItem(row)
            if refs:
                add_show_me(self.findings, row, lambda f=f: self.findingActivated.emit(f))
            self.rows.append(f)
        if item.get("ok") and prov.get("process"):
            from ..processes.rules import rules_for

            fired = {f["rule"] for f in findings}
            info = item.get("process_info") or {}
            skipped = set((info.get("imported") or info.get("modified") or {}).get("not_checked") or ())
            passed = [r.title for r in rules_for(prov["process"]) if r.id not in fired and r.id not in skipped]
            if skipped:
                titles = [r.title for r in rules_for(prov["process"]) if r.id in skipped]
                why = ("the bought part is the stock, and the changes have no operations" if modified else
                       "they need the part's operations; an imported file has none")
                row = QTreeWidgetItem([f"–  {len(titles)} not checked", ", ".join(titles) + f" ({why})", ""])
                row.setForeground(0, QBrush(QColor(MUTE)))
                row.setForeground(1, QBrush(QColor(MUTE)))
                row.setToolTip(1, "\n".join(titles))
                self.findings.addTopLevelItem(row)
            if passed:
                row = QTreeWidgetItem([f"✓  {len(passed)} rules pass", ", ".join(passed), ""])
                row.setForeground(0, QBrush(QColor(OK)))
                row.setForeground(1, QBrush(QColor(MUTE)))
                row.setToolTip(1, "\n".join(passed))
                self.findings.addTopLevelItem(row)

    @staticmethod
    def _summary_html(summary: dict[str, int]) -> str:
        e, w, i = summary.get("errors", 0), summary.get("warnings", 0), summary.get("info", 0)
        if e:
            lead = f'<b style="color:{ERROR_COLOR}">DFM: {e} error(s)</b>'
        elif w:
            lead = f'<b style="color:{WARN}">DFM: no errors</b>'
        else:
            lead = f'<b style="color:{OK}">DFM: clean</b>'
        return f'{lead}<span style="color:{MUTE}"> · {w} warning(s) · {i} note(s)</span>'

    @staticmethod
    def _measure(f: dict[str, Any]) -> str:
        def show(v):
            return f"{v:g}" if isinstance(v, (int, float)) else str(v)

        unit = f.get("unit", "")
        unit = f" {unit}" if unit and unit not in ("x D", "L/D") else (f" {unit}" if unit else "")
        if "measured" in f and "limit" in f:
            return f"{show(f['measured'])} / {show(f['limit'])}{unit}"
        if "measured" in f:
            return f"{show(f['measured'])}{unit}"
        return ""

    def _on_link(self, href: str) -> None:
        if href == "maker:change" and self.item is not None:
            self.makerChangeRequested.emit(self.item["name"])
        elif href == "mock:lock" and self.item is not None:
            self.mockLockRequested.emit(self.item["name"])
        elif href == "mock:revise" and self.item is not None:
            self.mockReviseRequested.emit(self.item["name"])
        elif href in ("geometry:step", "geometry:rebuild") and self.item is not None:
            self.geometryUseRequested.emit(self.item["name"], href.split(":", 1)[1])
        elif href == "geometry:again" and self.item is not None:
            self.rebuildRequested.emit(self.item["name"])
        elif href.startswith("stock:refresh:"):
            self.stockRefreshRequested.emit(href.split(":", 2)[2])
        elif href == "modify:bought" and self.item is not None:
            self.modifyRequested.emit(self.item["name"])
        elif href.startswith("bought:show:"):
            self.boughtShowRequested.emit(href.split(":", 2)[2])
        elif href.startswith(("http://", "https://")):
            self.urlRequested.emit(href)

    def _on_clicked(self, row: QTreeWidgetItem, _col: int = 0) -> None:
        index = row.data(0, Qt.ItemDataRole.UserRole)
        if index is None:
            return
        self.findingActivated.emit(self.rows[int(index)])

    def activate(self, index: int) -> None:
        """Programmatic click on the ``index``-th finding (tests and scripted evidence)."""
        self._on_clicked(self.findings.topLevelItem(index))

    def toPlainText(self) -> str:  # noqa: N802 - mirrors QTextBrowser for callers and tests
        rows = []
        for i in range(self.findings.topLevelItemCount()):
            it = self.findings.topLevelItem(i)
            rows.append(" | ".join(it.text(c) for c in range(3)))
        from PySide6.QtGui import QTextDocument

        doc = QTextDocument()
        doc.setHtml(self.header.text())
        return doc.toPlainText() + "\n" + "\n".join(rows)


ProcessPanel = DfmPanel
