"""Arthan's REST API (https://arthan.com/api/v1, OpenAPI at /api/v1/openapi.json), used for the live machining check
and quote of a machined part and the user's checkout links.

* Arthan quotes on the user's own Arthan account, so every call carries the user's sign-in. Gusset makes none of its
  own: it uses the sign-in the user made with Arthan's ``arthan-quote`` skill (``arthan_quote.py --sign-in EMAIL``,
  then ``--code``), which the skill keeps in ``~/.config/arthan/token.json`` (``%APPDATA%\\arthan`` on Windows). Gusset
  only reads it to call arthan.com: never shown, logged, cached or copied. Without one (or once Arthan rejects it) the
  check says how to sign in with the skill.
* Quote: reserve an upload (``POST /api/v1/uploads/presign``), PUT the part's STEP to the signed URL, finalize it and
  poll its status until analysed, then ``POST /api/v1/quotes`` in the part's material (makers.toml ``material_codes``)
  and quantity. Arthan's verdict and every finding are reported (decline reasons as errors, review causes as warnings,
  advisories as info), with its automated pre-check notice.
* A part a machinist must price (``IN_REVIEW``) is never uploaded again: ``.gusset/makers/arthan/state.json`` keeps
  each part hash's upload id, and the next check reads the machinist's quote once it exists.
* The quote's ``payUrl`` (a signed checkout link) never goes into a result the agent reads: only "Prepare cart", the
  user's click, returns it, and the user pays on arthan.com. Gusset never orders or pays.

Tests point ``GUSSET_ARTHAN_API`` at ``tests/fixtures/mock_makers.py`` and ``GUSSET_ARTHAN_CONFIG`` at a scratch sign-in.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from . import live
from .live import HttpError, LiveClient, LiveError, finding

DEFAULT_URL = "https://arthan.com"
PENDING = ("PENDING", "PROCESSING")
NOTICE = "Automated pre-check for Arthan's machines. Final eligibility is decided when the order is reviewed."
REVIEW_NOTE = ("A machinist at Arthan is reviewing it (usually within 1 business day); its quote comes by email and on "
               "the user's Arthan account. Check live again later: the part is not uploaded again.")
ASK_REVIEW = ("Arthan's automated checks need a machinist's review before a price: the user requests it from Arthan's "
              "review page (the Manufacturers tab's link, its Email us button). Check live again later: the part is not "
              "uploaded again.")
SIGN_IN = ("Arthan quotes on the user's own Arthan account, and {why}. The user signs in once with Arthan's "
           "arthan-quote skill, in their own terminal: `python3 arthan_quote.py --sign-in EMAIL`, then `--code CODE` "
           "from Arthan's email (https://arthan.com/docs/api). Never ask the user for the code or a token. Until then "
           "use the built-in DFM.")


def config_dir() -> Path:
    """Where the arthan-quote skill keeps the user's sign-in."""
    env = os.environ.get("GUSSET_ARTHAN_CONFIG")
    if env:
        return Path(env)
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home())
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "arthan"


def _code(exc: HttpError) -> str:
    return str(exc.body.get("code") or "") if isinstance(exc.body, dict) else ""


class ArthanClient(LiveClient):
    maker_id = "arthan"

    def __init__(self, url: str | None = None):
        self.url = url or live.api_url("arthan", DEFAULT_URL)
        self.poll = float(os.environ.get("GUSSET_LIVE_POLL", "3.0"))
        self.wait = float(os.environ.get("GUSSET_LIVE_WAIT", "240"))

    # ------------------------------------------------------------- transport
    def _token(self) -> str:
        try:
            saved = json.loads((config_dir() / "token.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = None
        if not isinstance(saved, dict) or not saved.get("access_token"):
            raise LiveError(SIGN_IN.format(why="the arthan-quote skill is not signed in on this computer"))
        if str(saved.get("base_url") or DEFAULT_URL).rstrip("/") != self.url:
            raise LiveError(SIGN_IN.format(why=f"the skill's sign-in is for {saved.get('base_url')}, not {self.url}"))
        if float(saved.get("expires_at") or 0) <= time.time() + 60:
            raise LiveError(SIGN_IN.format(why="the skill's sign-in expired"))
        return str(saved["access_token"])

    def _call(self, method: str, path: str, token: str, body: Any = None,
              headers: dict[str, str] | None = None, timeout: float = 120.0) -> Any:
        hdrs = {"Accept": "application/json", "Authorization": f"Bearer {token}", **(headers or {})}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        try:
            _status, _h, out = live.request(self.url + path, method=method, headers=hdrs, data=data, timeout=timeout)
        except HttpError as exc:
            if exc.status == 401:
                raise LiveError(SIGN_IN.format(why="Arthan rejected the skill's sign-in")) from exc
            raise
        return json.loads(out.decode("utf-8")) if out else {}

    # --------------------------------------------------------------- upload
    def _status(self, token: str, upload_id: str) -> dict[str, Any]:
        path = f"/api/v1/uploads/{upload_id}/status"
        st = self._call("GET", path, token)
        deadline = time.monotonic() + self.wait
        while st.get("status") in PENDING:
            if time.monotonic() > deadline:
                raise LiveError(f"Arthan is still analysing the part (stage {st.get('stage')}); check again in a "
                                "minute: it is not uploaded again")
            time.sleep(self.poll)
            st = self._call("GET", path, token)
        return st

    def _remember(self, root: Path, item: dict[str, Any], upload_id: str | None) -> None:
        state = live.read_state(root, self.maker_id)
        uploads = state.setdefault("uploads", {})
        if upload_id:
            uploads[item["hash"]] = upload_id
        else:
            uploads.pop(item["hash"], None)
        live.write_state(root, self.maker_id, state)

    def _upload(self, root: Path, token: str, item: dict[str, Any]) -> dict[str, Any]:
        """The part's upload at Arthan, analysed: the one this part hash already has, else a new one."""
        known = (live.read_state(root, self.maker_id).get("uploads") or {}).get(item["hash"])
        if known:
            try:
                return self._status(token, known)
            except HttpError as exc:
                if exc.status not in (404, 410):
                    raise
                self._remember(root, item, None)  # expired at Arthan (7 days): upload it again
        raw = Path(item["file"]).read_bytes()
        up = self._call("POST", "/api/v1/uploads/presign", token, {"filename": f"{item['part']}.step", "size": len(raw)},
                        headers={"Idempotency-Key": f"gusset-up-{item['hash'][:32]}"})
        put = {str(k): str(v) for k, v in (up.get("headers") or {}).items()}
        try:
            live.request(up["url"], method="PUT", headers=put, data=raw, timeout=600.0)  # the signed URL: no token
        except HttpError as exc:
            if exc.status != 412:  # 412: the file is already stored
                raise LiveError(f"Arthan's storage refused {item['part']}.step (HTTP {exc.status})") from exc
        upload_id = up["uploadId"]
        for attempt in range(5):
            try:
                self._call("POST", f"/api/v1/uploads/{upload_id}/finalize", token)
                break
            except HttpError as exc:
                if _code(exc) != "MISSING_FILE" or attempt == 4:
                    raise
                time.sleep(self.poll)
        self._remember(root, item, upload_id)  # finalized: never uploaded again (a retried presign reuses its key)
        return self._status(token, upload_id)

    # ---------------------------------------------------------------- quote
    @staticmethod
    def material(item: dict[str, Any]) -> str:
        from ..processes import data

        codes = data.maker_table("arthan").get("material_codes") or {}
        mat = item["provenance"].get("material") or ""
        code = codes.get(data.material(mat)[0] or mat) or codes.get(mat)
        if not code:
            raise LiveError(f"{item['part']}: Arthan machines only {', '.join(codes) or '6061-T6'}, not {mat!r}")
        return str(code)

    @staticmethod
    def _findings(m: dict[str, Any]) -> list[dict[str, Any]]:
        out = []
        for key, sev in (("declineReasons", "error"), ("reviewCauses", "warning"), ("advisories", "info")):
            for f in m.get(key) or []:
                text = f"{f['title']}: {f.get('detail', '')}" if f.get("title") else str(f.get("detail", ""))
                meas = f.get("measured") or {}
                out.append(finding(sev, str(f.get("code") or key), text, arthan_faces=f.get("faceIds") or None,
                                   measured=meas.get("value"), limit=meas.get("limit"), unit=meas.get("unit")))
        return out

    @staticmethod
    def _price(q: dict[str, Any]) -> dict[str, Any] | None:
        if q.get("totalPrice") is None:
            return None
        lead = q.get("leadTimeText")
        return {"currency": str(q.get("currency") or "USD").lower(), "quantity": q.get("quantity"),
                "options": [{"name": "Standard", "total": round(float(q["totalPrice"]), 2), "lead_time": lead,
                             "ship_date": str(q.get("readyAt") or "")[:10] or None}],
                "unit": round(float(q["perUnitPrice"]), 2) if q.get("perUnitPrice") is not None else None,
                "valid_until": q.get("expiresAt"),
                "note": "Arthan's price before shipping and tax" + (f"; lead time {lead}" if lead else "")}

    def _ask(self, root: Path, token: str, item: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        """``(the upload's status, Arthan's quote answer or {})`` for one part: a new quote of an analysed upload,
        or the one it has (a machinist's) when it is for this quantity."""
        st = self._upload(root, token, item)
        qty = int(item.get("qty") or 1)
        if st.get("quoteId"):
            got = self._call("GET", f"/api/v1/quotes/{st['quoteId']}", token)
            if st.get("status") != "COMPLETED" or (got.get("quote") or {}).get("quantity") == qty:
                return st, got
        if st.get("status") != "COMPLETED":
            return st, {}
        body = {"uploadId": st.get("id") or st.get("uploadId"), "material": self.material(item), "qty": qty,
                "tolerance": "standard"}
        deadline = time.monotonic() + self.wait
        while True:
            try:
                return st, self._call("POST", "/api/v1/quotes", token, body)
            except HttpError as exc:
                if _code(exc) not in ("UPLOAD_NOT_READY", "RATE_LIMITED") or time.monotonic() > deadline:
                    raise
                time.sleep(self.poll)

    @staticmethod
    def _result(st: dict[str, Any], got: dict[str, Any]) -> dict[str, Any]:
        """Arthan's answer as a live result, without its checkout link."""
        status = st.get("status")
        if not got:
            out: dict[str, Any] = {"findings": [], "status": str(status or "").lower(), "price": None,
                                   "upload": st.get("id"), "notice": NOTICE}
            if status == "IN_REVIEW":
                out["note"] = REVIEW_NOTE
            elif status == "DECLINED":
                out["findings"] = [finding("error", "declined", st.get("nextAction")
                                           or "A machinist reviewed it: Arthan cannot make this part")]
                out["note"] = "Arthan cannot make it as drawn"
            elif status == "FAILED":
                out["findings"] = [finding("error", str(st.get("errorCode") or "upload_failed"),
                                           st.get("nextAction") or "Arthan could not use the file")]
                out["note"] = "Arthan could not use the file: fix what it says, then check again"
            return out
        q = got.get("quote") or {}
        m = got.get("manufacturability") or {}
        verdict = m.get("verdict")
        out = {"findings": ArthanClient._findings(m), "status": str(q.get("status", "")).lower(), "quote": q.get("id"),
               "verdict": verdict, "upload": st.get("id"), "price": ArthanClient._price(q),
               "notice": got.get("notice") or NOTICE}
        if m.get("summary"):
            out["summary"] = m["summary"]
        if got.get("reviewUrl"):
            out["review_url"] = got["reviewUrl"]
        if verdict == "INFEASIBLE":
            out["note"] = "Arthan cannot make it as drawn: fix the errors, then check again"
        elif verdict == "NEEDS_REVIEW" or q.get("status") == "NEEDS_REVIEW" or status == "IN_REVIEW":
            out["note"] = (ASK_REVIEW if status != "IN_REVIEW" else REVIEW_NOTE) if out["price"] is None \
                else "A machinist confirms this price before the order"
        return out

    def quote(self, root: Path, item: dict[str, Any]) -> dict[str, Any]:
        token = self._token()
        return self._result(*self._ask(root, token, item))

    # ----------------------------------------------------------------- cart
    def cart(self, root: Path, items: list[dict[str, Any]]) -> dict[str, Any]:
        """Arthan checks out one quote at a time: a checkout link per part the user can buy now (only the user's
        "Prepare cart" asks for them; the user pays on arthan.com)."""
        token = self._token()
        links, held, findings, total = [], [], [], 0.0
        for it in items:
            st, got = self._ask(root, token, it)
            res = self._result(st, got)
            findings += [{**f, "message": f"{it['part']}: {f['message']}"} for f in res["findings"]]
            opt = ((res.get("price") or {}).get("options") or [{}])[0]
            if got.get("payUrl"):
                links.append({"part": it["part"], "qty": int(it.get("qty") or 1), "url": got["payUrl"],
                              "total": opt.get("total")})
                total += float(opt.get("total") or 0)
            else:
                held.append({"part": it["part"], "status": res.get("status"), "review_url": res.get("review_url"),
                             "note": res.get("note")})
        if not links:
            why = "; ".join(f"{h['part']}: {h.get('note') or h.get('status')}" for h in held)
            raise LiveError(f"no part can be bought at Arthan now ({why})")
        return {"cart_url": links[0]["url"], "links": links, "held": held, "findings": findings,
                "parts": [{"part": i["part"], "qty": int(i.get("qty") or 1)} for i in items],
                "price": {"currency": "usd", "quantity": sum(x["qty"] for x in links),
                          "options": [{"name": "Parts", "total": round(total, 2)}],
                          "note": "Arthan's prices before shipping and tax"},
                "note": "Arthan checks out one part per link: pay for each on arthan.com. Gusset never orders or pays."}
