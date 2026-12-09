"""The stand-in for mcmaster-cli in tests (``GUSSET_MCMASTER_STANDIN``, served by
``gusset.vendors.mcmaster.StandinClient``): a JSON file of searches and items and the STEP file each item downloads.
Everything here is made up (part numbers, prices, specs); the STEP is the synthetic flanged bushing of
``step_fixtures``. No test reaches McMaster."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

BUSHING_SPECS = {"For Shaft Dia.": "8 mm", "OD": "12 mm", "Lg.": "10 mm", "Material": "Bronze", "group_1": "SAE 841"}
FLANGED = {
    "total": 2, "product_family": "Flanged Sleeve Bearings",
    "listings": [
        {"part_number": "12345A678", "specs": BUSHING_SPECS, "price_text": "$4.10", "package_quantity": 2,
         "url": "https://www.mcmaster.com/12345A678/"},
        {"part_number": "12345A679", "specs": {**BUSHING_SPECS, "Lg.": "12 mm"}, "price_text": "$4.35 Each",
         "url": "https://www.mcmaster.com/12345A679/"},
    ],
}


def _screws() -> dict:
    """A broad family for the spec filter chips: made-up socket head screws, in no size order (as McMaster lists)."""
    sizes = {"M3": ("0.5 mm", "2.5 mm", [6, 8, 10, 12, 16, 20, 25, 30, 35, 40]), "M10": ("1.5 mm", "8 mm", [20, 40]),
             "M2": ("0.4 mm", "1.5 mm", [4, 6, 8]), "M4": ("0.7 mm", "3 mm", [10, 12, 16]),
             "M2.5": ("0.45 mm", "2 mm", [6, 8, 10])}
    rows = []
    for thread, (pitch, drive, lengths) in sizes.items():
        for lg in lengths:
            materials = ["Black-Oxide Alloy Steel"] + (["18-8 Stainless Steel"] if thread == "M3" and lg in (8, 10) else [])
            for material in materials:
                n = len(rows) + 1
                rows.append({"part_number": f"11111A{100 + n}", "url": f"https://www.mcmaster.com/11111A{100 + n}/",
                             "price_text": f"${5 + n * 0.25:.2f}", "package_quantity": 100,
                             "specs": {"Thread Size": thread, "Lg.": f"{lg} mm",
                                       "Threading": "Partially Threaded" if lg >= 40 else "Fully Threaded",
                                       "Material": material, "Drive Size": drive, "Thread Pitch": pitch,
                                       "group_1": "DIN 912"}})
    return {"total": len(rows), "product_family": "Socket Head Screws", "listings": rows}


SCREWS = _screws()
DATA = {
    "searches": {
        "socket head screw": SCREWS,
        "flanged bushing": FLANGED,
        "sleeve bearing": FLANGED,  # the UI tests' searches
        "bearing 8 mm bore": FLANGED,
        # a broad search: McMaster lists its product families, no parts; a family shows its parts
        "bushing": {"total": 480, "listings": [], "families": [
            {"title": "Sleeve Bearings", "product_count": 320}, {"title": "Flanged Sleeve Bearings", "product_count": 120},
            {"title": "Thrust Bearings", "product_count": 40}], "by_family": {"flanged sleeve bearings": FLANGED}},
        "6215-2rs bearing 75 mm bore": {"total": 1, "product_family": "Ball Bearings", "listings": [
            {"part_number": "54321K215", "specs": {"Bearing Seal Type": "Sealed", "For Shaft Dia., mm": "75",
                                                   "For Housing ID, mm": "130", "Wd., mm": "25"},
             "price_text": "$61.20 Each", "url": "https://www.mcmaster.com/54321K215/"}]},
    },
    "items": {
        "12345A678": {"title": "Flanged Bushing, Bronze, 8 mm Shaft, 12 mm OD, 10 mm Long",
                      "specs": {"For Shaft Diameter": "8 mm", "OD": "12 mm", "Length": "10 mm", "Material": "Bronze"},
                      "price_text": "$4.10 per pack of 2",
                      "price_breaks": [{"quantity": "1-9 Packs", "price_text": "$4.10", "price": 4.10},
                                       {"quantity": "10 or more", "price_text": "$3.69", "price": 3.69}],
                      "step": "bushing.step"},
        "12345A679": {"title": "Flanged Bushing, Bronze, 8 mm Shaft, 12 mm OD, 12 mm Long", "price_text": "$4.35 Each",
                      "step": "bushing.step"},
        "54321K215": {"title": "Ball Bearing, Sealed, Trade Number 6215-2RS, for 75 mm Shaft Diameter",
                      "price_text": "$61.20 Each", "step": "bushing.step"},
        "99999Z999": {"title": "A part without CAD", "price_text": "$1.00 Each"},
    },
    # McMaster's bot check refuses these parts' price request (as it does at times): the part comes without a price
    "price_refused": ["12345A679"],
}


def write(folder: Path, step: Path | None) -> Path:
    """The stand-in's JSON (and the STEP beside it) in ``folder``; without ``step``, no searches or items."""
    folder.mkdir(parents=True, exist_ok=True)
    data = DATA if step is not None else {"searches": {}, "items": {}}
    if step is not None:
        shutil.copyfile(step, folder / "bushing.step")
    path = folder / "mcmaster.json"
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return path


def calls(path: Path) -> list[dict]:
    """What Gusset asked the stand-in (in any process)."""
    log = path.with_suffix(".calls.jsonl")
    if not log.is_file():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
