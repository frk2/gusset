"""McMaster-Carr's session for ``mcmaster-cli`` (the ``mcmaster`` package), made with Gusset's own Qt WebEngine.

McMaster's site hands out its session cookies only to a browser that runs its JavaScript. ``mcmaster-cli`` makes
that session with Playwright and Chrome; Gusset ships Qt WebEngine instead, so this module makes it:
``python -m gusset.vendors.mcmaster_session <out.json>`` loads McMaster's home page once in an off-the-record,
offscreen Qt WebEngine page (its own user agent, unchanged), waits for the cookies McMaster sets, and writes them in
``mcmaster-cli``'s ``session.json`` format. Everything after that is ``mcmaster-cli``'s plain HTTP.

``GussetSession`` is ``mcmaster-cli``'s ``Session`` with that bootstrap: a missing, stale or rejected session runs
the child process again (``mint``). The session lives in Gusset's cache folder (``<cache>/mcmaster/session.json``):
cookies only, never McMaster's CAD or data. The child is a Gusset module (``runtime.module_command``), so it runs
the same way from the app, the MCP server and an installed build.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from .base import VendorError

ENV_SETTINGS = "GUSSET_MCMASTER_SESSION"  # the child's settings (JSON): home, cookies, timeout_s


def session_settings() -> dict[str, Any]:
    from .mcmaster import _data

    return dict(_data()["session"])


def session_file() -> Path:
    from ..catalog.images import cache_dir

    return cache_dir() / "mcmaster" / "session.json"


# ---------------------------------------------------------------------- the parent: run the child
def mint(out: Path, timeout_s: float | None = None) -> dict[str, Any]:
    """Make a session in a child process and return it (``mcmaster-cli``'s ``session.json`` as a dict)."""
    from ..runtime import child_env, module_command

    cfg = session_settings()
    if timeout_s is not None:
        cfg["timeout_s"] = timeout_s
    env = child_env()
    env[ENV_SETTINGS] = json.dumps(cfg)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="gusset-mcmaster-") as tmp:
        target = Path(tmp) / "session.json"
        try:
            # no console window: an installed Gusset is a windowed app, and on Windows its console child
            # (gusset-cli.exe) would open one of its own for the few seconds the session takes
            proc = subprocess.run(module_command("gusset.vendors.mcmaster_session", str(target)), env=env,
                                  capture_output=True, text=True, timeout=float(cfg["timeout_s"]) + 30,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise VendorError("McMaster-Carr did not answer in time; try again in a minute") from exc
        if proc.returncode != 0 or not target.is_file():
            why = (proc.stderr or "").strip().splitlines()[-1:] or ["no session"]
            raise VendorError(f"Could not open a McMaster-Carr session: {why[0][:300]}")
        data = json.loads(target.read_text(encoding="utf-8"))
    tmp_out = out.with_suffix(".tmp")
    tmp_out.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp_out.replace(out)
    try:
        out.chmod(0o600)
    except OSError:  # pragma: no cover - a file system without modes
        pass
    return data


def gusset_session_class():
    """``mcmaster-cli``'s ``Session`` whose bootstrap is ``mint`` (imported late: the package is optional at import
    time of this module, and the child never needs it)."""
    from mcmaster._browse import SessionData
    from mcmaster.client import Session
    from mcmaster.errors import SessionError

    class GussetSession(Session):
        def _bootstrap(self) -> SessionData:  # noqa: D401 - mcmaster-cli's hook
            try:
                data = mint(self.session_file)
            except VendorError as exc:
                raise SessionError(str(exc)) from exc
            return SessionData.from_dict(data)

    return GussetSession


# ---------------------------------------------------------------------- the child: Qt WebEngine
def _api_version(html: str, cookies: dict[str, str]) -> str:
    """McMaster's API build tag (``mv1796676537``): in the page's script paths, else the ``volver`` cookie."""
    m = re.search(r"/(mv\d+)/", html) or re.search(r"(mv\d{6,})", cookies.get("volver", ""))
    return m.group(1) if m else ""


def main() -> None:
    out = Path(sys.argv[1])
    cfg = json.loads(os.environ[ENV_SETTINGS])
    os.environ["QT_QPA_PLATFORM"] = "offscreen"  # never a window, whatever the app's platform
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if "--disable-gpu" not in flags:
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (flags + " --disable-gpu").strip()
    from PySide6.QtCore import QCoreApplication, Qt, QTimer, QUrl
    from PySide6.QtGui import QGuiApplication

    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QGuiApplication(sys.argv[:1])
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile

    profile = QWebEngineProfile(app)  # off the record: nothing is written to disk
    cookies: dict[str, dict[str, Any]] = {}

    def added(c) -> None:
        name = bytes(c.name()).decode("utf-8", "replace")
        cookies[name] = {"name": name, "value": bytes(c.value()).decode("utf-8", "replace"), "domain": c.domain(),
                         "path": c.path() or "/", "httpOnly": c.isHttpOnly(), "secure": c.isSecure()}

    profile.cookieStore().cookieAdded.connect(added)
    page = QWebEnginePage(profile)
    need = set(cfg["cookies"])
    start = time.monotonic()
    html: dict[str, str] = {}

    done = False

    def finish() -> None:
        nonlocal done
        if done:
            return
        done = True
        page.toHtml(lambda text: (html.__setitem__("text", text), app.quit()))

    def poll() -> None:
        if time.monotonic() - start > float(cfg["timeout_s"]):
            finish()
            return
        if need <= set(cookies):
            # McMaster's JS sets trkrvisit/cntnrwdth/viewporthgt a beat after the sensor cookies; a session
            # captured too early is missing them, and Akamai caps it (~6 requests) then answers 403.
            QTimer.singleShot(1500, finish)
            return
        QTimer.singleShot(250, poll)

    page.load(QUrl(cfg["home"]))
    QTimer.singleShot(250, poll)
    app.exec()
    values = {k: v["value"] for k, v in cookies.items()}
    version = _api_version(html.get("text", ""), values)
    missing = sorted(need - set(cookies))
    if missing or not version:
        print(f"McMaster-Carr gave no session (missing: {', '.join(missing) or 'its API version'})", file=sys.stderr)
        page.deleteLater()
        os._exit(1)
    out.write_text(json.dumps({"version": 1, "created": time.time(), "user_agent": profile.httpUserAgent(),
                               "api_version": version, "cookies": list(cookies.values())}), encoding="utf-8")
    page.deleteLater()
    os._exit(0)  # WebEngine's helper processes need no orderly shutdown


if __name__ == "__main__":
    main()
