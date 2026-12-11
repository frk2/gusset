"""Local stand-ins for OSH Cut's, RMFG's and Arthan's public APIs (never the real ones): plain HTTP on
127.0.0.1.

``MockOshCut`` answers OSH Cut's MCP endpoint (JSON-RPC ``tools/call`` over HTTP, answered as an
event stream as OSH Cut does) for the tools Gusset uses: ``check_manufacturability``,
``add_parts_to_cart``, ``get_cart``, ``remove_cart_parts`` and ``quote_cart``. The response shapes
are copied from OSH Cut's real answers for a synthetic 60 x 40 mm test plate (2026-11-29).
``findings`` sets what the DFM check finds; every other tool name is an error.

``MockRmfg`` answers the RMFG REST endpoints Gusset uses (``/v1/agent-projects``, ``/v1/analyze``,
``/v1/designs/{id}``, ``/v1/quotes``, ``/v1/quotes/{id}``, ``/v1/carts``) in the shapes of RMFG's
OpenAPI schema (api_version 2026-09-01). Uploads and quotes answer ``processing`` first, so the
client must poll. ``issues`` sets the DFM issues of the next quotes; ``expire_projects()`` makes
every key answer 410 once; ``/v1/carts/{id}/pay`` is recorded and refused (Gusset must never call
it).

``MockArthan`` answers Arthan's REST API (``/api/v1/uploads/presign``, the signed storage PUT,
``/uploads/{id}/finalize``, ``/uploads/{id}/status``, ``/api/v1/quotes``, ``/api/v1/quotes/{id}``) in the
shapes its arthan-quote skill reads, with a bearer ``token``. Analysis answers ``PROCESSING`` first;
``review = True`` sends the next uploads to a machinist (``IN_REVIEW``, no price) and ``review_quote()`` then
prices them; ``causes``/``advisories``/``decline`` set the findings.

All record every request in ``calls``.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class _Server:
    def __init__(self, handle):
        self.calls: list[dict[str, Any]] = []
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status: int, body: Any, content_type: str = "application/json"):
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _do(self, method: str):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                call = {"method": method, "path": self.path, "headers": dict(self.headers), "body": body}
                mock.calls.append(call)
                status, out, ctype = handle(method, self.path, dict(self.headers), body)
                self._send(status, out, ctype)

            def do_GET(self):  # noqa: N802
                self._do("GET")

            def do_POST(self):  # noqa: N802
                self._do("POST")

            def do_PATCH(self):  # noqa: N802
                self._do("PATCH")

            def do_PUT(self):  # noqa: N802
                self._do("PUT")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


# ------------------------------------------------------------------ OSH Cut

CLEAN: list[dict[str, Any]] = []
SMALL_HOLE = {"severity": "error", "key": "smallContourError", "title": "Small holes",
              "detail": "Your drawing has 1 hole that is too small to cut in this material. The minimum hole size "
                        "for the selected material is 0.375 mm."}
NARROW = {"severity": "warning", "key": "smallPositiveFeatures", "title": "Narrow features",
          "detail": "Your drawing contains 1 narrow or sharp area. We can still cut your part, but narrow and sharp "
                    "features may cause excessive heating."}


class MockOshCut:
    TOOLS = ("check_manufacturability", "add_parts_to_cart", "get_cart", "remove_cart_parts", "quote_cart")

    def __init__(self):
        self.findings: list[dict[str, Any]] = list(CLEAN)
        self.carts: dict[str, list[dict[str, Any]]] = {}
        self.gone: set[str] = set()  # carts that became orders (get_cart fails)
        self._srv = _Server(self._handle)
        self.calls = self._srv.calls

    @property
    def url(self) -> str:
        return self._srv.url + "/api/mcp"

    def tools(self, name: str | None = None) -> list[dict[str, Any]]:
        out = []
        for c in self.calls:
            msg = json.loads(c["body"] or b"{}")
            if msg.get("method") == "tools/call" and (name is None or msg["params"]["name"] == name):
                out.append(msg["params"])
        return out

    def _result(self, payload: Any, error: bool = False) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": payload if isinstance(payload, str) else json.dumps(payload)}],
                **({"isError": True} if error else {})}

    def _tool(self, name: str, a: dict[str, Any]) -> dict[str, Any]:
        if name == "check_manufacturability":
            assert isinstance(a["materialId"], int) and a["file"]["content_base64"]
            errs = any(f["severity"] == "error" for f in self.findings)
            return self._result({"part_type": "sheetMetal", "material": "Aluminum 5052 H32", "size": "60.00 mm x 40.00 mm",
                                 "bend_count": 1, "manufacturable": not errs, "findings": self.findings})
        if name == "add_parts_to_cart":
            guid = a.get("order_guid") or f"O-{uuid.uuid4().hex[:24]}"
            if guid in self.gone:
                return self._result(f"cart {guid} is an order now", error=True)
            opts = {o["file"]: o for o in json.loads(a.get("parts") or "[]")}
            parts = []
            for f in a["files"]:
                o = opts.get(f["filename"], {})
                assert "material_sheet_id" in o or "material_tube_id" in o, o
                pid = f"P-{uuid.uuid4().hex[:24]}"
                self.carts.setdefault(guid, []).append({"guid": f"I-{uuid.uuid4().hex[:24]}", "part_id": pid,
                                                        "name": o.get("name"), "qty": o.get("qty", 1),
                                                        "price_cents": 345})
                parts.append({"file": f["filename"], "warnings": [], "part_id": pid,
                              "type": o.get("part_type", "sheetMetal"), "dfm_errors": [], "dfm_warnings": [],
                              "name": o.get("name"), "qty": o.get("qty", 1)})
            self.carts.setdefault(guid, [])
            return self._result({"success": True, "order_guid": guid, "cart_url": f"https://app.oshcut.com/cart/{guid}",
                                 "parts": parts})
        if name == "get_cart":
            guid = a["order_guid"]
            if guid in self.gone or guid not in self.carts:
                return self._result("Order not found", error=True)
            return self._result({"orderParts": self.carts[guid]})
        if name == "remove_cart_parts":
            for cart in self.carts.values():
                cart[:] = [p for p in cart if p["guid"] not in a["guids"]]
            return self._result([{"guid": g, "affectedRows": 1} for g in a["guids"]])
        if name == "quote_cart":
            parts = self.carts.get(a["order_guid"], [])
            base = sum(p["price_cents"] * p["qty"] for p in parts) / 100 + 6.9
            return self._result({"complete": True, "lead_options": [
                {"name": "Priority Rush", "ship_date": "2026-11-30", "business_days": 0, "total_usd": round(base * 16, 2)},
                {"name": "Expedited", "ship_date": "2026-12-01", "business_days": 1, "total_usd": round(base * 13, 2)},
                {"name": "Standard", "ship_date": "2026-12-02", "business_days": 2, "total_usd": round(base, 2)},
                {"name": "Standby", "ship_date": "2026-12-14", "business_days": 10, "total_usd": round(base * 0.4, 2)}],
                "prices_valid_until": "2026-11-30T17:30:00.000Z"})
        return self._result(f"unknown tool {name}", error=True)

    def _handle(self, method: str, path: str, headers: dict[str, str], body: bytes):
        if method != "POST" or not path.startswith("/api/mcp"):
            return 404, {"error": "not found"}, "application/json"
        msg = json.loads(body)
        if msg.get("method") != "tools/call":
            out = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32601, "message": "method not found"}}
        else:
            p = msg["params"]
            out = {"jsonrpc": "2.0", "id": msg.get("id"), "result": self._tool(p["name"], p.get("arguments") or {})}
        return 200, f"event: message\ndata: {json.dumps(out)}\n\n".encode(), "text/event-stream"

    def close(self) -> None:
        self._srv.close()


# --------------------------------------------------------------------- RMFG

HOLE_NEAR_BEND = {"code": "hole_too_close_to_bend", "message": "Hole 3 is 1.2 mm from bend 1; it may distort when "
                  "the part is formed.", "severity": "blocking", "customer_visible": True, "accepted": False,
                  "source": "manufacturing_rules", "part_id": "part_1", "hole_id": 3, "bend_id": 1, "details": {}}
NO_RELIEF = {"code": "no_bend_relief", "message": "Bend 1 has no relief at its end.", "severity": "warning",
             "customer_visible": True, "accepted": False, "source": "manufacturing_rules", "part_id": "part_1",
             "details": {}}


class MockRmfg:
    def __init__(self):
        self.issues: list[dict[str, Any]] = []
        self.keys: dict[str, str] = {}  # key -> project id
        self.expired: set[str] = set()
        self.designs: dict[str, dict[str, Any]] = {}
        self.quotes: dict[str, dict[str, Any]] = {}
        self.carts: dict[str, dict[str, Any]] = {}
        self.polls: dict[str, int] = {}
        self._srv = _Server(self._handle)
        self.calls = self._srv.calls

    @property
    def url(self) -> str:
        return self._srv.url

    def count(self, method: str, prefix: str) -> int:
        return sum(1 for c in self.calls if c["method"] == method and c["path"].startswith(prefix))

    def expire_projects(self) -> None:
        self.expired |= set(self.keys)

    def _project(self, headers: dict[str, str]) -> str | None:
        auth = headers.get("Authorization", "")
        key = auth[7:] if auth.startswith("Bearer ") else ""
        return key if key in self.keys else None

    @staticmethod
    def _err(status: int, code: str, message: str, kind: str = "invalid_request_error"):
        return status, {"error": {"type": kind, "code": code, "message": message, "request_id": "req_mock",
                                  "retryable": False}}, "application/json"

    def _design(self, did: str) -> dict[str, Any]:
        d = self.designs[did]
        self.polls[did] = self.polls.get(did, 0) + 1
        status = "ready" if self.polls[did] > 1 else "processing"
        return {"id": did, "object": "design", "status": status, "status_url": f"/v1/designs/{did}",
                "name": d["name"], "models_status": "ready",
                "parts": [{"analysis_status": "ready", "id": "part_1", "name": d["name"], "suggested_process": "sheet_metal",
                           "instance_count": 1, "formed_dimensions": {"x_mm": 60, "y_mm": 40, "z_mm": 20},
                           "detected_thickness_mm": 1.6, "bend_count": 1, "hole_count": 2,
                           "model_url": f"/v1/designs/{did}/model"}] if status == "ready" else []}

    def _quote(self, qid: str) -> dict[str, Any]:
        q = self.quotes[qid]
        self.polls[qid] = self.polls.get(qid, 0) + 1
        if self.polls[qid] < 2:
            return {"id": qid, "object": "quote", "status": "processing", "status_url": f"/v1/quotes/{qid}",
                    "created_at": "2026-11-29T00:00:00Z", "updated_at": "2026-11-29T00:00:00Z"}
        blocking = any(i["severity"] == "blocking" and not i.get("accepted") for i in q["issues"])
        items = []
        total = 0
        for it in q["items"]:
            unit = 1850
            amount = unit * it["quantity"]
            total += amount
            items.append({"design_id": it["design_id"], "quantity": it["quantity"], "status": "blocked" if blocking else "ready",
                          "client_reference_id": it.get("client_reference_id"), "unit_amount_cents": unit,
                          "amount_cents": amount, "assembly_operations_amount_cents": 0,
                          "dfm": {"id": f"dfm_{qid}", "object": "dfm_report", "design_id": it["design_id"],
                                  "configuration_hash": "h", "status": "blocked" if blocking else "ready",
                                  "configuration": it["configuration"],
                                  "parts": [{"part_id": "part_1", "status": "blocked" if blocking else "ready",
                                             "issues": q["issues"]}],
                                  "requirements": [], "assembly_issues": [], "production_files": {}},
                          "requirements": []})
        return {"id": qid, "object": "quote", "api_version": "2026-09-01",
                "status": "blocked" if blocking else "ready", "status_url": f"/v1/quotes/{qid}", "currency": "usd",
                "amount_subtotal_cents": total, "amount_shipping_cents": None, "amount_tax_cents": None,
                "amount_total_cents": total, "items": items, "requirements": [],
                "fulfillment": {"production": [
                    {"speed": "standard", "production_days": 5, "estimated_ship_date": "2026-12-07", "surcharge_cents": 0},
                    {"speed": "expedited", "production_days": 2, "estimated_ship_date": "2026-12-02", "surcharge_cents": 2500}],
                    "shipping_status": "destination_required", "shipping_options": []},
                "created_at": "2026-11-29T00:00:00Z", "updated_at": "2026-11-29T00:00:00Z",
                "expires_at": "2026-12-06T00:00:00Z"}

    def _handle(self, method: str, path: str, headers: dict[str, str], body: bytes):
        if method == "POST" and path == "/v1/agent-projects":
            pid, key = f"proj_{uuid.uuid4().hex[:10]}", f"rmfg_tmp_{uuid.uuid4().hex}"
            self.keys[key] = pid
            return 201, {"id": pid, "name": json.loads(body)["name"], "key": key, "expires_at": "2099-01-01T00:00:00Z",
                         "limits": {"file_bytes": 52428800}, "instructions": "Give the human cart_url."}, "application/json"
        key = self._project(headers)
        if key is None:
            return self._err(401, "authentication_required", "send Authorization: Bearer <key>", "authentication_error")
        if key in self.expired:
            return self._err(410, "project_expired", "this temporary project expired", "invalid_request_error")
        if method == "POST" and path == "/v1/analyze":
            assert headers.get("Idempotency-Key"), "uploads need an Idempotency-Key"
            m = re.search(rb'filename="([^"]+)"', body)
            assert m and b"ISO-10303" in body, "a STEP file in multipart form data"
            did = f"des_{uuid.uuid4().hex[:10]}"
            self.designs[did] = {"name": m.group(1).decode(), "project": self.keys[key]}
            self.polls[did] = 0
            return 202, self._design(did), "application/json"
        if method == "GET" and (m := re.fullmatch(r"/v1/designs/(\w+)", path)):
            if m.group(1) not in self.designs:
                return self._err(404, "not_found", "no such design", "not_found_error")
            return 200, self._design(m.group(1)), "application/json"
        if method == "POST" and path == "/v1/quotes":
            req = json.loads(body)
            for it in req["items"]:
                assert it["design_id"] in self.designs
                d = it["configuration"].get("defaults", {})
                assert d.get("material_id") or d.get("tube_profile_id"), "a catalog id"
                assert "accepted_risks" not in it["configuration"], "Gusset never accepts a risk"
            qid = f"quo_{uuid.uuid4().hex[:10]}"
            self.quotes[qid] = {"items": req["items"], "issues": [dict(i) for i in self.issues]}
            return 202, self._quote(qid), "application/json"
        if method == "GET" and (m := re.fullmatch(r"/v1/quotes/(\w+)", path)):
            return 200, self._quote(m.group(1)), "application/json"
        if method == "POST" and path == "/v1/carts":
            req = json.loads(body)
            cid = f"cart_{uuid.uuid4().hex[:10]}"
            total = sum(1850 * it["quantity"] for it in req["items"])
            self.carts[cid] = req
            mo = None if total >= 3200 else {"amount_cents": 3200, "shortfall_cents": 3200 - total,
                                             "message": "The minimum order is $32.00 before sales tax, including shipping."}
            return 201, {"id": cid, "object": "cart", "status": "open", "cart_url": f"https://www.rmfg.com/cart?cart={cid}",
                         "items": req["items"], "quote": {"items": [], "requirements": []},
                         "totals": {"amount_subtotal_cents": total, "tax_status": "destination_required",
                                    "amount_total_cents": total}, "minimum_order": mo, "saved_to_account": False,
                         "order_id": None, "created_at": "2026-11-29T00:00:00Z",
                         "updated_at": "2026-11-29T00:00:00Z"}, "application/json"
        if method == "POST" and path.endswith("/pay"):
            return self._err(403, "account_required", "paying needs an account", "permission_error")
        return self._err(404, "not_found", f"{method} {path}", "not_found_error")

    def close(self) -> None:
        self._srv.close()


# ------------------------------------------------------------------ Arthan

ARTHAN_CAUSE = {"code": "DEEP_POCKET", "title": "Deep pocket", "detail": "A pocket is 4.2 x the cutter's diameter deep.",
                "faceIds": [12, 13], "measured": {"value": 4.2, "limit": 3.0, "unit": "xD"}}
ARTHAN_ADVISORY = {"code": "SHARP_INSIDE_EDGE", "title": "Sharp inside edge",
                   "detail": "Inside vertical edges get a 1.5 mm radius.", "faceIds": [7]}


class MockArthan:
    def __init__(self, token: str = "arthan-test-token"):
        self.token = token
        self.review = False
        self.causes: list[dict[str, Any]] = []
        self.advisories: list[dict[str, Any]] = []
        self.decline: list[dict[str, Any]] = []
        self.unpriced = False  # review causes withhold the price (as Arthan did for a slender wall, 2026-12-11)
        self.uploads: dict[str, dict[str, Any]] = {}
        self.quotes: dict[str, dict[str, Any]] = {}
        self._srv = _Server(self._handle)
        self.calls = self._srv.calls

    @property
    def url(self) -> str:
        return self._srv.url

    def count(self, method: str, prefix: str) -> int:
        return sum(1 for c in self.calls if c["method"] == method and c["path"].startswith(prefix))

    @staticmethod
    def _err(status: int, code: str, message: str):
        return status, {"error": message, "code": code, "requestId": "req_mock"}, "application/json"

    def _status(self, uid: str) -> dict[str, Any]:
        u = self.uploads[uid]
        if not u["finalized"]:
            return {"id": uid, "status": "PENDING", "stage": "UPLOAD"}
        u["polls"] += 1
        if u["polls"] < 2:
            return {"id": uid, "status": "PROCESSING", "stage": "ANALYSIS"}
        if u["review"]:
            out = {"id": uid, "status": "IN_REVIEW", "nextAction": "A machinist prices this part within 1 business day."}
            if u.get("quote"):
                out["quoteId"] = u["quote"]
            return out
        return {"id": uid, "status": "COMPLETED", **({"quoteId": u["quote"]} if u.get("quote") else {})}

    def _quote_body(self, qid: str) -> dict[str, Any]:
        q = self.quotes[qid]
        priced = q["priced"]
        verdict = "INFEASIBLE" if q["decline"] else ("NEEDS_REVIEW" if q["causes"] else "FEASIBLE")
        quote = {"id": qid, "status": "NEEDS_REVIEW" if not priced else "READY", "materialCode": q["material"],
                 "materialName": "Aluminum 6061-T6", "quantity": q["qty"], "currency": "USD"}
        if priced and not q["decline"]:
            quote.update({"totalPrice": 84.5 * q["qty"], "perUnitPrice": 84.5, "leadTimeText": "48 hours",
                          "readyAt": "2026-12-13T00:00:00Z", "expiresAt": "2026-12-25T00:00:00Z"})
        out = {"quote": quote, "manufacturability": {
            "verdict": verdict, "summary": "Automated checks ran on the part.",
            "declineReasons": q["decline"], "reviewCauses": q["causes"], "advisories": q["advisories"]},
            "notice": "Automated pre-check for Arthan's machines. Final eligibility is decided when the order is reviewed.",
            "reviewUrl": f"https://arthan.com/review/{qid}"}
        if priced and not q["decline"]:
            out["payUrl"] = f"https://arthan.com/pay/{qid}?sig=mock"
        return out

    def review_quote(self) -> None:
        """A machinist prices every upload in review."""
        for u in self.uploads.values():
            if u["review"]:
                qid = f"q_{uuid.uuid4().hex[:8]}"
                self.quotes[qid] = {"material": "AL_6061_T6", "qty": 1, "priced": True, "decline": [], "causes": [],
                                    "advisories": []}
                u["quote"] = qid

    def _handle(self, method: str, path: str, headers: dict[str, str], body: bytes):
        if method == "PUT" and (m := re.fullmatch(r"/storage/(\w+)", path)):
            assert "Authorization" not in headers, "the signed URL never gets the user's token"
            assert b"ISO-10303" in body, "a STEP file"
            self.uploads[m.group(1)]["stored"] = True
            return 200, b"", "text/plain"
        if headers.get("Authorization") != f"Bearer {self.token}":
            return self._err(401, "UNAUTHORIZED", "sign in again")
        if method == "POST" and path == "/api/v1/uploads/presign":
            assert headers.get("Idempotency-Key"), "presign needs an Idempotency-Key"
            req = json.loads(body)
            assert req["filename"].endswith(".step") and req["size"] > 0
            uid = f"up_{uuid.uuid4().hex[:8]}"
            self.uploads[uid] = {"name": req["filename"], "stored": False, "finalized": False, "polls": 0,
                                 "review": self.review}
            return 200, {"uploadId": uid, "url": f"{self.url}/storage/{uid}",
                         "headers": {"Content-Type": "application/octet-stream"}}, "application/json"
        if method == "POST" and (m := re.fullmatch(r"/api/v1/uploads/(\w+)/finalize", path)):
            u = self.uploads.get(m.group(1))
            if u is None:
                return self._err(404, "NOT_FOUND", "no such upload")
            if not u["stored"]:
                return self._err(409, "MISSING_FILE", "the file is not in storage yet")
            u["finalized"] = True
            return 200, {"id": m.group(1), "status": "PENDING"}, "application/json"
        if method == "GET" and (m := re.fullmatch(r"/api/v1/uploads/(\w+)/status", path)):
            if m.group(1) not in self.uploads:
                return self._err(404, "NOT_FOUND", "no such upload")
            return 200, self._status(m.group(1)), "application/json"
        if method == "POST" and path == "/api/v1/quotes":
            req = json.loads(body)
            u = self.uploads.get(req["uploadId"])
            assert u is not None and u["finalized"]
            if req["material"] != "AL_6061_T6":
                return self._err(400, "INVALID_INPUT", f"unknown material {req['material']}")
            qid = f"q_{uuid.uuid4().hex[:8]}"
            self.quotes[qid] = {"material": req["material"], "qty": req["qty"],
                                "priced": not (self.unpriced and self.causes),
                                "decline": list(self.decline), "causes": list(self.causes),
                                "advisories": list(self.advisories)}
            u["quote"] = qid
            return 201, self._quote_body(qid), "application/json"
        if method == "GET" and (m := re.fullmatch(r"/api/v1/quotes/(\w+)", path)):
            if m.group(1) not in self.quotes:
                return self._err(404, "NOT_FOUND", "no such quote")
            return 200, self._quote_body(m.group(1)), "application/json"
        return self._err(404, "NOT_FOUND", f"{method} {path}")

    def close(self) -> None:
        self._srv.close()
