"""Local repository verification: Python syntax, Web UI TypeScript/build, and secret hygiene scan."""

from pathlib import Path
import py_compile
import re
import subprocess
import sys


def main() -> int:
    root = Path(__file__).resolve().parent.parent

    py_files = [
        p for p in root.rglob("*.py")
        if not any(x in p.parts for x in ("node_modules", ".next", "out", ".git"))
    ]
    for p in py_files:
        py_compile.compile(str(p), doraise=True)
    print(f"Python OK ({len(py_files)} files)")

    patterns = [
        ("GH_PAT", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
        ("DEEPSEEK_SK", re.compile(r"sk-[A-Za-z0-9]{20,}")),
        ("TG_BOT", re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{30,}\b")),
        ("GEMINI_KEY", re.compile(r"(?:AIza|AQ\.Ab8)[0-9A-Za-z\-_]{20,}")),
        ("JWT", re.compile(r"eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+")),
    ]
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        if any(x in p.parts for x in ("node_modules", ".next", "out", ".git")):
            continue
        if p.suffix.lower() in (".onnx", ".tflite", ".wav", ".zlib", ".png", ".jpg", ".ico"):
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        for label, rx in patterns:
            if rx.search(txt):
                print(f"SECRET DETECTED ({label}) in {p.relative_to(root)}", file=sys.stderr)
                return 1
    print("Secret scan OK")

    web_dir = root / "web-ui"
    if (web_dir / "node_modules").is_dir():
        for cmd in (["npx", "tsc", "--noEmit"], ["npm", "run", "build"]):
            res = subprocess.run(cmd, cwd=web_dir, shell=(sys.platform == "win32"))
            if res.returncode != 0:
                return res.returncode
        print("Web UI build OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
