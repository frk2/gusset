"""Smoke test of a Gusset build: ``gusset-cli smoke --out DIR`` (installed) or
``python -m gusset.smoke --out DIR`` (a checkout).

The release workflow runs it on each installed build, and ``gusset-verify --only package``
runs it on the local frozen build. Every check starts the build's own executables, the way
the app and the ``claude`` CLI do:

  resources   version, ``gusset.data`` through importlib.resources (DFM data, the catalog index,
              vendors), the bundled examples and license texts, the agent's built-in skills (the plugin the
              CLI loads with --plugin-dir)
  stock       every maker's stock: none ships (no stock_*.toml in gusset.data) and, with --fetch-stock, the
              first-use download of each maker with a downloader (OSH Cut, RMFG, SendCutSend) into a scratch
              maker data folder
  claude      the ``claude`` CLI detection (reported, never a failure: the app works without it)
  kernel      a copy of examples/catalog_demo builds in the kernel worker (every part, component and
              the assembly; 1 DOF, no interference)
  render      an offscreen OCCT render of that copy, in its own process (``-m gusset.render``)
  webengine   Qt WebEngine's helper process loads a local page (``-m gusset.smoke --webengine``);
              on Linux it also reads Chromium's chrome://sandbox report (namespace and seccomp-BPF layers)
  mcp         Gusset's MCP server starts as the agent's MCP config says, lists its tools and
              answers list_project

It writes ``smoke.json`` and ``catalog_demo.png`` to ``--out`` and exits 1 if a check failed.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any

EXPECTED_TOOLS = {"list_project", "get_selection", "read_part", "new_part", "edit_part", "regen", "render_view",
                  "dfm", "catalog_search", "place", "import_step", "check_assembly", "vendor_fetch_cad"}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _check(name: str, fn, results: list[dict[str, Any]]) -> Any:
    t0 = time.perf_counter()
    try:
        detail = fn()
        ok, note = True, ""
        if isinstance(detail, tuple):
            ok, detail = detail
    except Exception as exc:
        ok, detail, note = False, {}, f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=4)}"
    results.append({"check": name, "ok": ok, "seconds": round(time.perf_counter() - t0, 1), "detail": detail,
                    "error": note})
    print(f"smoke: {'PASS' if ok else 'FAIL'} {name} ({results[-1]['seconds']} s)"
          + (f" — {note.splitlines()[0]}" if note else ""), flush=True)
    return detail


# --------------------------------------------------------------------------- checks
def check_resources() -> tuple[bool, dict[str, Any]]:
    from importlib import resources

    from . import __version__, runtime
    from .catalog.index import _bd_index, families
    from .processes.data import load

    data = resources.files("gusset.data")
    names = sorted(p.name for p in data.iterdir() if p.name.endswith((".toml", ".json")))
    fams = families()
    bd_sizes = _bd_index()
    materials = load("materials")
    examples = [p.name for p in runtime.example_projects()]
    lic = runtime.licenses_dir()
    detail = {"version": __version__, "frozen": runtime.frozen(), "executable": sys.executable,
              "cli_executable": runtime.cli_executable(), "data_files": names,
              "catalog_families": len(fams), "bd_warehouse_index_keys": len(bd_sizes),
              "materials": len(materials), "examples": examples,
              "licenses": str(lic) if lic else None,
              "license_files": len(list(lic.rglob("*"))) if lic else 0}
    # no build carries a maker's stock (every maker's downloads on first use); Gusset's curated JLCCNC data does
    stock_ok = not [n for n in names if n.startswith("stock_")] and "jlccnc.toml" in names
    if runtime.frozen():  # the GPL: Gusset's license and the corresponding source ship with the build
        sources = sorted(p.name for p in (lic / "source").glob("*")) if lic else []
        detail["license"] = bool(lic and (lic / "LICENSE").is_file())
        detail["sources"] = sources
        stock_ok = stock_ok and detail["license"] and any(s.startswith("gusset-") for s in sources) \
            and any(s.startswith("gmsh-") for s in sources)
    from .agent.cli import PLUGIN_DIR

    skills = sorted(p.parent.name for p in PLUGIN_DIR.glob("skills/*/SKILL.md"))
    detail["agent_plugin"] = {"dir": str(PLUGIN_DIR), "manifest": (PLUGIN_DIR / ".claude-plugin" / "plugin.json").is_file(),
                              "skills": skills}
    ok = ("catalog_demo" in examples and stock_ok and "catalog.toml" in names
          and lic is not None and len(fams) > 20 and bool(bd_sizes)
          and detail["agent_plugin"]["manifest"] and "gusset-task" in skills)
    return ok, detail


def check_stock(fetch: bool, tmp: Path) -> tuple[bool, dict[str, Any]]:
    """Every maker's stock: its state here and, with ``fetch``, a first-use download of each maker into a scratch
    maker data folder (``GUSSET_MAKER_DATA``, which the kernel worker started afterwards reads too). One attempt
    per maker, from its public source."""
    from .makers import stock
    from .processes import data

    before = {s["maker"]: s["state"] for s in stock.statuses()}
    if not fetch:
        return True, {"before": before}
    os.environ[data.MAKER_DATA_ENV] = str(tmp / "makers")
    data.clear_caches()
    fetched = stock.refresh_many()
    after = {s["maker"]: {k: s.get(k) for k in ("state", "materials", "sheet", "tube", "error")}
             for s in stock.statuses()}
    downloadable = [m for m, s in after.items() if s["state"] != "curated"]
    ok = bool(downloadable) and all(after[m]["state"] == "up to date" and (after[m]["materials"] or 0) > 0
                                    for m in downloadable)
    return ok, {"before": before, "fetched": {m: {k: r.get(k) for k in ("result", "requests", "error")}
                                              for m, r in fetched.items()}, "after": after}


def check_claude() -> dict[str, Any]:
    from .agent.cli import check_cli, setup_help

    status = check_cli()
    return {"ok": status.ok, "message": status.message, "command": status.command,
            "help": None if status.ok else setup_help(status)["title"]}


def check_kernel(project: Path) -> tuple[bool, dict[str, Any]]:
    from .kernel.client import KernelClient

    with KernelClient() as kernel:
        result = kernel.build(project)
    items = {i["name"]: bool(i.get("ok")) for i in result["items"]}
    asm = result.get("assembly") or {}
    findings = [f for f in asm.get("findings", []) if f.get("severity") == "error"]
    detail = {"items": items, "assembly_ok": bool(asm.get("ok")), "dof": asm.get("dof"),
              "errors": {i["name"]: i.get("error") for i in result["items"] if not i.get("ok")},
              "assembly_errors": [f.get("message") for f in findings][:5]}
    return all(items.values()) and bool(asm.get("ok")) and not findings and len(items) >= 5, detail


def check_render(project: Path, out: Path) -> tuple[bool, dict[str, Any]]:
    from .runtime import child_env, module_command

    png = out / "catalog_demo.png"
    proc = subprocess.run(module_command("gusset.render", str(project), "--out", str(png), "--width", "960",
                                         "--height", "640"),
                          capture_output=True, text=True, timeout=600, env=child_env(), creationflags=NO_WINDOW)
    info: dict[str, Any] = {"returncode": proc.returncode, "png": str(png), "stderr": proc.stderr.strip()[-1500:]}
    for line in reversed(proc.stdout.strip().splitlines()):
        try:
            info.update(json.loads(line))
            break
        except json.JSONDecodeError:
            continue
    info["png_bytes"] = png.stat().st_size if png.is_file() else 0
    return proc.returncode == 0 and info["png_bytes"] > 10_000, info


def check_webengine(out: Path, require_sandbox: bool = False) -> tuple[bool, dict[str, Any]]:
    from .runtime import child_env, module_command

    proc = subprocess.run(module_command("gusset.smoke", "--webengine", "--out", str(out)), capture_output=True,
                          text=True, timeout=300, env=child_env(), creationflags=NO_WINDOW)
    info: dict[str, Any] = {"returncode": proc.returncode, "stderr": proc.stderr.strip()[-1500:]}
    p = out / "webengine.json"
    if p.is_file():
        info.update(json.loads(p.read_text(encoding="utf-8")))
    ok = proc.returncode == 0 and bool(info.get("loaded")) and info.get("title") == "Gusset smoke page"
    if require_sandbox and sys.platform.startswith("linux"):
        sandbox = info.get("sandbox") or {}
        ok = ok and sandbox.get("layer1") == "Namespace" and bool(sandbox.get("seccomp_bpf"))
    return ok, info


def check_mcp(project: Path) -> tuple[bool, dict[str, Any]]:
    import anyio

    from .agent.cli import mcp_config

    cfg = mcp_config(project, {})["mcpServers"]["gusset"]

    async def scenario() -> dict[str, Any]:
        from mcp.client import Client
        from mcp.client.stdio import StdioServerParameters

        params = StdioServerParameters(command=cfg["command"], args=cfg["args"], env={**os.environ, **cfg["env"]})
        async with Client(params) as client:
            names = sorted(t.name for t in (await client.list_tools()).tools)
            listing = (await client.call_tool("list_project", {})).structured_content or {}
        return {"command": [cfg["command"], *cfg["args"]], "tools": names, "tool_count": len(names),
                "parts": [p["name"] for p in listing.get("parts", [])],
                "parts_ok": all(p.get("ok") for p in listing.get("parts", []))}

    detail = anyio.run(scenario)
    return EXPECTED_TOOLS <= set(detail["tools"]) and detail["parts_ok"] and bool(detail["parts"]), detail


# ------------------------------------------------------------------ WebEngine child
def _parse_sandbox(text: str) -> dict[str, Any]:
    """Chromium's own report (``chrome://sandbox``, Linux): the layer-1 sandbox (Namespace, SUID or None),
    seccomp-BPF, and its verdict."""
    rows = {}
    for line in text.splitlines():
        if "\t" in line:
            k, v = line.split("\t", 1)
            rows[k.strip()] = v.strip()
    return {"layer1": rows.get("Layer 1 Sandbox"), "seccomp_bpf": rows.get("Seccomp-BPF sandbox") == "Yes",
            "pid_namespaces": rows.get("PID namespaces") == "Yes",
            "network_namespaces": rows.get("Network namespaces") == "Yes",
            "adequate": "You are adequately sandboxed" in text, "rows": rows}


def webengine_child(out: Path) -> int:
    """Load a local page in Qt WebEngine (``QtWebEngineProcess``) and write ``webengine.json``."""
    import http.server
    import threading

    from .qtenv import prepare_qt_platform

    prepare_qt_platform()
    from PySide6.QtCore import QTimer, QUrl
    from PySide6.QtWebEngineCore import QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication

    site = tempfile.mkdtemp(prefix="gusset-smoke-web-")
    Path(site, "index.html").write_text("<!doctype html><title>Gusset smoke page</title><h1>Local page</h1>",
                                        encoding="utf-8")

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=site, **k)

        def log_message(self, *a):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/index.html"

    app = QApplication(sys.argv[:1])
    from PySide6.QtWebEngineCore import QWebEnginePage

    profile = QWebEngineProfile(app)  # off the record: nothing written to the user's profile
    view = QWebEngineView()
    view.setPage(QWebEnginePage(profile, view))
    view.resize(640, 400)
    view.show()
    result: dict[str, Any] = {"url": url, "loaded": False}
    state = {"phase": "page"}

    def on_loaded(ok: bool) -> None:
        if state["phase"] == "page":
            result.update({"loaded": ok, "title": view.title()})
            try:
                from PySide6.QtCore import QLibraryInfo

                result["qt"] = QLibraryInfo.version().toString()
            except Exception:  # noqa: BLE001
                pass
            if sys.platform.startswith("linux"):
                state["phase"] = "sandbox"
                view.load(QUrl("chrome://sandbox"))  # Chromium's own sandbox report
            else:
                app.quit()
        elif state["phase"] == "sandbox":
            state["phase"] = "done"
            QTimer.singleShot(800, lambda: view.page().toPlainText(on_sandbox_text))

    def on_sandbox_text(text: str) -> None:
        result["sandbox"] = _parse_sandbox(text)
        app.quit()

    view.loadFinished.connect(on_loaded)
    QTimer.singleShot(120_000, app.quit)
    view.load(QUrl(url))
    app.exec()
    httpd.shutdown()
    (out / "webengine.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    view.deleteLater()  # the view and its page go before the profile (the app's child)
    app.processEvents()
    return 0 if result["loaded"] else 1


# --------------------------------------------------------------------------- main
def run(out: Path, skip: set[str] | None = None, require_sandbox: bool = False,
        fetch_stock: bool = False) -> dict[str, Any]:
    from . import runtime

    skip = skip or set()
    out.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    _check("resources", check_resources, results)
    _check("claude", check_claude, results)
    with tempfile.TemporaryDirectory(prefix="gusset-smoke-") as tmp:
        if "stock" not in skip:
            _check("stock", lambda: check_stock(fetch_stock, Path(tmp)), results)
        project = runtime.copy_example("catalog_demo", Path(tmp))
        if "kernel" not in skip:
            _check("kernel", lambda: check_kernel(project), results)
        if "render" not in skip:
            _check("render", lambda: check_render(project, out), results)
        if "webengine" not in skip:
            _check("webengine", lambda: check_webengine(out, require_sandbox), results)
        if "mcp" not in skip:
            _check("mcp", lambda: check_mcp(project), results)
    report = {"ok": all(r["ok"] for r in results), "version": runtime.VERSION, "frozen": runtime.frozen(),
              "platform": sys.platform, "checks": results}
    (out / "smoke.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="gusset-cli smoke", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default="smoke-out")
    p.add_argument("--skip", default="", help="comma-separated checks to skip (kernel, render, webengine, mcp)")
    p.add_argument("--require-sandbox", action="store_true",
                   help="Linux: fail unless Chromium reports its namespace (layer 1) and seccomp-BPF sandbox "
                        "(an installed .deb with its AppArmor profile)")
    p.add_argument("--fetch-stock", action="store_true",
                   help="download every maker's stock into a scratch folder, as Gusset does on first use")
    p.add_argument("--webengine", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if args.webengine:
        return webengine_child(out)
    report = run(out, {s for s in args.skip.split(",") if s}, args.require_sandbox, args.fetch_stock)
    print(f"smoke: {'PASS' if report['ok'] else 'FAIL'} — {out / 'smoke.json'}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
