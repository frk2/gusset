"""Run the real Gusset window from a script and capture it: ``gusset-cli -m gusset.app.scripted``.

    gusset-cli -m gusset.app.scripted PROJECT --out DIR [--example catalog_demo] [--ask "message"]
                                      [--about] [--setup-claude]

Opens the window (or a copy of a bundled example), waits for the build, writes ``window.png`` and
``session.json`` (version, frozen, OpenGL renderer, items, the agent's MCP command), and with ``--ask`` sends
one message to the agent through the user's signed-in ``claude`` CLI (Gusset's MCP server started from this
build), waits for the reply and writes ``window-after.png`` and ``transcript.txt``. ``--about`` also captures
Help ▸ About. For support and release checks on an installed build; it uses only the app's own UI paths.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="gusset-cli -m gusset.app.scripted", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("project", nargs="?")
    p.add_argument("--example", help="open a copy of this bundled example instead (File ▸ Open example)")
    p.add_argument("--out", required=True)
    p.add_argument("--ask", help="one agent message")
    p.add_argument("--about", action="store_true", help="also capture Help ▸ About")
    p.add_argument("--timeout", type=float, default=900)
    p.add_argument("--size", default="1600x1000")
    args = p.parse_args(argv)
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)

    from ..qtenv import prepare_qt_platform

    prepare_qt_platform()
    from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    from .. import runtime
    from ..agent.cli import mcp_config
    from .capture import capture_window
    from .external import install as install_link_opener
    from .window import MainWindow

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Gusset")
    app.setOrganizationName("Gusset")
    app.setDesktopFileName("gusset")
    app.setStyle("Fusion")
    from . import theme

    theme.apply(app)
    install_link_opener()
    w, h = (int(v) for v in args.size.split("x"))
    window = MainWindow()
    window.resize(w, h)
    window.show()

    def wait(cond, timeout: float) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 100)
            time.sleep(0.02)
        return cond()

    if args.example:
        root = window.open_example(args.example)
    else:
        window.open_project(Path(args.project).resolve())
        root = Path(args.project).resolve()
    built = wait(lambda: bool(window.items) and window.viewer.core is not None and bool(window.viewer.core.ais), 300)
    wait(lambda: window.session.status is not None, 60)
    wait(lambda: False, 2)  # let the viewer settle
    capture_window(window, window.viewer, out / "window.png")
    info = {"version": runtime.VERSION, "frozen": runtime.frozen(), "executable": sys.executable,
            "project": str(root), "built": built, "title": window.windowTitle(),
            "gl": getattr(window, "gl_info", {}), "items": {n: bool(i.get("ok")) for n, i in window.items.items()},
            "claude": window.session.status.message if window.session.status else None,
            "assembly_findings": [(f["severity"], f["rule"], f["message"]) for f in (window.assembly or {}).get("findings", [])],
            "stock": {st["maker"]: st["state"] for st in
                      __import__("gusset.makers.stock", fromlist=["statuses"]).statuses()},
            "mcp_command": [mcp_config(root, {})["mcpServers"]["gusset"]["command"],
                            *mcp_config(root, {})["mcpServers"]["gusset"]["args"]]}
    if args.about:
        window.show_about()
        wait(lambda: False, 1)
        box = window._about_box
        box.grab().save(str(out / "about.png"))
        info["about"] = box.text()
        box.close()
    if args.ask:
        before = set(window.items)
        window.agent.input.setPlainText(args.ask)
        window.agent._on_send()
        wait(lambda: window.session.busy, 30)
        done = wait(lambda: not window.session.busy, args.timeout)
        wait(lambda: False, 3)
        capture_window(window, window.viewer, out / "window-after.png")
        transcript = window.agent.transcript_text()
        (out / "transcript.txt").write_text(transcript, encoding="utf-8")
        cfg = root / ".gusset" / "mcp.json"
        info["agent"] = {"message": args.ask, "finished": done, "new_items": sorted(set(window.items) - before),
                         "items_ok": {n: bool(i.get("ok")) for n, i in window.items.items() if n not in before},
                         "mcp_json": json.loads(cfg.read_text(encoding="utf-8")) if cfg.is_file() else None,
                         "tools_used": [e["text"].split("(")[0] for e in window.agent.entries if e.get("role") == "tool"]}
    (out / "session.json").write_text(json.dumps(info, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in info.items() if k not in ("about",)}, indent=1, default=str)[:4000])
    window.close()
    QTimer.singleShot(0, QCoreApplication.quit)
    app.processEvents()
    return 0


if __name__ == "__main__":
    sys.exit(main())
