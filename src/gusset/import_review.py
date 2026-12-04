"""Made-STEP review data from the staged build, and exact edits for user-selected card options."""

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


def review(service, item: dict, meta: dict, confirmed: dict | None) -> dict | None:
    info = item.get("process_info") or {}
    if not info.get("imported"):
        return None
    prov = item["provenance"]
    kind, maker, material = (prov[k] for k in ("process", "maker", "material"))
    mk = registry.get(maker)
    with data.material_project(service.root):
        stock = _stock(service, prov, info)
        label, details = data.material(material)
    return {"process": kind, "maker": maker, "maker_name": mk.name if mk else maker, "material": material,
            "material_label": label or material, "material_code": (stock or {}).get("code") or details.get("code"),
            "material_status": ("confirmed" if confirmed == {"maker": maker, "material": material}
                                or meta.get("material_status") == "confirmed" else "suggested"),
            "reason": meta.get("reason", ""),
            "measurements": {k: info[k] for k in MEASUREMENTS.get(kind, ()) if k in info},
            "stock": stock, "not_checked": info["imported"].get("not_checked", [])}


def revise(service, name: str, option: dict) -> dict:
    """Stage the exact selected material or verified repair, leaving the STEP bytes untouched."""
    from .service import compact_finding

    with service._lock:
        plan = recipe(service, name)
        if plan is None:
            raise service._error(f"{name} is no longer an unmodified Gusset import recipe")
        if option["kind"] == "repair":
            plan.options = option["plan"]
        elif option["kind"] == "material":
            chosen = material_option(service, service.results[name], option["maker"], option["material"])
            if chosen is None or chosen["stock"] != option["stock"]:
                raise service._error(f"{name}: the selected material or stock is no longer available")
            plan.maker = chosen["maker"]
            plan.args["material"] = chosen["material"]
            if chosen["stock"] and "bar_diameter" in chosen["stock"]:
                plan.args["bar_diameter"] = chosen["stock"]["bar_diameter"]
        if option["kind"] == "confirm":
            # Keep the exact current declaration, including a manually chosen bar.
            service.regen([name])
        else:
            path = service.root / "parts" / f"{name}.py"
            with service.history.transaction(f"{name}: {option['label']}", kind="part") as tx:
                try:
                    tx.write(path, plan.source())
                    service.regen([name])
                    built = service.results.get(name) or {}
                    if not built.get("ok"):
                        raise service._error(f"{name} did not build: {built.get('error')}")
                    if option["kind"] == "repair" and (
                        built["metrics"] != option["metrics"]
                        or [f["message"] for f in built.get("dfm", []) if f["severity"] == "error"] != option["remaining"]
                    ):
                        raise service._error(f"{name}: the selected repair did not reproduce its preview")
                except Exception:
                    tx.rollback()
                    service.regen([name])
                    raise
        item = service.results[name]
        return {"part": name, "provenance": item["provenance"],
                "dfm": [compact_finding(f) for f in item.get("dfm", [])]}
