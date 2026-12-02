"""What every Qt WebEngine browser in Gusset shares (the in-app vendor browser the user drives and the
background browser of agentic catalogs): the test rewrites and the test guard.

Tests: ``GUSSET_BROWSER_REWRITE="<a site>=http://127.0.0.1:8000"`` serves that site's pages from a local
stand-in, and ``GUSSET_BROWSER_BLOCK="mcmaster.com"`` blocks (and records) any request to those hosts, so no
test reaches McMaster.
"""

from __future__ import annotations

import os

BLOCKED: list[str] = []  # requests the test guard blocked (this process)


def rewrites() -> list[tuple[str, str]]:
    out = []
    for pair in filter(None, (os.environ.get("GUSSET_BROWSER_REWRITE") or "").split(",")):
        real, _, local = pair.partition("=")
        if real and local:
            out.append((real.rstrip("/"), local.rstrip("/")))
    return out


def to_browser(url: str) -> str:
    """The address the browser loads for ``url`` (a local stand-in in tests)."""
    for real, local in rewrites():
        if url.startswith(real):
            return local + url[len(real):]
    return url


def from_browser(url: str) -> str:
    """The real address of a page the browser loaded."""
    for real, local in rewrites():
        if url.startswith(local):
            return real + url[len(local):]
    return url


def blocked_hosts() -> list[str]:
    return [h.strip().lower() for h in (os.environ.get("GUSSET_BROWSER_BLOCK") or "").split(",") if h.strip()]


def host_in(host: str | None, hosts: list[str] | tuple[str, ...]) -> bool:
    host = (host or "").lower()
    return any(host == h or host.endswith("." + h) for h in (x.lower() for x in hosts))


def make_guard(hosts: list[str], parent=None):
    """A request interceptor that blocks (and records in ``BLOCKED``) every request to ``hosts``."""
    from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor

    class Guard(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info) -> None:  # noqa: N802 - Qt override
            if host_in(info.requestUrl().host(), hosts):
                BLOCKED.append(info.requestUrl().toString())
                info.block(True)

    return Guard(parent)
