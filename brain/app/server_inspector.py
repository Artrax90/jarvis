"""Read-only remote SSH server inspection and natural-language credential/check parser."""

import asyncio
import logging
import re

import logging
import asyncssh
logging.getLogger("asyncssh").setLevel(logging.WARNING)

_LOGGER = logging.getLogger("jarvis_brain.server_inspector")

_INSPECT_SCRIPT = r"""
echo "===HOST==="
hostname 2>/dev/null || true
. /etc/os-release 2>/dev/null && echo "$PRETTY_NAME" || uname -sr
echo "===UPTIME==="
uptime -p 2>/dev/null || uptime
cat /proc/loadavg 2>/dev/null || true
nproc 2>/dev/null || true
echo "===CPU==="
grep -m1 'model name' /proc/cpuinfo 2>/dev/null | cut -d: -f2- | xargs || true
echo "===MEM==="
free -m 2>/dev/null | awk '/Mem:/ {print $2,$3,$7} /Swap:/ {print "SWAP",$2,$3}' || true
echo "===DISK==="
df -PT -x tmpfs -x devtmpfs -x overlay -x squashfs 2>/dev/null | awk 'NR>1 {print $7"|"$3"|"$4"|"$6}' || true
echo "===SYSTEMD==="
systemctl --failed --no-legend --no-pager 2>/dev/null | head -n 10 || true
echo "===DOCKER==="
docker ps -a --format '{{.Names}}|{{.Status}}' 2>/dev/null | head -n 25 || true
echo "===ERRORS==="
journalctl -p 3 -n 6 --no-pager -q 2>/dev/null || dmesg -l err -T 2>/dev/null | tail -n 6 || true
echo "===TEMP==="
cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null || true
"""


def _normalize_spoken_ip(text: str) -> str:
    """Convert spoken IP phrases like '192 точка 168 1 50' into dotted IPv4 when clear."""
    s = re.sub(r"\bточка\b|\bтчк\b", ".", text, flags=re.IGNORECASE)
    s = re.sub(r"(\d{1,3})\s*\.\s*(\d{1,3})\s*\.\s*(\d{1,3})\s*\.\s*(\d{1,3})", r"\1.\2.\3.\4", s)
    s = re.sub(r"\b(192|10|172)\s+(\d{1,3})\s+(\d{1,3})\s+(\d{1,3})\b", r"\1.\2.\3.\4", s)
    return s


def parse_server_intent(text: str) -> dict | None:
    """Detect whether user wants to register/check a remote SSH server."""
    raw = (text or "").strip()
    if not raw:
        return None
    norm = _normalize_spoken_ip(raw)
    low = norm.lower()

    ip_m = re.search(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b", norm)
    host_m = re.search(r"(?:сервер[а-я]*|хост[а-я]*|ssh)\s+([a-z0-9.-]+\.[a-z]{2,})", low)
    has_creds = bool(re.search(r"\b(логин|user|пользователь|пароль|pass(?:word)?)\b", low))
    has_check_verb = bool(
        re.search(
            r"\b(сходи|проверь|посмотри|глянь|продиагностируй|загляни|зайди)\b",
            low,
        )
    )
    has_add_verb = bool(re.search(r"\b(у\s+меня\s+есть|добавь|сохрани|запомни|новый\s+сервер)\b", low))

    if has_creds and (ip_m or host_m or has_add_verb):
        host = ip_m.group(1) if ip_m else (host_m.group(1) if host_m else "")
        port_m = re.search(r"\bпорт\s+(\d{2,5})\b", low)
        port = int(port_m.group(1)) if port_m else 22

        user_m = re.search(r"(?:логин|user|пользователь)\s*[:=]?\s*([^\s,;]+)", norm, re.IGNORECASE)
        username = user_m.group(1).strip() if user_m else "root"
        if username.lower() in ("рут", "root"):
            username = "root"

        pass_m = re.search(
            r"(?:пароль|pass(?:word)?)\s*[:=]?\s*([^\s,;]+)",
            norm,
            re.IGNORECASE,
        )
        password = pass_m.group(1).strip() if pass_m else ""

        name = ""
        name_m = re.search(
            r"(?:сервер[а-я]*)\s+(?!с\b|на\b|от\b|логин\b|пароль\b|порт\b)(\d{1,3}(?:\.\d{1,3}){3}|[a-zа-я0-9_-]{2,24})",
            norm,
            re.IGNORECASE,
        )
        if name_m and not re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", name_m.group(1)):
            cand = name_m.group(1).strip()
            if cand.lower() not in ("вот", "есть", "такой", "наш", "мой", "этот"):
                name = cand
        if not name:
            name = host

        return {
            "action": "add_and_check" if has_check_verb else "add",
            "name": name,
            "host": host,
            "port": port,
            "username": username,
            "password": password,
            "wants_telegram": bool(re.search(r"\b(телеграм|телегу|тг)\b", low)),
        }

    # Check an existing saved server or explicit IP/hostname without inline creds
    if has_check_verb and (ip_m or host_m or re.search(r"\b(сервер\w*|хост\w*|по\s+ssh)\b", low)):
        # Do NOT hijack local "наш сервер / статуса сервера" unless target alias/IP is named or "сходи / зайди по ssh"
        if re.search(r"\b(наш\w*\s+сервер\w*|статус\s+сервера|как\s+там\s+сервер|характеристик\w*\s+(?:нашего\s+)?сервер\w*)\b", low) and not ip_m:
            return None

        target = ""
        if ip_m:
            target = ip_m.group(1)
        elif host_m:
            target = host_m.group(1)
        else:
            m_alias = re.search(
                r"(?:с\s+сервер\w*|сервер\w*|на\s+сервер\w*|на)\s+([a-zа-я0-9._-]{2,32})",
                norm,
                re.IGNORECASE,
            )
            if m_alias:
                cand = m_alias.group(1).strip(".,!? ")
                if cand.lower() not in ("что", "ним", "ней", "все", "всё", "там", "наш", "мой", "свой"):
                    target = cand

        return {
            "action": "check",
            "target": target,
            "wants_telegram": bool(re.search(r"\b(телеграм|телегу|тг)\b", low)),
        }

    return None


def _parse_sections(raw_out: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    cur = "RAW"
    for line in raw_out.splitlines():
        m = re.match(r"^===([A-Z]+)===$", line.strip())
        if m:
            cur = m.group(1)
            sections.setdefault(cur, [])
        else:
            sections.setdefault(cur, []).append(line.rstrip())
    return sections


async def inspect_remote_server(
    host: str,
    port: int = 22,
    username: str = "root",
    secret: str = "",
    auth_type: str = "password",
    alias: str = "",
) -> dict:
    """Connect via SSH (read-only) and return structured diagnostics + spoken/Telegram summaries."""
    display = alias or host
    connect_kwargs: dict = {
        "host": host,
        "port": int(port or 22),
        "username": username or "root",
        "known_hosts": None,
        "connect_timeout": 8,
        "login_timeout": 8,
    }
    if auth_type == "key" and secret:
        connect_kwargs["client_keys"] = [asyncssh.import_private_key(secret)]
    elif secret:
        connect_kwargs["password"] = secret

    try:
        async with asyncssh.connect(**connect_kwargs) as conn:
            res = await asyncio.wait_for(conn.run(_INSPECT_SCRIPT, check=False), timeout=15.0)
            out = res.stdout or ""
    except asyncssh.PermissionDenied:
        return {
            "ok": False,
            "status": "error",
            "alerts": ["Ошибка авторизации SSH"],
            "spoken_summary": f"Не удалось зайти на сервер {display}: неверный логин или пароль.",
            "detailed_report": f"❌ Сервер {display} ({host}:{port}): ошибка авторизации SSH ({username}).",
        }
    except Exception as e:
        err = str(e) or type(e).__name__
        return {
            "ok": False,
            "status": "error",
            "alerts": [f"SSH недоступен: {err}"],
            "spoken_summary": f"Сервер {display} не отвечает по SSH.",
            "detailed_report": f"❌ Сервер {display} ({host}:{port}) недоступен по SSH: {err}",
        }

    sec = _parse_sections(out)
    host_lines = [l for l in sec.get("HOST", []) if l.strip()]
    hostname = host_lines[0] if host_lines else display
    os_name = host_lines[1] if len(host_lines) > 1 else "Linux"

    up_lines = [l for l in sec.get("UPTIME", []) if l.strip()]
    uptime_str = up_lines[0] if up_lines else ""
    load1, nproc = 0.0, 1
    for l in up_lines[1:]:
        parts = l.split()
        if len(parts) >= 3 and "." in parts[0]:
            try:
                load1 = float(parts[0])
            except ValueError:
                pass
        elif l.strip().isdigit():
            nproc = max(1, int(l.strip()))

    cpu_model = next((l.strip() for l in sec.get("CPU", []) if l.strip()), "")

    mem_total_mb = mem_used_mb = mem_avail_mb = 0
    for l in sec.get("MEM", []):
        p = l.split()
        if len(p) == 3 and p[0].isdigit():
            mem_total_mb, mem_used_mb, mem_avail_mb = int(p[0]), int(p[1]), int(p[2])
    mem_pct = round(((mem_total_mb - mem_avail_mb) / mem_total_mb) * 100, 1) if mem_total_mb else 0.0

    disks: list[dict] = []
    alerts: list[str] = []
    for l in sec.get("DISK", []):
        parts = l.split("|")
        if len(parts) == 4:
            mnt, sz_kb, used_kb, pct_str = parts
            try:
                pct = int(pct_str.rstrip("%"))
                tot_gb = round(int(sz_kb) / (1024 * 1024), 1)
                used_gb = round(int(used_kb) / (1024 * 1024), 1)
                disks.append({"mount": mnt, "total_gb": tot_gb, "used_gb": used_gb, "pct": pct})
                if pct >= 85:
                    alerts.append(f"Диск {mnt} заполнен на {pct}%")
            except ValueError:
                pass

    failed_units = [l.split()[0] for l in sec.get("SYSTEMD", []) if l.strip()]
    if failed_units:
        alerts.append(f"Упавшие сервисы: {', '.join(failed_units[:5])}")

    docker_lines = [l for l in sec.get("DOCKER", []) if "|" in l]
    bad_containers: list[str] = []
    for dl in docker_lines:
        cname, cst = dl.split("|", 1)
        st_l = cst.lower()
        if any(bad in st_l for bad in ("exited", "restarting", "dead", "unhealthy")) and "exited (0)" not in st_l:
            bad_containers.append(f"{cname} ({cst})")
    if bad_containers:
        alerts.append(f"Проблемы с Docker: {', '.join(bad_containers[:5])}")

    if mem_pct >= 92:
        alerts.append(f"Мало свободной RAM: занято {mem_pct}%")
    if load1 > max(2.0, nproc * 1.5):
        alerts.append(f"Высокая нагрузка CPU: Load {load1} при {nproc} ядрах")

    errors = [l.strip() for l in sec.get("ERRORS", []) if l.strip()]
    temp_raw = next((l.strip() for l in sec.get("TEMP", []) if l.strip().isdigit()), "")
    temp_c = round(int(temp_raw) / 1000) if temp_raw and int(temp_raw) > 1000 else None

    status = "warn" if alerts else "ok"
    root_disk = next((d for d in disks if d["mount"] == "/"), disks[0] if disks else None)

    if alerts:
        spoken = f"На сервере {display} есть проблемы: {'. '.join(alerts[:3])}."
    else:
        mem_r = round(mem_pct)
        d_txt = f", диск на {root_disk['pct']}%" if root_disk else ""
        t_txt = f", температура {temp_c} градусов" if temp_c is not None else ""
        spoken = (
            f"Сервер {display} работает штатно: нагрузка {load1}, память занята на {mem_r}%{d_txt}{t_txt}. "
            "Все сервисы и контейнеры в порядке."
        )

    icon = "⚠️" if alerts else "✅"
    lines = [
        f"{icon} Сервер {display} ({hostname} · {host}:{port})",
        f"• ОС: {os_name}",
        f"• Аптайм: {uptime_str} · Load: {load1} ({nproc} vCPU)",
    ]
    if cpu_model:
        lines.append(f"• CPU: {cpu_model}" + (f" · {temp_c}°C" if temp_c is not None else ""))
    if mem_total_mb:
        lines.append(f"• RAM: {mem_pct}% ({round((mem_total_mb - mem_avail_mb)/1024, 1)} / {round(mem_total_mb/1024, 1)} ГБ)")
    for d in disks[:4]:
        lines.append(f"• Диск {d['mount']}: {d['pct']}% ({d['used_gb']} / {d['total_gb']} ГБ)")
    if docker_lines:
        lines.append(f"• Docker: {len(docker_lines)} контейнеров" + (f" (проблемы: {', '.join(bad_containers)})" if bad_containers else " (все работают)"))
    if failed_units:
        lines.append(f"• Упавшие systemd: {', '.join(failed_units)}")
    else:
        lines.append("• Systemd: ошибок юнитов нет")
    if errors:
        lines.append("• Свежие ошибки лога:")
        for e_line in errors[:3]:
            lines.append(f"  - {e_line[:140]}")

    return {
        "ok": True,
        "status": status,
        "hostname": hostname,
        "alerts": alerts,
        "spoken_summary": spoken,
        "detailed_report": "\n".join(lines),
    }
