"""The background browser of an agentic catalog: ``python -m gusset.catalog.browser_server``.

An MCP server (stdio) for the one agent that searches a catalog's site (``catalog/agentic.py`` starts both).
It drives an offscreen Qt WebEngine page, so a site that renders its results with JavaScript reads like it
does in a browser. Its tools:

* ``open_page(url)`` - load a page of the catalog's site and return its title, its text, its links and its
  images;
* ``page_text(offset)`` - more of the last page's text;
* ``report_results(results)`` - the parts found, each with its exact product page and, optionally, its image
  (written for Gusset). The browser fetches each reported image once (``catalog/images.py``: the catalog's hosts
  only, robots.txt, GussetBot, size-capped) and hands it to Gusset beside the results; never for a vendor whose
  policy keeps its images out.

A catalog that searches the web instead (``search = "web"``) uses only ``report_results`` from here: its agent
reads a web search engine's results (the CLI's WebSearch), and no browser starts.

What it never does: open a host the catalog does not list, open more than ``max_pages`` pages, open a page the
site's ``robots.txt`` disallows for Gusset's robot, download files, or keep cookies or storage (an off-the-record
profile per run). It says who it is: ``GussetBot/<version>`` is added to the browser's user agent.

Configuration comes from ``GUSSET_CATALOG_BROWSER`` (JSON: hosts, max_pages, results, out, settle_s,
page_timeout_s, text_limit, links_limit, user_agent, images, images_limit, image_max_kb, image_timeout_s). Tests serve the site from a local stand-in
(``GUSSET_BROWSER_REWRITE``) and block the guarded vendor hosts (``GUSSET_BROWSER_BLOCK``), as for the in-app
browser.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from ..webguard import blocked_hosts, from_browser, host_in, make_guard, to_browser
from .robots import Robots

ENV_CONFIG = "GUSSET_CATALOG_BROWSER"
ROBOT = "GussetBot"
EXTRACT = """(() => {
  const links = [], seen = new Map();
  for (const a of document.querySelectorAll('a[href]')) {
    const h = a.href;
    if (!h || h.startsWith('javascript:')) continue;
    const t = (a.innerText || a.title || a.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ');
    if (seen.has(h)) {  // a picture's link, then the same link's text: keep the text
      const k = seen.get(h);
      if (!links[k][0] && t) links[k][0] = t.slice(0, 120);
      continue;
    }
    seen.set(h, links.length);
    links.push([t.slice(0, 120), h]);
    if (links.length >= %d) break;
  }
  const images = [], seenImg = new Set();
  for (const img of document.images) {
    const src = img.currentSrc || img.src;
    if (!src || seenImg.has(src) || !/^https?:/.test(src)) continue;
    if (img.naturalWidth && img.naturalWidth < 40 && img.naturalHeight < 40) continue;  // icons
    seenImg.add(src);
    const link = img.closest('a[href]');
    images.push([(img.alt || img.title || '').trim().slice(0, 120), src, link ? link.href : '']);
    if (images.length >= %d) break;
  }
  const body = document.body ? document.body.innerText : '';
  return JSON.stringify({title: document.title, url: location.href, text: body, links: links, images: images});
})()"""
LENGTH = "document.body ? document.body.innerText.length : 0"


class BrowseError(RuntimeError):
    pass


class SiteRules:
    """robots.txt per site, read once, for Gusset's robot (``catalog/robots.py``). A file that cannot be read
    allows, as for browsers; 401 or 403 refuses the site."""

    def __init__(self, user_agent: str):
        self.user_agent = user_agent
        self.sites: dict[str, Robots | None] = {}

    def allowed(self, url: str) -> bool:
        parts = urllib.parse.urlsplit(url)
        site = f"{parts.scheme}://{parts.netloc}"
        if site not in self.sites:
            rules: Robots | None = None
            try:
                req = urllib.request.Request(to_browser(site + "/robots.txt"), headers={"User-Agent": self.user_agent})
                with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310 - the catalog's own host
                    text = resp.read(512 * 1024).decode("utf-8", "replace")
                    if "html" not in resp.headers.get("Content-Type", "").lower():
                        rules = Robots(text, ROBOT)
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403):
                    rules = Robots("User-agent: *\nDisallow: /", ROBOT)
            except (OSError, ValueError):
                pass
            self.sites[site] = rules
        rules = self.sites[site]
        return True if rules is None else rules.allowed(url)


class Browser:
    """The offscreen page (Qt's main thread). ``call(fn)`` runs ``fn(future)`` there from the MCP thread."""

    def __init__(self, cfg: dict[str, Any]):
        from PySide6.QtCore import QObject, Signal
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile

        class Bridge(QObject):
            job = Signal(object)

        self.cfg = cfg
        self.hosts = [h.lower() for h in cfg["hosts"]]
        self.bridge = Bridge()
        self.bridge.job.connect(lambda fn: fn())
        self.profile = QWebEngineProfile(self.bridge)  # off the record: nothing kept between runs
        self.profile.setHttpUserAgent(f"{self.profile.httpUserAgent()} {cfg['user_agent']}".strip())
        blocked = blocked_hosts()
        if blocked:
            self.guard = make_guard(blocked, self.profile)
            self.profile.setUrlRequestInterceptor(self.guard)
        self.profile.downloadRequested.connect(lambda req: req.cancel())
        hosts = self.hosts

        class Page(QWebEnginePage):
            def acceptNavigationRequest(self, url, nav_type, is_main_frame):  # noqa: N802 - Qt override
                if is_main_frame and not host_in(urllib.parse.urlsplit(from_browser(url.toString())).hostname, hosts):
                    return False  # a redirect or a script never takes the page off the catalog's site
                return super().acceptNavigationRequest(url, nav_type, is_main_frame)

        self.page = Page(self.profile, self.bridge)

    def call(self, fn) -> concurrent.futures.Future:
        fut: concurrent.futures.Future = concurrent.futures.Future()

        def run() -> None:
            try:
                fn(fut)
            except Exception as exc:  # noqa: BLE001 - reaches the agent as the tool's error
                if not fut.done():
                    fut.set_exception(exc)

        self.bridge.job.emit(run)
        return fut

    def load(self, url: str, fut: concurrent.futures.Future) -> None:
        from PySide6.QtCore import QTimer, QUrl

        cfg = self.cfg
        state = {"done": False, "last": -1, "stable": 0, "empty": 0}
        started = time.monotonic()

        def finish(result: Any = None, error: str | None = None) -> None:
            if state["done"]:
                return
            state["done"] = True
            try:
                self.page.loadFinished.disconnect(loaded)
            except (RuntimeError, TypeError):
                pass
            if error:
                fut.set_exception(BrowseError(error))
            else:
                fut.set_result(result)

        def extract() -> None:
            def got(raw: Any) -> None:
                try:
                    finish(json.loads(raw))
                except (TypeError, ValueError):
                    finish(error="the page could not be read")

            self.page.runJavaScript(EXTRACT % (int(cfg["links_limit"]), int(cfg.get("images_limit", 40))), 0, got)

        def settle() -> None:
            # wait for the page's scripts to fill it in: its text stops growing, or the time is up
            def length(n: Any) -> None:
                n = int(n or 0)
                state["stable"] = state["stable"] + 1 if n == state["last"] and n > 0 else 0
                state["empty"] = state["empty"] + 1 if n == 0 else 0
                state["last"] = n
                # an empty page that stays empty (a site that sends robots nothing) is read at once, as it is
                if state["stable"] >= 2 or state["empty"] >= 6 or time.monotonic() - started > float(cfg["page_timeout_s"]):
                    extract()
                else:
                    QTimer.singleShot(500, settle)

            if not state["done"]:
                self.page.runJavaScript(LENGTH, 0, length)

        def loaded(ok: bool) -> None:
            QTimer.singleShot(int(float(cfg["settle_s"]) * 1000), settle)

        self.page.loadFinished.connect(loaded)
        QTimer.singleShot(int(float(cfg["page_timeout_s"]) * 1000) + 15000,
                          lambda: finish(error=f"{url} did not load in time"))
        self.page.load(QUrl(to_browser(url)))


def _limit(text: str, offset: int, size: int) -> dict[str, Any]:
    chunk = text[offset:offset + size]
    out: dict[str, Any] = {"text": chunk, "offset": offset, "length": len(text)}
    if offset + size < len(text):
        out["more_at"] = offset + size
        out["note"] = f"page_text(offset={offset + size}) reads on"
    return out


def _fetch_images(results: list[dict[str, Any]], cfg: dict[str, Any], robots: SiteRules, seen: set[str],
                  folder: Path) -> list[str]:
    """Fetch each result's image once (``images.fetch``: the catalog's hosts, robots.txt, GussetBot, the size cap)
    into ``folder`` as ``image-<n>.<kind>`` (``image_file``); a refused one is dropped from its result. Only an
    image the browser saw on a page it opened, and only when the catalog may fetch images (``images``)."""
    from .images import ImageError, fetch

    problems: list[str] = []
    fetched: dict[str, str] = {}
    for n, r in enumerate(results):
        url = str(r.pop("image", "") or "").strip()
        if not url:
            continue
        if not cfg.get("images"):
            continue  # a catalog that searches the web, or a vendor whose policy keeps its images out
        if url not in seen:
            problems.append(f"{url}: not an image of a page this search opened")
            continue
        if url not in fetched:
            try:
                data, kind = fetch(url, cfg["hosts"], cfg["user_agent"], int(float(cfg.get("image_max_kb", 768)) * 1024),
                                   float(cfg.get("image_timeout_s", 15)), robots.allowed)
            except ImageError as exc:
                problems.append(str(exc)[:300])
                continue
            name = f"image-{n}.{kind}"
            (folder / name).write_bytes(data)
            fetched[url] = name
        r["image"] = url
        r["image_file"] = fetched[url]
    return problems


def build_server(browser: Browser | None, cfg: dict[str, Any]):
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError

    server = MCPServer("catalog_browser", instructions=(
        "A background browser on one catalog's site. open_page loads a page of it (only its hosts, a few pages per "
        "search); page_text reads more of the last page; report_results gives Gusset the parts you found, each with "
        "its exact product page. Call report_results once, at the end."))
    state: dict[str, Any] = {"pages": 0, "last": None, "opened": [], "images": set()}
    lock = asyncio.Lock()
    robots = SiteRules(cfg["user_agent"])

    @server.tool(structured_output=True)
    async def open_page(url: str) -> dict[str, Any]:
        """Open a page of the catalog's site (an absolute https URL on its hosts) and return its title, its text
        (the first part; page_text reads on), its links on the site and its images (a product's picture, with the
        link it sits in, for report_results' image)."""
        if not cfg.get("browse", True):
            raise ToolError("this catalog searches the web, not the site: use WebSearch")
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not host_in(parts.hostname, cfg["hosts"]):
            raise ToolError(f"{url}: this catalog's browser opens only {', '.join(cfg['hosts'])}")
        async with lock:
            if state["pages"] >= int(cfg["max_pages"]):
                raise ToolError(f"the page budget of this search ({cfg['max_pages']}) is used up: report what you "
                                "found with report_results")
            if not await asyncio.to_thread(robots.allowed, url):
                raise ToolError(f"{url}: the site's robots.txt does not allow Gusset's robot there")
            state["pages"] += 1
            state["opened"].append(url)
            try:
                page = await asyncio.wrap_future(browser.call(lambda fut: browser.load(url, fut)))
            except BrowseError as exc:
                raise ToolError(str(exc)) from exc
        final = from_browser(page.get("url") or url)
        links = []
        for text, href in page.get("links") or []:
            href = from_browser(href)
            if host_in(urllib.parse.urlsplit(href).hostname, cfg["hosts"]):
                links.append({"text": text, "url": href})
        images = []
        for alt, src, link in page.get("images") or []:
            src = from_browser(src)
            if host_in(urllib.parse.urlsplit(src).hostname, cfg["hosts"]):
                images.append({"alt": alt, "url": src, **({"link": from_browser(link)} if link else {})})
                state["images"].add(src)
        state["last"] = {"url": final, "text": page.get("text") or ""}
        if not state["last"]["text"].strip():
            raise ToolError(f"{final}: the site sent Gusset's robot (GussetBot) an empty page; it does not serve "
                            "automated browsers. Do not try other pages: report what you have (maybe nothing).")
        out = {"url": final, "title": page.get("title") or "", "pages_left": int(cfg["max_pages"]) - state["pages"],
               **_limit(state["last"]["text"], 0, int(cfg["text_limit"])), "links": links}
        if cfg.get("images"):
            out["images"] = images
        return out

    @server.tool(structured_output=True)
    async def page_text(offset: int = 0) -> dict[str, Any]:
        """More of the last page's text, from offset (open_page's more_at)."""
        if state["last"] is None:
            raise ToolError("open a page first")
        return {"url": state["last"]["url"], **_limit(state["last"]["text"], max(0, int(offset)),
                                                      int(cfg["text_limit"]))}

    @server.tool(structured_output=True)
    async def report_results(results: list[dict[str, Any]]) -> dict[str, Any]:
        """The parts you found, best first: each {"title": short title with the specs that tell it apart,
        "part_number": the site's part number, "url": its exact product page on the site, "description": optional,
        "specs": optional {name: value}, "image": optional, the URL of the part's own picture from open_page's
        images (never a logo or a banner)}. At most the number the search asked for."""
        good = []
        for r in results or []:
            if isinstance(r, dict) and str(r.get("title") or "").strip() and (r.get("url") or r.get("part_number")):
                good.append({k: r[k] for k in ("title", "part_number", "url", "description", "specs", "image")
                             if r.get(k)})
        good = good[:int(cfg["results"])]
        out = Path(cfg["out"])
        problems = await asyncio.to_thread(_fetch_images, good, cfg, robots, state["images"], out.parent)
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps({"results": good, "opened": state["opened"], "image_problems": problems}),
                       encoding="utf-8")
        state["reported"] = True
        tmp.replace(out)
        reply: dict[str, Any] = {"reported": len(good), "note": "Gusset shows these to the user. You are done."}
        if problems:
            reply["images_refused"] = problems
        return reply

    return server


def main() -> None:
    cfg = json.loads(os.environ[ENV_CONFIG])
    os.environ["QT_QPA_PLATFORM"] = "offscreen"  # never a window, whatever the app's platform
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if "--disable-gpu" not in flags:
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (flags + " --disable-gpu").strip()
    from PySide6.QtCore import QCoreApplication, Qt
    from PySide6.QtGui import QGuiApplication

    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QGuiApplication(sys.argv[:1])
    browser = Browser(cfg) if cfg.get("browse", True) else None
    server = build_server(browser, cfg)

    def serve() -> None:
        try:
            asyncio.run(server.run_stdio_async())
        finally:
            if browser is not None:
                browser.bridge.job.emit(app.quit)  # the agent closed the connection: done
            else:
                os._exit(0)

    threading.Thread(target=serve, daemon=True).start()
    app.exec()
    if browser is not None:
        browser.page.deleteLater()
    os._exit(0)  # the MCP thread may still sit in a blocking stdin read


if __name__ == "__main__":
    main()
