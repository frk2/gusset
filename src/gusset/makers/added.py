"""Makers the user added: the agent researches a manufacturer and the user approves it as a task.

The user names a maker (its name or website) with "+ Add manufacturer…" in the Manufacturers tab, or asks the
agent in chat. The agent reads the maker's public pages (``maker_page``; ``WebSearch`` finds the site from a
name), works out what it makes, its stock and limits, and calls ``add_maker(id, maker)``. In the app that call
opens a task: the maker is staged in the task's sandbox (``.gusset/added_makers.toml``, not a project file),
the task's card shows it and only the user's Approve saves it. Added makers belong to the user, not to a
project: approved, the maker goes to ``added.toml`` in the maker data folder (``data.added_path()``) and every
project can use it. Settings -> Manufacturers lists them and removes one.

A maker's table has makers.toml's schema (name, homepage, location, ships_to, processes, quote, upload_url,
upload_files, lead_time, services, terms, account, minimum_order and per-process limit tables), plus:

- ``sources``: the public pages its numbers came from (required);
- ``limits``: a stock file's ``[limits]`` (max_blank, max_bend_length, max_angle_thin/thick, thick_from, ...);
- ``material``: its stock per Gusset material, ``{"5052-H32": {"sheet": [{t, radius, k, flange, ...}],
  "tube": [{shape, size, wall, ...}]}}``, the rows of a stock file.

An added maker is a vendor (strict: what it does not stock is an error); it quotes on its own site
(``upload``) or Gusset does not know how (``none``), never live. Its id cannot be a built-in's or an addon's.
"""

from __future__ import annotations

import datetime as dt
import html.parser
import json
import os
import re
import urllib.parse
import urllib.robotparser
from pathlib import Path
from typing import Any

from ..processes import data
from .base import Maker, MakerError

STAGED = Path(".gusset") / "added_makers.toml"
ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
QUOTES = ("upload", "none")
UPLOAD_FORMATS = ("step", "stl", "dxf", "3mf", "iges")
SCALARS = {"name": str, "homepage": str, "location": str, "lead_time": str, "terms": str, "account": str,
           "upload_url": str, "quote": str, "notes": str}
LISTS = ("ships_to", "processes", "services", "sources")
TABLES = ("limits", "material", "upload_files")
SHEET_NUMBERS = ("t", "radius", "k", "flange", "flange_obtuse", "hole_to_bend", "hole_to_edge", "min_hole",
                 "min_hole_rec", "max_angle", "max_bend_length")
TUBE_NUMBERS = ("wall", "max_length", "min_length")
PAGE_LIMIT = 40_000  # characters of a page's text the agent gets


def _err(mid: str, text: str) -> MakerError:
    return MakerError(f"add_maker {mid!r}: {text}")


def _url(mid: str, key: str, v: Any) -> str:
    if not isinstance(v, str) or urllib.parse.urlsplit(v).scheme not in ("http", "https") \
            or not urllib.parse.urlsplit(v).netloc:
        raise _err(mid, f"{key} must be an http(s) URL, not {v!r}")
    return v


def _number(mid: str, where: str, v: Any, positive: bool = True) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise _err(mid, f"{where} must be a number, not {v!r}")
    if positive and v <= 0:
        raise _err(mid, f"{where} must be > 0, not {v!r}")
    return float(v)


def _numbers(mid: str, where: str, v: Any) -> Any:
    """A limit: a number or a list of numbers (sizes), or a table of them (a print technology)."""
    if isinstance(v, bool) or isinstance(v, str):
        return v
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, (list, tuple)):
        return [x if isinstance(x, str) else _number(mid, where, x, positive=False) for x in v]
    if isinstance(v, dict):
        return {str(k): _numbers(mid, f"{where}.{k}", x) for k, x in v.items()}
    raise _err(mid, f"{where} has a value TOML cannot hold: {v!r}")


def _rows(mid: str, mat: str, kind: str, rows: Any) -> list[dict[str, Any]]:
    if not isinstance(rows, list) or not rows:
        raise _err(mid, f"material.{mat}.{kind} must be a non-empty list of stock rows")
    out = []
    for i, r in enumerate(rows):
        where = f"material.{mat}.{kind}[{i}]"
        if not isinstance(r, dict):
            raise _err(mid, f"{where} must be a table")
        row = dict(r)
        if kind == "sheet":
            if "t" not in row:
                raise _err(mid, f"{where} needs t (the thickness, mm)")
            for k in SHEET_NUMBERS:
                if k in row:
                    row[k] = _number(mid, f"{where}.{k}", row[k])
            if "bend" in row and not isinstance(row["bend"], bool):
                raise _err(mid, f"{where}.bend must be true or false")
            if "max" in row:
                row["max"] = [_number(mid, f"{where}.max", x) for x in row["max"]]
                if len(row["max"]) != 2:
                    raise _err(mid, f"{where}.max is the largest blank, [length, width] in mm")
            if "tol" in row:
                row["tol"] = [_number(mid, f"{where}.tol", x, positive=False) for x in row["tol"]]
        else:
            if row.get("shape") not in data.TUBE_SHAPES:
                raise _err(mid, f"{where}.shape must be one of {', '.join(data.TUBE_SHAPES)}")
            size = row.get("size")
            size = [size] if isinstance(size, (int, float)) else size
            if not isinstance(size, list) or not size:
                raise _err(mid, f"{where} needs size (OD, or [width, height], mm)")
            row["size"] = [_number(mid, f"{where}.size", x) for x in size]
            if "wall" not in row:
                raise _err(mid, f"{where} needs wall (mm)")
            for k in TUBE_NUMBERS:
                if k in row:
                    row[k] = _number(mid, f"{where}.{k}", row[k])
        out.append(row)
    return out


def taken_ids() -> set[str]:
    """Ids an added maker cannot use: Gusset's built-ins and the addons'."""
    from . import registry

    return {m.id for m in registry.makers().values() if m.origin != "added"}


def validate(mid: str, table: dict[str, Any]) -> dict[str, Any]:
    """The maker's table checked and normalized (``kind``, ``added``); raises ``MakerError`` with what to fix."""
    mid = str(mid or "").strip().lower()
    if not ID_RE.match(mid):
        raise _err(mid, "the id is 2-40 characters: a lower-case letter, then letters, digits or _")
    if mid in taken_ids():
        raise _err(mid, "that id is one of Gusset's makers (or an addon's); choose another")
    if not isinstance(table, dict):
        raise _err(mid, "maker must be a table")
    known = set(SCALARS) | set(LISTS) | set(TABLES) | set(data.PROCESS_KINDS) | {"minimum_order", "kind", "added"}
    extra = sorted(set(table) - known)
    if extra:
        raise _err(mid, f"unknown keys {', '.join(extra)}; a maker has {', '.join(sorted(known))}")
    t: dict[str, Any] = {}
    for k, typ in SCALARS.items():
        if k in table:
            if not isinstance(table[k], typ):
                raise _err(mid, f"{k} must be text")
            t[k] = table[k].strip()
    if not t.get("name"):
        raise _err(mid, "name is required")
    t["homepage"] = _url(mid, "homepage", table.get("homepage"))
    if table.get("kind", "vendor") != "vendor":
        raise _err(mid, "an added maker is a vendor (Homegrown is your own shop: Settings → Manufacturers)")
    t["kind"] = "vendor"
    for k in LISTS:
        v = table.get(k, [])
        if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
            raise _err(mid, f"{k} must be a list of text")
        t[k] = [x.strip() for x in v]
    if not t["processes"] or any(p not in data.PROCESS_KINDS for p in t["processes"]):
        raise _err(mid, f"processes must name what it makes: {', '.join(data.PROCESS_KINDS)}")
    if not t["sources"]:
        raise _err(mid, "sources must list the public pages the numbers came from")
    t["sources"] = [_url(mid, "sources", s) for s in t["sources"]]
    t["ships_to"] = [c.upper() for c in t["ships_to"]]
    if any(not re.fullmatch(r"[A-Z]{2}", c) for c in t["ships_to"]):
        raise _err(mid, "ships_to lists ISO country codes, e.g. [\"US\", \"CA\"]")
    quote = t.get("quote", "none")
    if quote not in QUOTES:
        raise _err(mid, "quote is \"upload\" (it quotes on its own site) or \"none\"; live quotes are OSH Cut's "
                        "and RMFG's APIs only")
    t["quote"] = quote
    if quote == "upload":
        t["upload_url"] = _url(mid, "upload_url", t.get("upload_url"))
    if "minimum_order" in table:
        t["minimum_order"] = _number(mid, "minimum_order", table["minimum_order"], positive=False)
    if "upload_files" in table:
        uf = table["upload_files"]
        if not isinstance(uf, dict) or any(p not in t["processes"] or not isinstance(v, list)
                                           or any(x not in UPLOAD_FORMATS for x in v) for p, v in uf.items()):
            raise _err(mid, f"upload_files maps a process it makes to formats ({', '.join(UPLOAD_FORMATS)})")
        t["upload_files"] = {p: list(v) for p, v in uf.items()}
    for p in data.PROCESS_KINDS:
        if p in table:
            if p not in t["processes"]:
                raise _err(mid, f"a {p} table needs {p} in processes")
            if not isinstance(table[p], dict):
                raise _err(mid, f"{p} must be a table of limits")
            t[p] = _numbers(mid, p, table[p])
    if "limits" in table:
        if not isinstance(table["limits"], dict):
            raise _err(mid, "limits must be a table")
        t["limits"] = _numbers(mid, "limits", table["limits"])
    mats: dict[str, dict[str, Any]] = {}
    for name, info in (table.get("material") or {}).items():
        canonical, _ = data.material(name)
        if canonical is None:
            raise _err(mid, f"material {name!r} is not a Gusset material; use materials() for the names")
        if not isinstance(info, dict) or not set(info) <= {"sheet", "tube"} or not info:
            raise _err(mid, f"material.{name} has sheet and/or tube rows")
        mats[canonical] = {k: _rows(mid, canonical, k, v) for k, v in info.items()}
    for p, k in (("sheet_metal", "sheet"), ("tube", "tube")):
        if p in t["processes"] and not any(m.get(k) for m in mats.values()):
            raise _err(mid, f"it makes {p}: list the {k} stock it cuts as material.<Gusset material>.{k} rows "
                            "(an added maker is strict: stock it does not list is an error)")
    if mats:
        t["material"] = mats
    t["added"] = str(table.get("added") or dt.date.today().isoformat())
    Maker(mid, {k: v for k, v in t.items() if k not in ("material", "limits")})  # it must load
    return t


# ------------------------------------------------------------------- files


def _value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{_key(k)} = {_value(x)}" for k, x in v.items() if x is not None) + " }"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_value(x) for x in v) + "]"
    raise MakerError(f"cannot write {v!r} to TOML")


def _key(k: str) -> str:
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else json.dumps(k, ensure_ascii=False)


def dumps(makers: dict[str, dict[str, Any]], header: str = "") -> str:
    """``added.toml`` (or a task's staged copy) for ``makers`` (id -> validated table)."""
    lines = [header or "# Makers you added (Gusset's agent researched them; you approved each). Gusset writes this "
             "file;\n# remove a maker in Settings → Manufacturers. Lengths are mm.", ""]
    for mid, t in makers.items():
        lines.append(f"[maker.{_key(mid)}]")
        for k, v in t.items():
            if k != "material":
                lines.append(f"{_key(k)} = {_value(v)}")
        for mat, info in (t.get("material") or {}).items():
            lines.append("")
            lines.append(f"[maker.{_key(mid)}.material.{_key(mat)}]")
            for kind, rows in info.items():
                lines.append(f"{kind} = [")
                lines += [f"  {_value(r)}," for r in rows]
                lines.append("]")
        lines.append("")
    return "\n".join(lines)


def _read(path: Path) -> dict[str, dict[str, Any]]:
    import tomllib

    try:
        doc = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise MakerError(f"{path} cannot be read: {exc}") from exc
    return {k: v for k, v in (doc.get("maker") or {}).items() if isinstance(v, dict)}


def _write(path: Path, makers: dict[str, dict[str, Any]], header: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not makers:
        path.unlink(missing_ok=True)
        return
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(dumps(makers, header), encoding="utf-8")
    os.replace(tmp, path)


def added() -> dict[str, dict[str, Any]]:
    """The user's added makers (id -> table)."""
    return _read(data.added_path())


def save(makers: dict[str, dict[str, Any]]) -> list[str]:
    """Add (or replace) makers in the user's ``added.toml``; returns their ids. Only an approved task (or the
    standalone MCP server, where every change applies at once) calls this."""
    cur = added()
    for mid, t in makers.items():
        cur[mid] = validate(mid, t)
    _write(data.added_path(), cur)
    data.clear_caches()
    return list(makers)


def remove(mid: str) -> bool:
    """Remove an added maker (Settings → Manufacturers). Parts that name it no longer build until they name
    another maker."""
    cur = added()
    if mid not in cur:
        return False
    del cur[mid]
    _write(data.added_path(), cur)
    data.clear_caches()
    return True


def staged(root: Path) -> dict[str, dict[str, Any]]:
    """The makers a task staged in its sandbox (``root``), id -> table."""
    return _read(Path(root) / STAGED)


def stage(root: Path, mid: str, table: dict[str, Any]) -> dict[str, Any]:
    """Stage a maker in a task's sandbox; returns its validated table."""
    t = validate(mid, table)
    cur = staged(root)
    cur[mid] = t
    _write(Path(root) / STAGED, cur, "# Makers this task adds for the user; saved to the user's added.toml on "
                                     "Approve.")
    return t


def unstage(root: Path, mid: str) -> bool:
    cur = staged(root)
    if mid not in cur:
        return False
    del cur[mid]
    _write(Path(root) / STAGED, cur)
    return True


def summary(mid: str, t: dict[str, Any]) -> dict[str, Any]:
    """What a task's card shows of a maker it adds."""
    mats = t.get("material") or {}
    return {"id": mid, "name": t.get("name", mid), "processes": t.get("processes", []),
            "location": t.get("location", ""), "ships_to": t.get("ships_to", []), "quote": t.get("quote", "none"),
            "lead_time": t.get("lead_time", ""), "homepage": t.get("homepage", ""), "sources": t.get("sources", []),
            "materials": {m: {k: len(v) for k, v in info.items()} for m, info in mats.items()},
            # every field its stock rows keep (per kind), so the agent can see nothing it sent was dropped
            "row_fields": {k: sorted({f for info in mats.values() for r in info.get(k, []) for f in r})
                           for k in ("sheet", "tube") if any(info.get(k) for info in mats.values())},
            "limits": dict(t.get("limits", {})),
            "replaces": mid in data.added_makers()}


# ------------------------------------------------------------- the maker's page


class _Text(html.parser.HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.title = ""
        self._skip = 0
        self._in_title = False
        self._href: str | None = None
        self._anchor: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
        if tag in self.SKIP:
            self._skip += 1
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._anchor = []
        if tag in ("p", "br", "li", "tr", "h1", "h2", "h3", "h4", "div", "table", "section"):
            self.out.append("\n")
        if tag in ("td", "th"):
            self.out.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        if tag == "a" and self._href:
            self.links.append((" ".join("".join(self._anchor).split()), self._href))
            self._href = None

    def handle_data(self, d: str) -> None:
        if self._in_title:
            self.title += d
        if self._skip:
            return
        self.out.append(d)
        if self._href is not None:
            self._anchor.append(d)


def _blocked_hosts() -> set[str]:
    """Hosts the agent never reads: every vendor's (McMaster-Carr is reached only through its browser and API)."""
    hosts = set()
    try:
        import tomllib
        from importlib import resources

        doc = tomllib.loads(resources.files("gusset.data").joinpath("vendors.toml").read_text(encoding="utf-8"))
        stack: list[Any] = [doc]
        while stack:
            cur = stack.pop()
            if isinstance(cur, dict):
                stack += list(cur.values())
            elif isinstance(cur, list):
                stack += cur
            elif isinstance(cur, str) and cur.startswith("http"):
                host = (urllib.parse.urlsplit(cur.replace("{", "").replace("}", "")).hostname or "")
                hosts.add(host.removeprefix("www.").removeprefix("api."))
    except (OSError, ValueError):
        pass
    return {h for h in hosts if h}


def read_page(url: str) -> dict[str, Any]:
    """One public page of a maker, as text, for the agent's research (``maker_page``): http(s) only, robots.txt
    honoured, never a vendor's site, ``GUSSET_NO_NETWORK`` honoured (the stock client), ``User-Agent: Gusset``,
    no cookies or account."""
    from .stock.http import Http, StockError, resolve

    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise MakerError(f"maker_page reads an http(s) page, not {url!r}")
    host = (parts.hostname or "").removeprefix("www.")
    if any(host == b or host.endswith("." + b) for b in _blocked_hosts()):
        raise MakerError(f"{host} is a vendor's site; maker_page never reads it (McMaster-Carr: catalog_search, "
                         "vendor_lookup and vendor_fetch_cad)")
    http = Http()
    robots = urllib.robotparser.RobotFileParser()
    robots_url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, "/robots.txt", "", ""))
    try:
        robots.parse(http.get(robots_url, accept="text/plain", conditional=False).text().splitlines())
    except (StockError, UnicodeDecodeError):
        robots.parse([])  # no robots.txt: allowed
    from .stock.http import user_agent

    if not robots.can_fetch(user_agent(), url):
        raise MakerError(f"{parts.netloc}'s robots.txt does not allow reading {parts.path or '/'}")
    try:
        resp = http.get(url, accept="text/html,text/plain;q=0.9,*/*;q=0.5", conditional=False)
    except StockError as exc:
        raise MakerError(str(exc)) from exc
    body = resp.body.decode("utf-8", errors="replace")
    if "<" in body[:2000] and re.search(r"<(html|body|div|p)\b", body[:20000], re.I):
        p = _Text()
        p.feed(body)
        text = "".join(p.out)
        title = " ".join(p.title.split())
        links = []
        for label, href in p.links:
            full = urllib.parse.urljoin(url, href)
            if full.startswith("http") and (label, full) not in links:
                links.append((label, full))
    else:
        text, title, links = body, "", []
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text).strip()
    out = {"url": url, "title": title, "text": text[:PAGE_LIMIT], "truncated": len(text) > PAGE_LIMIT,
           "links": [{"text": a, "url": b} for a, b in links[:120]]}
    if resolve(url) != url:
        out["served_from"] = resolve(url)
    return out
