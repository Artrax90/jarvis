"""Lightweight Windows PC agent for Jarvis (status, screenshot, file search, lock/sleep).
Run manually on Artrax PC with PC_AGENT_TOKEN set in environment.
"""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys

TOKEN = os.environ.get("PC_AGENT_TOKEN", "")
PORT = int(os.environ.get("PC_AGENT_PORT", "18765"))
SEARCH_ROOT = Path(os.environ.get("PC_AGENT_SEARCH_ROOT", str(Path.home() / "Documents")))


class Handler(BaseHTTPRequestHandler):
    def _auth_ok(self) -> bool:
        if not TOKEN:
            return False
        hdr = self.headers.get("Authorization", "")
        return hdr == f"Bearer {TOKEN}"

    def _send(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send(200, {"ok": True})
            return
        if not self._auth_ok():
            self._send(401, {"ok": False, "error": "unauthorized"})
            return
        if self.path.startswith("/search?q="):
            from urllib.parse import unquote

            q = unquote(self.path.split("?q=", 1)[1]).strip().lower()
            hits = []
            if q and SEARCH_ROOT.is_dir():
                for p in SEARCH_ROOT.rglob("*"):
                    if p.is_file() and q in p.name.lower():
                        hits.append(str(p))
                        if len(hits) >= 15:
                            break
            self._send(200, {"ok": True, "files": hits})
            return
        if self.path == "/screenshot":
            try:
                from PIL import ImageGrab
                import io, base64

                img = ImageGrab.grab()
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=75)
                self._send(200, {"ok": True, "jpeg_b64": base64.b64encode(buf.getvalue()).decode("ascii")})
            except Exception as e:
                self._send(500, {"ok": False, "error": str(e)})
            return
        self._send(404, {"ok": False, "error": "not_found"})

    def do_POST(self) -> None:
        if not self._auth_ok():
            self._send(401, {"ok": False, "error": "unauthorized"})
            return
        if self.path == "/lock" and sys.platform == "win32":
            subprocess.Popen(["rundll32.exe", "user32.dll,LockWorkStation"])
            self._send(200, {"ok": True, "action": "lock"})
            return
        self._send(404, {"ok": False, "error": "not_found"})

    def log_message(self, *args) -> None:
        pass


if __name__ == "__main__":
    if not TOKEN:
        print("Set PC_AGENT_TOKEN before running.", file=sys.stderr)
        raise SystemExit(1)
    print(f"Jarvis PC agent listening on 0.0.0.0:{PORT}")
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
