"""McMaster-Carr's Product Information API (https://www.mcmaster.com/help/api/), for customers
McMaster has approved: a client certificate McMaster issues plus the account's user name and
password. This module is the only code in Gusset that sends requests to McMaster.

Requests (the base in ``data/vendors.toml``, TLS with the client certificate):
  POST   /v1/login                {"UserName", "Password"} → {"AuthToken", "ExpirationTS"} (24 h)
  POST   /v1/logout
  PUT    /v1/products             {"URL": <the part's product URL>}: subscribe to a product
  DELETE /v1/products             {"URL": ...}: unsubscribe
  GET    /v1/products/<pn>        description, specifications, Links (incl. "3-D STEP")
  GET    /v1/products/<pn>/price
  GET    /v1/cad/<path>           a CAD file named by a product's Links
There is no search: lookup is by part number.

Limits: subscriptions count against a per-user cap and CAD downloads are rate-limited, so Gusset
reuses the token until shortly before it expires (kept in the keyring, shared by the app and the MCP
server), reuses a subscription it or the account already has (it asks for the product before it
subscribes), offers ``unsubscribe`` when a part leaves a project, and after a 429 or a limit message
makes no request at all until the backoff has passed. One re-login after a 401 is the only retry.

Tests point ``GUSSET_MCMASTER_API`` at a local mock (and ``GUSSET_MCMASTER_CA`` at its CA); no test
contacts McMaster.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import shutil
import ssl
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .base import NotConfigured, RateLimited, VendorError

if TYPE_CHECKING:
    from .mcmaster import McMasterVendor

ENV_BASE = "GUSSET_MCMASTER_API"
ENV_CA = "GUSSET_MCMASTER_CA"


class ApiError(VendorError):
    def __init__(self, status: int, message: str):
        super().__init__(f"McMaster API error {status}: {message}")
        self.status = status
        self.message = message


def _message(payload: bytes) -> str:
    try:
        data = json.loads(payload or b"{}")
    except ValueError:
        return payload[:200].decode("utf-8", "replace").strip()
    if isinstance(data, dict):
        for key in ("ErrorMessage", "ErrorDescription", "Message", "message", "error"):
            if data.get(key):
                return str(data[key])
    return str(data)[:200]


def _epoch(ts: Any, default: float) -> float:
    if isinstance(ts, (int, float)):
        return float(ts)
    if isinstance(ts, str) and ts:
        try:
            when = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=dt.UTC)
            return when.timestamp()
        except ValueError:
            pass
    return default


class McMasterApi:
    def __init__(self, vendor: McMasterVendor, now=time.time):
        self.vendor = vendor
        self.s = vendor.settings
        self.cfg = vendor.data()["api"]
        self.base = (os.environ.get(ENV_BASE) or self.cfg["base"]).rstrip("/")
        self.now = now
        self._ctx: ssl.SSLContext | None = None
        self.requests = 0  # sent by this client (tests read it)

    # ------------------------------------------------------------ transport
    def _context(self) -> ssl.SSLContext:
        if self._ctx is not None:
            return self._ctx
        cert = self.s.get("certificate")
        if not cert:
            raise NotConfigured("McMaster's API needs the client certificate McMaster issued (Settings → Vendors)")
        path = Path(cert).expanduser()
        if not path.is_file():
            raise NotConfigured(f"the McMaster client certificate {path} does not exist (Settings → Vendors)")
        password = self.s.get("certificate_password")
        ctx = ssl.create_default_context(cafile=os.environ.get(ENV_CA) or None)
        if path.suffix.lower() in (".pfx", ".p12"):
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.serialization import pkcs12

            try:
                key, crt, extra = pkcs12.load_key_and_certificates(path.read_bytes(),
                                                                   password.encode() if password else None)
            except ValueError as exc:
                raise NotConfigured("the McMaster certificate could not be opened: check its password "
                                    "(Settings → Vendors)") from exc
            if key is None or crt is None:
                raise NotConfigured("the McMaster certificate file has no private key")
            pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption())
            pem += crt.public_bytes(serialization.Encoding.PEM)
            for c in extra or []:
                pem += c.public_bytes(serialization.Encoding.PEM)
            # ssl loads a certificate chain only from a file: a private folder, removed at once
            folder = tempfile.mkdtemp(prefix="gusset-mc-")
            try:
                tmp = Path(folder) / "client.pem"
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(pem)
                ctx.load_cert_chain(str(tmp))
            finally:
                shutil.rmtree(folder, ignore_errors=True)
        else:
            try:
                ctx.load_cert_chain(str(path), password=password or None)
            except (ssl.SSLError, OSError) as exc:
                raise NotConfigured(f"the McMaster certificate could not be loaded: {exc}") from exc
        self._ctx = ctx
        return ctx

    def _check_backoff(self) -> None:
        until = float(self.s.state("blocked_until") or 0)
        if until > self.now():
            when = dt.datetime.fromtimestamp(until).strftime("%H:%M")
            raise RateLimited(f"McMaster's API limit was reached; Gusset makes no McMaster API request until "
                              f"{when}. Meanwhile the user can download the STEP in Gusset's McMaster browser.", until)

    def _limited(self, retry_after: str | None, message: str) -> RateLimited:
        hits = int(self.s.state("limit_hits") or 0) + 1
        try:
            wait = float(retry_after) if retry_after else None
        except ValueError:
            wait = None
        if wait is None:
            wait = min(float(self.cfg["backoff_s"]) * 2 ** (hits - 1), float(self.cfg["backoff_max_s"]))
        until = self.now() + wait
        self.s.set_state("blocked_until", until)
        self.s.set_state("limit_hits", hits)
        when = dt.datetime.fromtimestamp(until).strftime("%H:%M")
        return RateLimited(f"McMaster's API limit was reached ({message}); Gusset makes no McMaster API request "
                           f"until {when}", until)

    def _send(self, method: str, path: str, body: Any = None, token: str | None = None, raw: bool = False) -> Any:
        self._check_backoff()
        headers = {"Accept": "application/json", "User-Agent": "Gusset"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=self._context()))
        self.requests += 1
        try:
            with opener.open(req, timeout=float(self.cfg["timeout_s"])) as resp:
                payload = resp.read()
        except urllib.error.HTTPError as exc:
            payload = exc.read()
            msg = _message(payload)
            if exc.code == 429 or (exc.code in (400, 403) and "limit" in msg.lower()):
                raise self._limited(exc.headers.get("Retry-After"), msg) from None
            raise ApiError(exc.code, msg) from None
        except urllib.error.URLError as exc:
            raise VendorError(f"McMaster's API is not reachable: {exc.reason}") from None
        if self.s.state("limit_hits"):
            self.s.set_state("limit_hits", None)
        if raw:
            return payload
        return json.loads(payload) if payload.strip() else None

    # ------------------------------------------------------------ session
    def _token(self, fresh: bool = False) -> str:
        cached = self.s.get_secret("token")
        if cached and not fresh:
            with contextlib.suppress(ValueError, KeyError, TypeError):
                tok = json.loads(cached)
                if float(tok["expires"]) - float(self.cfg["token_margin_s"]) > self.now():
                    return tok["token"]
        return self.login()

    def login(self) -> str:
        user, password = self.s.get("username"), self.s.get("password")
        if not user or not password:
            raise NotConfigured("McMaster's API needs the account's user name and password (Settings → Vendors)")
        out = self._send("POST", "/v1/login", {"UserName": user, "Password": password})
        token = (out or {}).get("AuthToken")
        if not token:
            raise VendorError("McMaster's API login returned no token")
        expires = _epoch((out or {}).get("ExpirationTS"), self.now() + 24 * 3600)
        self.s.set_secret("token", json.dumps({"token": token, "expires": expires}))
        return token

    def logout(self) -> None:
        cached = self.s.get_secret("token")
        self.s.set_secret("token", None)
        if cached:
            with contextlib.suppress(VendorError, ValueError, KeyError):
                self._send("POST", "/v1/logout", token=json.loads(cached)["token"])

    def _call(self, method: str, path: str, body: Any = None, raw: bool = False) -> Any:
        try:
            return self._send(method, path, body, token=self._token(), raw=raw)
        except ApiError as exc:
            if exc.status != 401:
                raise
        return self._send(method, path, body, token=self._token(fresh=True), raw=raw)  # the one retry

    # ------------------------------------------------------------ products
    def subscriptions(self) -> list[str]:
        return list(self.s.state("subscriptions") or [])

    def _record(self, pn: str, on: bool) -> None:
        subs = [p for p in self.subscriptions() if p != pn]
        if on:
            subs.append(pn)
        self.s.set_state("subscriptions", sorted(subs))

    def _url(self, pn: str) -> str:
        return self.vendor.data()["api_product_url"].format(part_number=urllib.parse.quote(pn, safe=""))

    def product(self, pn: str) -> dict[str, Any]:
        """The product's information, subscribing first only when neither Gusset nor the account
        has a subscription to it."""
        path = f"/v1/products/{urllib.parse.quote(pn, safe='')}"
        known = pn in self.subscriptions()
        try:
            info = self._call("GET", path)
            if not known:
                self._record(pn, True)  # the account already had it: reuse, add nothing
            return info
        except ApiError as exc:
            if exc.status not in (400, 403, 404):
                raise
            if known:
                self._record(pn, False)
        self._call("PUT", "/v1/products", {"URL": self._url(pn)})
        self._record(pn, True)
        return self._call("GET", path)

    def price(self, pn: str) -> list[dict[str, Any]]:
        if pn not in self.subscriptions():
            self.product(pn)
        out = self._call("GET", f"/v1/products/{urllib.parse.quote(pn, safe='')}/price")
        return out if isinstance(out, list) else [out] if out else []

    def cad_link(self, info: dict[str, Any], fmt: str = "step") -> str | None:
        keys = [k.lower() for k in self.cfg["cad_links"].get(fmt, [])]
        for link in info.get("Links") or []:
            if str(link.get("Key", "")).lower() in keys:
                return str(link.get("Value") or "")
        return None

    def cad(self, pn: str, fmt: str = "step") -> tuple[bytes, str]:
        """(the file's bytes, its file name) of the product's CAD in ``fmt``."""
        info = self.product(pn)
        link = self.cad_link(info, fmt)
        if not link:
            raise VendorError(f"McMaster offers no {fmt.upper()} model for {pn}")
        parts = urllib.parse.urlsplit(link)
        if parts.scheme and parts.netloc and urllib.parse.urlsplit(self.base).netloc != parts.netloc:
            raise VendorError(f"McMaster's CAD link for {pn} points outside its API ({parts.netloc})")
        path = urllib.parse.quote(parts.path, safe="/%") + (f"?{parts.query}" if parts.query else "")
        if not path.startswith("/v1/cad/"):
            raise VendorError(f"unexpected CAD link for {pn}: {link}")
        data = self._call("GET", path, raw=True)
        name = urllib.parse.unquote(parts.path.rsplit("/", 1)[-1]) or f"{pn}.step"
        return data, name

    def unsubscribe(self, pn: str) -> None:
        self._call("DELETE", "/v1/products", {"URL": self._url(pn)})
        self._record(pn, False)
