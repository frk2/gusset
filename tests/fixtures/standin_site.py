"""A local stand-in for a vendor's web pages, for the in-app browser and the catalogs' background browser tests
(never McMaster's site): a robots.txt, a page that is empty for robots, a search page, a product page with a "Download STEP" link, the STEP (served as an attachment
whose name has no part number, so Gusset must read it from the page URL) and a PDF (not a STEP:
the browser refuses it). Product images for the catalogs' image fetch (``/img/``): the part's picture (a PNG
drawn here), a tiny logo, one larger than any cap (``big.png``), one that is not an image (``fake.png``), one that
redirects off the site (``away.png``) and one robots.txt disallows (``/orders/photo.png``). Everything is
generated here."""

from __future__ import annotations

import html
import struct
import threading
import urllib.parse
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STYLE = """
body { font: 14px/1.45 -apple-system, Segoe UI, Roboto, sans-serif; margin: 0; color: #222; background: #fff; }
header { background: #3d3a36; color: #fff; padding: 10px 16px; font-weight: 600; }
header small { font-weight: 400; color: #d8d2c4; margin-left: 8px; }
main { padding: 14px 18px; max-width: 760px; }
.row { display: flex; gap: 14px; border-bottom: 1px solid #e3ded4; padding: 10px 0; }
.pn { font-family: ui-monospace, monospace; color: #8a5a00; }
a.button { display: inline-block; background: #2f6fde; color: #fff; padding: 6px 12px; border-radius: 4px;
           text-decoration: none; margin-top: 8px; }
table { border-collapse: collapse; margin-top: 8px; } td { border: 1px solid #e3ded4; padding: 4px 10px; }
"""


ROBOTS = """User-agent: ClaudeBot
User-agent: GPTBot
Disallow: /

User-agent: *
Allow: /*.css
Disallow: /orders
Disallow: /?
Disallow: /_
"""


def png(size: int, rgb: tuple[int, int, int], ring: bool = True) -> bytes:
    """A PNG drawn here: a ring (a bearing's face) or a filled square, on transparency."""
    rows = []
    c = (size - 1) / 2
    for y in range(size):
        row = bytearray(b"\x00")
        for x in range(size):
            r = ((x - c) ** 2 + (y - c) ** 2) ** 0.5 / (size / 2)
            on = 0.42 < r < 0.95 if ring else True
            shade = 1.0 - 0.35 * max(0.0, (x + y) / (2 * size) - 0.2)
            row += bytes([int(rgb[0] * shade), int(rgb[1] * shade), int(rgb[2] * shade), 255 if on else 0])
        rows.append(bytes(row))

    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b""))


PART_IMAGE = png(96, (196, 140, 72))  # a bronze sleeve bearing
LOGO = png(24, (61, 58, 54), ring=False)


def _page(title: str, body: str) -> bytes:
    return (f"<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title>"
            f"<style>{STYLE}</style></head><body><header>Stand-in vendor site<small>local test page, not "
            f"McMaster-Carr</small></header><main>{body}</main></body></html>").encode()


class StandinSite:
    def __init__(self, step_bytes: bytes):
        self.step = step_bytes
        self.requests: list[str] = []
        self.agents: dict[str, str] = {}  # path -> the User-Agent that asked for it
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, body: bytes, ctype="text/html; charset=utf-8", headers=None):
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                site.requests.append(self.path)
                site.agents[self.path] = self.headers.get("User-Agent", "")
                path = urllib.parse.unquote(self.path)
                if path == "/img/12345A678.png":
                    return self._send(200, PART_IMAGE, "image/png")
                if path == "/img/logo.png":
                    return self._send(200, LOGO, "image/png")
                if path == "/img/big.png":  # a PNG header, then far more than any image cap
                    return self._send(200, PART_IMAGE[:16] + b"\x00" * (2 * 1024 * 1024), "image/png")
                if path == "/img/fake.png":  # says it is a PNG, is a page
                    return self._send(200, b"<!doctype html><p>not an image</p>", "image/png")
                if path == "/img/away.png":
                    self.send_response(302)
                    self.send_header("Location", "https://elsewhere.example/photo.png")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                if path == "/orders/photo.png":
                    return self._send(200, PART_IMAGE, "image/png")
                if path.startswith("/cad/") and path.lower().endswith(".step"):
                    name = path.rsplit("/", 1)[-1]
                    return self._send(200, site.step, "application/step",
                                      {"Content-Disposition": f'attachment; filename="{name}"'})
                if path.endswith(".pdf"):
                    return self._send(200, b"%PDF-1.4 stand-in", "application/pdf",
                                      {"Content-Disposition": 'attachment; filename="drawing.pdf"'})
                if path.strip("/").upper() == "12345A678":
                    body = ("<h2>Flanged Sleeve Bearing</h2><div class='pn'>12345A678</div>"
                            "<table><tr><td>For shaft</td><td>8 mm</td></tr><tr><td>OD</td><td>22 mm</td></tr>"
                            "<tr><td>Flange OD</td><td>26 mm</td></tr></table>"
                            "<a class='button' href='/cad/12345A678/bushing.STEP'>Download 3-D STEP</a> "
                            "<a class='button' href='/cad/12345A678/drawing.pdf'>Download PDF drawing</a>")
                    return self._send(200, _page("12345A678 Flanged Sleeve Bearing", body))
                if path == "/robots.txt":  # like McMaster's: training crawlers barred, the rest kept off a few paths
                    return self._send(200, ROBOTS.encode(), "text/plain")
                if path.rstrip("/") == "/blank":  # what a site that serves robots nothing answers
                    return self._send(200, b"", "text/html")
                if path == "/":
                    return self._send(200, _page("Stand-in vendor", "<p>Search for a part.</p>"))
                query = path.strip("/")
                body = (f"<p><img src='/img/logo.png' alt='Stand-in vendor' width='24' height='24'></p>"
                        f"<h2>Results for “{html.escape(query)}”</h2>"
                        "<div class='row'><a href='/12345A678/'><img src='/img/12345A678.png' alt='Flanged Sleeve "
                        "Bearing' width='96' height='96'></a><div><a href='/12345A678/'>Flanged Sleeve Bearing</a> "
                        "<span class='pn'>12345A678</span><br>8 mm ID, 22 mm OD, bronze</div></div>"
                        "<div class='row'><div>Ball Bearing, 75 mm shaft <span class='pn'>99999K99</span></div></div>")
                return self._send(200, _page(f"Search: {query}", body))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
