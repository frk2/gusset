"""A local stand-in for McMaster-Carr's Product Information API (never the real one): HTTPS on
127.0.0.1 that requires a client certificate signed by a test CA, as McMaster's does. The shapes
follow https://www.mcmaster.com/help/api/ (login/logout, subscribe and unsubscribe, product,
price, CAD); everything is generated here, nothing comes from McMaster.

``MockMcMaster(folder, step_bytes)`` writes the CA, the server certificate and a client .pfx
(password ``PFX_PASSWORD``) into ``folder`` and serves until ``close()``. ``calls`` records every
request; ``limit_next`` makes the next requests answer 429; ``expire_tokens()`` invalidates the
issued tokens (the client must log in again once).
"""

from __future__ import annotations

import datetime as dt
import json
import ssl
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

USER = "gusset-test"
PASSWORD = "not-a-real-password"
PFX_PASSWORD = "pfx-pass"


def _certs(folder: Path) -> dict[str, Path]:
    import ipaddress

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = dt.datetime.now(dt.UTC)

    def name(cn):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])

    def cert(subject, key, issuer, issuer_key, ca=False, server=False):
        b = (x509.CertificateBuilder().subject_name(name(subject)).issuer_name(name(issuer))
             .public_key(key.public_key()).serial_number(x509.random_serial_number())
             .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=2))
             .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
        if ca:
            b = b.add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                              content_commitment=False, key_encipherment=False,
                                              data_encipherment=False, key_agreement=False, encipher_only=False,
                                              decipher_only=False), critical=True)
            b = b.add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        else:
            b = b.add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()),
                                critical=False)
        if server:
            b = b.add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"),
                                                             x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                                critical=False)
            b = b.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        elif not ca:
            b = b.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
        return b.sign(issuer_key, hashes.SHA256())

    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = cert("Gusset test CA", ca_key, "Gusset test CA", ca_key, ca=True)
    srv_key = ec.generate_private_key(ec.SECP256R1())
    srv = cert("localhost", srv_key, "Gusset test CA", ca_key, server=True)
    cli_key = ec.generate_private_key(ec.SECP256R1())
    cli = cert("gusset-test client", cli_key, "Gusset test CA", ca_key)
    pem = serialization.Encoding.PEM
    out = {"ca": folder / "ca.pem", "server": folder / "server.pem", "server_key": folder / "server.key",
           "client_pfx": folder / "client.pfx"}
    out["ca"].write_bytes(ca.public_bytes(pem))
    out["server"].write_bytes(srv.public_bytes(pem))
    out["server_key"].write_bytes(srv_key.private_bytes(pem, serialization.PrivateFormat.PKCS8,
                                                        serialization.NoEncryption()))
    out["client_pfx"].write_bytes(pkcs12.serialize_key_and_certificates(
        b"gusset-test", cli_key, cli, None, serialization.BestAvailableEncryption(PFX_PASSWORD.encode())))
    return out


class MockMcMaster:
    def __init__(self, folder: Path, step_bytes: bytes):
        folder.mkdir(parents=True, exist_ok=True)
        self.certs = _certs(folder)
        self.step_bytes = step_bytes
        self.calls: list[dict[str, Any]] = []
        self.tokens: set[str] = set()
        self.logins = 0
        self.limit_next = 0
        self.retry_after: str | None = "120"
        # the account already subscribes to 91290A115 (from an earlier project): Gusset must reuse it
        self.subscribed: set[str] = {"91290A115"}
        self.products = {
            "12345A678": {"PartNumber": "12345A678", "DetailDescription": "Flanged Bushing, 8 mm ID, 22 mm OD",
                          "FamilyDescription": "Flanged Sleeve Bearings", "ProductStatus": "Active",
                          "Specifications": [{"Attribute": "For Shaft Diameter", "Values": ["8 mm"]},
                                             {"Attribute": "OD", "Values": ["22 mm"]},
                                             {"Attribute": "Material", "Values": ["Bronze"]}],
                          "Links": [{"Key": "Image", "Value": "/v1/images/12345A678.png"},
                                    {"Key": "3-D STEP", "Value": "/v1/cad/12345A678/12345A678_Flanged Bushing.STEP"}],
                          "price": [{"Amount": 3.21, "MinimumQuantity": 1, "UnitOfMeasure": "Each"}]},
            "91290A115": {"PartNumber": "91290A115", "DetailDescription": "Socket Head Screw, M3 x 0.5 mm, 8 mm long",
                          "ProductStatus": "Active", "Specifications": [{"Attribute": "Thread Size", "Values": ["M3"]}],
                          "Links": [{"Key": "3-D STEP", "Value": "/v1/cad/91290A115/91290A115.STEP"}],
                          "price": [{"Amount": 9.5, "MinimumQuantity": 100, "UnitOfMeasure": "Pack"}]},
        }
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status: int, body: Any = None, raw: bytes | None = None, headers=None):
                data = raw if raw is not None else json.dumps(body).encode() if body is not None else b""
                self.send_response(status)
                self.send_header("Content-Type", "application/octet-stream" if raw is not None else "application/json")
                self.send_header("Content-Length", str(len(data)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def _body(self) -> Any:
                n = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(n) or b"null") if n else None

            def _authorized(self) -> bool:
                auth = self.headers.get("Authorization", "")
                return auth.startswith("Bearer ") and auth[7:] in mock.tokens

            def _handle(self, method: str) -> None:
                body = self._body()
                path = self.path
                mock.calls.append({"method": method, "path": path, "body": body,
                                   "token": self.headers.get("Authorization", "").startswith("Bearer "),
                                   "client_cert": bool(self.connection.getpeercert())})
                if mock.limit_next > 0:
                    mock.limit_next -= 1
                    hdr = {"Retry-After": mock.retry_after} if mock.retry_after else {}
                    return self._send(429, {"ErrorMessage": "Too many requests"}, headers=hdr)
                if path == "/v1/login" and method == "POST":
                    if (body or {}).get("UserName") != USER or (body or {}).get("Password") != PASSWORD:
                        return self._send(401, {"ErrorMessage": "Invalid user name or password"})
                    token = uuid.uuid4().hex
                    mock.tokens.add(token)
                    mock.logins += 1
                    exp = (dt.datetime.now(dt.UTC) + dt.timedelta(hours=24)).isoformat()
                    return self._send(200, {"AuthToken": token, "ExpirationTS": exp})
                if not self._authorized():
                    return self._send(401, {"ErrorMessage": "Unauthorized"})
                if path == "/v1/logout" and method == "POST":
                    mock.tokens.discard(self.headers["Authorization"][7:])
                    return self._send(200, {})
                if path == "/v1/products" and method in ("PUT", "DELETE"):
                    pn = str((body or {}).get("URL", "")).rstrip("/").rsplit("/", 1)[-1].upper()
                    if pn not in mock.products:
                        return self._send(404, {"ErrorMessage": f"Invalid part number {pn}"})
                    (mock.subscribed.add if method == "PUT" else mock.subscribed.discard)(pn)
                    return self._send(200, {})
                parts = [p for p in path.split("/") if p]
                if parts[:2] == ["v1", "products"] and method == "GET" and len(parts) >= 3:
                    pn = parts[2].upper()
                    if pn not in mock.products:
                        return self._send(404, {"ErrorMessage": f"Invalid part number {pn}"})
                    if pn not in mock.subscribed:
                        return self._send(403, {"ErrorMessage": f"Not subscribed to {pn}"})
                    info = {k: v for k, v in mock.products[pn].items() if k != "price"}
                    if len(parts) == 4 and parts[3] == "price":
                        return self._send(200, mock.products[pn]["price"])
                    return self._send(200, info)
                if parts[:2] == ["v1", "cad"] and method == "GET":
                    pn = parts[2].upper()
                    if pn not in mock.subscribed:
                        return self._send(403, {"ErrorMessage": f"Not subscribed to {pn}"})
                    return self._send(200, raw=mock.step_bytes)
                return self._send(404, {"ErrorMessage": "Not found"})

            def do_GET(self):  # noqa: N802
                self._handle("GET")

            def do_POST(self):  # noqa: N802
                self._handle("POST")

            def do_PUT(self):  # noqa: N802
                self._handle("PUT")

            def do_DELETE(self):  # noqa: N802
                self._handle("DELETE")

        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(self.certs["server"]), str(self.certs["server_key"]))
        ctx.verify_mode = ssl.CERT_REQUIRED  # the client certificate McMaster issues
        ctx.load_verify_locations(str(self.certs["ca"]))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.socket = ctx.wrap_socket(self.server.socket, server_side=True)
        self.url = f"https://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def expire_tokens(self) -> None:
        self.tokens.clear()

    def count(self, method: str | None = None, prefix: str = "") -> int:
        return sum(1 for c in self.calls if (method is None or c["method"] == method) and c["path"].startswith(prefix))

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
