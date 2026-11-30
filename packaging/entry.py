"""Entry point of the frozen (PyInstaller) build: ``Gusset``, ``gusset-cli``.

    gusset [PROJECT]                 the desktop app
    gusset-cli -m MODULE [ARGS...]   run a Gusset module, as ``python -m MODULE`` would
    gusset-cli mcp | render | validate | smoke | version

The frozen build has no Python interpreter, so this is how the app starts its kernel worker
(``-m gusset.kernel.worker``), how the ``claude`` CLI starts Gusset's MCP server
(``-m gusset.agent.mcp_server``) and how offscreen renders run (``-m gusset.render``).
"""

from __future__ import annotations

import multiprocessing
import runpy
import sys

ALIASES = {
    "mcp": "gusset.agent.mcp_server",
    "render": "gusset.render",
    "validate": "gusset.validate",
    "smoke": "gusset.smoke",
    "worker": "gusset.kernel.worker",
}

# Modules that ``-m`` may run. Part scripts run inside the worker, never through here.
ALLOWED_PREFIXES = ("gusset.",)


def run_module(module: str, args: list[str]) -> None:
    if not module.startswith(ALLOWED_PREFIXES):
        raise SystemExit(f"gusset: -m runs Gusset's own modules only, not {module!r}")
    sys.argv = [module, *args]
    runpy.run_module(module, run_name="__main__", alter_sys=True)


def _windowed_streams() -> None:
    """The windowed Gusset.exe has no console: sys.stdout and sys.stderr are None. Send them to a log
    (``%LOCALAPPDATA%\\Gusset\\logs\\gusset.log``) so a write never fails and errors can be read later."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    import os

    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    log_dir = os.path.join(base, "Gusset", "logs")
    try:
        os.makedirs(log_dir, exist_ok=True)
        stream = open(os.path.join(log_dir, "gusset.log"), "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


def main() -> None:
    multiprocessing.freeze_support()  # a library that uses multiprocessing re-enters here
    _windowed_streams()
    argv = sys.argv[1:]
    if argv[:1] == ["-m"] and len(argv) >= 2:
        run_module(argv[1], argv[2:])
        return
    if argv[:1] in (["version"], ["--version"]):
        from gusset import __version__

        print(f"Gusset {__version__}")
        return
    if argv and argv[0] in ALIASES:
        run_module(ALIASES[argv[0]], argv[1:])
        return
    from gusset.app.main import main as app_main

    sys.exit(app_main(argv))


if __name__ == "__main__":
    main()
