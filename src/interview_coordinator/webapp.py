from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib.resources import files
import json
import secrets

from .cli import connect
from .workflow import ValidationError


def handler_for(coordinator, port, token):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body, kind="application/json"):
            data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(data)

        def valid_host(self):
            return self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}

        def do_GET(self):
            if not self.valid_host():
                return self.reply(403, {"error": "Local host required"})
            if self.path == "/":
                return self.reply(200, files("interview_coordinator").joinpath("web/index.html").read_text(), "text/html")
            if self.path == "/api/bootstrap":
                return self.reply(200, {"csrf": token, "recruiter": coordinator.recruiter,
                                        "mode": "Google test resources" if coordinator.sync_source else "Offline simulation · frozen clock" if coordinator.store.get("meta", "mode", {}).get("demo") else "Offline simulation",
                                        "now": coordinator.clock().isoformat(),
                                        "roles": coordinator.store.all("role")})
            return self.reply(404, {"error": "Not found"})

        def do_POST(self):
            origin = self.headers.get("Origin")
            if not self.valid_host() or not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), token) or origin not in {None, f"http://127.0.0.1:{port}", f"http://localhost:{port}"}:
                return self.reply(403, {"error": "Direct local recruiter action required"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 65536:
                    raise ValidationError("Invalid request size")
                body = json.loads(self.rfile.read(length))
                role = body.get("role", "ai-engineer")
                if self.path == "/api/status":
                    result = coordinator.status(role)
                elif self.path == "/api/preview":
                    result = coordinator.preview(role)
                elif self.path == "/api/approve":
                    result = coordinator.approve(body["id"], body["version"], coordinator.recruiter)
                elif self.path == "/api/apply":
                    result = coordinator.apply(body["id"], body["version"])
                elif self.path == "/api/reconcile":
                    result = coordinator.reconcile(role)
                elif self.path == "/api/sync":
                    if not isinstance(body.get("rows"), list):
                        raise ValidationError("Supply decision rows as a JSON array")
                    result = coordinator.workflow.sync(body["rows"])
                elif self.path == "/api/attendance":
                    coordinator.workflow.attendance(body["application"], body["outcome"])
                    result = {"recorded": True}
                elif self.path == "/api/disrupt":
                    from .demo import disrupt
                    if coordinator.sync_source or not coordinator.store.get("meta", "mode", {}).get("demo"):
                        raise ValidationError("Disruption is only available for the offline fixture")
                    disrupt(coordinator.store)
                    result = {"disrupted": True}
                else:
                    return self.reply(404, {"error": "Not found"})
                self.reply(200, result)
            except (ValueError, RuntimeError, KeyError, TypeError) as exc:
                self.reply(400, {"error": str(exc)})

    return Handler


def serve(database, config, port, now=None):
    coordinator = connect(database, config, now)
    server = HTTPServer(("127.0.0.1", port), handler_for(coordinator, port, secrets.token_urlsafe(32)))
    server.timeout = 30
    print(f"Recruiter workbench: http://127.0.0.1:{port} (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        coordinator.store.close()
