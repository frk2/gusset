"""Press fits and tolerances: ISO 286 limits, a bought part's known tolerance, what a maker holds, and the plan
that brings a made part's seat to its class (``data/fits.toml``; docs/design.md, "Press fits and tolerances").

Pure Python (no OCP): the kernel's fit check (``assembly/fitcheck.py``), the builders' second operations and
toleranced features, the Process tab and the agent's tools all use it. Sizes are mm; ISO tables are µm.

Precedence (decided with Faraz on 2026-12-10): a bought part's vendor data (its ``[spec]``) comes before the
catalog family's or category's default, and a maker's own tolerances (makers.toml ``[maker.<id>.tolerance]``,
a Homegrown shop's machines) before the generic process numbers. A maker may hold a tighter tolerance than its
standard one for extra cost: those are its ``options``.
"""

from __future__ import annotations

import functools
import math
import re
from typing import Any

CLASS_RE = re.compile(r"^(js|JS|[A-Za-z])(\d{1,2})$")
_HOLE_FROM_SHAFT = {"F": "f", "G": "g", "H": "h"}
_HOLE_DELTA = {"K": ("k", 8), "M": ("m", 8), "N": ("n", 8), "P": ("p", 7)}  # letter -> (shaft letter, max grade)
SEAT_SURFACES = ("od", "bore")


class FitError(ValueError):
    """A fit or tolerance class that Gusset cannot read; the text is for the user or the agent."""


@functools.cache
def data() -> dict[str, Any]:
    from .processes import data as data_files

    return data_files.load("fits")


def _range(bounds: list[float], d: float) -> int:
    if not d > 0:
        raise FitError(f"a size must be positive, got {d!r}")
    for i, upper in enumerate(bounds):
        if d <= upper + 1e-9:
            return i
    raise FitError(f"Ø{d:g} mm is past ISO 286's tables (up to {bounds[-1]:g} mm)")


def it(grade: int, d: float) -> float:
    """The ISO 286 tolerance grade's width at size ``d`` (mm)."""
    table = data()["iso286"]
    values = table["it"].get(str(grade))
    if values is None:
        raise FitError(f"IT{grade} is not in Gusset's tables (IT{min(map(int, table['it']))} to "
                       f"IT{max(map(int, table['it']))})")
    return values[_range(table["bounds"], d)] / 1000.0


def parse_class(text: str) -> tuple[str, int]:
    """``"H7"`` -> ("H", 7): an ISO 286 class, upper case a hole and lower case a shaft."""
    m = CLASS_RE.match(str(text).strip())
    if not m:
        raise FitError(f"{text!r} is not an ISO 286 class such as H7 or s7")
    return m.group(1), int(m.group(2))


def is_hole(cls: str) -> bool:
    letter, _ = parse_class(cls)
    return letter[0].isupper()


def _shaft_deviation(letter: str, d: float) -> tuple[float, str]:
    """A shaft letter's fundamental deviation (mm) and whether it is ``es`` or ``ei``."""
    iso = data()["iso286"]
    if letter in iso["shaft"]:
        value = iso["shaft"][letter][_range(iso["bounds"], d)] / 1000.0
        return value, "es" if letter in "fgh" else "ei"
    if letter in iso["shaft_fine"] and letter != "bounds":
        fine = iso["shaft_fine"]
        return fine[letter][_range(fine["bounds"], d)] / 1000.0, "ei"
    raise FitError(f"shaft deviation {letter!r} is not in Gusset's tables (f, g, h, js, k, m, n, p, r, s)")


def limits(cls: str, d: float) -> tuple[float, float]:
    """The class's lower and upper deviation from nominal at size ``d`` (mm)."""
    letter, grade = parse_class(cls)
    width = it(grade, d)
    if letter.lower() == "js":
        return -width / 2, width / 2
    if letter.islower():
        dev, kind = _shaft_deviation(letter, d)
        if letter == "k" and not 4 <= grade <= 7:
            dev = 0.0
        return (dev - width, dev) if kind == "es" else (dev, dev + width)
    if letter in _HOLE_FROM_SHAFT:
        es, _ = _shaft_deviation(_HOLE_FROM_SHAFT[letter], d)
        return -es + 0.0, -es + width  # + 0.0: H is 0, never -0
    if letter in _HOLE_DELTA:
        shaft, top = _HOLE_DELTA[letter]
        if grade > top:
            raise FitError(f"{cls}: Gusset's tables give {letter} up to grade {top}")
        ei, _ = _shaft_deviation(shaft, d)
        delta = width - it(grade - 1, d)
        return -ei + delta - width, -ei + delta
    raise FitError(f"hole deviation {letter!r} is not in Gusset's tables (F, G, H, JS, K, M, N, P)")


def parse_fit(text: str | None) -> dict[str, str | None]:
    """``"H7/s7"`` -> {"hole": "H7", "shaft": "s7"}; one class alone is the hole's (upper case) or the shaft's."""
    out: dict[str, str | None] = {"hole": None, "shaft": None}
    if text is None or not str(text).strip():
        return out
    parts = [p.strip() for p in str(text).split("/")]
    if len(parts) > 2:
        raise FitError(f"a fit is a hole class and a shaft class such as 'H7/s7', got {text!r}")
    for part in parts:
        side = "hole" if is_hole(part) else "shaft"
        if out[side] is not None:
            raise FitError(f"{text!r} gives two {side} classes: write the hole's (upper case) and the shaft's "
                           "(lower case), such as 'H7/s7'")
        limits(part, 25.0)  # a class Gusset can compute
        out[side] = part
    return out


def band(value: Any, d: float) -> float:
    """The width of a tolerance (mm) at size ``d``: ``0.13`` is ±0.13 (0.26 wide), ``"IT7"`` the grade's width,
    ``"ISO2768-m"`` twice the general tolerance class's ± at that size, ``[lower, upper]`` its span."""
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return abs(float(value[1]) - float(value[0]))
    if isinstance(value, str):
        text = value.strip()
        if m := re.match(r"^IT(\d{1,2})$", text):
            return it(int(m.group(1)), d)
        if m := re.match(r"^ISO\s?2768-?([fmcv])$", text, re.IGNORECASE):
            return 2.0 * iso2768(m.group(1).lower(), d)
        raise FitError(f"a tolerance is ± mm, an ISO grade such as IT7 or ISO2768-m, got {value!r}")
    return 2.0 * float(value)


def iso2768(cls: str, d: float) -> float:
    """ISO 2768-1's general ± (mm) of class f, m, c or v at length ``d`` (data/annotations.toml)."""
    from .processes import data as data_files

    table = data_files.load("annotations")["iso2768"]
    col = 2 + table["classes"].index(cls)
    for row in table["linear"]:
        if row[0] < d <= row[1] or (d <= row[0] and row is table["linear"][0]):
            return float(row[col])
    return float(table["linear"][-1][col])


def holds(value: Any, cls: str, d: float) -> bool:
    """Does a process that holds ``value`` (± mm or an IT grade) keep a size within ``cls`` at ``d``?"""
    lo, hi = limits(cls, d)
    return band(value, d) <= (hi - lo) + 1e-9


def describe(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return f"{float(value[0]):+g}/{float(value[1]):+g}"
    return value if isinstance(value, str) else f"±{float(value):g}"


def _table_value(table: dict[str, Any], key: str, d: float) -> float:
    return float(table[key][_range(table["bounds"], d)])


def ream_allowance(d: float) -> tuple[float, float]:
    """The stock a reamer takes off at diameter ``d``, on the diameter (mm): (least, most)."""
    t = data()["ream_allowance"]
    i = min(_range(t["bounds"] + [1e9], d), len(t["bounds"]) - 1)
    return float(t["min"][i]), float(t["max"][i])


def pilot(d: float) -> float:
    """The pilot hole to ream ``d`` from: the middle of the allowance, to 0.1 mm."""
    lo, hi = ream_allowance(d)
    return round(d - (lo + hi) / 2, 1)


# ------------------------------------------------------------------------ the bought side


def _deviation_of(value: Any, d: float) -> tuple[float, float]:
    if isinstance(value, str):
        if value.lower() == "iso492":
            raise FitError("iso492 needs the surface: use bought_tolerance")
        return limits(value, d)
    if isinstance(value, (list, tuple)) and len(value) == 2 and all(isinstance(v, (int, float)) for v in value):
        lo, hi = sorted(float(v) for v in value)
        return lo, hi
    raise FitError(f"a tolerance is an ISO 286 class or [lower, upper] in mm, got {value!r}")


def bought_defaults(provenance: dict[str, Any] | None) -> dict[str, Any]:
    """The fit data for a bought (or mock) part: its catalog family's table, else its category's, else {}."""
    from .assembly import joins

    prov = provenance or {}
    table = data().get("bought", {})
    family = ((prov.get("library") or {}).get("family")) or ""
    if family in table.get("family", {}):
        return {**table["family"][family], "family": family}
    category = joins.category(prov) if prov.get("kind") != "mock" else joins.mock_category(prov)
    if category in table.get("category", {}):
        return {**table["category"][category], "category": category}
    return {}


def bought_tolerance(provenance: dict[str, Any] | None, spec: dict[str, Any] | None, surface: str,
                     d: float) -> dict[str, Any] | None:
    """A bought part's seat tolerance on ``surface`` ("od" or "bore") at size ``d``: {"lo", "hi" (deviations,
    mm), "text", "source"}; None when neither its vendor's data nor the catalog knows it."""
    if surface not in SEAT_SURFACES:
        raise FitError(f"surface must be od or bore, got {surface!r}")
    spec = spec or {}
    keys = [f"{surface}_tolerance"] + (["tolerance"] if surface == "od" else [])
    for key in keys:
        value = spec.get(key)
        if value is None:
            continue
        try:
            lo, hi = _bought_value(value, surface, d)
        except FitError:
            continue
        return {"lo": lo, "hi": hi, "text": _value_text(value, lo, hi), "source": "vendor"}
    defaults = bought_defaults(provenance)
    value = defaults.get(surface)
    if value is None:
        return None
    lo, hi = _bought_value(value, surface, d)
    return {"lo": lo, "hi": hi, "text": _value_text(value, lo, hi), "source": defaults.get("source", "catalog")}


def _bought_value(value: Any, surface: str, d: float) -> tuple[float, float]:
    if isinstance(value, str) and value.lower() == "iso492":
        t = data()["iso492"]
        return _table_value(t, surface, d) / 1000.0, 0.0
    return _deviation_of(value, d)


def _value_text(value: Any, lo: float, hi: float) -> str:
    if isinstance(value, str) and CLASS_RE.match(value.strip()):
        return value.strip()
    if isinstance(value, str) and value.lower() == "iso492":
        return "ISO 492 Normal"
    return f"{lo:+.3f}/{hi:+.3f}"


def advised_class(fit: dict[str, str | None], provenance: dict[str, Any] | None, made_is_hole: bool) -> str | None:
    """The class the made side's seat should hold: the joint's fit for that side, else the bought part's default."""
    side = "hole" if made_is_hole else "shaft"
    if fit.get(side):
        return fit[side]
    return bought_defaults(provenance).get("housing" if made_is_hole else "shaft")


def interference(hole: tuple[float, float], shaft: tuple[float, float]) -> tuple[float, float]:
    """The least and most interference (mm, on the diameter; negative is clearance) of a hole's and a shaft's
    deviations from the same nominal size."""
    return shaft[0] - hole[1], shaft[1] - hole[0]


# ------------------------------------------------------------------------ the made side


def process_tolerance(op: str) -> Any:
    """What an operation holds when its maker's data says nothing (``[process]``)."""
    value = data()["process"].get(op)
    if value is None:
        raise FitError(f"no tolerance for the operation {op!r}")
    return value


def tiers(maker_id: str | None, process: str, op: str) -> list[dict[str, Any]]:
    """What the maker holds for ``op`` of ``process``, tightest last: [{"name", "tolerance", "cost", "source"}].
    The first is its standard tolerance; later ones are options it offers (``cost``: "extra" when they cost more).
    A maker without data for it gets the generic process number."""
    from .makers import registry

    maker = registry.get(maker_id) if maker_id else None
    found = maker.tolerance_tiers(process, op) if maker is not None else []
    if found:
        return found
    return [{"name": "standard", "tolerance": process_tolerance(op), "cost": None, "source": "generic"}]


def second_op_maker(part_maker: str | None, kind: str, by: str | None = None) -> str:
    """Who does a second operation: ``by``, else the part's maker when it offers it, else Homegrown (decided with
    Faraz on 2026-12-10)."""
    from .makers import registry

    if by:
        return by
    maker = registry.get(part_maker) if part_maker else None
    if maker is not None and kind in maker.second_ops():
        return maker.id
    return "homegrown"


def maker_name(maker_id: str | None) -> str:
    from .makers import registry

    maker = registry.get(maker_id) if maker_id else None
    return maker.name if maker is not None else (maker_id or "a machine shop")


def nominal(d: float) -> float:
    """The nominal size a model's diameter stands for: the nearest 0.5 mm or 1/16 in within 0.1 mm (a press-fit
    part drawn a little oversize, an inch part), else the size to 0.01 mm."""
    best = min((round(d * 2) / 2, round(d / 1.5875) * 1.5875), key=lambda n: abs(n - d))
    return round(best, 4) if abs(best - d) <= 0.1 else round(d, 2)


def plan(d: float, cls: str, process: str, op: str, maker_id: str | None, *,
         second_op: dict[str, Any] | None = None, requested: str | None = None,
         no_ream: str | None = None, ream_with: str | None = None) -> dict[str, Any]:
    """How the made side's seat of size ``d`` holds ``cls``.

    ``op`` is the operation that makes it (fits.toml ``[process]``); ``second_op`` a ream or bore the part already
    has for it ({"kind", "by"}); ``requested`` a tolerance class the feature asks its maker for (``tol=``);
    ``no_ream`` why a reamer cannot take it to size (a tube's ID as drawn), ``ream_with`` the stock that can. The
    result: {"class", "lo", "hi", "band", "held" (bool), "how" (what holds it, or why not), "plans" (each a way to
    hold it, cheapest first), "cost" ("extra" when a maker's tighter option holds it)}."""
    lo, hi = limits(cls, d)
    need = hi - lo
    out: dict[str, Any] = {"class": cls, "d": d, "lo": lo, "hi": hi, "band": need, "op": op, "held": False,
                           "cost": None, "plans": []}
    standard, *options = tiers(maker_id, process, op)
    name = maker_name(maker_id)
    op_text = _op_text(op)
    if second_op is not None:
        kind = second_op["kind"]
        holds_ = data()["second_op"][kind]["holds"]
        by = maker_name(second_op.get("by"))
        if holds(holds_, cls, d):
            out.update(held=True, how=f"{op_text} by {name}, then {kind} to Ø{d:g} {cls} by {by}")
            return out
        out["how"] = f"a {kind} holds {holds_}, not {cls}"
    if holds(standard["tolerance"], cls, d):
        out.update(held=True, how=f"{op_text} by {name} holds {describe(standard['tolerance'])}")
        return out
    tighter = next((t for t in options if holds(t["tolerance"], cls, d)), None)
    if requested is not None and tighter is not None and holds(limits_tol(requested, d), cls, d):
        out.update(held=True, cost=tighter.get("cost"),
                   how=f"{name}'s {tighter['name']} tolerance {describe(tighter['tolerance'])}"
                       + (" (extra cost)" if tighter.get("cost") else ""))
        return out
    out.setdefault("how", f"{op_text} by {name} holds {describe(standard['tolerance'])}"
                   + (f"; {no_ream}" if no_ream else ""))
    plans: list[str] = []
    if tighter is not None:
        plans.append(f"ask {name} for {describe(tighter['tolerance'])} ({tighter['name']}"
                     + (", extra cost" if tighter.get("cost") else "") + f"): tol=\"{cls}\" on the feature")
    ream_by = maker_name(second_op_maker(maker_id, "ream"))
    if ream_with:
        plans.append(f"{ream_with}, then ream to Ø{d:g} {cls} ({ream_by})")
    elif not no_ream:
        plans.append(f"{op_text} to Ø{pilot(d):g}, then ream to Ø{d:g} {cls} ({ream_by})")
    bore_by = maker_name(second_op_maker(maker_id, "bore"))
    plans.append(f"bore to Ø{d:g} {cls} ({bore_by})")
    out["plans"] = plans
    return out


def limits_tol(cls: str, d: float) -> str:
    """A class's own grade as a process tolerance (``"H7"`` -> ``"IT7"``)."""
    return f"IT{parse_class(cls)[1]}"


_OPS = {"laser": "laser cut", "tube_laser": "laser cut", "tube_id": "the tube's ID as drawn", "drilled": "drill",
        "milled": "mill", "turned": "turn", "bored": "bore", "reamed": "ream", "printed": "print", "cast": "cast"}


def _op_text(op: str) -> str:
    return _OPS.get(op, op)


def range_text(d: float, lo: float, hi: float) -> str:
    return f"{d + lo:.3f}–{d + hi:.3f}"


def fmt_um(mm: float) -> str:
    return f"{mm * 1000:.0f} µm"


def isclose(a: float, b: float, tol: float = 0.02) -> bool:
    return math.isclose(a, b, abs_tol=tol)
