"""Lightweight Windows PC agent for Jarvis (status, screenshot, file search, project folders, allowlisted app launch, lock).
Run manually on Artrax PC with PC_AGENT_TOKEN set in environment.
"""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys

TOKEN = os.environ.get("PC_AGENT_TOKEN", "")
PORT = int(os.environ.get("PC_AGENT_PORT", "18765"))
SEARCH_ROOT = Path(os.environ.get("PC_AGENT_SEARCH_ROOT", str(Path.home() / "Documents")))
PROJECTS_ROOT = Path(os.environ.get("PC_AGENT_PROJECTS_ROOT", r"D:\antigravity\projects"))

APP_ALLOWLIST: dict[str, list[str]] = {
    "notepad": ["notepad.exe"],
    "calc": ["calc.exe"],
    "explorer": ["explorer.exe"],
    "terminal": ["wt.exe"],
    "chrome": ["cmd", "/c", "start", "", "chrome"],
    "vscode": ["cmd", "/c", "start", "", "code"],
    "blender": ["cmd", "/c", "start", "", "blender"],
}


def _get_pc_status() -> dict:
    info: dict = {
        "ok": True,
        "hostname": socket.gethostname(),
        "platform": sys.platform,
        "cpu_pct": None,
        "ram_pct": None,
        "ram_used_gb": None,
        "ram_total_gb": None,
        "disk_free_gb": None,
        "top_processes": [],
    }
    try:
        usage = shutil.disk_usage(PROJECTS_ROOT.anchor or "C:\\")
        info["disk_free_gb"] = round(usage.free / (1024 ** 3), 1)
    except Exception:
        pass
    try:
        import psutil  # type: ignore

        info["cpu_pct"] = round(psutil.cpu_percent(interval=0.2), 1)
        vm = psutil.virtual_memory()
        info["ram_pct"] = round(vm.percent, 1)
        info["ram_used_gb"] = round(vm.used / (1024 ** 3), 1)
        info["ram_total_gb"] = round(vm.total / (1024 ** 3), 1)
        procs = []
        for p in psutil.process_iter(["name", "memory_info"]):
            try:
                mi = p.info.get("memory_info")
                if mi:
                    procs.append((mi.rss, p.info.get("name") or "?"))
            except Exception:
                continue
        procs.sort(reverse=True)
        info["top_processes"] = [{"name": n, "ram_mb": round(rss / (1024 ** 2))} for rss, n in procs[:5]]
    except ImportError:
        pass
    return info


class Handler(BaseHTTPRequestHandler):
    def _auth_ok(self) -> bool:
        if not TOKEN:
            return False
        hdr = self.headers.get("Authorization", "")
        return hdr == f"Bearer {TOKEN}"

    def _read_json(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 65536:
                return {}
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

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
        if self.path == "/status":
            self._send(200, _get_pc_status())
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
                import base64
                import io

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
        if self.path == "/project/create":
            body = self._read_json()
            raw_name = str(body.get("name") or "").strip()
            safe_name = re.sub(r"[^a-zA-Zа-яА-ЯёЁ0-9_\- ]", "", raw_name).strip(" .")
            if len(safe_name) < 2 or len(safe_name) > 64:
                self._send(400, {"ok": False, "error": "invalid_name"})
                return
            target = (PROJECTS_ROOT / safe_name).resolve()
            if PROJECTS_ROOT.resolve() not in target.parents:
                self._send(400, {"ok": False, "error": "invalid_path"})
                return
            target.mkdir(parents=True, exist_ok=True)
            readme = target / "README.md"
            if not readme.exists():
                readme.write_text(f"# {safe_name}\n", encoding="utf-8")
            self._send(200, {"ok": True, "path": str(target), "name": safe_name})
            return
        if self.path == "/app/open" and sys.platform == "win32":
            body = self._read_json()
            app_key = str(body.get("app") or "").strip().lower()
            cmd = APP_ALLOWLIST.get(app_key)
            if not cmd:
                self._send(400, {"ok": False, "error": "app_not_allowed", "allowed": list(APP_ALLOWLIST.keys())})
                return
            try:
                subprocess.Popen(cmd)
                self._send(200, {"ok": True, "app": app_key})
            except Exception as e:
                self._send(500, {"ok": False, "error": str(e)})
            return
        self._send(404, {"ok": False, "error": "not_found"})

    def log_message(self, *args) -> None:
        pass


if __name__ == "__main__":
    if not TOKEN:
        print("Set PC_AGENT_TOKEN before running.", file=sys.stderr)
        raise SystemExit(1)
    print(f"Jarvis PC agent listening on 0.0.0.0:{PORT} (projects={PROJECTS_ROOT})")
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
