"""The built-in catalog's offline index: one entry per family and size.

Pure Python (no build123d), so the UI, the agent tools and the search use it in any process.
Families and Gusset's dimension tables come from ``data/catalog.toml``; bd_warehouse's sizes and
specs from ``data/catalog_index.json`` (``scripts/catalog_index.py``). An entry knows how to
write its ``component.toml``: provenance (vendor "library", cad_origin "parametric"), the
``[library]`` table (generator, size, params, family, order_as) and a ``[spec]`` table.
"""

from __future__ import annotations

import datetime as dt
import functools
import json
import re
import string
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from typing import Any

SEAL_TEXT = {"2RS": "rubber sealed both sides (2RS)", "2Z": "metal shields both sides (2Z)", "open": "open"}


class CatalogError(ValueError):
    pass


@functools.cache
def catalog_data() -> dict[str, Any]:
    text = resources.files("gusset.data").joinpath("catalog.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)


@functools.cache
def _bd_index() -> dict[str, Any]:
    text = resources.files("gusset.data").joinpath("catalog_index.json").read_text(encoding="utf-8")
    return json.loads(text)


def families() -> dict[str, dict[str, Any]]:
    return {f["id"]: f for f in catalog_data()["family"]}


def family_for_generator(generator: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The family a ``[library] generator`` belongs to (the D-cut shaft shares the round shaft's
    generator; its params tell them apart)."""
    found = [f for f in catalog_data()["family"] if f["generator"] == generator]
    if len(found) > 1 and params is not None:
        for f in found:
            if all(params.get(k) == v for k, v in (f.get("params") or {}).items()):
                return f
    return found[0] if found else None


class _Fmt(string.Formatter):
    """str.format that leaves unknown fields empty and formats None as ''."""

    def get_value(self, key, args, kwargs):
        return kwargs.get(key, "")

    def format_field(self, value, format_spec):
        if value in (None, ""):
            return ""
        try:
            return super().format_field(value, format_spec)
        except (ValueError, TypeError):
            return str(value)


def fmt(template: str, values: dict[str, Any]) -> str:
    return re.sub(r"\s+", " ", _Fmt().format(template, **values)).strip()


def _g(v: float) -> str:
    return f"{v:g}"


@dataclass
class Entry:
    """One size of one family. ``variable`` are the choices made at drop-in time (a screw's
    length, a bearing's seals) with their defaults."""

    family: str
    size: str
    label: str
    specs: dict[str, Any]
    popular: bool = False
    variable: dict[str, list[Any]] = field(default_factory=dict)
    defaults: dict[str, Any] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)  # generator params beyond the family's
    extra: dict[str, Any] = field(default_factory=dict)  # template fields that are not specs
    hidden: bool = False  # resolvable by id (existing components) but left out of search

    @property
    def id(self) -> str:
        return f"{self.family}/{self.size}"

    @property
    def fam(self) -> dict[str, Any]:
        return families()[self.family]

    @property
    def category(self) -> str:
        return self.fam["category"]

    @property
    def generator(self) -> str:
        return self.fam["generator"]

    def choose(self, choices: dict[str, Any] | None = None) -> dict[str, Any]:
        """The variable values: the defaults, overridden by ``choices`` (checked)."""
        out = dict(self.defaults)
        for k, v in (choices or {}).items():
            if k not in self.variable:
                if k in self.defaults:
                    out[k] = v
                    continue
                raise CatalogError(f"{self.id}: {k!r} is not a choice; choices: {', '.join(self.variable) or 'none'}")
            allowed = self.variable[k]
            if k == "length" and isinstance(v, (int, float)):
                if not any(abs(float(v) - float(a)) < 1e-6 for a in allowed):
                    if self.fam.get("any_length") or self.category in ("extrusion", "shaft", "pipe"):
                        if not 1 <= float(v) <= 6000:
                            raise CatalogError(f"{self.id}: length must be 1..6000 mm")
                    else:
                        raise CatalogError(f"{self.id}: length {v:g} is not a stock length; stock lengths: "
                                           + ", ".join(_g(a) for a in allowed))
                v = int(v) if float(v).is_integer() else float(v)
            elif v not in allowed:
                raise CatalogError(f"{self.id}: {k} must be one of {', '.join(map(str, allowed))}")
            out[k] = v
        return out

    def values(self, choices: dict[str, Any] | None = None) -> dict[str, Any]:
        """Every field the family's templates use."""
        chosen = self.choose(choices)
        vals: dict[str, Any] = {"size": self.size, **self.extra, **self.specs, **chosen}
        if "seal" in chosen:
            vals["seal_suffix"] = "" if chosen["seal"] == "open" else f"-{chosen['seal']}"
            vals["seal_text"] = SEAL_TEXT.get(chosen["seal"], chosen["seal"])
        for k, v in list(vals.items()):
            if isinstance(v, float) and v.is_integer():
                vals[k] = int(v)
        return vals

    def title(self, choices: dict[str, Any] | None = None) -> str:
        return fmt(self.fam["label"], self.values(choices))

    def description(self, choices: dict[str, Any] | None = None) -> str:
        return fmt(self.fam["description"], self.values(choices))

    def order_search(self, choices: dict[str, Any] | None = None) -> str:
        return fmt(self.fam["order"], self.values(choices))

    def generator_params(self, choices: dict[str, Any] | None = None) -> dict[str, Any]:
        """The params the generator is called with (the family's, the entry's, the length)."""
        chosen = self.choose(choices)
        out = {**(self.fam.get("params") or {}), **self.params}
        for k in self.fam.get("param_options") or ():
            if k in chosen:
                out[k] = chosen[k]
        if "length" in chosen:
            out["length"] = chosen["length"]
        return out

    def spec_table(self, choices: dict[str, Any] | None = None) -> dict[str, Any]:
        chosen = self.choose(choices)
        spec = {k: v for k, v in self.specs.items() if k not in ("lengths",) and v not in (None, "")}
        if "length" in chosen:
            spec["length"] = chosen["length"]
        return spec

    def component_name(self, choices: dict[str, Any] | None = None) -> str:
        """A folder name for the component, e.g. ``bearing_6000_2rs``, ``shcs_m4x12``."""
        base = {"bearing": "bearing", "motor": "stepper", "extrusion": "rail", "shaft": "shaft",
                "coupler": "coupler"}.get(self.category, self.family)
        text = f"{base}_{self.title(choices)}".lower().replace(" mm", "")
        text = text.replace(" x ", "x").replace("/", "_").replace(".", "_")
        text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
        text = re.sub(r"_+", "_", text)
        if not text[0].isalpha():
            text = "c_" + text
        return text[:60]

    def summary(self, choices: dict[str, Any] | None = None) -> dict[str, Any]:
        """What search results and the agent see."""
        fam = self.fam
        out = {"id": self.id, "family": self.family, "category": fam["category"], "title": self.title(choices),
               "family_title": fam["title"], "size": self.size, "description": self.description(choices),
               "specs": self.spec_table(choices), "order_as": {"vendor": "mcmaster", "search": self.order_search(choices)},
               "source": fam["source"], "generator": fam["generator"], "mount": fam.get("mount")}
        if self.variable:
            out["choices"] = {k: v for k, v in self.variable.items()}
            out["defaults"] = dict(self.defaults)
        if fam.get("note"):
            out["note"] = fam["note"]
        return out

    def component_toml(self, choices: dict[str, Any] | None = None, retrieved: str | None = None) -> str:
        """The ``component.toml`` of this entry as a bought library component."""
        today = retrieved or dt.date.today().isoformat()
        params = self.generator_params(choices)
        chosen = self.choose(choices)
        options = {k: v for k, v in chosen.items() if k != "length"}
        lines = ["[source]", 'kind = "bought"', 'vendor = "library"', f"description = {_q(self.description(choices))}",
                 'cad_origin = "parametric"', f'retrieved = "{today}"', "", "[library]",
                 f"generator = {_q(self.generator)}", f"size = {_q(self.size)}", f"family = {_q(self.family)}"]
        if params:
            lines.append(f"params = {_inline(params)}")
        if options:
            lines.append(f"options = {_inline(options)}")
        lines.append(f"order_as = {_inline({'vendor': 'mcmaster', 'search': self.order_search(choices)})}")
        spec = self.spec_table(choices)
        if spec:
            lines += ["", "[spec]"] + [f"{k} = {_value(v)}" for k, v in spec.items()]
        return "\n".join(lines) + "\n"


def _q(s: str) -> str:
    return json.dumps(str(s), ensure_ascii=False)


def _value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return _inline(v)
    return _q(v)


def _inline(d: dict[str, Any]) -> str:
    return "{ " + ", ".join(f"{k} = {_value(v)}" for k, v in d.items()) + " }"


# --------------------------------------------------------------------------- building the index


def _bd_entries(fam: dict[str, Any]) -> list[Entry]:
    rows = _bd_index()["families"].get(fam["id"], [])
    out = []
    cat = fam["category"]
    for row in rows:
        specs = dict(row["specs"])
        variable: dict[str, list[Any]] = {}
        defaults: dict[str, Any] = {}
        extra: dict[str, Any] = {}
        if "base" in row:
            extra["base"] = row["base"]
        if "lengths" in specs:
            lengths = specs["lengths"]
            variable["length"] = lengths
            want = fam.get("default_length", lengths[0])
            defaults["length"] = min(lengths, key=lambda v: (abs(v - want), v))
        for k, choices in (fam.get("options") or {}).items():
            variable[k] = list(choices)
            defaults[k] = choices[0]
        if cat == "insert":
            extra["length"] = specs.get("length")
        params: dict[str, Any] = {}
        if cat == "shaft_key":
            specs.pop("lengths", None)
        out.append(Entry(family=fam["id"], size=row["size"], label="", specs=specs, popular=row.get("popular", False),
                         variable=variable, defaults=defaults, params=params, extra=extra))
    return out


def _inline_entries(fam: dict[str, Any]) -> list[Entry]:
    out = []
    for row in fam["sizes"]:
        size = row["size"]
        specs = {k: v for k, v in row.items() if k not in ("size", "popular")}
        params: dict[str, Any] = {}
        variable: dict[str, list[Any]] = {}
        defaults: dict[str, Any] = {}
        fid = fam["id"]
        if fid == "spur_gear":
            params = {"module": row["module"], "tooth_count": row["teeth"], "pressure_angle": 20,
                      "thickness": row["width"]}
            specs["od"] = round(row["module"] * (row["teeth"] + 2), 3)
            specs["pitch_diameter"] = round(row["module"] * row["teeth"], 3)
        elif fid == "sprocket":
            params = {"num_teeth": row["teeth"], "chain_pitch": row["pitch"], "roller_diameter": row["roller"],
                      "thickness": row["thickness"], "bore_diameter": row["bore"]}
        elif fid == "eccentric_bushing":
            params = {"bore_diameter": row["bore"], "body_diameter": row["body"], "body_length": row["length"],
                      "flange_height": row["flange"], "hex_size": row["hex"], "eccentricity": row["eccentricity"]}
        elif fid == "iso_thread":
            params = {"major_diameter": row["major"], "pitch": row["pitch"], "external": True}
        if fam.get("default_length"):
            variable["length"] = [fam["default_length"]]
            defaults["length"] = fam["default_length"]
        out.append(Entry(family=fid, size=size, label="", specs=specs, params=params, variable=variable,
                         defaults=defaults, popular=bool(row.get("popular")),
                         extra={k: v for k, v in row.items() if k not in ("size", "popular")}))
    return out


def _table_entries(fam: dict[str, Any]) -> list[Entry]:
    data = catalog_data()
    table = fam["table"]
    fid = fam["id"]
    out = []
    if table == "nema":
        for frame, row in data["nema"].items():
            for length, torque in zip(row["lengths"], row["torque_nm"], strict=True):
                specs = {"frame": int(frame), "flange": row["flange"], "length": length, "shaft": row["shaft"],
                         "shaft_length": row["shaft_length"], "pilot": row["pilot"], "hole_pitch": row["hole_pitch"],
                         "mounting_thread": row["hole_thread"], "torque_nm": torque}
                out.append(Entry(family=fid, size=f"{frame}-{length}", label="", specs=specs,
                                 popular=length == row["default"],
                                 extra={"frame": frame}))
    elif table in ("shaft", "shaft_dcut"):
        rows = data[table]
        flats = rows.get("flat") or [None] * len(rows["diameters"])
        for d, flat in zip(rows["diameters"], flats, strict=True):
            specs = {"diameter": d, "od": d, "tolerance": "h6"}
            if flat is not None:
                specs["flat"] = flat
            length = fam.get("default_length", 100)
            out.append(Entry(family=fid, size=_g(d), label="", specs=specs, variable={"length": [length]},
                             defaults={"length": length}))
    elif table == "coupler":
        for row in data["coupler"]:
            specs = {k: row[k] for k in ("bore_a", "bore_b", "od", "length")}
            specs["bore"] = row["bore_a"]
            out.append(Entry(family=fid, size=row["size"], label="", specs=specs, params={}))
    elif table == "tslot":
        for row in data["tslot"]:
            specs = {"width": row["width"], "height": row["height"], "slot": row["slot"], "bore": row["bore"]}
            length = fam.get("default_length", 250)
            out.append(Entry(family=fid, size=row["size"], label="", specs=specs, variable={"length": [length]},
                             defaults={"length": length}, extra={"size_text": row["size_text"]},
                             popular=row["size"] == "2020"))
    elif table == "bearing_iso15":
        iso = data["bearing_iso15"]
        popular = set(iso.get("popular", []))
        options = fam.get("options") or {}
        for series, rows in iso["series"].items():
            for designation, (bore, od, width, chamfer) in rows.items():
                specs = {"bore": bore, "od": od, "width": width, "chamfer": chamfer, "series": series,
                         "standard": "ISO 15"}
                out.append(Entry(family=fid, size=designation, label="", specs=specs, popular=designation in popular,
                                 variable={k: list(v) for k, v in options.items()},
                                 defaults={k: v[0] for k, v in options.items()}, extra={"base": designation}))
    elif table == "pem":
        from ..processes import data as pdata

        for pn, row in pdata.load("pem").items():
            kind = row["kind"]
            geo = data["pem_geometry"][kind].get(row["thread"])
            if geo is None:
                continue
            specs = {"thread": row["thread"], "major": float(row["thread"][1:]), "hole": row["hole"],
                     "min_sheet": row["min_sheet"], "min_edge": row["min_edge"], "head": geo["head"]}
            variable: dict[str, list[Any]] = {}
            defaults: dict[str, Any] = {}
            if kind in ("stud", "standoff"):
                variable["length"] = [geo["length"]]
                defaults["length"] = geo["length"]
            text = {"nut": "Self-clinching nut", "stud": "Self-clinching stud", "standoff": "Self-clinching standoff"}
            out.append(Entry(family=fid, size=pn, label="", specs=specs, variable=variable, defaults=defaults,
                             extra={"kind": kind, "kind_text": text[kind]}))
    return out


def _replaced(out: list[Entry]) -> None:
    """Hide the bd_warehouse sizes a Gusset table replaces (``replaces`` in its table): the same
    designation, or an alias of it (bd_warehouse's 61800 is ISO 15's 6800)."""
    data = catalog_data()
    for fam in catalog_data()["family"]:
        table = data.get(fam.get("table", ""), None)
        if not isinstance(table, dict) or "replaces" not in table:
            continue
        rule = table["replaces"]
        mine = {e.extra.get("base") for e in out if e.family == fam["id"]}
        aliases = rule.get("aliases", {})
        for e in out:
            base = str(e.extra.get("base", ""))
            if e.family == rule["family"] and (base in mine or aliases.get(base) in mine):
                e.hidden = True


@functools.cache
def all_entries() -> tuple[Entry, ...]:
    """Every entry, including the hidden ones (still resolvable by id)."""
    out: list[Entry] = []
    for fam in catalog_data()["family"]:
        if fam["source"] == "bd_warehouse" and "sizes" not in fam:
            out += _bd_entries(fam)
        elif "sizes" in fam:
            out += _inline_entries(fam)
        elif "table" in fam:
            out += _table_entries(fam)
    for e in out:
        e.label = e.title()
    _replaced(out)
    return tuple(out)


@functools.cache
def entries() -> tuple[Entry, ...]:
    """The entries search sees."""
    return tuple(e for e in all_entries() if not e.hidden)


def entry(entry_id: str, size: str | None = None) -> Entry:
    """An entry by id (``family/size``), or by family and size."""
    if size is not None and "/" not in entry_id:
        entry_id = f"{entry_id}/{size}"
    for e in all_entries():
        if e.id == entry_id:
            return e
    fam, _, sz = entry_id.partition("/")
    if fam in families():
        sizes = [e.size for e in entries() if e.family == fam] or [e.size for e in all_entries() if e.family == fam]
        raise CatalogError(f"{fam} has no size {sz!r}; sizes: {', '.join(sizes[:40])}"
                           + (" ..." if len(sizes) > 40 else ""))
    raise CatalogError(f"no catalog entry {entry_id!r}; catalog_search finds entries (ids look like "
                       "\"bearing_deep_groove/M10-26-8\" or \"shcs/M4-0.7\")")


def entry_for_library(lib: dict[str, Any]) -> Entry | None:
    """The catalog entry a ``[library]`` table was made from (None for an unknown generator)."""
    fam = lib.get("family")
    if fam and fam in families():
        try:
            return entry(fam, lib.get("size"))
        except CatalogError:
            return None
    f = family_for_generator(lib.get("generator", ""), lib.get("params"))
    if f is None:
        return None
    try:
        return entry(f["id"], lib.get("size"))
    except CatalogError:
        return None
