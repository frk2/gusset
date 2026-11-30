"""The one HTTP client a maker's stock downloader uses.

Plain ``urllib``: a ``User-Agent: Gusset/<version>`` with no contact details, no cookies, no account and no
user data. A GET sends the validators (ETag, Last-Modified) saved from the last good download, so a source
that supports conditional requests answers 304 Not Modified. ``GUSSET_STOCK_ORIGIN`` sends every request to
another origin with the same path (the tests' local server, or a closed port to check offline behaviour);
``GUSSET_NO_NETWORK`` refuses every host but the loopback.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from ... import __version__

ORIGIN_ENV = "GUSSET_STOCK_ORIGIN"
NO_NETWORK_ENV = "GUSSET_NO_NETWORK"
TIMEOUT = 60
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class StockError(RuntimeError):
    """A download or a conversion failed; the text is for the user (the last good copy is kept)."""


class Offline(StockError):
    """The network is off or the source cannot be reached."""


def user_agent() -> str:
    return f"Gusset/{__version__}"


def resolve(url: str) -> str:
    """``url`` with its scheme and host replaced by ``GUSSET_STOCK_ORIGIN`` when that is set."""
    origin = os.environ.get(ORIGIN_ENV)
    if not origin:
        return url
    u, o = urllib.parse.urlsplit(url), urllib.parse.urlsplit(origin)
    return urllib.parse.urlunsplit((o.scheme, o.netloc, u.path, u.query, ""))


@dataclass
class Response:
    url: str
    status: int
    body: bytes = b""
    etag: str | None = None
    last_modified: str | None = None

    @property
    def not_modified(self) -> bool:
        return self.status == 304

    def text(self) -> str:
        return self.body.decode("utf-8")

    def json(self) -> Any:
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise StockError(f"{self.url} did not return JSON ({exc})") from exc


@dataclass
class Http:
    """One download's requests. ``validators`` (url -> {"etag", "last_modified"}) come from the last good
    download; ``seen`` collects the new ones, saved only when the download succeeds."""

    validators: dict[str, dict[str, str]] = field(default_factory=dict)
    seen: dict[str, dict[str, str]] = field(default_factory=dict)
    requests: int = 0

    def _open(self, url: str, data: bytes | None, headers: dict[str, str]) -> Response:
        real = resolve(url)
        host = urllib.parse.urlsplit(real).hostname or ""
        if os.environ.get(NO_NETWORK_ENV) and host not in LOOPBACK:
            raise Offline(f"network access is off ({NO_NETWORK_ENV})")
        req = urllib.request.Request(real, data=data, headers={"User-Agent": user_agent(), **headers})
        self.requests += 1
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # noqa: S310 - maker URLs from makers.toml
                return Response(url, resp.status, resp.read(), resp.headers.get("ETag"),
                                resp.headers.get("Last-Modified"))
        except urllib.error.HTTPError as exc:
            if exc.code == 304:
                return Response(url, 304)
            raise StockError(f"{real} answered HTTP {exc.code} {exc.reason}") from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise Offline(f"cannot reach {urllib.parse.urlsplit(real).netloc}: {reason}") from exc

    def get(self, url: str, accept: str = "*/*", conditional: bool = True) -> Response:
        """GET ``url``; with ``conditional`` (and validators from the last good download) a 304 is possible."""
        headers = {"Accept": accept}
        v = self.validators.get(url, {}) if conditional else {}
        if v.get("etag"):
            headers["If-None-Match"] = v["etag"]
        if v.get("last_modified"):
            headers["If-Modified-Since"] = v["last_modified"]
        resp = self._open(url, None, headers)
        if resp.not_modified:
            self.seen[url] = dict(v)
        else:
            self.seen[url] = {k: val for k, val in (("etag", resp.etag), ("last_modified", resp.last_modified)) if val}
        return resp

    def post_json(self, url: str, payload: Any, accept: str = "application/json") -> Response:
        return self._open(url, json.dumps(payload).encode(), {"Content-Type": "application/json", "Accept": accept})
