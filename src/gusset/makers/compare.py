"""Compare makers for a process and material, before or after there is geometry.

``evaluate`` reads one maker's data for a part's process, material and stock (a sheet thickness, a
tube profile, a print technology) and says whether it can make it, with its tooling for the gauge,
lead time, how a price is had, whether it ships to the project's country and the published import
duty. ``compare`` does it for every maker (or the project's allowed ones), best first. A built
part is compared by building it at each maker (``ProjectService.compare_makers``), which adds each
maker's real DFM counts to these rows. Plain Python: no build123d.
"""

from __future__ import annotations

from typing import Any

from ..processes import data
from . import registry
from .base import PROCESS_MACHINES, Maker, MakerError

VERDICTS = ("ok", "check", "no")  # makes it | makes it with a warning or unknowns | cannot


def _r(v: Any, nd: int = 3) -> Any:
    return round(float(v), nd) if isinstance(v, (int, float)) and not isinstance(v, bool) else v


def evaluate(maker: Maker, process: str, material: str, *, thickness: float | None = None,
             profile: str | None = None, size: Any = None, wall: float | None = None,
             technology: str | None = None, ship_to: str | None = None) -> dict[str, Any]:
    """One maker's row for a part's process and material (see the module docstring)."""
    row: dict[str, Any] = {"maker": maker.id, "name": maker.name, "kind": maker.kind, "quote": maker.quote,
                           "lead_time": maker.lead_time, "location": maker.location, "notes": []}
    problems: list[str] = []
    cautions: list[str] = []
    if not maker.offers(process):
        row.update(verdict="no", reason=f"{maker.name} does not make {process.replace('_', ' ')} parts")
        return row
    canonical, info = data.material(material)
    fam = info.get("family")
    row["material"] = canonical or material

    if maker.kind == "homegrown":
        try:
            machines = maker.machines_for(process)
        except MakerError as e:
            machines, problems = [], [str(e)]
        if not machines and not problems:
            kinds = " or ".join(PROCESS_MACHINES.get(process, ()))
            problems.append(f"your shop has no {kinds}")
        row["machines"] = [m.get("name", m["id"]) for m in machines]
        if process == "printed" and technology and machines and not maker.printer(technology):
            problems.append(f"no {technology} printer in your shop")
    elif process in ("sheet_metal", "tube"):
        if data.maker_stock_source(maker.id).get("missing"):
            cautions.append(f"{maker.name}: catalog not downloaded yet (Settings ▸ Manufacturers ▸ Refresh)")
        elif process == "sheet_metal" and thickness is not None:
            lim = data.sheet_limits(material, thickness, maker.id)
            g = lim["gauge"]
            if g is not None:
                row["stock"] = g.get("label") or f"{_r(g['t'])} mm"
                row["tooling"] = {"radius": _r(lim["min_radius"]), "k": _r(lim["k_factor"]),
                                  "min_flange": _r(lim["min_flange"]), "hole_to_bend": _r(lim["hole_to_bend"]),
                                  "bendable": lim["bendable"]}
                for key in ("max_angle", "max_bend_length", "max_blank"):
                    if lim.get(key):
                        row["tooling"][key] = lim[key]
                if not lim["bendable"]:
                    cautions.append("flat only: this gauge is not bent")
                if g.get("estimated"):
                    cautions.append("tooling for this gauge is estimated by the maker")
            elif lim["gauges"]:
                near = sorted(lim["gauges"], key=lambda t: abs(t - thickness))[:2]
                problems.append(f"no {_r(thickness)} mm {canonical or material} (has "
                                f"{', '.join(str(_r(t, 2)) for t in sorted(near))} mm)")
                row["nearest"] = [_r(t) for t in sorted(near)]
            else:
                problems.append(f"stocks no {canonical or material} sheet")
        elif process == "tube" and profile and size is not None and wall is not None:
            st = data.tube_stock(material, profile, size, wall, maker.id)
            if st["row"] is not None:
                row["stock"] = st["row"].get("label")
                row["tooling"] = {"bend_radii": [_r(b["radius"]) for b in st["row"].get("bends") or []]}
                if maker.limits("tube").get("bending") is False:
                    cautions.append("straight tube only (no bending)")
            elif st["all"]:
                problems.append(f"no {data.tube_label(profile, size, wall)} {canonical or material} {profile} tube")
            else:
                problems.append(f"stocks no {canonical or material} tube")
    else:
        allowed = maker.materials(process)
        if process == "printed":
            techs = maker.technologies()
            if technology and technology not in techs:
                problems.append(f"does not print {technology} (prints {', '.join(techs)})")
            tech = techs.get(technology or "", {})
            allowed = tech.get("materials") if tech else allowed
            if tech.get("volume"):
                row["build_volume"] = tech["volume"]
        if allowed is not None:
            names = {data.material(a)[0] or a for a in allowed}
            if (canonical or material) not in names:
                problems.append(f"does not offer {canonical or material} (offers {', '.join(allowed)})")
        lim = maker.limits(process)
        if lim.get("envelope"):
            row["envelope"] = lim["envelope"]

    duty = maker.duty(process, fam) if (ship_to or "US") == "US" else None
    if duty:
        row["duty"] = duty
        cautions.append(f"+{round(duty * 100)} % US import duty on {fam}")
    ships = maker.ships(ship_to)
    if ships is False:
        problems.append(f"does not ship to {ship_to}")
    row["ships"] = ships
    if maker.account:
        row["account"] = maker.account
    row["notes"] = problems + cautions
    row["verdict"] = "no" if problems else ("check" if cautions else "ok")
    return row


def compare(process: str, material: str, *, allowed: list[str] | None = None, **kw: Any) -> list[dict[str, Any]]:
    """Every non-reference maker's row (or the ``allowed`` ones'), best first: those that make it,
    then those with something to check, then those that cannot; ties keep the registry's order."""
    rows = []
    for i, m in enumerate(registry.makers().values()):
        if not m.processes or (allowed is not None and m.id not in allowed):
            continue
        r = evaluate(m, process, material, **kw)
        r["_order"] = i
        rows.append(r)
    rows.sort(key=lambda r: (VERDICTS.index(r["verdict"]), "does not make" in (r.get("reason") or ""),
                             r["kind"] == "homegrown", r["_order"]))
    for r in rows:
        r.pop("_order", None)
    return rows


def default_maker(process: str, material: str | None = None, settings: dict[str, Any] | None = None,
                  **kw: Any) -> str | None:
    """The maker a tool uses when none is named: the project's default for the process, else the first
    maker (of the allowed ones) that makes it with this material, else the first that makes the process."""
    settings = settings or {}
    allowed = settings.get("allowed")
    dflt = (settings.get("default") or {}).get(process)
    if dflt and (allowed is None or dflt in allowed):
        return dflt
    if material:
        rows = compare(process, material, allowed=allowed, ship_to=settings.get("ship_to"), **kw)
        for r in rows:
            if r["verdict"] != "no":
                return r["maker"]
    for m in registry.for_process(process):
        if allowed is None or m.id in allowed:
            return m.id
    return None
