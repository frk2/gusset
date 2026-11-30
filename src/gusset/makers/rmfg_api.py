"""RMFG's public REST API (https://api.rmfg.com/v1, no signup), used for the live DFM and quote and
the user's cart.

* A temporary RMFG project per Gusset project (``POST /v1/agent-projects``): no account, it lasts
  seven days. Its key is a secret and lives only in the OS keyring (service ``gusset/maker/rmfg``,
  named by the project's id); ``.gusset/makers/rmfg/state.json`` keeps the id and expiry.
* Quote: upload the part's STEP (``POST /v1/analyze``, polled until analysed), then ``POST
  /v1/quotes`` in the stock row's RMFG catalog id (``material_id`` for sheet, ``tube_profile_id``
  for tube). The quote runs RMFG's DFM: every finding is reported, nothing is accepted for the user
  (no ``accepted_risks``) and no material is substituted.
* Cart, on the user's click only: ``POST /v1/carts`` and the user gets its ``cart_url``, where they
  sign in and pay or save the parts. Gusset never calls ``/pay``, places an order or connects an
  account.

Tests point ``GUSSET_RMFG_API`` at ``tests/fixtures/mock_makers.py``.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

from . import live
from .live import HttpError, LiveClient, LiveError, finding

DEFAULT_URL = "https://api.rmfg.com"
KEYRING = "gusset/maker/rmfg"
SEVERITY = {"blocking": "error", "warning": "warning", "info": "info"}
PENDING = ("queued", "processing")


def _keyring():
    import keyring

    return keyring


class RmfgClient(LiveClient):
    maker_id = "rmfg"

    def __init__(self, url: str | None = None):
        self.url = url or live.api_url("rmfg", DEFAULT_URL)
        self.poll = float(os.environ.get("GUSSET_LIVE_POLL", "2.0"))
        self.wait = float(os.environ.get("GUSSET_LIVE_WAIT", "240"))

    # ------------------------------------------------------------- transport
    def _call(self, method: str, path: str, key: str | None, body: Any = None, idem: str | None = None,
              raw: tuple[bytes, str] | None = None, timeout: float = 120.0) -> Any:
        url = path if path.startswith("http") else self.url + path
        headers = {"Accept": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        if idem:
            headers["Idempotency-Key"] = idem
        data = None
        if raw is not None:
            data, headers["Content-Type"] = raw
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        _status, _h, out = live.request(url, method=method, headers=headers, data=data, timeout=timeout)
        return json.loads(out.decode("utf-8")) if out else {}

    # -------------------------------------------------------------- project
    def _key(self, root: Path, renew: bool = False) -> str:
        state = live.read_state(root, self.maker_id)
        pid = state.get("project_id")
        kr = _keyring()
        key = kr.get_password(KEYRING, pid) if pid and not renew else None
        expires = state.get("expires_at") or ""
        if key and (not expires or expires > live.now()):
            return key
        if pid:
            try:
                kr.delete_password(KEYRING, pid)
            except Exception:  # noqa: BLE001 - already gone
                pass
        made = self._call("POST", "/v1/agent-projects", None, {"name": "Gusset"})
        if not made.get("key") or not made.get("id"):
            raise LiveError("RMFG did not return a project key")
        kr.set_password(KEYRING, made["id"], made["key"])
        live.write_state(root, self.maker_id, {"project_id": made["id"], "expires_at": made.get("expires_at"),
                                               "designs": {}})
        return made["key"]

    def _with_project(self, root: Path, fn):
        """Run ``fn(key)``; a 410 (the temporary project expired or was saved to an account) starts a new
        project once."""
        try:
            return fn(self._key(root))
        except HttpError as exc:
            if exc.status != 410:
                raise
            return fn(self._key(root, renew=True))

    def _poll(self, obj: dict[str, Any], key: str, what: str) -> dict[str, Any]:
        deadline = time.monotonic() + self.wait
        while obj.get("status") in PENDING:
            if time.monotonic() > deadline:
                raise LiveError(f"RMFG is still working on the {what}; check again in a minute")
            time.sleep(self.poll)
            obj = self._call("GET", obj["status_url"], key)
        return obj

    # --------------------------------------------------------------- design
    def _design(self, root: Path, key: str, item: dict[str, Any]) -> dict[str, Any]:
        state = live.read_state(root, self.maker_id)
        known = (state.get("designs") or {}).get(item["hash"])
        if known:
            try:
                d = self._poll(self._call("GET", f"/v1/designs/{known}", key), key, "upload")
                if d.get("status") == "ready":
                    return d
            except HttpError as exc:
                if exc.status == 410:
                    raise
        path = Path(item["file"])
        boundary = f"gusset-{uuid.uuid4().hex}"
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{item['part']}.step\"\r\n"
                "Content-Type: application/step\r\n\r\n").encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        d = self._call("POST", "/v1/analyze", key, idem=f"gusset-up-{item['hash'][:32]}",
                       raw=(body, f"multipart/form-data; boundary={boundary}"), timeout=600.0)
        d = self._poll(d, key, "upload")
        if d.get("status") == "failed":
            err = d.get("error") or {}
            raise LiveError(f"RMFG could not analyse {item['part']}: {err.get('message', 'analysis failed')}")
        state = live.read_state(root, self.maker_id)
        state.setdefault("designs", {})[item["hash"]] = d["id"]
        live.write_state(root, self.maker_id, state)
        return d

    @staticmethod
    def _configuration(item: dict[str, Any]) -> dict[str, Any]:
        row = item.get("stock") or {}
        if not row.get("id"):
            raise LiveError(f"{item['part']}: RMFG does not stock this material and size (see its DFM: sheet.gauge / "
                            "tube.stock), so it cannot check or price it")
        field = "tube_profile_id" if item["provenance"].get("process") == "tube" else "material_id"
        return {"defaults": {field: str(row["id"])}}

    def _item(self, design: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
        return {"design_id": design["id"], "quantity": int(item.get("qty") or 1),
                "configuration": self._configuration(item), "client_reference_id": item["part"]}

    # ---------------------------------------------------------------- quote
    @staticmethod
    def _findings(quote: dict[str, Any], design: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for p in (design or {}).get("parts") or []:
            if p.get("analysis_status") == "failed":
                err = p.get("analysis_error") or {}
                out.append(finding("error", err.get("code", "analysis_failed"),
                                   f"{p.get('name', p.get('id'))}: {err.get('message', 'RMFG could not analyse it')}"))
        for it in quote.get("items") or []:
            dfm = it.get("dfm") or {}
            for part in dfm.get("parts") or []:
                for iss in part.get("issues") or []:
                    if iss.get("customer_visible") is False:
                        continue
                    sev = "warning" if iss.get("accepted") else SEVERITY.get(iss.get("severity", ""), "warning")
                    out.append(finding(sev, iss.get("code", "rmfg"), iss.get("message", ""),
                                       hole=iss.get("hole_id"), bend=iss.get("bend_id")))
            for iss in dfm.get("assembly_issues") or []:
                out.append(finding(SEVERITY.get(iss.get("severity", ""), "warning"), iss.get("code", "rmfg"),
                                   iss.get("message", "")))
            for req in (it.get("requirements") or []) + (dfm.get("requirements") or []):
                out.append(finding("error", req.get("code", "requirement"), req.get("message", "")))
        for req in quote.get("requirements") or []:
            out.append(finding("error", req.get("code", "requirement"), req.get("message", "")))
        seen, unique = set(), []
        for f in out:
            if (f["code"], f["message"]) not in seen:
                seen.add((f["code"], f["message"]))
                unique.append(f)
        return unique

    @staticmethod
    def _price(quote: dict[str, Any], qty: int) -> dict[str, Any] | None:
        sub = quote.get("amount_subtotal_cents")
        if sub is None:
            amounts = [it.get("amount_cents") for it in quote.get("items") or []]
            sub = sum(amounts) if amounts and all(a is not None for a in amounts) else None
        if sub is None:
            return None
        options = []
        for p in ((quote.get("fulfillment") or {}).get("production") or []):
            options.append({"name": str(p.get("speed", "")).capitalize(), "ship_date": p.get("estimated_ship_date"),
                            "days": p.get("production_days"), "total": round((sub + (p.get("surcharge_cents") or 0)) / 100, 2)})
        if not options:
            options = [{"name": "Standard", "total": round(sub / 100, 2)}]
        unit = next((it.get("unit_amount_cents") for it in quote.get("items") or []), None)
        return {"currency": "usd", "quantity": qty, "options": options,
                "unit": round(unit / 100, 2) if unit is not None else None, "valid_until": quote.get("expires_at"),
                "note": "RMFG's quote before shipping and tax; its minimum order is $32.00 with shipping"}

    def quote(self, root: Path, item: dict[str, Any]) -> dict[str, Any]:
        qty = int(item.get("qty") or 1)

        def run(key: str) -> dict[str, Any]:
            design = self._design(root, key, item)
            q = self._call("POST", "/v1/quotes", key, {"items": [self._item(design, item)]},
                           idem=f"gusset-q-{item['hash'][:32]}-{qty}")
            q = self._poll(q, key, "quote")
            findings = self._findings(q, design)
            status = q.get("status")
            out = {"findings": findings, "status": status, "quote": q.get("id"),
                   "price": self._price(q, qty) if status in ("ready", "requires_input") else None}
            if status == "failed":
                out["note"] = f"RMFG could not quote it: {(q.get('error') or {}).get('message', 'failed')}"
            elif status == "blocked":
                out["note"] = "RMFG cannot make it as drawn: fix the errors, then check again"
            elif status == "requires_input":
                out["note"] = "RMFG needs a decision before it can be ordered (see the findings)"
            return out

        return self._with_project(root, run)

    # ----------------------------------------------------------------- cart
    def cart(self, root: Path, items: list[dict[str, Any]]) -> dict[str, Any]:
        def run(key: str) -> dict[str, Any]:
            reqs = [self._item(self._design(root, key, i), i) for i in items]
            idem = "gusset-c-" + live.part_hash(json.dumps(reqs, sort_keys=True), {}, None)[:32]
            c = self._call("POST", "/v1/carts", key, {"items": reqs}, idem=idem, timeout=300.0)
            totals = c.get("totals") or {}
            price = None
            if totals.get("amount_total_cents") is not None:
                price = {"currency": "usd", "quantity": sum(int(i.get("qty") or 1) for i in items),
                         "options": [{"name": "Cart", "total": round(totals["amount_total_cents"] / 100, 2)}],
                         "note": "RMFG's cart total; shipping and tax are set on its cart page"}
            out = {"cart_url": c.get("cart_url"), "cart": c.get("id"), "price": price,
                   "findings": self._findings(c.get("quote") or {}),
                   "parts": [{"part": i["part"], "qty": int(i.get("qty") or 1)} for i in items],
                   "note": "Review the cart on RMFG's site: sign in there to pay or save the parts. Gusset never "
                           "checks out."}
            mo = c.get("minimum_order")
            if mo:
                out["minimum_order"] = mo.get("message") or f"below RMFG's minimum order by ${mo.get('shortfall_cents', 0) / 100:.2f}"
            if not out["cart_url"]:
                raise LiveError("RMFG did not return a cart link")
            return out

        return self._with_project(root, run)
