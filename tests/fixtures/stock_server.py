"""A local stand-in for the makers' public stock sources, so no test reaches a maker.

It answers on 127.0.0.1 at the same paths as the real sources (``GUSSET_STOCK_ORIGIN`` points Gusset at it),
from saved copies in ``tests/fixtures/stock/sources`` and the synthetic SendCutSend and Fabworks catalogs:

  POST /api/mcp                         OSH Cut's MCP ``list_materials`` (the JMESPath forms Gusset sends)
  GET  /docs/manufacturing-rules.txt    RMFG's rules (an ETag only when ``rmfg_etag`` is set: RMFG sends none)
  GET  /sendcutsend-catalog.json        SendCutSend's two JSON files, with Last-Modified (304 when unchanged)
  GET  /sendcutsend-specs.json
  GET  /llms/catalog.json               Fabworks' two JSON feeds, with independently versioned ETags
  GET  /llms/specs.json
  GET  /fixture/<stock>.toml            a whole stock file (tests/fixtures/stock), for a test's own downloader

``broken`` serves a page whose layout changed; ``down`` answers 503;
``files`` overrides a fixture stock file's text. Every request is recorded in ``requests``.
"""

from __future__ import annotations

import http.server
import json
import re
import threading
from pathlib import Path
from typing import Any

FIX = Path(__file__).resolve().parent
SOURCES = FIX / "stock" / "sources"
SCS = FIX / "makers" / "sendcutsend"
FABWORKS = FIX / "makers" / "fabworks"
LAST_MODIFIED = "Tue, 24 Nov 2026 18:22:03 GMT"


class StockServer:
    def __init__(self):
        self.osh = json.loads((SOURCES / "oshcut_mcp.json").read_text(encoding="utf-8"))
        self.rules = (SOURCES / "rmfg_manufacturing-rules.txt").read_text(encoding="utf-8")
        self.scs = {"/sendcutsend-catalog.json": (SCS / "catalog.json").read_bytes(),
                    "/sendcutsend-specs.json": (SCS / "specs.json").read_bytes()}
        self.fabworks = {f"/llms/{name}.json": (FABWORKS / f"{name}.json").read_bytes()
                         for name in ("catalog", "specs")}
        self.fabworks_etags = {path: '"rev-1"' for path in self.fabworks}
        self.last_modified = LAST_MODIFIED
        self.rmfg_etag: str | None = None
        self.broken: set[str] = set()
        self.down: set[str] = set()
        self.files: dict[str, str] = {}
        self.requests: list[dict[str, Any]] = []
        self.httpd: http.server.ThreadingHTTPServer | None = None

    # -------------------------------------------------------------- answers
    def mcp(self, body: dict[str, Any]) -> str:
        expr = body["params"]["arguments"]["jmespath"]
        if "oshcut" in self.broken:
            result: Any = {"materials": "a new layout"}
        elif m := re.fullmatch(r"length\((\w+)\)", expr):
            result = len(self.osh[m.group(1)])
        elif m := re.fullmatch(r"(\w+)\[(\d+):(\d+)\]\.\[(.+)\]", expr):
            rows = self.osh[m.group(1)][int(m.group(2)):int(m.group(3))]
            fields = m.group(4).split(",")
            result = [[r.get(f) for f in fields] for r in rows]
        elif expr in self.osh:
            result = self.osh[expr]
        else:
            raise ValueError(f"the stand-in does not know {expr!r}")
        msg = {"jsonrpc": "2.0", "id": body.get("id", 1),
               "result": {"content": [{"type": "text", "text": json.dumps(result)}]}}
        return f"event: message\ndata: {json.dumps(msg)}\n\n"

    # ---------------------------------------------------------------- server
    def __enter__(self) -> StockServer:
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def _record(self, body: bytes = b"") -> None:
                owner.requests.append({"method": self.command, "path": self.path, "headers": dict(self.headers),
                                       "body": body.decode("utf-8", "replace")})

            def _send(self, code: int, body: bytes = b"", ctype: str = "text/plain", headers: dict | None = None):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self._record(body)
                if self.path != "/api/mcp":
                    return self._send(404)
                if "oshcut" in owner.down:
                    return self._send(503, b"unavailable")
                self._send(200, owner.mcp(json.loads(body)).encode(), "text/event-stream")

            def do_GET(self):  # noqa: N802
                self._record()
                if self.path == "/docs/manufacturing-rules.txt":
                    if "rmfg" in owner.down:
                        return self._send(503, b"unavailable")
                    if owner.rmfg_etag and self.headers.get("If-None-Match") == owner.rmfg_etag:
                        return self._send(304, headers={"ETag": owner.rmfg_etag})
                    text = "<html><body>We moved things around</body></html>" if "rmfg" in owner.broken else owner.rules
                    return self._send(200, text.encode(), "text/plain; charset=utf-8",
                                      {"ETag": owner.rmfg_etag} if owner.rmfg_etag else None)
                if self.path in owner.scs:
                    if "sendcutsend" in owner.down:
                        return self._send(503, b"unavailable")
                    if self.headers.get("If-Modified-Since") == owner.last_modified:
                        return self._send(304, headers={"Last-Modified": owner.last_modified})
                    body = b'{"materials": [' if "sendcutsend" in owner.broken else owner.scs[self.path]
                    return self._send(200, body, "application/json", {"Last-Modified": owner.last_modified})
                if self.path in owner.fabworks:
                    if "fabworks" in owner.down:
                        return self._send(503, b"unavailable")
                    etag = owner.fabworks_etags[self.path]
                    if "fabworks" not in owner.broken and self.headers.get("If-None-Match") == etag:
                        return self._send(304, headers={"ETag": etag})
                    body = b'{"materials": []}' if "fabworks" in owner.broken else owner.fabworks[self.path]
                    return self._send(200, body, "application/json", {"ETag": etag})
                if m := re.fullmatch(r"/fixture/(stock_\w+)\.toml", self.path):
                    text = owner.files.get(m.group(1))
                    if text is None:
                        text = (FIX / "stock" / f"{m.group(1)}.toml").read_text(encoding="utf-8")
                    return self._send(200, text.encode(), "text/plain; charset=utf-8")
                self._send(404)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()

    @property
    def url(self) -> str:
        assert self.httpd is not None
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def paths(self) -> list[str]:
        return [r["path"] for r in self.requests]


def closed_port() -> str:
    """An origin on 127.0.0.1 where nothing listens (offline)."""
    import socket

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}"


if __name__ == "__main__":  # the release workflow's installed-app smoke test: serve until killed
    import argparse
    import time

    ap = argparse.ArgumentParser(description="Serve the makers' saved stock sources on 127.0.0.1")
    ap.add_argument("--port-file", help="write the origin (http://127.0.0.1:<port>) to this file")
    args = ap.parse_args()
    with StockServer() as srv:
        print(srv.url, flush=True)
        if args.port_file:
            Path(args.port_file).write_text(srv.url, encoding="utf-8")
        while True:
            time.sleep(3600)
