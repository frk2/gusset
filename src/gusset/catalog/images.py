"""Images of the parts in the Components panel's results. Pure Python (no Qt): the panel, the kernel worker and the
background browser share it.

Where a row's image comes from (design.md, "Catalogs"):

* the built-in catalog: rendered in the kernel worker from the generated model (``catalog/thumbnail.py``),
  cached in the user's cache folder (``thumbnail_path``) per entry, size and params;
* a local catalog: its part's ``image``, a file next to the catalog file or an https URL (``fetch``);
* an agentic catalog that searches with the background browser: the image the agent reported, which the browser
  fetched once from the catalog's site (``fetch``) and Gusset keeps in memory (``remember``);
* a catalog that searches the web: none, a placeholder.

Nothing fetched from the network is written to disk: a vendor's data stays out of global caches. ``fetch`` is the
only code that downloads an image: only from the hosts it is given (the catalog's site), never from a vendor whose
policy says ``product_images = false``, within the site's robots.txt for GussetBot when a check is
given, as GussetBot, and only a PNG, JPEG, GIF or WebP no larger than the cap.
"""

from __future__ import annotations

import collections
import hashlib
import json
import os
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

CACHE_ENV = "GUSSET_CACHE"
THUMB_VERSION = 1  # bump when the renderer's look changes: old thumbnails are not reused
MEMORY_LIMIT = 240  # images kept in memory (the newest)
LOCAL_FILE_MAX = 8 * 1024 * 1024  # a local catalog's image file
MAGIC = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"), (b"GIF87a", "gif"), (b"GIF89a", "gif"))


class ImageError(RuntimeError):
    pass


# ---------------------------------------------------------------------- the user's cache (built-in renders only)
def cache_dir() -> Path:
    """Gusset's cache folder: Linux ``$XDG_CACHE_HOME/gusset``, Windows ``%LOCALAPPDATA%\\Gusset\\Cache``, macOS
    ``~/Library/Caches/Gusset`` (``GUSSET_CACHE`` overrides it)."""
    if os.environ.get(CACHE_ENV):
        return Path(os.environ[CACHE_ENV]).expanduser()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Gusset" / "Cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "Gusset"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "gusset"


def thumbnail_settings() -> dict[str, Any]:
    from .index import catalog_data

    return dict(catalog_data().get("thumbnail") or {})


def thumbnail_key(entry_id: str, choices: dict[str, Any] | None = None) -> str:
    """The cache key of a built-in entry's render: what the model is built from (generator, size, params) and how it
    is drawn: choices that are not the generator's params share one image."""
    from .index import entry

    e = entry(entry_id)
    blob = json.dumps({"v": THUMB_VERSION, "generator": e.generator, "size": e.size, "family": e.family,
                       "params": e.generator_params(choices), "look": thumbnail_settings()},
                      sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


def thumbnail_path(entry_id: str, choices: dict[str, Any] | None = None) -> Path:
    return cache_dir() / "thumbnails" / f"{thumbnail_key(entry_id, choices)}.png"


# ---------------------------------------------------------------------- memory (images from the network)
_MEMORY: collections.OrderedDict[str, bytes] = collections.OrderedDict()
_LOCK = threading.Lock()


def remember(key: str, data: bytes) -> None:
    with _LOCK:
        _MEMORY[key] = data
        _MEMORY.move_to_end(key)
        while len(_MEMORY) > MEMORY_LIMIT:
            _MEMORY.popitem(last=False)


def recall(key: str) -> bytes | None:
    with _LOCK:
        data = _MEMORY.get(key)
        if data is not None:
            _MEMORY.move_to_end(key)
        return data


def forget_all() -> None:
    with _LOCK:
        _MEMORY.clear()


# ---------------------------------------------------------------------- checks
def sniff(data: bytes) -> str | None:
    """The image's type from its first bytes (png, jpg, gif, webp), or None: never trust a server's word."""
    for magic, kind in MAGIC:
        if data.startswith(magic):
            return kind
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def host_in(host: str | None, hosts: list[str] | tuple[str, ...]) -> bool:
    host = (host or "").lower()
    return any(host == h or host.endswith("." + h) for h in (x.lower() for x in hosts))


def refused_by_vendor(host: str | None) -> str | None:
    """Why no image may come from ``host``: a registered vendor's host whose policy keeps its images out."""
    from .. import vendors

    for vid in vendors.vendors():
        v = vendors.get(vid)
        if v is not None and not v.policy.product_images and host_in(host, v.web_hosts):
            return f"{v.name}'s images are never fetched (its policy); its rows show a placeholder"
    return None


def local_file(path: str | Path) -> bytes:
    """A local catalog's image file, checked."""
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError as exc:
        raise ImageError(f"{p}: {exc.strerror or exc}") from exc
    if size > LOCAL_FILE_MAX:
        raise ImageError(f"{p.name} is larger than {LOCAL_FILE_MAX // (1024 * 1024)} MB")
    data = p.read_bytes()
    if sniff(data) is None:
        raise ImageError(f"{p.name} is not a PNG, JPEG, GIF or WebP image")
    return data


def _loopback(host: str | None) -> bool:
    return (host or "").lower() in ("127.0.0.1", "localhost", "::1")


# ---------------------------------------------------------------------- the one image download
def fetch(url: str, hosts: list[str], user_agent: str, max_bytes: int, timeout: float = 15.0,
          allowed: Callable[[str], bool] | None = None) -> tuple[bytes, str]:
    """Download one image (``url``, a real address) from the catalog's ``hosts``: (bytes, kind). Refused: another
    host (also by a redirect), a vendor whose policy keeps its images out, a path the site's robots.txt disallows
    (``allowed``), anything larger than ``max_bytes`` or not a PNG, JPEG, GIF or WebP. Tests serve the site from a
    local stand-in (``GUSSET_BROWSER_REWRITE``); with ``GUSSET_NO_NETWORK`` only the loopback is reached."""
    from ..webguard import from_browser, to_browser

    def check(real: str) -> None:
        parts = urllib.parse.urlsplit(real)
        if parts.scheme not in ("http", "https"):
            raise ImageError(f"{real}: not a web address")
        if not host_in(parts.hostname, hosts):
            raise ImageError(f"{real}: images come only from the catalog's site ({', '.join(hosts)})")
        why = refused_by_vendor(parts.hostname)
        if why:
            raise ImageError(why)
        if allowed is not None and not allowed(real):
            raise ImageError(f"{real}: the site's robots.txt does not allow Gusset's robot there")
        target = urllib.parse.urlsplit(to_browser(real)).hostname
        if os.environ.get("GUSSET_NO_NETWORK") and not _loopback(target):
            raise ImageError(f"network access is off (GUSSET_NO_NETWORK); not contacting {target}")

    class OnSite(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802 - urllib's name
            check(from_browser(urllib.parse.urljoin(req.full_url, newurl)))
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    check(url)
    opener = urllib.request.build_opener(OnSite)
    req = urllib.request.Request(to_browser(url), headers={
        "User-Agent": user_agent, "Accept": "image/png,image/jpeg,image/gif,image/webp;q=0.9,*/*;q=0.1"})
    try:
        with opener.open(req, timeout=timeout) as resp:  # noqa: S310 - checked above: the catalog's own site
            length = resp.headers.get("Content-Length")
            if length and length.isdigit() and int(length) > max_bytes:
                raise ImageError(f"{url}: the image is {int(length) // 1024} KB; the most Gusset takes is "
                                 f"{max_bytes // 1024} KB")
            data = resp.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        raise ImageError(f"{url}: HTTP {exc.code}") from exc
    except (OSError, ValueError) as exc:  # a redirect off the site raises ImageError itself, through urllib
        raise ImageError(f"{url}: {getattr(exc, 'reason', exc)}") from exc
    if len(data) > max_bytes:
        raise ImageError(f"{url}: the image is larger than {max_bytes // 1024} KB, the most Gusset takes")
    kind = sniff(data)
    if kind is None:
        raise ImageError(f"{url}: not a PNG, JPEG, GIF or WebP image")
    return data, kind


def robot_user_agent() -> str:
    """The user agent the image fetch says (the agentic catalogs' GussetBot)."""
    from .. import __version__
    from .sources import agentic_defaults

    return str(agentic_defaults().get("user_agent") or "GussetBot/{version}").replace("{version}", __version__)
