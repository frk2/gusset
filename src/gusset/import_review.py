"""Gusset's own data for the task agent's cards: the stock a part is cut from, the materials its maker offers that
fit it (the ready card's material choices) and, for a made STEP import, the measured values and Gusset's verified
corner repair as a part file the agent can offer as an option (``repair_options``)."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .makers import registry
from .part_import import render_part
from .processes import data

MEASUREMENTS = {
    "tube": ("profile", "size", "wall", "inside_diameter", "centerline_length", "cut_length", "bends", "operations"),
    "turned": ("max_diameter", "bores", "length", "bar_diameter"),
    "machined": ("stock", "setups", "holes"),
    "sheet_metal": ("measured_thickness", "flat_size", "bends"),
    "printed": (),
    "cast": (),
}


@dataclass
class Recipe:
    """Only Gusset's generated import recipe is eligible for a one-click rewrite.

    An agent-authored geometry edit must not be silently discarded by re-rendering the recipe.
    """

    name: str
    file: str
    maker: str
    cls: str
    args: dict[str, Any]
    description: str
    options: dict[str, Any] = field(default_factory=dict)
    orient: str | None = None

    def source(self) -> str:
        return render_part(self.name, self.file, self.maker, self.cls, self.args,
                           self.description, self.options, self.orient)


def recipe(service, name: str) -> Recipe | None:
    path = service.root / "parts" / f"{name}.py"
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        header = tree.body[2].value
        args = {k.arg: k.value for k in header.keywords}
        process = args["process"]
        imported = tree.body[3].value
        orient = ast.literal_eval(tree.body[4].value.args[0]) if len(tree.body) == 6 else None
        result = Recipe(name, ast.literal_eval(imported.args[0]), ast.literal_eval(args["by"]), process.func.id,
                        {k.arg: ast.literal_eval(k.value) for k in process.keywords},
                        ast.literal_eval(args["description"]),
                        {k.arg: ast.literal_eval(k.value) for k in imported.keywords}, orient)
        if Path(result.file).name == result.file and ast.dump(ast.parse(result.source())) == ast.dump(tree):
            return result
    except (AttributeError, OSError, IndexError, KeyError, SyntaxError, TypeError, ValueError):
        pass
    return None


def _stock(service, provenance: dict, info: dict) -> dict | None:
    kind = provenance["process"]
    if kind in ("tube", "sheet_metal"):
        row = service._stock_row(provenance, provenance["maker"]) or {}
        label = row.get("label") or info.get("gauge") or info.get("stock")
        if label:
            source = row.get("stock")
            code = data.material(source)[1].get("code") if source else None
            return {"id": row.get("id"), "label": label, "source": source, "code": code,
                    "bend_radii": [b["radius"] for b in row.get("bends", [])]}
        return None
    if kind == "turned" and (diameter := info.get("bar_diameter")):
        return {"label": f"Ø{diameter:g} mm bar", "bar_diameter": diameter}
    return None


def material_option(service, item: dict, maker: str, material: str) -> dict | None:
    """Resolve an offered material and its stock from Gusset's data, not the agent's prose."""
    with data.material_project(service.root):
        return _material_option(service, item, maker, material)


def _material_option(service, item: dict, maker: str, material: str) -> dict | None:
    prov, info = item["provenance"], item["process_info"]
    kind = prov["process"]
    mk = registry.get(maker)
    allowed = service.maker_settings().get("allowed")
    if mk is None or not mk.offers(kind) or (allowed is not None and mk.id not in allowed):
        return None
    canonical = data.material(material)[0]
    if not canonical or not any(row["name"] == canonical
                                for row in service.materials(query=canonical, process=kind, maker=mk.id)["materials"]):
        return None
    stock_info = {}
    if kind == "turned":
        bars = [b for b in data.bar_sizes(material) if b >= info["max_diameter"] - 1e-6]
        if not bars:
            return None
        stock_info["bar_diameter"] = min(bars)
    stock = _stock(service, {**prov, "maker": mk.id, "material": canonical}, stock_info)
    if kind in ("sheet_metal", "tube") and stock is None and mk.kind != "homegrown":
        return None
    return {"maker": mk.id, "maker_name": mk.name, "material": canonical, "stock": stock}


def stock_label(service, item: dict) -> str | None:
    """The stock row a part is cut from, in words ("1.25\" OD x 0.12\" wall · ST-1020"), when Gusset knows it."""
    prov, info = item.get("provenance") or {}, item.get("process_info") or {}
    if not prov.get("process") or not prov.get("maker"):
        return None
    with data.material_project(service.root):
        try:
            stock = _stock(service, prov, info)
        except Exception:  # noqa: BLE001 - no stock data: the card leaves it out
            return None
    if not stock:
        return None
    text = stock["label"]
    if stock.get("code"):
        text += f" · {stock['code']}"
    return text


def material_choices(service, item: dict) -> list[dict]:
    """Every material the part's maker offers for its process that fits the part (its stock: the same gauge or tube
    section, a bar big enough), the current one first; from Gusset's data, never the agent's prose."""
    prov = item.get("provenance") or {}
    kind, maker, current = prov.get("process"), prov.get("maker"), prov.get("material")
    if not kind or not maker:
        return []
    try:
        rows = service.materials(process=kind, maker=maker)["materials"]
    except Exception:  # noqa: BLE001 - a maker without data: no choices
        return []
    out = []
    with data.material_project(service.root):
        canonical = data.material(current)[0] or current
        for row in rows:
            try:
                chosen = _material_option(service, {"provenance": prov, "process_info": item.get("process_info") or {}},
                                          maker, row["name"])
            except Exception:  # noqa: BLE001 - a material whose stock cannot be read is not offered
                chosen = None
            if chosen is None and row["name"] != canonical:
                continue
            label = data.material(row["name"])[0] or row["name"]
            out.append({"material": row["name"], "label": label, "current": row["name"] == canonical,
                        **({"stock": chosen["stock"]["label"]} if chosen and chosen.get("stock") else {})})
    out.sort(key=lambda m: (not m["current"], m["material"].lower()))
    return out


def measurements(item: dict) -> dict:
    """The measured values of a made STEP import for its process (the part card shows them)."""
    info = item.get("process_info") or {}
    if not info.get("imported"):
        return {}
    kind = (item.get("provenance") or {}).get("process")
    return {k: info[k] for k in MEASUREMENTS.get(kind, ()) if k in info} | {
        "not_checked": info["imported"].get("not_checked", [])}


def repair_options(service, name: str) -> dict:
    """Gusset's verified local repair of an imported machined part's sharp internal corners: the whole part file
    with the repair (``round_corners``, and the extra setup it needs), what it changes and the DFM it leaves. The
    agent offers it as an option on the part's card; nothing is staged."""
    from .kernel.client import KernelError

    item = service.results.get(name) or {}
    plan = recipe(service, name)
    if plan is None or plan.cls != "Machined":
        return {"part": name, "repairs": [], "note": "only an unmodified machined STEP import has a verified repair"}
    if plan.options.get("round_corners"):
        return {"part": name, "repairs": [], "note": "its corners are already repaired"}
    import tempfile

    with tempfile.TemporaryDirectory(prefix="gusset-repair-") as folder:
        try:
            candidate = service.kernel.request("preview_import_repair", project=str(service.root), name=name,
                                               path=str(service.root / "parts" / plan.file), maker=plan.maker,
                                               args=plan.args, options=plan.options, baseline=item.get("dfm") or [],
                                               out=folder)
        except KernelError as exc:
            return {"part": name, "repairs": [], "note": f"no verified repair: {exc}"}
    if not candidate:
        return {"part": name, "repairs": [], "note": "no verified repair fits this part"}
    plan.options = candidate["options"]
    return {"part": name, "repairs": [{"label": "Round the sharp corners", "what": candidate["what"],
                                       "why": candidate["why"], "added_volume": candidate["added_volume"],
                                       "remaining_errors": candidate["remaining"], "code": plan.source()}],
            "note": "Offer it with show_part_options as one option (its code); Gusset builds and previews it."}
