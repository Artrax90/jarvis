"""Install Jarvis HA conversation agent patch and alarm audio into a Home Assistant Docker container."""

import argparse
from pathlib import Path
import shlex
import subprocess
import sys


def _run(cmd: list[str], stdin_bytes: bytes | None = None) -> None:
    res = subprocess.run(cmd, input=stdin_bytes)
    if res.returncode != 0:
        raise RuntimeError(f"Command failed ({res.returncode}): {' '.join(cmd)}")


def _wrap_cmd(ssh_target: str | None, remote_cmd: str) -> list[str]:
    if ssh_target:
        return ["ssh", ssh_target, remote_cmd]
    return ["sh", "-c", remote_cmd]


def main() -> int:
    parser = argparse.ArgumentParser(description="Deploy Jarvis agent into Home Assistant Docker container")
    parser.add_argument("--container", default="homeassistant", help="Docker container name (default: homeassistant)")
    parser.add_argument("--ssh", default="", help="Optional SSH host (e.g. root@ha-host.local)")
    parser.add_argument("--no-restart", action="store_true", help="Do not restart Home Assistant after install")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    conv_src = repo_root / "ha-agent" / "ha_conversation_fast.py"
    clean_tts_src = repo_root / "tts-gateway" / "clean_tts_module.py"
    alarm_wav = repo_root / "firmware" / "sounds" / "alarm_chime.wav"

    if not conv_src.is_file():
        print(f"Missing {conv_src}", file=sys.stderr)
        return 1

    c = shlex.quote(args.container)
    ha_ollama = "/usr/src/homeassistant/homeassistant/components/ollama"
    ssh_target = args.ssh.strip() or None

    print(f"Installing conversation.py -> {args.container}:{ha_ollama}/conversation.py ...")
    _run(
        _wrap_cmd(ssh_target, f"docker exec -i {c} sh -c 'cat > {ha_ollama}/conversation.py'"),
        conv_src.read_bytes(),
    )

    if clean_tts_src.is_file():
        print(f"Installing clean_tts.py -> {args.container}:{ha_ollama}/clean_tts.py ...")
        _run(
            _wrap_cmd(ssh_target, f"docker exec -i {c} sh -c 'cat > {ha_ollama}/clean_tts.py'"),
            clean_tts_src.read_bytes(),
        )

    if alarm_wav.is_file():
        print(f"Copying alarm_chime.wav -> {args.container}:/config/www/alarm_chime.wav ...")
        _run(
            _wrap_cmd(ssh_target, f"docker exec -i {c} sh -c 'mkdir -p /config/www && cat > /config/www/alarm_chime.wav'"),
            alarm_wav.read_bytes(),
        )

    _run(
        _wrap_cmd(
            ssh_target,
            f"docker exec {c} python3 -m py_compile {ha_ollama}/conversation.py {ha_ollama}/clean_tts.py",
        )
    )

    if not args.no_restart:
        print(f"Restarting {args.container} ...")
        _run(_wrap_cmd(ssh_target, f"docker restart {c}"))

    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
