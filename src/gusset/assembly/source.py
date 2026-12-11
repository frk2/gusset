"""Edit ``assembly.py`` statement by statement, keeping everything else as written.

Each instance and joint is one ``ASSEMBLY.<method>("name", ...)`` statement. Tools find a
statement by its name with ``ast`` and replace, change or remove just its text, so comments,
blank lines and hand-written code around it survive. Pure Python; the UI process uses it.
"""

from __future__ import annotations

import ast
import json
import math
from dataclasses import dataclass
from typing import Any

from .model import CONSTRAINT_KINDS, DIMENSION_KINDS, JOINT_TYPES

VAR = "ASSEMBLY"
JOINT_METHODS = (*JOINT_TYPES, "fasten")
ANNOTATION_METHODS = ("dimension", "constrain")
REFERENCE_METHODS = ("point", "axis", "plane", "line")  # the assembly's reference geometry (references.py)
REF_FUNCS = ("face", "edge", "frame", "origin", "datum", "vertex", "reference")
JOIN_FUNCS = ("fastened", "clamped", "welded", "pressed")

TEMPLATE = '''"""{title} assembly: component instances and the joints between them."""

from gusset.assembly import *

ASSEMBLY = Assembly({name})

# components: instances of parts/ and components/ (provenance comes from the source)

# joints: side a (nearer the ground) <-> side b
'''
ANNOTATIONS_MARKER = "# dimensions and constraints"
REFERENCES_MARKER = "# reference geometry: points, axes, planes and lines placed from the primary planes"
REFERENCES_MARKERS = (REFERENCES_MARKER, "# reference geometry: points, axes and planes placed from the primary planes")


class SourceError(ValueError):
    pass


def new_file(project_name: str) -> str:
    return TEMPLATE.format(title=project_name, name=q(project_name))


@dataclass
class Statement:
    kind: str  # "add", "joint", "reference" (a point, axis or plane) or "annotation" (a dimension or constraint)
    method: str
    name: str
    start: int  # character offsets of the whole statement
    end: int
    call: ast.Call
    node: ast.stmt


def _offsets(source: str) -> list[int]:
    starts, pos = [0], 0
    for line in source.splitlines(keepends=True):
        pos += len(line)
        starts.append(pos)
    return starts


def _abs(starts: list[int], line: int, col: int, source: str) -> int:
    # ast columns are UTF-8 byte offsets
    base = starts[line - 1]
    text = source[base:starts[line] if line < len(starts) else len(source)]
    return base + len(text.encode("utf-8")[:col].decode("utf-8", errors="ignore"))


def _call_of(node: ast.stmt) -> ast.Call | None:
    value = node.value if isinstance(node, (ast.Expr, ast.Assign)) else None
    if (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
            and isinstance(value.func.value, ast.Name) and value.func.value.id == VAR):
        return value
    return None


def _const(node: ast.AST | None) -> Any:
    return node.value if isinstance(node, ast.Constant) else None


def statements(source: str) -> list[Statement]:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise SourceError(f"assembly.py: syntax error at line {exc.lineno}: {exc.msg}") from exc
    starts = _offsets(source)
    out = []
    for node in tree.body:
        call = _call_of(node)
        if call is None:
            continue
        method = call.func.attr
        if method == "add":
            name = _const(call.args[0]) if call.args else None
            kind = "add"
        elif method in JOINT_METHODS:
            kind = "joint"
            if method == "fasten":
                kw = {k.arg: k.value for k in call.keywords}
                name = _const(kw.get("name"))
                if name is None:
                    screw = _const(call.args[0]) if call.args else _const(kw.get("screw"))
                    name = f"fasten_{screw}" if screw else None
            else:
                name = _const(call.args[0]) if call.args else None
        elif method in ANNOTATION_METHODS:
            kind = "annotation"
            name = _const(call.args[0]) if call.args else None
        elif method in REFERENCE_METHODS:
            kind = "reference"
            name = _const(call.args[0]) if call.args else None
        else:
            continue
        if not isinstance(name, str):
            continue
        start = _abs(starts, node.lineno, node.col_offset, source)
        end = _abs(starts, node.end_lineno, node.end_col_offset, source)
        out.append(Statement(kind, method, name, start, end, call, node))
    return out


def find(source: str, name: str) -> Statement | None:
    return next((s for s in statements(source) if s.name == name), None)


def _line_bounds(source: str, start: int, end: int) -> tuple[int, int]:
    """Extend [start, end) to whole lines (with the trailing newline)."""
    ls = source.rfind("\n", 0, start) + 1
    le = source.find("\n", end)
    return ls, (len(source) if le < 0 else le + 1)


def insert(source: str, code: str, kind: str) -> str:
    """Add a statement after the last one of its kind (instances, then joints, then reference geometry, then
    dimensions and constraints)."""
    stmts = statements(source)
    same = [s for s in stmts if s.kind == kind]
    code = code.rstrip("\n") + "\n"
    if same:
        _ls, le = _line_bounds(source, same[-1].start, same[-1].end)
        return source[:le] + code + source[le:]
    if kind == "reference":
        idx = max(source.find(m) for m in REFERENCES_MARKERS)
        if idx >= 0:
            _ls, le = _line_bounds(source, idx, idx)
            return source[:le] + code + source[le:]
        block = REFERENCES_MARKER + "\n" + code
        anns = [s for s in stmts if s.kind == "annotation"]
        idx = source.find(ANNOTATIONS_MARKER)
        first = min([s.start for s in anns] + ([idx] if idx >= 0 else []), default=None)
        if first is not None:  # before the dimensions, which may measure to it
            ls, _le = _line_bounds(source, first, first)
            return source[:ls] + block + "\n" + source[ls:]
        if not source.endswith("\n"):
            source += "\n"
        return source + ("\n" if source.strip() else "") + block
    if kind == "annotation":
        idx = source.find(ANNOTATIONS_MARKER)
        if idx >= 0:
            _ls, le = _line_bounds(source, idx, idx)
            return source[:le] + code + source[le:]
        if not source.endswith("\n"):
            source += "\n"
        return source + ("\n" if source.strip() else "") + ANNOTATIONS_MARKER + "\n" + code
    marker = "# components" if kind == "add" else "# joints"
    idx = source.find(marker)
    if idx >= 0:
        _ls, le = _line_bounds(source, idx, idx)
        return source[:le] + code + source[le:]
    later = [s for s in stmts if s.kind == "joint"] if kind == "add" else []
    later += [s for s in stmts if s.kind in ("reference", "annotation")]
    if later:
        first = min(later, key=lambda s: s.start)
        ls, _le = _line_bounds(source, first.start, first.end)
        return source[:ls] + code + source[ls:]
    if not source.endswith("\n"):
        source += "\n"
    return source + code


def replace(source: str, name: str, code: str) -> str:
    s = find(source, name)
    if s is None:
        raise SourceError(f"assembly.py has nothing named {name!r}")
    return source[:s.start] + code.rstrip("\n") + source[s.end:]


def remove(source: str, name: str) -> str:
    s = find(source, name)
    if s is None:
        raise SourceError(f"assembly.py has nothing named {name!r}")
    ls, le = _line_bounds(source, s.start, s.end)
    return source[:ls] + source[le:]


def references(stmt: Statement, instance: str) -> bool:
    """Does a joint, dimension or constraint statement reference the instance (through face/edge/frame/datum/origin
    or fasten's screw)?"""
    if stmt.method == "fasten" and stmt.call.args and _const(stmt.call.args[0]) == instance:
        return True
    for node in ast.walk(stmt.call):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in REF_FUNCS
                and node.args and _const(node.args[0]) == instance):
            return True
    return False


def join_of(stmt: Statement) -> dict[str, Any] | None:
    """The ``join=`` of a rigid joint statement as {"kind", "screws"/"clamps"/"edge" (code)}, or None."""
    kw = next((k for k in stmt.call.keywords if k.arg == "join"), None)
    if kw is None:
        return None
    node = kw.value
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in JOIN_FUNCS):
        return {"kind": "unknown"}
    kind = node.func.id
    names = [_const(a) for a in node.args]
    out: dict[str, Any] = {"kind": kind}
    if kind == "fastened":
        out["screws"] = [n for n in names if isinstance(n, str)]
    elif kind == "clamped":
        out["clamps"] = [n for n in names if isinstance(n, str)]
    elif kind == "welded" and node.args:
        out["edge_code"] = ast.unparse(node.args[0])
        process = next((_const(k.value) for k in node.keywords if k.arg == "process"), None)
        if isinstance(process, str):
            out["process"] = process
    elif kind == "pressed":
        fit = next((_const(k.value) for k in node.keywords if k.arg == "fit"), _const(node.args[0]) if node.args
                   else None)
        if isinstance(fit, str):
            out["fit"] = fit
    return out


def joint_sides(stmt: Statement) -> tuple[str | None, str | None]:
    """The instances on sides a and b of a joint statement (None where it is not a reference)."""
    def inst(node: ast.AST) -> str | None:
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in REF_FUNCS
                and node.args):
            v = _const(node.args[0])
            return v if isinstance(v, str) else None
        return None

    args = stmt.call.args
    return (inst(args[1]) if len(args) > 1 else None, inst(args[2]) if len(args) > 2 else None)


def is_origin(node: ast.AST) -> bool:
    """Whether a joint side is a component's origin: ``origin("inst")`` or a bare instance name."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return True
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "origin"


def literal(node: ast.AST | None) -> Any:
    """A literal argument's value (a number, a string, a tuple of numbers), else None."""
    if node is None:
        return None
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None


def set_kwargs(source: str, name: str, values: dict[str, str | None]) -> str:
    """Set (or with None, remove) keyword arguments of a statement's call; values are code."""
    s = find(source, name)
    if s is None:
        raise SourceError(f"assembly.py has nothing named {name!r}")
    starts = _offsets(source)
    edits: list[tuple[int, int, str]] = []
    existing = {k.arg: k for k in s.call.keywords if k.arg}
    for key, code in values.items():
        kw = existing.get(key)
        if kw is not None:
            k0 = _abs(starts, kw.lineno, kw.col_offset, source)
            k1 = _abs(starts, kw.value.end_lineno, kw.value.end_col_offset, source)
            if code is None:  # remove ", key=value" (or "key=value, ")
                before = source.rfind(",", s.start, k0)
                edits.append((before if before >= 0 else k0, k1, ""))
            else:
                v0 = _abs(starts, kw.value.lineno, kw.value.col_offset, source)
                edits.append((v0, k1, code))
        elif code is not None:
            close = _abs(starts, s.call.end_lineno, s.call.end_col_offset, source) - 1
            inner = source[s.start:close].rstrip()
            sep = "" if inner.endswith("(") else ", "
            edits.append((close, close, f"{sep}{key}={code}"))
    for a, b, text in sorted(edits, key=lambda e: e[0], reverse=True):
        source = source[:a] + text + source[b:]
    return source


def rename(source: str, name: str, new_name: str) -> str:
    """Give a dimension, constraint or reference statement a new name (its first argument); a reference's new name
    follows it into every ``reference(name)`` that measures to it."""
    s = find(source, name)
    if s is None or s.kind not in ("annotation", "reference"):
        raise SourceError(f"assembly.py has no dimension, constraint or reference point, axis or plane named {name!r}")
    starts = _offsets(source)
    args = [s.call.args[0]]
    if s.kind == "reference":  # its dimensions and constraints, and the references placed on it (a plane)
        args += [node.args[0] for t in statements(source) if t.kind in ("annotation", "reference")
                 for node in ast.walk(t.call)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "reference"
                 and node.args and _const(node.args[0]) == name]
    spans = [(_abs(starts, a.lineno, a.col_offset, source), _abs(starts, a.end_lineno, a.end_col_offset, source))
             for a in args]
    for a, b in sorted(spans, reverse=True):
        source = source[:a] + q(new_name) + source[b:]
    return source


# ---------------------------------------------------------------------------- formatting


def q(text: str) -> str:
    """A string literal in double quotes, like the hand-written files."""
    return json.dumps(text, ensure_ascii=False)


def num(v: float) -> str:
    v = float(v)
    if math.isinf(v):
        return "math.inf" if v > 0 else "-math.inf"
    r = round(v, 4)
    if r == int(r) and abs(r) < 1e12:
        return str(int(r))
    return f"{r:g}" if len(f"{r:g}") <= 12 else repr(r)


def vec(v) -> str:
    return "(" + ", ".join(num(x) for x in v) + ")"


def py(v: Any) -> str:
    if isinstance(v, bool) or v is None:
        return repr(v)
    if isinstance(v, (int, float)):
        return num(v)
    if isinstance(v, (list, tuple)):
        if all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v):
            return vec(v)
        return "(" + ", ".join(py(x) for x in v) + ")"
    return q(v) if isinstance(v, str) else repr(v)


def ref_code(ref: dict[str, Any]) -> str:
    kind = ref.get("kind", "origin")
    if kind == "reference":
        at = ref.get("at")
        return f"reference({q(ref['name'])}" + (f", {q(at)})" if isinstance(at, str) else ")")
    inst = q(ref["instance"])
    if kind == "origin":
        return f"origin({inst})"
    if kind == "frame":
        return f"{'datum' if ref.get('datum') else 'frame'}({inst}, {q(ref['name'])})"
    parts = [inst, str(int(ref["index"]))]
    sig = ref.get("signature") or {}
    if kind == "vertex":
        if "center" in sig:
            parts.append(f"center={py(sig['center'])}")
        return f"vertex({', '.join(parts)})"
    if ref.get("point"):
        bare = {k: v for k, v in ref.items() if k not in ("point", "at")}
        return f"point({ref_code(bare)}, {q(ref.get('at') or 'mid')})"
    order = ("type", "radius", "center", "normal", "axis") if kind == "face" else ("type", "radius", "center", "axis")
    for key in order:
        if key in sig:
            parts.append(f"{key}={py(sig[key])}")
    at = ref.get("at")
    if at is not None:
        parts.append(f"at={py(at)}")
    return f"{kind}({', '.join(parts)})"


def add_code(name: str, source: str | None = None, ground: bool = False, at=None, rotate=None,
             fixed: bool = False) -> str:
    args = [q(name)]
    if source and source != name:
        args.append(q(source))
    if ground:
        args.append("ground=True")
    if at is not None and any(float(x) for x in at):
        args.append(f"at={vec(at)}")
    if rotate is not None and any(float(x) for x in rotate):
        args.append(f"rotate={vec(rotate)}")
    if fixed and not ground:
        args.append("fixed=True")
    return f"{VAR}.add({', '.join(args)})"


VALUE_KW = {"revolute": ("angle",), "linear": ("position",), "cylindrical": ("angle", "position"),
            "ball": ("angles",), "rigid": ()}
LIMIT_KW = {"revolute": {"angle": "limits"}, "linear": {"position": "limits"},
            "cylindrical": {"angle": "angle_limits", "position": "position_limits"}, "ball": {}, "rigid": {}}


def joint_kwargs(joint_type: str, values: dict[str, Any] | None = None, limits: dict[str, Any] | None = None,
                 offset=None, offset_rotate=None, flip=None) -> dict[str, str]:
    """Keyword arguments (as code) for a joint call."""
    values, limits = values or {}, limits or {}
    out: dict[str, str] = {}
    if joint_type == "ball":
        if any(k in values for k in ("rx", "ry", "rz")):
            out["angles"] = vec([values.get(k, 0.0) for k in ("rx", "ry", "rz")])
        elif "angles" in values:
            out["angles"] = vec(values["angles"])
        if limits:
            lim = limits.get("angles") or [limits.get(k, (-45, 45)) for k in ("rx", "ry", "rz")]
            out["limits"] = "(" + ", ".join(vec(p) for p in lim) + ")"
    else:
        for key in VALUE_KW[joint_type]:
            if key in values:
                out[key] = num(values[key])
        for key, kw in LIMIT_KW[joint_type].items():
            if key in limits and limits[key] is not None:
                out[kw] = vec(limits[key])
    if offset is not None:
        out["offset"] = num(offset) if isinstance(offset, (int, float)) else vec(offset)
    if offset_rotate is not None:
        out["offset_rotate"] = vec(offset_rotate)
    if flip is not None:
        out["flip"] = repr(bool(flip))
    return out


def join_code(join: dict[str, Any]) -> str:
    """``fastened("screw_1", ...)``, ``clamped("clamp")``, ``welded(edge(...))`` or ``pressed()``
    from {"kind", "screws" | "clamps" | "edge" (a ref dict) | "edge_code"}."""
    kind = join.get("kind")
    if kind == "fastened":
        return f"fastened({', '.join(q(n) for n in join.get('screws') or [])})"
    if kind == "clamped":
        return f"clamped({', '.join(q(n) for n in join.get('clamps') or [])})"
    if kind == "welded":
        edge = join["edge_code"] if join.get("edge_code") else ref_code(join["edge"])
        return f"welded({edge}, process={q(join['process'])})" if join.get("process") else f"welded({edge})"
    if kind == "pressed":
        return f"pressed(fit={q(join['fit'])})" if join.get("fit") else "pressed()"
    raise SourceError(f"join must be fastened, clamped, welded or pressed, got {kind!r}")


def joint_code(joint_type: str, name: str, a: dict[str, Any], b: dict[str, Any], join: dict[str, Any] | None = None,
               **kw: Any) -> str:
    if joint_type not in JOINT_TYPES:
        raise SourceError(f"joint type must be one of {', '.join(JOINT_TYPES)}, got {joint_type!r}")
    kwargs = joint_kwargs(joint_type, **kw)
    if join is not None and joint_type == "rigid":
        kwargs = {"join": join_code(join), **kwargs}
    args = [q(name), ref_code(a), ref_code(b)] + [f"{k}={v}" for k, v in kwargs.items()]
    return f"{VAR}.{joint_type}({', '.join(args)})"


def fasten_code(screw: str, hole: dict[str, Any], seat: dict[str, Any] | None = None, name: str | None = None,
                depth: float = 0.0) -> str:
    args = [q(screw), f"hole={ref_code(hole)}"]
    if seat is not None:
        args.append(f"seat={ref_code(seat)}")
    if name and name != f"fasten_{screw}":
        args.append(f"name={q(name)}")
    if depth:
        args.append(f"depth={num(depth)}")
    return f"{VAR}.fasten({', '.join(args)})"


def dimension_code(name: str, refs: list[dict[str, Any]], kind: str | None = None, value: float | None = None,
                   tol: float | None = None, at=None) -> str:
    """``ASSEMBLY.dimension("name", a, b, value=..., tol=..., at=(x, y, z))``; ``kind`` only where it is not the
    default (distance for two refs, diameter for one)."""
    default = "diameter" if len(refs) == 1 else "distance"
    if kind is not None and kind not in DIMENSION_KINDS:
        raise SourceError(f"a dimension's kind is one of {', '.join(DIMENSION_KINDS)}, got {kind!r}")
    args = [q(name)] + [ref_code(r) for r in refs]
    if kind and kind != default:
        args.append(f"kind={q(kind)}")
    if value is not None:
        args.append(f"value={num(value)}")
    if tol is not None:
        args.append(f"tol={num(tol)}")
    if at is not None:
        args.append(f"at={point_code(at)}")
    return f"{VAR}.dimension({', '.join(args)})"


def point_code(p) -> str:
    """``(x, y, z)``, each to 0.01 mm: where a dimension's value sits needs no finer."""
    if not (isinstance(p, (list, tuple)) and len(p) == 3 and all(isinstance(v, (int, float)) and math.isfinite(v)
                                                                   for v in p)):
        raise SourceError(f"a place is (x, y, z), got {p!r}")
    return "(" + ", ".join(num(round(float(v), 2)) for v in p) + ")"


def constraint_code(name: str, kind: str, a: dict[str, Any], b: dict[str, Any], tol: float | None = None,
                    about: dict[str, Any] | None = None) -> str:
    """``ASSEMBLY.constrain("name", "kind", a, b)``; a symmetric one with ``about=`` (its mirror)."""
    if kind not in CONSTRAINT_KINDS:
        raise SourceError(f"a constraint's kind is one of {', '.join(CONSTRAINT_KINDS)}, got {kind!r}")
    if (kind == "symmetric") != (about is not None):
        raise SourceError("symmetric needs about, the plane, axis or line the two mirror about" if about is None
                          else "about is for a symmetric constraint")
    args = [q(name), q(kind), ref_code(a), ref_code(b)]
    if about is not None:
        args.append(f"about={ref_code(about)}")
    if tol is not None:
        args.append(f"tol={num(tol)}")
    return f"{VAR}.constrain({', '.join(args)})"


def reference_code(name: str, kind: str, on: Any, near: Any = None, along: str | None = None,
                   about: str | None = None) -> str:
    """``ASSEMBLY.point("point_1", "top", near=(40, 10))``, ``ASSEMBLY.axis("axis_1", "top", near=(40, 10))``,
    ``ASSEMBLY.plane("plane_1", "front", near=12)``, ``ASSEMBLY.line("line_1", "top", near=((0, 0), (60, 20)))``:
    where it starts, and ``along`` or ``about`` where not the default. Never a fixed placement: it floats. ``on`` a
    part's face, datum or a reference plane (a ref dict) is written as one: ``face("bracket", 7, ...)``,
    ``reference("plane_1")``."""
    from .references import GeometryError, check

    try:
        a = check(kind, on, near, along, about)
    except GeometryError as exc:
        raise SourceError(str(exc)) from exc
    if a["on"] is None:  # an axis made from geometry: on no plane, its point and direction
        return f'{VAR}.axis({q(name)}, near=({vec(a["near"][0])}, {vec(a["near"][1])}))'
    args = [q(name), q(a["on"]) if isinstance(a["on"], str) else ref_code(a["on"])]
    if kind == "axis" and a["along"] != "normal":
        args.append(f"along={q(a['along'])}")
    if kind == "plane" and a["about"] is not None:
        args.append(f"about={q(a['about'])}")
    near = a["near"]
    args.append("near=" + (num(near) if isinstance(near, float) else
                           "(" + ", ".join(vec(p) for p in near) + ")" if kind == "line" else vec(near)))
    return f"{VAR}.{kind}({', '.join(args)})"
