"""OSH Cut's public API: its MCP endpoint (JSON-RPC over HTTP, no account), used for the live DFM
check, the quote and the user's cart.

* Check: a sheet part goes to ``check_manufacturability`` in its OSH Cut sheet (the stock row's
  ``id``, OSH Cut's material_sheet_id), which saves nothing. A tube has no such check: its findings
  come from the quote cart below.
* Quote: OSH Cut prices only a cart (parts share material and setup), so Gusset keeps one quote cart
  per project (a draft order nobody checks out; its guid in ``.gusset/makers/oshcut/state.json``),
  puts only the part in it and asks ``quote_cart`` for the total per lead time.
* Cart, on the user's click only: the parts go into the project's cart (the parts Gusset put there
  before are replaced, anything the user added on OSH Cut's site stays) and the user gets its link.
  Checkout, shipping, tax and payment happen on OSH Cut's cart page; Gusset never checks out.

Tests point ``GUSSET_OSHCUT_API`` at ``tests/fixtures/mock_makers.py``; nothing here runs in tests
against OSH Cut.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from . import live
from .live import LiveClient, LiveError, finding

DEFAULT_URL = "https://app.oshcut.com/api/mcp"
CART_PAGE = "https://app.oshcut.com/cart/"


def _parse_rpc(content_type: str, body: bytes) -> dict[str, Any]:
    text = body.decode("utf-8")
    if "text/event-stream" in content_type:
        data = [ln[5:].strip() for ln in text.splitlines() if ln.startswith("data:")]
        if not data:
            raise LiveError("OSH Cut sent an empty event stream")
        text = data[-1]
    try:
        return json.loads(text)
    except ValueError as exc:
        raise LiveError(f"OSH Cut sent something that is not JSON: {text[:200]}") from exc


class OshCutClient(LiveClient):
    maker_id = "oshcut"

    def __init__(self, url: str | None = None):
        self.url = url or live.api_url("oshcut", DEFAULT_URL)
        self._id = 0

    # ------------------------------------------------------------- transport
    def tool(self, name: str, args: dict[str, Any], timeout: float = 180.0) -> Any:
        """Call one of OSH Cut's tools and return its JSON result."""
        self._id += 1
        body = json.dumps({"jsonrpc": "2.0", "id": self._id, "method": "tools/call",
                           "params": {"name": name, "arguments": args}}).encode("utf-8")
        _status, headers, raw = live.request(self.url, method="POST", data=body, timeout=timeout, headers={
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
        msg = _parse_rpc(headers.get("content-type", ""), raw)
        if msg.get("error"):
            err = msg["error"]
            raise LiveError(f"OSH Cut {name}: {err.get('message', err) if isinstance(err, dict) else err}")
        result = msg.get("result") or {}
        text = "".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
        if result.get("isError"):
            raise LiveError(f"OSH Cut {name}: {text[:500] or 'failed'}")
        try:
            return json.loads(text) if text else result.get("structuredContent")
        except ValueError:
            return text

    @staticmethod
    def _file(path: Path, name: str) -> dict[str, str]:
        return {"filename": f"{name}{path.suffix}", "content_base64": base64.b64encode(path.read_bytes()).decode()}

    @staticmethod
    def _stock_option(item: dict[str, Any]) -> dict[str, Any]:
        row = item.get("stock")
        if row and row.get("id") is None:  # a stock list downloaded before Gusset kept OSH Cut's ids
            raise LiveError("this machine's OSH Cut stock list has no OSH Cut ids yet: refresh it (Settings ▸ "
                            "Manufacturers ▸ Stock ▸ Refresh), then check again")
        if not row:
            raise LiveError(f"{item['part']}: OSH Cut does not stock this material and size (see its DFM: "
                            "sheet.gauge / tube.stock), so it cannot check or price it")
        if item["provenance"].get("process") == "tube":
            return {"material_tube_id": int(row["id"]), "part_type": "tube"}
        return {"material_sheet_id": int(row["id"]), "part_type": "sheetMetal"}

    # ---------------------------------------------------------------- quote
    def check(self, item: dict[str, Any]) -> dict[str, Any]:
        """OSH Cut's DFM check of a sheet part (nothing saved)."""
        opt = self._stock_option(item)
        out = self.tool("check_manufacturability", {
            "materialId": opt["material_sheet_id"], "file": self._file(Path(item["file"]), item["part"]),
            "summary": True, "units": "mm"})
        findings = [finding(f.get("severity", "warning"), f.get("key", "oshcut"),
                            ": ".join(x for x in (f.get("title"), f.get("detail")) if x))
                    for f in (out or {}).get("findings", [])]
        return {"findings": findings, "manufacturable": bool((out or {}).get("manufacturable")),
                "size": (out or {}).get("size"), "bend_count": (out or {}).get("bend_count"),
                "material": (out or {}).get("material")}

    def _cart_parts(self, guid: str) -> list[dict[str, Any]]:
        out = self.tool("get_cart", {"order_guid": guid})
        return list((out or {}).get("orderParts") or [])

    def _add(self, items: list[dict[str, Any]], guid: str | None) -> dict[str, Any]:
        files = [self._file(Path(i["file"]), i["part"]) for i in items]
        opts = [{"file": f["filename"], "qty": int(i.get("qty") or 1), "name": i["part"], **self._stock_option(i)}
                for f, i in zip(files, items, strict=True)]
        args: dict[str, Any] = {"files": files, "parts": json.dumps(opts)}
        if guid:
            args["order_guid"] = guid
        out = self.tool("add_parts_to_cart", args, timeout=600.0)
        if not isinstance(out, dict) or not out.get("order_guid"):
            raise LiveError(f"OSH Cut did not return a cart: {str(out)[:300]}")
        return out

    def _fresh(self, guid: str | None, only: set[str] | None) -> str | None:
        """Remove the parts ``only`` names from a cart (every part when None); None when the cart is
        gone (ordered, expired), so a new one is started."""
        if not guid:
            return None
        try:
            parts = self._cart_parts(guid)
        except LiveError:
            return None
        drop = [p["guid"] for p in parts if p.get("guid") and (only is None or p.get("part_id") in only)]
        if drop:
            self.tool("remove_cart_parts", {"guids": drop})
        return guid

    @staticmethod
    def _part_findings(out: dict[str, Any]) -> list[dict[str, Any]]:
        res = []
        for p in out.get("parts") or []:
            for key, sev in (("dfm_errors", "error"), ("dfm_warnings", "warning"), ("warnings", "warning")):
                for f in p.get(key) or []:
                    if isinstance(f, dict):
                        res.append(finding(f.get("severity", sev), f.get("key", key),
                                           ": ".join(x for x in (f.get("title"), f.get("detail") or f.get("message"))
                                                     if x)))
                    else:
                        res.append(finding(sev, key, str(f)))
            if p.get("error"):
                res.append(finding("error", "upload", str(p["error"])))
        return res

    @staticmethod
    def _price(q: dict[str, Any], qty: int) -> dict[str, Any] | None:
        options = [{"name": o.get("name"), "ship_date": o.get("ship_date"), "days": o.get("business_days"),
                    "total": o.get("total_usd")} for o in (q or {}).get("lead_options") or [] if o.get("total_usd") is not None]
        if not options:
            return None
        return {"currency": "usd", "quantity": qty, "options": options, "valid_until": q.get("prices_valid_until"),
                "complete": bool(q.get("complete", True)),
                "note": "OSH Cut's cart total for this part alone, per lead time; shipping and tax at checkout"}

    def quote(self, root: Path, item: dict[str, Any]) -> dict[str, Any]:
        qty = int(item.get("qty") or 1)
        findings: list[dict[str, Any]] = []
        extra: dict[str, Any] = {}
        if item["provenance"].get("process") != "tube":
            chk = self.check(item)
            findings += chk["findings"]
            extra = {k: chk[k] for k in ("size", "bend_count", "material") if chk.get(k) is not None}
            if any(f["severity"] == "error" for f in findings):
                return {"findings": findings, "price": None, **extra,
                        "note": "OSH Cut cannot make it as drawn: fix the errors, then check again for a price"}
        state = live.read_state(root, self.maker_id)
        guid = self._fresh(state.get("quote_cart"), None)
        out = self._add([item], guid)
        state["quote_cart"] = out["order_guid"]
        live.write_state(root, self.maker_id, state)
        seen = {(f["code"], f["message"]) for f in findings}
        findings += [f for f in self._part_findings(out) if (f["code"], f["message"]) not in seen]
        if any(f["severity"] == "error" for f in findings):
            return {"findings": findings, "price": None, **extra,
                    "note": "OSH Cut cannot make it as drawn: fix the errors, then check again for a price"}
        q = self.tool("quote_cart", {"order_guid": out["order_guid"], "summary": True}, timeout=300.0)
        return {"findings": findings, "price": self._price(q, qty), **extra}

    # ----------------------------------------------------------------- cart
    def cart(self, root: Path, items: list[dict[str, Any]]) -> dict[str, Any]:
        state = live.read_state(root, self.maker_id)
        mine = set(state.get("cart_parts") or [])
        guid = self._fresh(state.get("cart"), mine)
        out = self._add(items, guid)
        guid = out["order_guid"]
        added = {p.get("part_id") for p in out.get("parts") or [] if p.get("part_id")}
        state.update(cart=guid, cart_parts=sorted(added))
        live.write_state(root, self.maker_id, state)
        findings = self._part_findings(out)
        price = None
        try:
            price = self._price(self.tool("quote_cart", {"order_guid": guid, "summary": True}, timeout=300.0),
                                sum(int(i.get("qty") or 1) for i in items))
            if price:
                price["note"] = "OSH Cut's cart total per lead time; shipping and tax at checkout"
        except LiveError:
            pass  # the cart page prices it anyway
        return {"cart_url": out.get("cart_url") or CART_PAGE + guid, "cart": guid, "price": price,
                "findings": findings, "parts": [{"part": i["part"], "qty": int(i.get("qty") or 1)} for i in items],
                "note": "Review the cart on OSH Cut's site: lead time, finishing, shipping, tax and payment are "
                        "chosen there. Gusset never checks out."}
