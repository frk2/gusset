"""Local control channel between the running app and its MCP server.

The ``claude`` CLI starts ``gusset.agent.mcp_server`` as a child process; that
server forwards each tool call to the app over a loopback TCP socket, so the
tools act on the live project, selection and viewport. JSON lines; every
request carries a random token, and the socket listens on 127.0.0.1 only.
"""

from __future__ import annotations

import json
import secrets
import socket
import socketserver
import threading
from collections.abc import Callable
from typing import Any

ENV_ADDRESS = "GUSSET_CONTROL"
ENV_TOKEN = "GUSSET_CONTROL_TOKEN"

Handler = Callable[[str, dict[str, Any]], Any]


class ControlError(RuntimeError):
    pass


class _RequestHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        server: ControlServer = self.server.owner  # type: ignore[attr-defined]
        for raw in self.rfile:
            try:
                req = json.loads(raw)
                if not secrets.compare_digest(str(req.get("token", "")), server.token):
                    resp = {"ok": False, "error": "bad token"}
                else:
                    result = server.handler(req["tool"], req.get("args") or {})
                    resp = {"ok": True, "result": result}
            except Exception as exc:  # report every failure to the tool caller
                resp = {"ok": False, "error": str(exc) or type(exc).__name__}
            self.wfile.write((json.dumps(resp) + "\n").encode("utf-8"))
            self.wfile.flush()


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


class ControlServer:
    def __init__(self, handler: Handler):
        self.handler = handler
        self.token = secrets.token_hex(16)
        self._server = _Server(("127.0.0.1", 0), _RequestHandler)
        self._server.owner = self  # type: ignore[attr-defined]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def address(self) -> str:
        host, port = self._server.server_address[:2]
        return f"{host}:{port}"

    def env(self) -> dict[str, str]:
        return {ENV_ADDRESS: self.address, ENV_TOKEN: self.token}

    def start(self) -> ControlServer:
        self._thread.start()
        return self

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


class ControlClient:
    def __init__(self, address: str, token: str, timeout: float = 300.0):
        host, _, port = address.rpartition(":")
        self._sock = socket.create_connection((host, int(port)), timeout=timeout)
        self._file = self._sock.makefile("rwb")
        self.token = token
        self._lock = threading.Lock()

    def call(self, tool: str, **args: Any) -> Any:
        with self._lock:
            wait = self._sock.gettimeout()
            interactive_import = tool in {"import_step_parts", "import_part_step"}
            if interactive_import and wait is not None:
                self._sock.settimeout(max(wait, 3660.0))  # the app can wait for the user's repair choice
            try:
                self._file.write((json.dumps({"token": self.token, "tool": tool, "args": args}) + "\n").encode())
                self._file.flush()
                line = self._file.readline()
            finally:
                if interactive_import:
                    self._sock.settimeout(wait)
        if not line:
            raise ControlError("the Gusset app closed the control connection")
        resp = json.loads(line)
        if not resp.get("ok"):
            raise ControlError(resp.get("error", "tool failed"))
        return resp["result"]

    def close(self) -> None:
        try:
            self._file.close()
            self._sock.close()
        except OSError:
            pass
