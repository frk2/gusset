"""Offline search over the catalog index by text and parameters.

``search("deep groove bearing 10 mm bore sealed")``, ``search("M4 x 12 socket head")``,
``search("nema 17")``. The query is read for structured parameters (a thread ``M4``, a length
``x 12``, ``10 mm bore``, ``26 mm OD``, ``NEMA 17``, ``5 mm shaft``, a designation such as
``6000-2RS``, ``608`` or ``CLS-M4-1``) and for words; every entry is scored on both and the
best come first, with the size, specs and order term. Pure Python, no network.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .index import Entry, catalog_data, entries

STOP = {"a", "an", "the", "for", "with", "and", "or", "of", "to", "in", "on", "mm", "x", "by", "me", "some", "one",
        "put", "add", "this", "that", "need", "i", "want", "please", "into", "onto", "inch", "in.", "metric", "size",
        "long", "length", "diameter", "dia", "id", "od", "bore", "wide", "width"}

# words that name a category (singular forms), in the order they are tried
CATEGORY_WORDS = {
    "bearing": "bearing", "bearings": "bearing",
    "screw": "screw", "screws": "screw", "bolt": "screw", "bolts": "screw", "shcs": "screw", "bhcs": "screw",
    "fhcs": "screw",
    "setscrew": "set_screw", "grub": "set_screw",
    "nut": "nut", "nuts": "nut",
    "washer": "washer", "washers": "washer",
    "insert": "insert", "inserts": "insert",
    "motor": "motor", "stepper": "motor", "nema": "motor",
    "extrusion": "extrusion", "profile": "extrusion", "rail": "extrusion", "vslot": "extrusion", "tslot": "extrusion",
    "shaft": "shaft", "rod": "shaft", "axle": "shaft",
    "coupler": "coupler", "coupling": "coupler",
    "collar": "collar",
    "gear": "gear", "pinion": "gear",
    "sprocket": "sprocket",
    "oring": "o_ring", "o-ring": "o_ring", "seal": "o_ring",
    "circlip": "retaining_ring", "snap": "retaining_ring", "retaining": "retaining_ring",
    "key": "shaft_key", "keyway": "shaft_key",
    "pipe": "pipe",
    "flange": "flange",
    "thread": "thread",
    "bushing": "bushing", "spacer": "bushing",
    "pem": "pem", "clinch": "pem", "self-clinching": "pem",
}
SEAL_WORDS = {"2rs": "2RS", "rs": "2RS", "sealed": "2RS", "seal": "2RS", "rubber": "2RS", "2z": "2Z", "zz": "2Z",
              "shielded": "2Z", "shield": "2Z", "open": "open"}
NUM = r"(\d+(?:\.\d+)?)"


@dataclass
class Query:
    text: str
    words: list[str] = field(default_factory=list)
    numbers: list[float] = field(default_factory=list)
    thread: str | None = None
    length: float | None = None
    bore: float | None = None
    od: float | None = None
    width: float | None = None
    shaft: float | None = None
    nema: int | None = None
    seal: str | None = None
    designations: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)


def _f(s: str) -> float:
    return float(s)


def parse(text: str) -> Query:
    t = text.lower().replace("×", "x").replace("ø", " ").replace("⌀", " ")
    q = Query(text=text)
    m = re.search(r"\bm(\d+(?:\.\d+)?)(?:\s*[-x]\s*(\d+(?:\.\d+)?))?\b", t)
    if m:
        q.thread = f"M{m.group(1).rstrip('0').rstrip('.') if '.' in m.group(1) else m.group(1)}"
        if m.group(2) is not None and "x" in t[m.start():m.end()]:
            q.length = _f(m.group(2))
    m = re.search(r"\bm\d+(?:\.\d+)?\s*x\s*" + NUM, t)
    if m:
        q.length = _f(m.group(1))
    for pat, key in ((NUM + r"\s*mm\s*(?:bore|id|inner)", "bore"), (r"\bbore\s*(?:of\s*)?" + NUM, "bore"),
                     (NUM + r"\s*mm\s*(?:od|outer|outside)", "od"), (r"\bod\s*" + NUM, "od"),
                     (NUM + r"\s*mm\s*(?:wide|width|thick)", "width"),
                     (NUM + r"\s*mm\s*(?:shaft|rod|axle)", "shaft"), (r"\b(?:shaft|rod|axle)\s*(?:of\s*)?" + NUM + r"\s*mm", "shaft"),
                     (NUM + r"\s*mm\s*(?:long|length)", "length"),
                     (r"\blength\s*" + NUM, "length")):
        m = re.search(pat, t)
        if m and getattr(q, key) is None:
            setattr(q, key, _f(m.group(1)))
    m = re.search(r"\bnema\s*-?\s*(\d{2})\b", t)
    if m:
        q.nema = int(m.group(1))
    for w in re.findall(r"[a-z0-9][a-z0-9./\-]*", t):
        w = w.strip(".-/")
        if not w:
            continue
        if w in SEAL_WORDS and q.seal is None:
            q.seal = SEAL_WORDS[w]
        if re.fullmatch(NUM, w):
            q.numbers.append(_f(w))
        if w not in SEAL_WORDS and (re.search(r"\d", w) and len(w) >= 3 or re.fullmatch(r"[a-z]{2,4}-m\d+(?:-\d+)?", w)):
            q.designations.append(w)
            dm = re.fullmatch(r"(\d{3,5})-?(2rs|2z|zz|rs)", w)
            if dm:
                q.designations.append(dm.group(1))
                q.seal = SEAL_WORDS[dm.group(2)]
        if w in CATEGORY_WORDS:
            cat = CATEGORY_WORDS[w]
            if w == "seal" and ("bearing" in t):
                continue
            if cat not in q.categories:
                q.categories.append(cat)
        if w not in STOP and not re.fullmatch(NUM, w):
            q.words.append(w)
    if re.search(r"\bset\s*screw|\bgrub\s*screw", t):
        q.categories = [c for c in q.categories if c != "screw"] + ["set_screw"]
    if re.search(r"\bo[\s-]?rings?\b", t) and "o_ring" not in q.categories:
        q.categories.append("o_ring")
    if re.search(r"\bheat[\s-]?set\b", t) and "insert" not in q.categories:
        q.categories.append("insert")
    if re.search(r"\b(2020|2040|3030|4040|20x20|20x40|40x40)\b", t) and "extrusion" not in q.categories:
        q.categories.append("extrusion")
    return q


def _close(a: float | None, b: Any, tol: float = 0.01) -> bool:
    return a is not None and isinstance(b, (int, float)) and abs(a - float(b)) <= tol


def _bag(e: Entry) -> tuple[set[str], str]:
    fam = e.fam
    text = " ".join([fam["title"], " ".join(fam.get("keywords", [])), e.label, e.size, e.description(), fam["category"],
                     str(e.extra.get("base", ""))]).lower()
    return set(re.findall(r"[a-z0-9][a-z0-9./\-]*", text)), text


def _series_bonus(base: str) -> float:
    order = catalog_data()["ranking"]["bearing_series"]
    digits = re.sub(r"[^0-9A-Z/]", "", base.upper())
    for i, prefix in enumerate(order):
        if digits.startswith(prefix) and (len(digits) - len(prefix) in (1, 2) or prefix in ("6", "7", "3")):
            return 2.0 * (len(order) - i) / len(order)
    return 0.0


def _designation_types(q: Query) -> list[list[str]]:
    rules = catalog_data()["ranking"].get("designations", [])
    out = []
    for d in q.designations:
        head = re.sub(r"-?(2rs|2z|zz|rs)$", "", d)
        for rule in rules:
            if re.fullmatch(rule["pattern"], head):
                out.append(rule["families"])
                break
    return out[:1]


def unmatched(e: Entry, q: Query, why: list[str]) -> list[str]:
    """What the query asked for that this entry does not have (a designation, a bore, a thread)."""
    out = []
    hits = " ".join(why).lower()
    numeric = {v for v in (q.length, q.bore, q.od, q.width, q.shaft) if v is not None}
    named = [d for d in q.designations
             if not re.fullmatch(r"\d+(\.\d+)?mm|m\d+(\.\d+)?(x\d+(\.\d+)?)?|\d{2}x\d{2}", d)
             and not (re.fullmatch(r"\d+(\.\d+)?", d) and (float(d) in numeric or len(d) < 3))]
    if named and not any(f"designation {d}" in hits for d in named):
        out.append("designation " + ", ".join(named))
    for key, label in (("bore", "bore"), ("od", "OD"), ("shaft", "shaft")):
        v = getattr(q, key)
        if v is not None and f"{label.lower()} {v:g}" not in hits:
            out.append(f"{label} {v:g} mm")
    if q.thread and q.thread.lower() not in hits:
        out.append(q.thread)
    if q.nema is not None and f"nema {q.nema}" not in hits:
        out.append(f"NEMA {q.nema}")
    if q.categories and e.category not in q.categories:
        out.append(q.categories[-1].replace("_", " "))
    return out


def score(e: Entry, q: Query) -> tuple[float, dict[str, Any], list[str]]:
    """(score, the choices the query implies, why)."""
    words, text = _bag(e)
    s = 0.0
    why: list[str] = []
    choices: dict[str, Any] = {}
    cat = e.category
    specs = e.specs
    # categories: the query's last category noun is the head ("shaft coupler" is a coupler)
    if q.categories:
        cats = set(q.categories)
        if cat in cats or (cat == "set_screw" and "screw" in cats and "set_screw" not in cats and False):
            s += 6 + (6 if cat == q.categories[-1] else 0)
            why.append(cat)
        else:
            s -= 12
    # words and phrases
    for kw in e.fam.get("keywords", []):
        if " " in kw and kw in q.text.lower():
            s += 4
    for w in q.words:
        if w in words:
            s += 2.5
        elif len(w) >= 4 and any(x.startswith(w) for x in words):
            s += 1
    # designations: 6000, 608, 6000-2rs, 2020, cls-m4-1, 012
    base = str(e.extra.get("base", "")).lower()
    names = {e.size.lower(), e.label.lower(), base, base.split(" ")[0]} - {""}
    for d in q.designations:
        if d in names or d.replace("-", "") in {n.replace("-", "") for n in names}:
            s += 16
            why.append(f"designation {d}")
    # a bearing designation names its type: 6205 is a deep groove bearing, 7201 an angular contact one
    if cat == "bearing":
        for fams in _designation_types(q):
            s += 8 if e.family in fams else -8
    # thread
    if q.thread:
        if specs.get("thread"):
            if specs["thread"].lower() == q.thread.lower():
                s += 10
                why.append(q.thread)
            else:
                s -= 10
        elif cat in ("screw", "nut", "washer", "insert", "set_screw", "pem"):
            s -= 4
    # length (a choice for screws, keys, extrusions, shafts)
    if q.length is not None and "length" in e.variable:
        allowed = e.variable["length"]
        if any(_close(q.length, a) for a in allowed) or cat in ("extrusion", "shaft", "pipe", "thread"):
            choices["length"] = int(q.length) if q.length.is_integer() else q.length
            s += 4
            why.append(f"length {q.length:g}")
        else:
            s -= 3
    # bore, OD, width, shaft diameter
    bores = [specs.get(k) for k in ("bore", "bore_a", "bore_b", "id", "shaft", "diameter") if specs.get(k) is not None]
    for want, have, label, weight in ((q.bore, bores, "bore", 1.0), (q.shaft, bores + [specs.get("shaft")], "shaft", 1.0),
                                      (q.od, [specs.get("od")], "OD", 0.4), (q.width, [specs.get("width")], "width", 0.4)):
        if want is None:
            continue
        have = [h for h in have if isinstance(h, (int, float))]
        if not have:
            s -= 3
            continue
        best = min(abs(want - float(h)) for h in have)
        if best < 0.01:
            s += 10
            why.append(f"{label} {want:g}")
        else:
            # the nearest size first, however far: a bore of 50 beats 10 when 75 was asked
            s -= min(10.0, 2.5 * best) + weight * max(0.0, best - 4.0)
    if q.nema is not None:
        if specs.get("frame") == q.nema:
            s += 14
            why.append(f"NEMA {q.nema}")
        elif cat == "motor":
            s -= 10
    # bare numbers that match a spec (8 -> an 8 mm shaft or bore, 17 -> a NEMA frame)
    used = {q.length, q.bore, q.od, q.width, q.shaft, float(q.nema) if q.nema else None}
    nums = [n for n in q.numbers if n not in used]
    for n in nums:
        vals = [v for k, v in specs.items() if isinstance(v, (int, float)) and k not in ("mass_kg", "speed_limit_rpm",
                                                                                        "load_dynamic_kn", "load_static_kn")]
        if any(_close(n, v) for v in vals):
            s += 2
    # seals
    if q.seal and "seal" in e.variable:
        choices["seal"] = q.seal
        s += 2
    elif q.seal == "2RS" and cat == "bearing":
        s -= 1  # sealed asked for, this family has no seals
    if e.popular:
        s += 1.5
    s += float(e.fam.get("rank", 0.0))
    if cat == "bearing" and e.extra.get("base"):
        s += _series_bonus(str(e.extra["base"]))
    del text
    return s, choices, why


def search(query: str, category: str | None = None, limit: int | None = None) -> list[dict[str, Any]]:
    """Ranked entries for a query (and optionally one category): each with id, title, size,
    description, specs, the order term, its choices and why it matched."""
    q = parse(query or "")
    limit = int(limit or catalog_data()["ranking"]["limit"])
    scored = []
    for e in entries():
        if category and e.category != category and e.family != category:
            continue
        sc, choices, why = score(e, q)
        if sc <= 0 and not (q.categories and e.category in q.categories):
            continue  # the asked-for category stays listed, nearest first, however far
        scored.append((sc, e, choices, why))
    scored.sort(key=lambda r: (-r[0], r[1].family, r[1].size))
    out = []
    for sc, e, choices, why in scored[:limit]:
        try:
            row = e.summary(choices)
        except ValueError:
            row = e.summary()
            choices = {}
        row["score"] = round(sc, 2)
        row["choices_used"] = choices
        row["matched"] = why
        missing = unmatched(e, q, why)
        if missing:
            row["unmatched"] = missing
        gap = size_gap(e, q)
        if gap:
            row["far"] = gap
        out.append(row)
    return out


FAR = 0.15  # a stated size more than 15 % (and 2 mm) from the entry's is "nothing close"


def size_gap(e: Entry, q: Query) -> str | None:
    """When the query states a size (bore, shaft, OD) and this entry is nowhere near it, what
    was asked and what is nearest: "bore 75 mm (the nearest here is 50 mm)"."""
    specs = e.specs
    for want, keys, label in ((q.bore, ("bore", "bore_a", "bore_b", "id", "shaft", "diameter"), "bore"),
                              (q.shaft, ("bore", "bore_a", "bore_b", "shaft", "diameter"), "shaft"),
                              (q.od, ("od",), "OD")):
        if want is None:
            continue
        have = [float(specs[k]) for k in keys if isinstance(specs.get(k), (int, float))]
        if not have:
            continue
        near = min(have, key=lambda h: abs(h - want))
        if abs(near - want) > max(2.0, FAR * want):
            return f"{label} {want:g} mm (the nearest here is {near:g} mm)"
    return None


def describe_query(query: str) -> dict[str, Any]:
    q = parse(query)
    return {k: v for k, v in q.__dict__.items() if v not in (None, [], "") and k != "text"}
