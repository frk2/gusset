"""Catalogs: every place the Components panel and the agent search for bought parts.

A catalog is data, never code. Gusset ships three (``data/catalogs/*.toml``):

* ``builtin`` - Gusset's parametric library (bd_warehouse and Gusset's own generators), offline;
* ``library`` - My library, the user's own STEP parts, offline;
* ``mcmaster`` - McMaster-Carr, searched by an agent that drives a background browser
  (``catalog/agentic.py``, ``catalog/browser_server.py``).

The user's catalogs live in their own folder, ``<Gusset's config folder>/catalogs/<id>.toml``, so an
update of Gusset never overwrites them. The built-in agent adds and customizes them
(``catalog_save``): a file whose id is a built-in catalog's holds only the user's changes, laid over
the built-in definition (``enabled = false`` hides one); any other id is a new catalog. Removing the
user's file (``catalog_remove``) restores a built-in catalog or deletes a user's.

Kinds:

* ``local`` - a list of parts (``[[part]]``) searched offline as the user types. A part is dropped in
  from a built-in catalog entry (``component``), a STEP file (``step``, next to the catalog file or an
  absolute path), or only opened (``url``, its exact product page). Its ``image`` (optional) is shown in the
  panel: a file next to the catalog file (or an absolute path) or an https URL.
* ``agentic`` - a search prompt for an agent with a background browser. It runs when the user presses
  Enter (each run costs the user's Claude subscription usage), may open only the catalog's ``hosts``,
  at most ``max_pages`` pages, and reports up to ``results`` parts with their exact product page.
* ``builtin`` and ``library`` are Gusset's two offline catalogs above (only their name, order and
  ``enabled`` can be customized).

Every hit is a dict: ``catalog``, ``id``, ``title``, ``description``, ``part_number``, ``url`` (the exact
product page), ``specs``, ``vendor``, ``image`` (a file path or URL of its picture, ``catalog/images.py``) and ``drop`` (how Drop in brings it in: a catalog entry, a My
library entry, a STEP file or the vendor's API) - a hit without ``drop`` is opened, not dropped in.
"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[1] / "data" / "catalogs"
ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
KINDS = ("builtin", "library", "local", "agentic", "vendor")
SPECIAL = ("builtin", "library")  # Gusset's own offline catalogs: implemented here, not by their data
COMMON_KEYS = {"id", "name", "kind", "description", "enabled", "order", "vendor"}
LOCAL_KEYS = COMMON_KEYS | {"part"}
VENDOR_KEYS = COMMON_KEYS | {"results", "cache_minutes"}
AGENTIC_KEYS = COMMON_KEYS | {"prompt", "search", "start_url", "hosts", "max_pages", "results", "timeout_s", "model",
                              "effort", "cache_minutes", "settle_s", "page_timeout_s"}
SEARCH_MODES = ("browser", "web")
PART_KEYS = {"id", "title", "description", "part_number", "url", "keywords", "specs", "component", "size",
             "choices", "step", "image"}
SCHEMA = (
    "A catalog is a TOML file in the user's catalogs folder: id (a-z, 0-9, _), name, kind, description, "
    "enabled (default true), order (lower first), vendor (optional: a registered vendor id such as \"mcmaster\"; "
    "its CAD download, when it has one, drops the hits in by part number). kind \"local\": [[part]] "
    "tables with title (required), description, part_number, url (the exact product page), keywords (list), "
    "specs (table), and how Drop in brings it in: component (a built-in catalog id such as "
    "\"bearing_deep_groove/M8-22-7\", with size and choices) or step (a STEP file path, relative to the catalog "
    "file); a part with only a url is opened, not dropped in; image (optional: the part's picture in the panel, a PNG, "
    "JPEG, GIF or WebP file next to the catalog file, or an https URL). kind \"agentic\": prompt (how to search; {query} is "
    "the user's search), search (\"browser\": a background browser on the site, which says it is GussetBot and "
    "keeps to robots.txt; \"web\": a web search engine's results for the site, for a site that serves robots "
    "nothing), hosts (the site: the only hosts the browser may open and results may point to), start_url (with "
    "{query}), max_pages (pages or web searches per search), results, timeout_s, "
    "model, effort, cache_minutes, settle_s (defaults in data/catalog.toml [agentic]). kind \"vendor\": vendor (a "
    "registered vendor whose own search finds the parts, run on Enter), results, cache_minutes. For a built-in catalog's id, save only the fields to "
    "change (enabled = false hides it).")


class CatalogSourceError(ValueError):
    pass


def user_dir() -> Path:
    """The user's catalogs: ``<Gusset's config folder>/catalogs`` (``GUSSET_CONFIG`` in tests)."""
    from ..vendors.settings import config_dir

    return config_dir() / "catalogs"


def agentic_defaults() -> dict[str, Any]:
    from .index import catalog_data

    return dict(catalog_data().get("agentic") or {})


@dataclass
class Catalog:
    id: str
    name: str
    kind: str
    definition: dict[str, Any]
    source: str  # "built-in", "user" or "built-in + user"
    path: Path | None = None  # the user's file, when there is one
    error: str | None = None
    parts: list[dict[str, Any]] = field(default_factory=list)

    @property
    def enabled(self) -> bool:
        return bool(self.definition.get("enabled", True)) and not self.error

    @property
    def order(self) -> int:
        return int(self.definition.get("order", 100))

    @property
    def vendor(self) -> str | None:
        return self.definition.get("vendor") or None

    @property
    def agentic(self) -> bool:
        return self.kind == "agentic"

    @property
    def on_enter(self) -> bool:
        """Searched when the user presses Enter, in the background (an agent's turn, or a vendor's search over the
        network), not as they type."""
        return self.kind in ("agentic", "vendor")

    def setting(self, key: str) -> Any:
        """An agentic catalog's setting: its own value, else Gusset's default (``[agentic]``)."""
        if key in self.definition:
            return self.definition[key]
        return agentic_defaults().get(key)

    def hosts(self) -> list[str]:
        hosts = list(self.definition.get("hosts") or [])
        if not hosts and self.vendor:
            from .. import vendors

            v = vendors.get(self.vendor)
            if v is not None:
                hosts = list(v.web_hosts)
        return [h.lower() for h in hosts]

    def start_url(self, query: str) -> str | None:
        import urllib.parse

        tmpl = self.definition.get("start_url")
        if tmpl:
            return tmpl.replace("{query}", urllib.parse.quote(query.strip()))
        return None

    def summary(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "name": self.name, "kind": self.kind, "source": self.source,
                               "enabled": self.enabled, "order": self.order}
        for k in ("description", "vendor"):
            if self.definition.get(k):
                out[k] = self.definition[k]
        if self.kind == "local":
            out["parts"] = len(self.parts)
        if self.agentic:
            out["search"] = self.definition.get("search", "browser")
            out["hosts"] = self.hosts()
            out["runs"] = "when the user presses Enter, or catalog_search(catalog=<id>)"
        if self.kind == "vendor":
            out["runs"] = ("when the user presses Enter, or catalog_search(catalog=<id>): the vendor's own search, "
                           "with part numbers, prices and the product families it spans")
        if self.path is not None:
            out["path"] = str(self.path)
        if self.error:
            out["error"] = self.error
        return out


# ---------------------------------------------------------------------- loading
def _read(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise CatalogSourceError(f"{path.name}: {exc}") from exc


def builtin_definitions() -> dict[str, dict[str, Any]]:
    out = {}
    for path in sorted(DATA.glob("*.toml")):
        doc = _read(path)
        out[path.stem] = {**doc, "id": path.stem}
    return out


def _user_files() -> dict[str, Path]:
    root = user_dir()
    if not root.is_dir():
        return {}
    return {p.stem: p for p in sorted(root.glob("*.toml")) if ID_RE.match(p.stem)}


def validate(cid: str, doc: dict[str, Any], builtin: dict[str, Any] | None = None) -> dict[str, Any]:
    """The effective definition of a catalog (a user's changes laid over the built-in one), checked."""
    if not ID_RE.match(cid):
        raise CatalogSourceError(f"invalid catalog id {cid!r}: lowercase letters, digits and _, starting with a letter")
    eff = {**(builtin or {}), **{k: v for k, v in doc.items() if v is not None}, "id": cid}
    kind = eff.get("kind")
    if builtin is not None and kind != builtin.get("kind"):
        raise CatalogSourceError(f"{cid}: a built-in catalog keeps its kind ({builtin.get('kind')!r})")
    if kind not in KINDS or (builtin is None and kind in SPECIAL):
        allowed = KINDS if builtin is not None else ("local", "agentic", "vendor")
        raise CatalogSourceError(f"{cid}: kind must be one of {', '.join(allowed)}")
    if not str(eff.get("name") or "").strip():
        raise CatalogSourceError(f"{cid}: give the catalog a name")
    keys = {"builtin": COMMON_KEYS, "library": COMMON_KEYS, "local": LOCAL_KEYS, "agentic": AGENTIC_KEYS,
            "vendor": VENDOR_KEYS}[kind]
    unknown = sorted(set(eff) - keys)
    if unknown:
        raise CatalogSourceError(f"{cid}: unknown field(s) {', '.join(unknown)} for {'an' if kind[0] in 'aeiou' else 'a'} {kind} catalog")
    if eff.get("vendor"):
        from .. import vendors

        if vendors.get(eff["vendor"]) is None:
            raise CatalogSourceError(f"{cid}: unknown vendor {eff['vendor']!r} "
                                     f"(registered: {', '.join(vendors.vendors()) or 'none'})")
    if kind == "agentic":
        if not str(eff.get("prompt") or "").strip():
            raise CatalogSourceError(f"{cid}: an agentic catalog needs a prompt (how to search the site)")
        if eff.get("search", "browser") not in SEARCH_MODES:
            raise CatalogSourceError(f"{cid}: search is \"browser\" (a background browser on the site) or \"web\" "
                                     "(a web search engine's results for the site)")
        hosts = eff.get("hosts")
        if hosts is not None and (not isinstance(hosts, list) or not all(isinstance(h, str) and h for h in hosts)):
            raise CatalogSourceError(f"{cid}: hosts is a list of host names, e.g. [\"www.example.com\"]")
        if not hosts and not eff.get("vendor"):
            raise CatalogSourceError(f"{cid}: an agentic catalog needs hosts (the only sites its browser may open)")
        if eff.get("search", "browser") == "browser" and not eff.get("start_url"):
            raise CatalogSourceError(f"{cid}: an agentic catalog needs a start_url with {{query}}")
        caps = agentic_defaults()
        for key, cap in (("max_pages", "max_pages_cap"), ("results", "results_cap"), ("timeout_s", "timeout_cap_s")):
            if key in eff:
                v = eff[key]
                if not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0:
                    raise CatalogSourceError(f"{cid}: {key} must be a positive number")
                if caps.get(cap) and v > caps[cap]:
                    raise CatalogSourceError(f"{cid}: {key} is at most {caps[cap]}")
    if kind == "vendor":
        from .. import vendors

        v = vendors.get(eff.get("vendor") or "")
        if v is None or "search" not in v.capabilities:
            raise CatalogSourceError(f"{cid}: a vendor catalog names a registered vendor with a search (vendor = ...)")
        for key in ("results", "cache_minutes"):
            val = eff.get(key)
            if val is not None and (not isinstance(val, (int, float)) or isinstance(val, bool) or val <= 0):
                raise CatalogSourceError(f"{cid}: {key} must be a positive number")
        cap = agentic_defaults().get("results_cap")
        if cap and (eff.get("results") or 0) > cap:
            raise CatalogSourceError(f"{cid}: results is at most {cap}")
    if kind == "local":
        parts = eff.get("part") or []
        if not isinstance(parts, list):
            raise CatalogSourceError(f"{cid}: part is a list of [[part]] tables")
        for i, p in enumerate(parts):
            if not isinstance(p, dict) or not str(p.get("title") or "").strip():
                raise CatalogSourceError(f"{cid}: part {i + 1} needs a title")
            bad = sorted(set(p) - PART_KEYS)
            if bad:
                raise CatalogSourceError(f"{cid}: part {i + 1} has unknown field(s) {', '.join(bad)}")
            if p.get("specs") is not None and not isinstance(p["specs"], dict):
                raise CatalogSourceError(f"{cid}: part {i + 1}: specs is a table")
            if p.get("component"):
                from .index import CatalogError, entry

                try:
                    entry(p["component"], p.get("size"))
                except CatalogError as exc:
                    raise CatalogSourceError(f"{cid}: part {i + 1}: {exc}") from exc
            if p.get("image") is not None:
                _check_image(cid, i, p["image"])
            if not (p.get("component") or p.get("step") or p.get("url")):
                raise CatalogSourceError(f"{cid}: part {i + 1} needs a component, a step file or a url")
    return eff


def _check_image(cid: str, i: int, image: Any) -> None:
    import urllib.parse

    from .images import refused_by_vendor

    if not isinstance(image, str) or not image.strip():
        raise CatalogSourceError(f"{cid}: part {i + 1}: image is a file path or an https URL")
    parts = urllib.parse.urlsplit(image)
    if parts.scheme and len(parts.scheme) > 1:  # (a Windows drive letter is a path)
        if parts.scheme != "https" or not parts.hostname:
            raise CatalogSourceError(f"{cid}: part {i + 1}: an image URL is https")
        why = refused_by_vendor(parts.hostname)
        if why:
            raise CatalogSourceError(f"{cid}: part {i + 1}: {why}")
    elif Path(image).suffix.lower() not in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
        raise CatalogSourceError(f"{cid}: part {i + 1}: image is a PNG, JPEG, GIF or WebP file")


def catalogs(include_disabled: bool = True) -> list[Catalog]:
    """Every catalog, in the panel's order: the built-in ones with the user's changes, then the user's."""
    built = builtin_definitions()
    user = _user_files()
    out: list[Catalog] = []
    for cid in sorted(set(built) | set(user)):
        base = built.get(cid)
        path = user.get(cid)
        source = "built-in + user" if base and path else ("built-in" if base else "user")
        try:
            doc = _read(path) if path else {}
            eff = validate(cid, doc, base)
            parts = [dict(p) for p in eff.get("part") or []] if eff["kind"] == "local" else []
            out.append(Catalog(cid, str(eff["name"]), eff["kind"], eff, source, path, parts=parts))
        except CatalogSourceError as exc:
            eff = dict(base or {"name": cid, "kind": "local"})
            out.append(Catalog(cid, str(eff.get("name") or cid), str(eff.get("kind") or "local"), eff, source, path,
                               error=str(exc)))
            if base:  # a broken user file never hides the built-in catalog: it shows, with the error
                out[-1].error = None
                out[-1].definition = {**base}
                out[-1].definition["_user_error"] = str(exc)
    out.sort(key=lambda c: (c.order, c.id))
    return [c for c in out if include_disabled or c.enabled]


def get(cid: str) -> Catalog:
    for c in catalogs():
        if c.id == cid:
            return c
    names = ", ".join(c.id for c in catalogs()) or "none"
    raise CatalogSourceError(f"no catalog {cid!r} (catalogs: {names})")


# ---------------------------------------------------------------------- writing (the user's folder only)
def _toml_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{_toml_key(k)} = {_toml_value(x)}" for k, x in v.items()) + " }"
    s = str(v)
    if "\n" in s and "'''" not in s:
        return "'''\n" + s + ("" if s.endswith("\n") else "\n") + "'''"
    return json.dumps(s, ensure_ascii=False)


def _toml_key(k: str) -> str:
    return k if re.fullmatch(r"[A-Za-z0-9_\-]+", k) else json.dumps(k)


def render(doc: dict[str, Any]) -> str:
    lines = ["# A Gusset catalog (see the catalogs section of Gusset's design notes). Written by Gusset."]
    for k, v in doc.items():
        if k in ("id", "part") or k.startswith("_") or v is None:
            continue
        lines.append(f"{_toml_key(k)} = {_toml_value(v)}")
    for p in doc.get("part") or []:
        lines += ["", "[[part]]"] + [f"{_toml_key(k)} = {_toml_value(v)}" for k, v in p.items() if v is not None]
    return "\n".join(lines) + "\n"


def save(cid: str, definition: dict[str, Any], replace: bool = False) -> Catalog:
    """Add a catalog or change one, in the user's folder. For a built-in catalog only the user's changes are
    stored; ``replace`` drops the user's earlier changes first (else the new fields are merged into them)."""
    built = builtin_definitions()
    path = user_dir() / f"{cid}.toml"
    current = {} if replace or not path.is_file() else _read(path)
    doc = {**current, **{k: v for k, v in definition.items() if k != "id"}}
    doc = {k: v for k, v in doc.items() if v is not None}
    validate(cid, doc, built.get(cid))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(render(doc), encoding="utf-8")
    tomllib.loads(tmp.read_text(encoding="utf-8"))  # what was written reads back
    tmp.replace(path)
    return get(cid)


def remove(cid: str) -> dict[str, Any]:
    path = user_dir() / f"{cid}.toml"
    built = cid in builtin_definitions()
    if not path.is_file():
        raise CatalogSourceError(f"{cid} has no user changes to remove" if built else f"no user catalog {cid!r}")
    path.unlink()
    return {"removed": cid, "now": "the built-in catalog, as shipped" if built else "gone"}


# ---------------------------------------------------------------------- searching (offline catalogs)
def _words(text: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9.\-]+", text.lower()) if len(w) > 1]


def _local_hit(cat: Catalog, part: dict[str, Any], index: int) -> dict[str, Any]:
    hit: dict[str, Any] = {"catalog": cat.id, "id": f"{cat.id}/{part.get('id') or index + 1}",
                           "title": part["title"]}
    for k in ("description", "part_number", "url", "specs"):
        if part.get(k):
            hit[k] = part[k]
    if cat.vendor:
        hit["vendor"] = cat.vendor
    if part.get("image"):
        image = str(part["image"])
        if not image.startswith("https://"):
            path = Path(image).expanduser()
            if not path.is_absolute() and cat.path is not None:
                path = cat.path.parent / path
            image = str(path)
        hit["image"] = image
    if part.get("component"):
        hit["drop"] = {"entry": part["component"], "size": part.get("size"), "choices": part.get("choices") or {}}
    elif part.get("step"):
        step = Path(part["step"]).expanduser()
        if not step.is_absolute() and cat.path is not None:
            step = cat.path.parent / step
        hit["drop"] = {"step": str(step)}
    elif part.get("part_number") and cat.vendor:
        api = _vendor_cad(cat.vendor)
        if api:
            hit["drop"] = api | {"part_number": part["part_number"]}
    return hit


def _vendor_cad(vendor_id: str) -> dict[str, Any] | None:
    """Drop in through the vendor's CAD download when it has one usable now (else the hit is opened)."""
    from .. import vendors

    v = vendors.get(vendor_id)
    if v is not None and "cad" in v.available():
        return {"vendor_cad": v.id}
    return None


def search_local(cat: Catalog, query: str, limit: int = 8) -> list[dict[str, Any]]:
    """A local catalog's parts that match the query's words (title, description, part number, keywords, specs)."""
    words = _words(query)
    if not words:
        return []
    scored = []
    for i, p in enumerate(cat.parts):
        title = _words(str(p.get("title", "")))
        text = " ".join([str(p.get(k, "")) for k in ("description", "part_number")]
                        + [str(k) for k in p.get("keywords") or []]
                        + [f"{k} {v}" for k, v in (p.get("specs") or {}).items()]).lower()
        score = sum(2 if w in title else (1 if w in text else 0) for w in words)
        if p.get("part_number") and query.strip().lower() == str(p["part_number"]).lower():
            score += 10
        if score:
            scored.append((score, i, p))
    scored.sort(key=lambda r: (-r[0], r[1]))
    return [_local_hit(cat, p, i) for _, i, p in scored[:limit]]


def search_builtin(query: str, category: str | None = None, limit: int = 8) -> list[dict[str, Any]]:
    from .search import search

    out = []
    for r in search(query, category, limit) if query.strip() else []:
        out.append({**r, "catalog": "builtin",
                    "drop": {"entry": r["id"], "choices": r.get("choices_used") or {}}})
    return out


def search_library(query: str, limit: int = 8) -> list[dict[str, Any]]:
    from . import library

    out = []
    for e in library.search(query)[:limit] if query.strip() else []:
        hit = {"catalog": "library", "id": e["id"], "title": e.get("description") or e["name"],
               "description": e.get("description") or "", "drop": {"entry": e["id"]}}
        for k in ("part_number", "url", "vendor"):
            if e.get(k):
                hit[k] = e[k]
        if e.get("spec"):
            hit["specs"] = e["spec"]
        out.append(hit)
    return out


def search_offline(cat: Catalog, query: str, limit: int = 8) -> list[dict[str, Any]]:
    if cat.kind == "builtin":
        return search_builtin(query, limit=limit)
    if cat.kind == "library":
        return search_library(query, limit)
    if cat.kind == "local":
        return search_local(cat, query, limit)
    raise CatalogSourceError(f"{cat.id} is searched on Enter: run it with catalog/agentic.py or "
                             "catalog/vendor_search.py")


def vendor_hit(cat: Catalog, product: Any, index: int) -> dict[str, Any]:
    """A vendor's product (``vendors.Product``) as a hit of its catalog: the part number, the vendor's price basis
    and key specs, its product page (opened in the user's own browser) and Drop in by part number."""
    pn = product.part_number
    hit: dict[str, Any] = {"catalog": cat.id, "id": f"{cat.id}/{pn or index + 1}", "vendor": cat.vendor,
                           "title": (product.family or product.description or pn)[:160], "part_number": pn}
    if product.product_url:
        hit["url"] = product.product_url
    if product.price_text:
        hit["price"] = product.price_text
    if product.description and product.description != hit["title"]:
        hit["description"] = product.description[:400]
    if product.specs:
        hit["specs"] = {str(k)[:40]: (v if isinstance(v, (int, float)) else str(v)[:80])
                        for k, v in list(product.specs.items())[:12]}
    columns = getattr(product, "columns", None)
    if columns:  # every spec column of a search row: the Components panel's spec filters (never sent to the agent)
        hit["columns"] = {str(k)[:40]: str(v)[:80] for k, v in columns.items()}
    api = _vendor_cad(cat.vendor) if pn else None
    if api:
        hit["drop"] = api | {"part_number": pn}
    return hit


def finish_agentic_hit(cat: Catalog, raw: dict[str, Any], index: int) -> dict[str, Any] | None:
    """An agentic catalog's reported part as a hit: its product page must be on the catalog's hosts (built from
    the vendor's product URL when only a part number came back); Drop in through the vendor's API when configured."""
    import urllib.parse

    title = str(raw.get("title") or "").strip()
    pn = str(raw.get("part_number") or "").strip() or None
    url = str(raw.get("url") or "").strip() or None
    vendor = None
    if cat.vendor:
        from .. import vendors

        vendor = vendors.get(cat.vendor)
    if vendor is not None and pn:
        pn = vendor.normalize(pn) if vendor.is_part_number(vendor.normalize(pn)) else pn
        if not url:
            url = vendor.product_url(pn)
    if not title or not url:
        return None
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if not any(host == h or host.endswith("." + h) for h in cat.hosts()):
        return None
    hit: dict[str, Any] = {"catalog": cat.id, "id": f"{cat.id}/{pn or index + 1}", "title": title[:160], "url": url}
    if pn:
        hit["part_number"] = pn
    if raw.get("description"):
        hit["description"] = str(raw["description"])[:400]
    specs = raw.get("specs")
    if isinstance(specs, dict) and specs:
        hit["specs"] = {str(k)[:40]: (v if isinstance(v, (int, float)) else str(v)[:80]) for k, v in
                        list(specs.items())[:12]}
    image = str(raw.get("image") or "").strip()
    if image:  # fetched by the background browser from the catalog's site, kept in memory (images.recall)
        from .images import host_in, refused_by_vendor

        ihost = urllib.parse.urlparse(image).hostname
        if host_in(ihost, cat.hosts()) and not refused_by_vendor(ihost):
            hit["image"] = image
    if cat.vendor:
        hit["vendor"] = cat.vendor
        if pn:
            api = _vendor_cad(cat.vendor)
            if api:
                hit["drop"] = api | {"part_number": pn}
    return hit
