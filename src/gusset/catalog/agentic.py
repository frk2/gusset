"""Run an agentic catalog's search: one headless agent turn of the user's ``claude`` CLI (their Claude Code
subscription) whose only tools are the catalog's background browser (``catalog/browser_server.py``).

``AgenticSearch(catalog, query).run()`` returns the parts the agent reported, as hits (``sources``): each
with its exact product page on the catalog's site, and Drop in through the vendor's API when the user
configured it. The panel runs one per agentic catalog when the user presses Enter, all at once; the agent's
``catalog_search(catalog=<id>)`` runs one. A run can be cancelled (a new search) and stops at the catalog's
``timeout_s``. Results are kept in memory for ``cache_minutes`` (never on disk: a vendor's data stays out of
global caches); a search that found nothing is not kept. A browser-mode catalog's parts may carry an image: the
browser fetched it once from the catalog's site, and it is kept in memory only (``images.remember``).

Two ways to search (the catalog's ``search``): ``browser`` - Gusset's background browser on the catalog's site
(``browser_server.py``); ``web`` - the CLI's WebSearch limited to the site, for a site that serves robots
nothing. The agent's only other tool is ``report_results``.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .images import remember, sniff
from .sources import Catalog, CatalogSourceError, finish_agentic_hit

TOOL_PREFIX = "mcp__catalog_browser__"
SYSTEM = """\
You search one parts catalog for Gusset, a CAD app, on behalf of its user, who is deciding what to buy. Your only
tools are a background browser on the catalog's site: open_page, page_text and report_results. The catalog:
{name}. Its site: {hosts}. Open the start page you are given, then at most {more} more pages ({max_pages} in all;
the browser refuses more). Find up to {results} parts that best match the user's search and call report_results once
with them, best first, each with its part number and its exact product page{product_hint}{image_hint}. Report only what
the pages show: never invent a part number, a page or an image. If nothing matches, call report_results with an empty list. After
report_results, reply with one short line.

How to search this catalog:
{prompt}"""
SYSTEM_WEB = """\
You search one parts catalog for Gusset, a CAD app, on behalf of its user, who is deciding what to buy. Your only
tools are WebSearch (a web search engine) and report_results. You never open the catalog's own pages. The catalog:
{name}. Its site: {hosts}. Run at most {max_pages} web searches, limited to the site (e.g. "site:{site} <words>"),
and read the results' titles, addresses and snippets. Find up to {results} parts that best match the user's search
and call report_results once with them, best first, each with its part number and its exact product page on the
site{product_hint}. Report only what the results show: never invent a part number or a page. If nothing matches, call
report_results with an empty list. After report_results, reply with one short line.

How to search this catalog:
{prompt}"""
_CACHE: dict[tuple[str, str, str], tuple[float, dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()


class AgenticError(RuntimeError):
    pass


def _key(cat: Catalog, query: str) -> tuple[str, str, str]:
    defn = hashlib.sha1(json.dumps(cat.definition, sort_keys=True, default=str).encode()).hexdigest()
    return cat.id, defn, " ".join(query.lower().split())


def cached(cat: Catalog, query: str) -> dict[str, Any] | None:
    with _CACHE_LOCK:
        hit = _CACHE.get(_key(cat, query))
    if hit and time.time() - hit[0] < float(cat.setting("cache_minutes") or 0) * 60:
        return {**hit[1], "cached": True}
    return None


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def browser_config(cat: Catalog, out: Path) -> dict[str, Any]:
    from .. import __version__

    s = cat.setting
    return {"hosts": cat.hosts(), "browse": mode(cat) == "browser", "max_pages": int(s("max_pages")), "results": int(s("results")), "out": str(out),
            "settle_s": float(s("settle_s")), "page_timeout_s": float(s("page_timeout_s")),
            "text_limit": int(s("text_limit")), "links_limit": int(s("links_limit")),
            "user_agent": str(s("user_agent")).replace("{version}", __version__),
            "images": images_allowed(cat), "images_limit": int(s("images_limit") or 40),
            "image_max_kb": float(s("image_max_kb") or 768), "image_timeout_s": float(s("image_timeout_s") or 15)}


def images_allowed(cat: Catalog) -> bool:
    """Whether the catalog's browser fetches the parts' images: only a browser-mode catalog (web search gives no
    images), and never for a vendor whose policy keeps its images out."""
    if mode(cat) != "browser":
        return False
    if cat.vendor:
        from .. import vendors

        v = vendors.get(cat.vendor)
        if v is not None and not v.policy.product_images:
            return False
    return True


def mode(cat: Catalog) -> str:
    return str(cat.definition.get("search") or "browser")


def system_prompt(cat: Catalog, query: str) -> str:
    hint = ""
    if cat.vendor:
        from .. import vendors

        v = vendors.get(cat.vendor)
        example = v.product_url("PARTNUMBER") if v is not None else ""
        if example:
            hint = f" (a part number's page is {example.replace('PARTNUMBER', '<part number>')})"
    max_pages = int(cat.setting("max_pages"))
    template = SYSTEM_WEB if mode(cat) == "web" else SYSTEM
    hosts = cat.hosts()
    return template.format(name=cat.name, hosts=", ".join(hosts), site=hosts[0] if hosts else "",
                         more=max(0, max_pages - 1), max_pages=max_pages,
                         results=int(cat.setting("results")), product_hint=hint,
                         image_hint=(" and, when the page shows one, the URL of its picture from open_page's images"
                                     if images_allowed(cat) else ""),
                         prompt=str(cat.definition["prompt"]).replace("{query}", query).strip())


class AgenticSearch:
    """One search of one agentic catalog. ``progress(text)`` is called from the run's thread."""

    def __init__(self, cat: Catalog, query: str, progress: Callable[[str], None] | None = None):
        if not cat.agentic:
            raise CatalogSourceError(f"{cat.id} is not an agentic catalog")
        self.cat = cat
        self.query = query.strip()
        self.progress = progress or (lambda _t: None)
        self.proc: subprocess.Popen | None = None
        self.cancelled = False
        self.timed_out = False
        self.tool_errors: list[str] = []  # what the browser refused or failed (shown when nothing came back)

    def cancel(self) -> None:
        self.cancelled = True
        proc = self.proc
        if proc is not None and proc.poll() is None:
            proc.kill()

    def run(self, use_cache: bool = True) -> dict[str, Any]:
        from ..agent.cli import STRIPPED_ENV, cli_command
        from ..runtime import child_env, external_env, module_command
        from .browser_server import ENV_CONFIG

        if not self.query:
            return {"catalog": self.cat.id, "query": "", "results": []}
        if use_cache and (hit := cached(self.cat, self.query)):
            return hit
        web = mode(self.cat) == "web"
        start = None if web else self.cat.start_url(self.query)
        if not start and not web:
            raise AgenticError(f"{self.cat.name}: no start page (give the catalog a start_url)")
        cmd = cli_command()
        if cmd is None:
            raise AgenticError("Claude Code is not installed: agentic catalogs search with your Claude subscription")
        tmp = Path(tempfile.mkdtemp(prefix="gusset-catalog-"))
        started = time.monotonic()
        try:
            out = tmp / "results.json"
            command, *args = module_command("gusset.catalog.browser_server")
            env = {k: v for k, v in child_env().items() if k not in STRIPPED_ENV}
            env[ENV_CONFIG] = json.dumps(browser_config(self.cat, out))
            config = {"mcpServers": {"catalog_browser": {"type": "stdio", "command": command, "args": args, "env": env}}}
            (tmp / "mcp.json").write_text(json.dumps(config), encoding="utf-8")
            if web:  # the CLI's own web search, and the report; never the site's pages
                tools = ["--tools", "WebSearch", "--allowedTools", "WebSearch", TOOL_PREFIX + "report_results"]
            else:
                tools = ["--tools", "", "--allowedTools", "mcp__catalog_browser"]
            argv = [*cmd, "-p", "--output-format", "stream-json", "--verbose", "--mcp-config", str(tmp / "mcp.json"),
                    "--strict-mcp-config", *tools, "--permission-mode", "dontAsk", "--no-session-persistence",
                    "--append-system-prompt", system_prompt(self.cat, self.query)]
            if self.cat.setting("model"):
                argv += ["--model", str(self.cat.setting("model"))]
            if self.cat.setting("effort"):
                argv += ["--effort", str(self.cat.setting("effort"))]
            cli_env = {k: v for k, v in external_env().items() if k not in STRIPPED_ENV}
            prompt = f"Search: {self.query}" + (f"\nStart page: {start}" if start else "")
            final = self._turn(argv, prompt, cli_env, tmp)
            raw = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else None
            for r in (raw or {}).get("results") or []:  # the images the browser fetched: into memory, never disk
                name = r.pop("image_file", None)
                file = tmp / Path(str(name)).name if name else None
                data = file.read_bytes() if file is not None and file.is_file() else None
                if data and sniff(data) and r.get("image"):
                    remember(str(r["image"]), data)
                else:
                    r.pop("image", None)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if self.cancelled:
            raise AgenticError("cancelled")
        if raw is None:
            why = "it took too long" if self.timed_out else (final or "the search agent reported nothing")
            raise AgenticError(f"{self.cat.name}: no results ({why})")
        hits = [h for i, r in enumerate(raw.get("results") or []) if (h := finish_agentic_hit(self.cat, r, i))]
        result = {"catalog": self.cat.id, "query": self.query, "results": hits, "opened": raw.get("opened") or [],
                  "seconds": round(time.monotonic() - started, 1)}
        if self.tool_errors:
            result["problems"] = self.tool_errors[-3:]
        if not hits and final:
            result["agent_said"] = final
        if hits:  # nothing found may be a passing failure: the next Enter tries again
            with _CACHE_LOCK:
                _CACHE[_key(self.cat, self.query)] = (time.time(), result)
        return result

    def _turn(self, argv: list[str], prompt: str, env: dict[str, str], cwd: Path) -> str:
        """Run the agent's turn; report the pages it opens; return its last text (or error)."""
        if self.cancelled:
            return ""
        err = open(cwd / "stderr.txt", "w+", encoding="utf-8", errors="replace")  # noqa: SIM115 - read below
        try:
            self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                                         cwd=str(cwd), env=env, encoding="utf-8", errors="replace",
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            err.close()
            raise AgenticError(f"could not start Claude Code: {exc}") from exc
        if self.cancelled:  # stopped while it started
            self.cancel_process()

        def expire() -> None:
            self.timed_out = True
            self.cancel_process()

        timer = threading.Timer(float(self.cat.setting("timeout_s")), expire)
        timer.daemon = True
        timer.start()
        final = ""
        try:
            assert self.proc.stdin is not None and self.proc.stdout is not None
            self.proc.stdin.write(prompt)
            self.proc.stdin.close()
            self.progress(f"searching {self.cat.name}…")
            for line in self.proc.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                final = self._event(event) or final
            self.proc.wait()
        finally:
            timer.cancel()
            err.seek(0)
            tail = err.read()[-600:].strip()
            err.close()
        if self.proc.returncode not in (0, None) and not final and not self.cancelled:
            final = tail or f"Claude Code exited with {self.proc.returncode}"
        return final

    def cancel_process(self) -> None:
        proc = self.proc
        if proc is not None and proc.poll() is None:
            proc.kill()

    def _event(self, event: dict[str, Any]) -> str | None:
        kind = event.get("type")
        if kind == "assistant":
            for block in (event.get("message") or {}).get("content") or []:
                if block.get("type") == "tool_use" and block.get("name") == "WebSearch":
                    self.progress(f"searching the web: {(block.get('input') or {}).get('query', '')}")
                elif block.get("type") == "tool_use" and str(block.get("name", "")).startswith(TOOL_PREFIX):
                    tool = block["name"][len(TOOL_PREFIX):]
                    url = (block.get("input") or {}).get("url")
                    if tool == "open_page" and url:
                        self.progress(f"reading {url}")
                    elif tool == "report_results":
                        self.progress("collecting results…")
        if kind == "user":
            for block in (event.get("message") or {}).get("content") or []:
                if block.get("type") == "tool_result" and block.get("is_error"):
                    content = block.get("content")
                    text = content if isinstance(content, str) else " ".join(
                        str(c.get("text", "")) for c in content or [] if isinstance(c, dict))
                    self.tool_errors.append(text.strip()[:300])
        if kind == "result":
            text = event.get("result")
            return str(text).strip()[:400] if text else None
        return None


def search(cat: Catalog, query: str, progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    return AgenticSearch(cat, query, progress).run()
