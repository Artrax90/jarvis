"""Local Frigate NVR / MQTT listener and on-demand camera vision (Variant B privacy)."""

import asyncio
import base64
from collections import deque
from datetime import datetime
import json
import logging
import os
import re
import time

import aiohttp
import numpy as np

from .db import JarvisDB
from .ru_nlp import format_plural_ru, parse_duration_seconds
from .web_api import GEMINI_PROXY, get_effective_secret

_LOGGER = logging.getLogger("jarvis_brain.vision")

FRIGATE_URL = os.environ.get("FRIGATE_URL", "http://192.168.1.142:5000").rstrip("/")
GO2RTC_URL = os.environ.get("GO2RTC_URL", "http://192.168.1.142:1984").rstrip("/")
MQTT_HOST = os.environ.get("MQTT_HOST", "192.168.1.142").strip()
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
DEFAULT_CAMERA = os.environ.get("FRIGATE_DEFAULT_CAMERA", "avtech").strip()

PRIVACY_SETTING_KEY = "camera_cloud_vision"
LAST_VISION_CTX_KEY = "last_camera_vision_context"
HA_PRIVACY_HELPER = "input_boolean.kamera_oblachnoe_zrenie"

VISION_MODELS = (
    "gemini-flash-lite-latest",
    "gemini-3.5-flash-lite",
    "gemini-3-flash-preview",
)

_LABEL_RU: dict[str, str] = {
    "person": "человек",
    "cat": "кот",
    "dog": "собака",
    "car": "машина",
    "package": "посылка",
    "bicycle": "велосипед",
    "motorcycle": "мотоцикл",
    "bird": "птица",
    "chair": "стул",
    "laptop": "ноутбук",
    "cup": "кружка",
}


def _label_to_ru(label: str) -> str:
    return _LABEL_RU.get(label.lower(), label)


def _fmt_ago_ru(ts: float) -> str:
    sec = max(0, int(time.time() - ts))
    if sec < 60:
        return "только что"
    mins = sec // 60
    if mins < 60:
        return f"{mins} мин назад"
    hrs = mins // 60
    if hrs < 24:
        return f"{hrs} ч назад"
    return datetime.fromtimestamp(ts).strftime("%d.%m %H:%M")


def is_cloud_vision_enabled(db: JarvisDB) -> bool:
    """Return True when user allows on-demand single-frame Gemini analysis (Variant B)."""
    return db.get_setting(PRIVACY_SETTING_KEY, "1") == "1"


async def set_cloud_vision_enabled(db: JarvisDB, scheduler, enabled: bool) -> None:
    """Persist privacy toggle and mirror it to the HA helper if configured."""
    db.set_setting(PRIVACY_SETTING_KEY, "1" if enabled else "0")
    svc = "turn_on" if enabled else "turn_off"
    try:
        await scheduler._ha_post(
            f"/api/services/input_boolean/{svc}",
            {"entity_id": HA_PRIVACY_HELPER},
        )
    except Exception:
        pass


class FrigateVisionBridge:
    """Tracks live Frigate detections locally via MQTT and serves on-demand vision queries."""

    def __init__(self, db: JarvisDB, scheduler) -> None:
        self.db = db
        self.scheduler = scheduler
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._watch_task: asyncio.Task | None = None
        self.mqtt_connected: bool = False
        self.live_counts: dict[str, dict[str, int]] = {}
        self.active_events: dict[str, dict] = {}
        self.recent_events: deque[dict] = deque(maxlen=60)
        self._alerted_event_ids: deque[str] = deque(maxlen=40)
        self._last_stranger_alert_ts: float = 0.0
        self._last_person_seen_ts: float = time.time()
        self._last_empty_alert_ts: float = 0.0
        self._desk_watch_until: float = 0.0
        self._desk_watch_cam: str = ""
        self._desk_prev_gray: np.ndarray | None = None
        self._last_desk_speak_ts: float = 0.0

    def _frigate_url(self) -> str:
        return (self.db.get_setting("frigate_url", "") or FRIGATE_URL).strip().rstrip("/")

    def _go2rtc_url(self) -> str:
        return (self.db.get_setting("go2rtc_url", "") or GO2RTC_URL).strip().rstrip("/")

    def _mqtt_host(self) -> str:
        return (self.db.get_setting("mqtt_host", "") or MQTT_HOST).strip()

    def _mqtt_port(self) -> int:
        raw = self.db.get_setting("mqtt_port", "")
        try:
            return int(raw) if raw else MQTT_PORT
        except (TypeError, ValueError):
            return MQTT_PORT

    def _default_camera(self) -> str:
        return (self.db.get_setting("frigate_camera", "") or DEFAULT_CAMERA).strip() or "avtech"

    def start(self) -> None:
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._mqtt_loop())
        if self._watch_task is None:
            self._watch_task = asyncio.create_task(self._watch_and_home_loop())

    async def stop(self) -> None:
        self._stop_event.set()
        for t_attr in ("_task", "_watch_task"):
            t = getattr(self, t_attr, None)
            if t:
                t.cancel()
                try:
                    await t
                except asyncio.CancelledError:
                    pass
                setattr(self, t_attr, None)

    async def restart_mqtt(self) -> None:
        await self.stop()
        self.start()

    async def _mqtt_loop(self) -> None:
        def _enc_len(n: int) -> bytes:
            out = bytearray()
            while True:
                b = n & 0x7F
                n >>= 7
                if n:
                    out.append(b | 0x80)
                else:
                    out.append(b)
                    return bytes(out)

        def _enc_str(s: str) -> bytes:
            b = s.encode("utf-8")
            return len(b).to_bytes(2, "big") + b

        async def _read_varint(reader: asyncio.StreamReader) -> int:
            mult, val = 1, 0
            for _ in range(4):
                b = (await reader.readexactly(1))[0]
                val += (b & 0x7F) * mult
                if not (b & 0x80):
                    return val
                mult *= 128
            raise ValueError("Invalid MQTT varint")

        while not self._stop_event.is_set():
            writer: asyncio.StreamWriter | None = None
            ping_task: asyncio.Task | None = None
            host = self._mqtt_host()
            port = self._mqtt_port()
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(host, port), timeout=8.0
                )
                var_hdr = _enc_str("MQTT") + b"\x04\x02\x00\x1e"
                conn_pay = _enc_str("jarvis-brain-vision")
                writer.write(b"\x10" + _enc_len(len(var_hdr) + len(conn_pay)) + var_hdr + conn_pay)
                await writer.drain()

                hdr = await asyncio.wait_for(reader.readexactly(2), timeout=5.0)
                rem = await _read_varint(reader) if (hdr[1] & 0x80) else hdr[1]
                ack = await reader.readexactly(rem)
                if (hdr[0] >> 4) != 2 or len(ack) < 2 or ack[1] != 0:
                    raise RuntimeError(f"MQTT CONNACK rejected: {ack!r}")

                topics = [
                    "frigate/events",
                    "frigate/+/person",
                    "frigate/+/all",
                ]
                sub_pay = b"\x00\x01" + b"".join(_enc_str(t) + b"\x00" for t in topics)
                writer.write(b"\x82" + _enc_len(len(sub_pay)) + sub_pay)
                await writer.drain()

                self.mqtt_connected = True
                _LOGGER.info("Connected to Frigate MQTT broker %s:%s", host, port)

                async def _keepalive() -> None:
                    while not self._stop_event.is_set():
                        await asyncio.sleep(20.0)
                        if writer is not None:
                            writer.write(b"\xc0\x00")
                            await writer.drain()

                ping_task = asyncio.create_task(_keepalive())

                while not self._stop_event.is_set():
                    h_b = await asyncio.wait_for(reader.readexactly(1), timeout=45.0)
                    rlen = await _read_varint(reader)
                    body = await asyncio.wait_for(reader.readexactly(rlen), timeout=10.0) if rlen else b""
                    pkt_type = h_b[0] >> 4
                    if pkt_type == 3 and len(body) >= 2:
                        qos = (h_b[0] >> 1) & 0x03
                        tlen = int.from_bytes(body[:2], "big")
                        topic = body[2 : 2 + tlen].decode("utf-8", errors="ignore")
                        off = 2 + tlen + (2 if qos > 0 else 0)
                        self._handle_mqtt_message(topic, body[off:])
            except asyncio.CancelledError:
                break
            except Exception as ex:
                self.mqtt_connected = False
                _LOGGER.debug("Frigate MQTT reconnect in 5s: %s", ex)
            finally:
                self.mqtt_connected = False
                if ping_task:
                    ping_task.cancel()
                if writer:
                    try:
                        writer.close()
                        await writer.wait_closed()
                    except Exception:
                        pass
            if not self._stop_event.is_set():
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    continue

    def _handle_mqtt_message(self, topic: str, payload_bytes: bytes) -> None:
        try:
            raw = payload_bytes.decode("utf-8", errors="ignore").strip()
        except Exception:
            return
        if not raw:
            return

        if topic == "frigate/events":
            try:
                ev = json.loads(raw)
            except Exception:
                return
            ev_type = ev.get("type")
            after = ev.get("after") or {}
            eid = str(after.get("id") or (ev.get("before") or {}).get("id") or "")
            if not eid:
                return
            cam = str(after.get("camera") or self._default_camera())
            label = str(after.get("label") or "object")
            sub_lbl = after.get("sub_label")
            if isinstance(sub_lbl, (list, tuple)) and sub_lbl:
                sub_lbl = sub_lbl[0]
            sub_str = str(sub_lbl).strip() if sub_lbl else ""
            if sub_str.lower() == "unknown":
                sub_str = ""
            rec = {
                "id": eid,
                "camera": cam,
                "label": label,
                "sub_label": sub_str,
                "zones": list(after.get("entered_zones") or after.get("current_zones") or []),
                "start_time": float(after.get("start_time") or time.time()),
                "end_time": float(after.get("end_time") or 0) or None,
                "updated_at": time.time(),
                "top_score": float(after.get("top_score") or after.get("score") or 0),
                "has_snapshot": bool(after.get("has_snapshot")),
            }
            if ev_type in ("new", "update"):
                self.active_events[eid] = rec
                if rec["label"] == "person":
                    self._last_person_seen_ts = time.time()
                try:
                    asyncio.create_task(self._maybe_fire_event_watches(rec))
                except RuntimeError:
                    pass
            elif ev_type == "end":
                self.active_events.pop(eid, None)
                self.recent_events.appendleft(rec)
                if rec["label"] == "person":
                    self._last_person_seen_ts = time.time()
                if rec["label"] == "person" and not rec["sub_label"]:
                    try:
                        asyncio.create_task(self._maybe_alert_stranger(rec))
                    except RuntimeError:
                        pass
            return

        parts = topic.split("/")
        if len(parts) == 3 and parts[0] == "frigate":
            cam, key = parts[1], parts[2]
            if cam in ("available", "stats", "events", "reviews"):
                return
            try:
                cnt = int(float(raw))
                self.live_counts.setdefault(cam, {})[key] = cnt
                if cnt == 0:
                    for eid_k in [
                        k for k, v in self.active_events.items()
                        if v.get("camera") == cam and (key == "all" or v.get("label") == key)
                    ]:
                        self.active_events.pop(eid_k, None)
            except ValueError:
                pass

    async def _frigate_get_json(self, path: str, timeout_sec: float = 4.0):
        url = f"{self._frigate_url()}{path}"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_sec)) as sess:
                async with sess.get(url) as resp:
                    if resp.status == 200:
                        return await resp.json()
        except Exception as ex:
            _LOGGER.debug("Frigate GET %s failed: %s", path, ex)
        return None

    async def _go2rtc_get_streams(self, timeout_sec: float = 2.0) -> dict | None:
        g_url = self._go2rtc_url()
        if not g_url:
            return None
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_sec)) as sess:
                async with sess.get(f"{g_url}/api/streams") as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        return data if isinstance(data, dict) else None
        except Exception as ex:
            _LOGGER.debug("go2rtc GET /api/streams failed: %s", ex)
        return None

    async def fetch_snapshot(self, camera: str | None = None, full_res: bool = True) -> tuple[bytes | None, str]:
        """Fetch latest local JPEG frame from go2rtc (full res) or Frigate API."""
        cam = (camera or "").strip() or self._default_camera()
        g_url = self._go2rtc_url()
        f_url = self._frigate_url()
        urls = (
            [f"{g_url}/api/frame.jpeg?src={cam}", f"{f_url}/api/{cam}/latest.jpg"]
            if full_res
            else [f"{f_url}/api/{cam}/latest.jpg", f"{g_url}/api/frame.jpeg?src={cam}"]
        )
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5.0)) as sess:
            for url in urls:
                try:
                    async with sess.get(url) as resp:
                        if resp.status == 200:
                            data = await resp.read()
                            if len(data) > 500:
                                return data, url
                except Exception:
                    continue
        return None, ""

    async def get_live_status(self, camera: str | None = None) -> dict:
        """Return 100% local camera occupancy, recognized faces, and recent events."""
        cam = (camera or "").strip() or self._default_camera()
        stats, api_events, g_streams = await asyncio.gather(
            self._frigate_get_json("/api/stats", timeout_sec=3.0),
            self._frigate_get_json(f"/api/events?camera={cam}&limit=10", timeout_sec=3.5),
            self._go2rtc_get_streams(timeout_sec=2.0),
        )
        cameras_map = (stats or {}).get("cameras") or {}
        cam_stats = cameras_map.get(cam) or {}
        det_info = ((stats or {}).get("detectors") or {}).get("ov") or {}
        counts = dict(self.live_counts.get(cam) or {})

        # Prefer live Frigate API events (end_time is None) over potentially stale MQTT map
        api_active = [
            ev for ev in (api_events if isinstance(api_events, list) else [])
            if ev.get("end_time") is None
        ]
        if isinstance(api_events, list):
            active_now = []
            for ev in api_active:
                sub_l = ev.get("sub_label")
                if isinstance(sub_l, (list, tuple)) and sub_l:
                    sub_l = sub_l[0]
                s_str = str(sub_l).strip() if sub_l else ""
                if s_str.lower() == "unknown":
                    s_str = ""
                active_now.append({
                    "label": str(ev.get("label") or "object"),
                    "sub_label": s_str,
                })
            # Sync local MQTT active_events cache with authoritative Frigate API
            api_active_ids = {str(ev.get("id")) for ev in api_active if ev.get("id")}
            for k in [k for k, v in self.active_events.items() if v.get("camera") == cam and k not in api_active_ids]:
                self.active_events.pop(k, None)
        else:
            active_now = [ev for ev in self.active_events.values() if ev.get("camera") == cam]

        active_faces = [ev["sub_label"] for ev in active_now if ev.get("sub_label")]
        active_labels = [_label_to_ru(ev["label"]) for ev in active_now]

        hist: list[dict] = []
        if isinstance(api_events, list) and api_events:
            for ev in api_events[:8]:
                sub_l = ev.get("sub_label")
                if isinstance(sub_l, (list, tuple)) and sub_l:
                    sub_l = sub_l[0]
                hist.append({
                    "id": ev.get("id"),
                    "label": str(ev.get("label") or "object"),
                    "label_ru": _label_to_ru(str(ev.get("label") or "object")),
                    "face": str(sub_l) if sub_l else "",
                    "zones": list(ev.get("zones") or []),
                    "start_time": float(ev.get("start_time") or 0),
                    "end_time": ev.get("end_time"),
                })
        else:
            for ev in list(self.recent_events)[:8]:
                if ev.get("camera") == cam:
                    hist.append({
                        "id": ev["id"],
                        "label": ev["label"],
                        "label_ru": _label_to_ru(ev["label"]),
                        "face": ev.get("sub_label") or "",
                        "zones": ev.get("zones") or [],
                        "start_time": ev["start_time"],
                        "end_time": ev.get("end_time"),
                    })

        return {
            "online": bool(cam_stats or stats),
            "camera": cam,
            "available_cameras": sorted(cameras_map.keys()),
            "frigate_url": self._frigate_url(),
            "go2rtc_url": self._go2rtc_url(),
            "go2rtc_online": bool(isinstance(g_streams, dict) and (cam in g_streams or len(g_streams) > 0)),
            "go2rtc_streams": sorted(g_streams.keys()) if isinstance(g_streams, dict) else [],
            "mqtt_connected": self.mqtt_connected,
            "camera_fps": cam_stats.get("camera_fps"),
            "inference_ms": det_info.get("inference_speed"),
            "counts": counts,
            "active_faces": active_faces,
            "active_labels": active_labels,
            "recent_events": hist,
            "cloud_vision_enabled": is_cloud_vision_enabled(self.db),
        }

    async def format_local_status_ru(self, camera: str | None = None) -> str:
        """Build a concise 1-2 sentence Russian local summary (0 cloud calls)."""
        st = await self.get_live_status(camera)
        if not st["online"] and not st["recent_events"]:
            return "Сервер зрения Frigate сейчас не отвечает, проверьте контейнер."
        p_cnt = int((st["counts"] or {}).get("person", 0))
        faces = st["active_faces"]
        other_active = [lbl for lbl in st["active_labels"] if lbl != "человек"]

        now_parts: list[str] = []
        if p_cnt > 0 or faces or ("человек" in st["active_labels"]):
            eff_cnt = max(p_cnt, sum(1 for lbl in st["active_labels"] if lbl == "человек"), len(faces))
            if faces:
                now_parts.append(f"в кадре {', '.join(dict.fromkeys(faces))}")
            elif eff_cnt == 1:
                now_parts.append("в кадре 1 незнакомый человек (лицо не опознано)")
            else:
                now_parts.append(f"в кадре людей: {eff_cnt} (лица не опознаны)")
        if other_active:
            now_parts.append(", ".join(dict.fromkeys(other_active)))

        recent = st["recent_events"]
        if now_parts:
            head = f"Сейчас на камере {', '.join(now_parts)}."
        else:
            head = "Сейчас в кадре никого нет."

        if recent:
            r0 = recent[0]
            who = r0["face"] if r0["face"] else r0["label_ru"]
            ago = _fmt_ago_ru(r0["start_time"])
            return f"{head} Последнее событие: {who}, {ago}."
        return head

    def get_confident_live_face(self, camera: str | None = None) -> str:
        """Return recognized face name only when exactly one known person is actively tracked."""
        cam = (camera or "").strip() or self._default_camera()
        faces = {
            ev["sub_label"]
            for ev in self.active_events.values()
            if ev.get("camera") == cam and ev.get("label") == "person" and ev.get("sub_label")
        }
        return next(iter(faces)) if len(faces) == 1 else ""

    async def _maybe_alert_stranger(self, rec: dict) -> None:
        """Notify owner in Telegram on unrecognized person when guard or stranger alerts are enabled."""
        alerts_on = (
            self.db.get_setting("camera_stranger_alerts", "0") == "1"
            or self.db.get_setting("guard_mode", "0") == "1"
        )
        if not alerts_on:
            return
        eid = str(rec.get("id") or "")
        if not eid or eid in self._alerted_event_ids:
            return
        dur = float(rec.get("end_time") or time.time()) - float(rec.get("start_time") or time.time())
        if dur < 3.0 or (time.time() - self._last_stranger_alert_ts) < 180.0:
            return
        self._alerted_event_ids.append(eid)
        self._last_stranger_alert_ts = time.time()

        cam = str(rec.get("camera") or self._default_camera())
        img_bytes: bytes | None = None
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5.0)) as sess:
                async with sess.get(f"{self._frigate_url()}/api/events/{eid}/snapshot.jpg") as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        if len(data) > 500:
                            img_bytes = data
        except Exception:
            pass
        if img_bytes is None:
            img_bytes, _ = await self.fetch_snapshot(camera=cam, full_res=True)
        if not img_bytes:
            return
        t_str = datetime.fromtimestamp(float(rec.get("start_time") or time.time())).strftime("%H:%M:%S")
        cap = f"⚠️ Камера {cam} ({t_str}): в кадре незнакомый человек (лицо не опознано)."
        await self.scheduler.send_telegram_photo(
            img_bytes,
            caption=cap,
            filename=f"{cam}_alert.jpg",
            reply_markup=self._camera_inline_kb(),
        )

    @staticmethod
    def _camera_inline_kb() -> dict:
        return {
            "inline_keyboard": [
                [
                    {"text": "🔊 Сказать «Кто там?»", "callback_data": "j:cam_say"},
                    {"text": "🚨 Импульс WLED", "callback_data": "j:cam_wled"},
                ],
                [
                    {"text": "📸 Свежий кадр", "callback_data": "j:cam_snap"},
                    {"text": "💡 Выкл. свет", "callback_data": "j:cam_lights_off"},
                ],
            ]
        }

    async def register_face(self, name: str, image_bytes: bytes) -> dict:
        """Upload a photo directly to Frigate Face Library for a given person name."""
        from urllib.parse import quote

        clean_name = re.sub(r"[^\wа-яА-ЯёЁ _-]", "", (name or "").strip()).strip()
        if len(clean_name) < 2:
            return {"ok": False, "message": "Укажите корректное имя (от 2 символов)."}
        url = f"{self._frigate_url()}/api/faces/{quote(clean_name)}/register"
        form = aiohttp.FormData()
        form.add_field("file", image_bytes, filename=f"{clean_name}.jpg", content_type="image/jpeg")
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12.0)) as sess:
                async with sess.post(url, data=form) as resp:
                    body = await resp.json(content_type=None)
                    if resp.status < 300 and isinstance(body, dict) and body.get("success"):
                        return {"ok": True, "name": clean_name, "message": f"Лицо «{clean_name}» сохранено во Frigate."}
                    msg = (body.get("message") if isinstance(body, dict) else str(body)) or f"HTTP {resp.status}"
                    return {"ok": False, "message": msg}
        except Exception as ex:
            return {"ok": False, "message": str(ex)}

    async def _decode_gray_64x48(self, img_bytes: bytes) -> np.ndarray | None:
        try:
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-f", "image2pipe", "-vcodec", "mjpeg", "-i", "pipe:0",
                "-vf", "scale=64:48,format=gray", "-f", "rawvideo", "pipe:1",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            out, _ = await asyncio.wait_for(proc.communicate(img_bytes), timeout=3.0)
            if len(out) == 64 * 48:
                return np.frombuffer(out, dtype=np.uint8).astype(np.float32)
        except Exception:
            pass
        return None

    async def _watch_and_home_loop(self) -> None:
        """Background loop for live desk-watch mode and empty-home forgotten-lights check."""
        last_empty_check = 0.0
        while not self._stop_event.is_set():
            try:
                now_ts = time.time()
                # 1. Live desk-watch mode ("смотри за столом")
                if self._desk_watch_until > 0:
                    if now_ts >= self._desk_watch_until or not is_cloud_vision_enabled(self.db):
                        self._desk_watch_until = 0.0
                        self._desk_prev_gray = None
                        try:
                            await self.scheduler.push_oled_toast("НАБЛЮДЕНИЕ ВЫКЛ", 2500)
                        except Exception:
                            pass
                    else:
                        cam = self._desk_watch_cam or self._default_camera()
                        img_bytes, src_url = await self.fetch_snapshot(camera=cam, full_res=True)
                        if img_bytes:
                            gray = await self._decode_gray_64x48(img_bytes)
                            if gray is not None:
                                prev = self._desk_prev_gray
                                self._desk_prev_gray = gray
                                if prev is not None and (now_ts - self._last_desk_speak_ts) >= 8.0:
                                    mad = float(np.mean(np.abs(gray - prev)))
                                    if mad >= 11.5:
                                        self._last_desk_speak_ts = now_ts
                                        vis = await self.analyze_live_frame(
                                            "Ты в режиме живого наблюдателя за рабочим столом. Сцена только что изменилась — "
                                            "коротко (1 фраза) опиши что изменилось или подскажи по предмету, если пользователь его показывает.",
                                            camera=cam,
                                            img_bytes=img_bytes,
                                            src_url=src_url,
                                        )
                                        if vis.get("ok") and vis.get("speech") and not self.scheduler.is_night_active():
                                            sat = self.db.get_setting("ha_satellite", "") or ""
                                            mp = self.db.get_setting("ha_media_player", "") or ""
                                            await self.scheduler._announce_with_optional_volume(
                                                sat or "assist_satellite.dzharvis_kolonka_test_assist_satellite",
                                                mp or "media_player.dzharvis_kolonka_test_kolonka",
                                                message=vis["speech"],
                                            )

                # 2. Empty-home forgotten lights/TV check (every 60s)
                if (now_ts - last_empty_check) >= 60.0:
                    last_empty_check = now_ts
                    await self._tick_empty_home(now_ts)

                step_sleep = 2.5 if self._desk_watch_until > 0 else 10.0
                await asyncio.wait_for(self._stop_event.wait(), timeout=step_sleep)
            except asyncio.CancelledError:
                break
            except Exception as ex:
                _LOGGER.debug("Vision watch loop err: %s", ex)
                await asyncio.sleep(5.0)

    async def _tick_empty_home(self, now_ts: float) -> None:
        if self.db.get_setting("camera_empty_home_alert", "1") != "1":
            return
        now_dt = datetime.now()
        if not (8 <= now_dt.hour < 23):
            return
        cam = self._default_camera()
        p_cnt = int((self.live_counts.get(cam) or {}).get("person", 0))
        if p_cnt > 0 or any(v.get("label") == "person" for v in self.active_events.values()):
            self._last_person_seen_ts = now_ts
            return
        if (now_ts - self._last_person_seen_ts) < 45 * 60:
            return
        if (now_ts - self._last_empty_alert_ts) < 4 * 3600:
            return

        states = await self.scheduler._ha_get("/api/states")
        if not isinstance(states, list):
            return
        active_devs: list[str] = []
        for st in states:
            eid = str(st.get("entity_id") or "")
            val = str(st.get("state") or "")
            if eid.startswith("light.") and not eid.startswith("light.dzharvis_") and val == "on":
                fn = str((st.get("attributes") or {}).get("friendly_name") or eid)
                active_devs.append(fn)
            elif eid == "switch.televizor" and val == "on":
                active_devs.append("Телевизор")
        if not active_devs:
            return

        self._last_empty_alert_ts = now_ts
        msg = f"💡 На камере уже 45+ минут никого нет, но включены: {', '.join(active_devs[:5])}. Выключить?"
        await self.scheduler.send_telegram(msg)

    async def start_desk_watch(self, minutes: int = 10, camera: str | None = None) -> str:
        if not is_cloud_vision_enabled(self.db):
            return "Не могу включить режим наблюдателя: глаза закрыты. Скажите «открой глаза»."
        cam = (camera or "").strip() or self._default_camera()
        mins = max(1, min(30, int(minutes)))
        self._desk_watch_cam = cam
        self._desk_watch_until = time.time() + mins * 60
        self._desk_prev_gray = None
        self._last_desk_speak_ts = 0.0
        try:
            await self.scheduler.push_oled_toast(f"СЛЕЖУ {mins}М", 3000)
        except Exception:
            pass
        return f"Включил живое наблюдение за столом на {mins} мин. Показывайте что угодно — буду комментировать изменения."

    async def stop_desk_watch(self) -> str:
        was = self._desk_watch_until > time.time()
        self._desk_watch_until = 0.0
        self._desk_prev_gray = None
        if was:
            try:
                await self.scheduler.push_oled_toast("СТОП СЛЕЖКА", 2500)
            except Exception:
                pass
            return "Режим живого наблюдения выключил."
        return "Режим наблюдения и так не запущен."

    async def get_visit_history_ru(self, hours: int = 12, camera: str | None = None) -> dict:
        """Return 100% local chronological summary of people/pets seen by Frigate."""
        cam = (camera or "").strip() or self._default_camera()
        after_ts = int(time.time() - max(1, hours) * 3600)
        events = await self._frigate_get_json(
            f"/api/events?camera={cam}&after={after_ts}&limit=60",
            timeout_sec=4.0,
        )
        if not isinstance(events, list) or not events:
            return {"ok": True, "summary": "", "speech": f"За последние {hours} часов на камере {cam} событий не было."}

        counts: dict[str, int] = {}
        latest_ts: dict[str, float] = {}
        for ev in events:
            lbl = str(ev.get("label") or "object")
            sub = ev.get("sub_label")
            if isinstance(sub, (list, tuple)) and sub:
                sub = sub[0]
            sub_s = str(sub).strip() if sub else ""
            if sub_s.lower() == "unknown":
                sub_s = ""
            if lbl == "person":
                key = sub_s if sub_s else "незнакомый человек"
            else:
                key = _label_to_ru(lbl)
            counts[key] = counts.get(key, 0) + 1
            st_t = float(ev.get("start_time") or 0)
            if st_t > latest_ts.get(key, 0):
                latest_ts[key] = st_t

        parts = []
        for who, cnt in sorted(counts.items(), key=lambda x: -latest_ts.get(x[0], 0))[:5]:
            t_s = datetime.fromtimestamp(latest_ts[who]).strftime("%H:%M")
            parts.append(f"{who} ({cnt} раз, последний в {t_s})" if cnt > 1 else f"{who} (в {t_s})")
        summary = ", ".join(parts)
        return {
            "ok": True,
            "summary": summary,
            "counts": counts,
            "speech": f"За последние {hours} часов на камере: {summary}.",
        }

    async def build_absence_digest_ru(
        self,
        hours: int | None = None,
        camera: str | None = None,
    ) -> dict:
        """Aggregate Frigate events over an absence window into grouped chronological episodes."""
        cam = (camera or "").strip() or self._default_camera()
        if hours is None:
            try:
                prev_ts = float(self.db.get_setting("last_owner_voice_ts", "0") or 0)
            except ValueError:
                prev_ts = 0.0
            gap_h = (time.time() - prev_ts) / 3600.0 if prev_ts > 0 else 0.0
            eff_hours = max(2, min(72, round(gap_h))) if 2.0 <= gap_h <= 72.0 else 12
        else:
            eff_hours = max(1, min(168, int(hours)))

        after_ts = int(time.time() - eff_hours * 3600)
        events = await self._frigate_get_json(
            f"/api/events?camera={cam}&after={after_ts}&limit=200",
            timeout_sec=5.0,
        )
        if not isinstance(events, list):
            return {
                "ok": False,
                "hours": eff_hours,
                "episodes": [],
                "summary": "",
                "speech": "Frigate сейчас не отвечает, не могу собрать сводку с камеры.",
            }
        if not events:
            return {
                "ok": True,
                "hours": eff_hours,
                "episodes": [],
                "summary": "",
                "speech": f"За последние {eff_hours} ч на камере {cam} всё было тихо — никого не зафиксировано.",
            }

        sorted_evs = sorted(events, key=lambda e: float(e.get("start_time") or 0))
        episodes: list[dict] = []
        for ev in sorted_evs:
            lbl = str(ev.get("label") or "object")
            sub = ev.get("sub_label")
            if isinstance(sub, (list, tuple)) and sub:
                sub = sub[0]
            sub_s = str(sub).strip() if sub else ""
            if sub_s.lower() == "unknown":
                sub_s = ""
            if lbl == "person":
                who = sub_s if sub_s else "незнакомый человек"
                kind = "known" if sub_s else "stranger"
            elif lbl in ("cat", "dog", "bird"):
                who = _label_to_ru(lbl)
                kind = "pet"
            else:
                who = _label_to_ru(lbl)
                kind = "object"

            st_t = float(ev.get("start_time") or 0)
            en_t = float(ev.get("end_time") or st_t)
            zones = [str(z) for z in (ev.get("zones") or []) if z]
            if episodes and episodes[-1]["who"] == who and (st_t - episodes[-1]["end_ts"]) <= 300.0:
                ep = episodes[-1]
                ep["end_ts"] = max(ep["end_ts"], en_t)
                ep["events_count"] += 1
                for z in zones:
                    if z not in ep["zones"]:
                        ep["zones"].append(z)
            else:
                episodes.append({
                    "who": who,
                    "kind": kind,
                    "start_ts": st_t,
                    "end_ts": en_t,
                    "events_count": 1,
                    "zones": zones,
                })

        by_who: dict[str, list[dict]] = {}
        for ep in episodes:
            by_who.setdefault(ep["who"], []).append(ep)

        parts: list[str] = []
        for who, eps in sorted(by_who.items(), key=lambda x: (-len(x[1]), -x[1][-1]["end_ts"]))[:4]:
            last_ep = eps[-1]
            t_start = datetime.fromtimestamp(last_ep["start_ts"]).strftime("%H:%M")
            t_end = datetime.fromtimestamp(last_ep["end_ts"]).strftime("%H:%M")
            t_span = f"{t_start}–{t_end}" if t_end != t_start and (last_ep["end_ts"] - last_ep["start_ts"]) >= 60 else t_start
            if len(eps) == 1:
                parts.append(f"{who} ({t_span})")
            else:
                v_word = format_plural_ru(len(eps), ("визит", "визита", "визитов"))
                parts.append(f"{who}: {v_word}, последний в {t_span}")

        stranger_cnt = sum(1 for ep in episodes if ep["kind"] == "stranger")
        summary = ", ".join(parts)
        alert_tail = f" Из них незнакомцев: {stranger_cnt}." if stranger_cnt and not any("незнакомый человек" in p for p in parts[:4]) else ""
        h_word = format_plural_ru(eff_hours, ("час", "часа", "часов"))
        speech = f"За последние {h_word} на камере {cam} зафиксировано эпизодов: {len(episodes)} — {summary}.{alert_tail}"
        return {
            "ok": True,
            "camera": cam,
            "hours": eff_hours,
            "total_events": len(sorted_evs),
            "episode_count": len(episodes),
            "summary": summary,
            "episodes": [
                {
                    "who": ep["who"],
                    "kind": ep["kind"],
                    "start_str": datetime.fromtimestamp(ep["start_ts"]).strftime("%H:%M"),
                    "end_str": datetime.fromtimestamp(ep["end_ts"]).strftime("%H:%M"),
                    "events_count": ep["events_count"],
                    "zones": ep["zones"],
                }
                for ep in reversed(episodes[-20:])
            ],
            "speech": speech,
        }

    async def _translate_clip_query_en(self, query: str) -> str:
        q = (query or "").strip()
        if not re.search(r"[а-яА-ЯёЁ]", q):
            return q
        api_key = get_effective_secret(self.db, "llm_api_key")
        if api_key:
            proxy_url = (self.db.get_setting("proxy_url") or GEMINI_PROXY or "").strip()
            if self.db.get_setting("proxy_mode", "external") == "direct":
                proxy_url = ""
            payload = {
                "contents": [{
                    "role": "user",
                    "parts": [{
                        "text": (
                            "Translate this home-security camera archive search phrase into concise English keywords "
                            "(2-5 words, visual nouns/adjectives only, no quotes): " + q
                        )
                    }],
                }],
                "generationConfig": {"maxOutputTokens": 24, "temperature": 0.0, "thinkingConfig": {"thinkingLevel": "MINIMAL"}},
            }
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4.0)) as sess:
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-lite-latest:generateContent?key={api_key}"
                    async with sess.post(url, json=payload, proxy=proxy_url or None) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                            en = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip(" .\"'")
                            if en:
                                return en
            except Exception:
                pass
        # Deterministic offline fallback map
        rep = {
            "человек": "person", "мужчина": "man", "женщина": "woman", "кот": "cat", "кошка": "cat",
            "собака": "dog", "машина": "car", "коробка": "box", "посылка": "package", "курьер": "delivery person",
            "свитер": "sweater", "кофта": "hoodie", "кружка": "mug", "рюкзак": "backpack", "стол": "desk",
            "кресло": "chair", "красной": "red", "синей": "blue", "черной": "black", "белой": "white", "полосатой": "striped",
        }
        words = [rep.get(w, w) for w in re.findall(r"[а-яa-z0-9]+", q.lower().replace("ё", "е"))]
        en_only = [w for w in words if re.match(r"^[a-z0-9]+$", w)]
        return " ".join(en_only) if en_only else "person"

    async def search_events_ru(self, query: str, limit: int = 5, send_media: bool = False) -> dict:
        """Search Frigate local semantic index (CLIP) and optionally send top clip/snapshot to Telegram."""
        from urllib.parse import quote

        en_q = await self._translate_clip_query_en(query)
        res = await self._frigate_get_json(
            f"/api/events/search?query={quote(en_q)}&limit={limit}",
            timeout_sec=5.0,
        )
        if not isinstance(res, list) or not res:
            return {"ok": True, "matches": [], "speech": f"По запросу «{query}» локальных событий в архиве не нашлось."}
        lines = []
        for ev in res[:limit]:
            lbl = _label_to_ru(str(ev.get("label") or "объект"))
            sub = ev.get("sub_label")
            if isinstance(sub, (list, tuple)) and sub:
                sub = sub[0]
            who = f"{lbl} ({sub})" if sub and str(sub).lower() != "unknown" else lbl
            t_str = _fmt_ago_ru(float(ev.get("start_time") or time.time()))
            lines.append(f"{who} — {t_str}")

        sent_tg = False
        if send_media and res:
            top_ev = res[0]
            eid = str(top_ev.get("id") or "")
            if eid:
                cap = f"🔎 Поиск «{query}» ({en_q}): {lines[0]}"
                try:
                    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12.0)) as sess:
                        if top_ev.get("has_clip"):
                            async with sess.get(f"{self._frigate_url()}/api/events/{eid}/clip.mp4") as resp:
                                if resp.status == 200:
                                    vid = await resp.read()
                                    if len(vid) > 2000:
                                        sent_tg, _ = await self.scheduler.send_telegram_video(vid, caption=cap, filename=f"{eid}.mp4")
                        if not sent_tg:
                            async with sess.get(f"{self._frigate_url()}/api/events/{eid}/snapshot.jpg") as resp:
                                if resp.status == 200:
                                    pic = await resp.read()
                                    if len(pic) > 500:
                                        sent_tg, _ = await self.scheduler.send_telegram_photo(pic, caption=cap, filename=f"{eid}.jpg")
                except Exception:
                    pass

        tail = " Видеофрагмент отправил в Telegram." if sent_tg else ""
        return {
            "ok": True,
            "matches": lines,
            "query_en": en_q,
            "sent_tg": sent_tg,
            "speech": "В архиве нашлось: " + "; ".join(lines[:3]) + "." + tail,
        }

    async def analyze_live_frame(
        self,
        question: str,
        camera: str | None = None,
        img_bytes: bytes | None = None,
        src_url: str = "",
    ) -> dict:
        """Variant B: send a single live snapshot to Gemini ONLY when user explicitly asks."""
        cam = (camera or "").strip() or self._default_camera()
        if not is_cloud_vision_enabled(self.db):
            return {
                "ok": False,
                "blocked": True,
                "speech": "Режим приватности камеры включён (глаза закрыты). Скажите «открой глаза», чтобы разрешить анализ кадра.",
            }

        api_key = get_effective_secret(self.db, "llm_api_key")
        if not api_key:
            return {"ok": False, "speech": "Не настроен ключ Gemini API для анализа кадра."}

        if img_bytes is None:
            img_bytes, src_url = await self.fetch_snapshot(camera=cam, full_res=True)
        if not img_bytes:
            return {"ok": False, "speech": "Не удалось получить свежий кадр с камеры, проверьте поток."}

        local_st = await self.get_live_status(cam)
        local_hint = ""
        if local_st.get("active_faces"):
            local_hint = f"Локальный детектор узнал лица: {', '.join(local_st['active_faces'])}. "
        elif local_st.get("counts"):
            nonzero = [f"{_label_to_ru(k)}: {v}" for k, v in local_st["counts"].items() if v > 0]
            if nonzero:
                local_hint = f"Локальный детектор видит: {', '.join(nonzero)}. "

        q_txt = (question or "").strip() or "Кратко опиши, что сейчас происходит в кадре."
        prompt_txt = (
            "Ты — голосовой ассистент Джарвис. Тебе передан один свежий кадр с домашней камеры.\n"
            f"{local_hint}"
            "Ответь пользователю по-русски за 1–2 короткие естественные фразы (без звёздочек, markdown и воды), "
            "точно по тому, что реально видно на изображении. Не пиши про доступ или отсутствие доступа к Telegram — "
            "описывай только сцену с камеры.\n"
            f"Вопрос пользователя: {q_txt}"
        )
        payload = {
            "contents": [{
                "role": "user",
                "parts": [
                    {"text": prompt_txt},
                    {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(img_bytes).decode("ascii")}},
                ],
            }],
            "generationConfig": {
                "maxOutputTokens": 260,
                "temperature": 0.2,
                "thinkingConfig": {"thinkingLevel": "MINIMAL"},
            },
        }
        proxy_url = (self.db.get_setting("proxy_url") or GEMINI_PROXY or "").strip()
        if self.db.get_setting("proxy_mode", "external") == "direct":
            proxy_url = ""

        reply = ""
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12.0)) as sess:
            for model_name in VISION_MODELS:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
                try:
                    async with sess.post(
                        url,
                        json=payload,
                        proxy=proxy_url or None,
                        headers={"Content-Type": "application/json"},
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                            reply = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                            if reply:
                                break
                except Exception as ex:
                    _LOGGER.warning("Camera vision (%s) failed: %s", model_name, ex)

        if not reply:
            return {"ok": False, "speech": "Не удалось проанализировать кадр с камеры, попробуйте чуть позже."}

        clean_reply = re.sub(r"[*_`#]", "", reply).strip()
        try:
            self.db.set_setting(
                LAST_VISION_CTX_KEY,
                json.dumps({"ts": time.time(), "camera": cam, "question": q_txt, "summary": clean_reply[:600]}, ensure_ascii=False),
            )
        except Exception:
            pass
        return {"ok": True, "speech": clean_reply, "source": src_url}

    async def send_snapshot_to_telegram(
        self,
        camera: str | None = None,
        caption: str = "",
        describe: bool = False,
        question: str = "",
    ) -> dict:
        cam = (camera or "").strip() or self._default_camera()
        img_bytes, src_url = await self.fetch_snapshot(camera=cam, full_res=True)
        if not img_bytes:
            return {"ok": False, "speech": "Не удалось получить кадр с камеры."}

        desc_text = ""
        if describe:
            vis = await self.analyze_live_frame(
                question or "Кратко опиши, что видно на кадре.",
                camera=cam,
                img_bytes=img_bytes,
                src_url=src_url,
            )
            desc_text = vis.get("speech") or ""

        if caption:
            cap = caption
        elif desc_text:
            cap = f"📷 {cam} ({datetime.now().strftime('%H:%M:%S')}): {desc_text}"
        else:
            cap = f"📷 Камера {cam} ({datetime.now().strftime('%H:%M:%S')})"

        ok, reason = await self.scheduler.send_telegram_photo(
            img_bytes,
            caption=cap[:1000],
            filename=f"{cam}.jpg",
            reply_markup=self._camera_inline_kb(),
        )
        if ok:
            if desc_text:
                return {"ok": True, "speech": f"Снимок отправил в Telegram. {desc_text}"}
            return {"ok": True, "speech": "Снимок с камеры отправлен в Telegram, сэр."}
        if desc_text:
            return {"ok": False, "speech": f"Не удалось отправить фото в Telegram ({reason}), но на кадре вижу: {desc_text}"}
        return {"ok": False, "speech": f"Не удалось отправить фото в Telegram: {reason}."}

    async def _maybe_fire_event_watches(self, rec: dict) -> None:
        try:
            watches = self.db.list_frigate_watches(only_active=True)
            if not watches:
                return
            lbl = str(rec.get("label") or "").lower()
            cam = str(rec.get("camera") or "")
            ev_ts = float(rec.get("start_time") or time.time())
            for w in watches:
                w_lbl = str(w.get("label") or "person").lower()
                w_cam = str(w.get("camera") or "")
                if w_cam and w_cam != cam:
                    continue
                if w_lbl not in ("any", "all", lbl):
                    continue
                # Ignore events started before the watch was created (with small clock slack)
                try:
                    created_ts = datetime.fromisoformat(str(w.get("created_at") or "")).timestamp()
                    if ev_ts < created_ts - 5.0:
                        continue
                except Exception:
                    pass
                self.db.mark_frigate_watch_fired(int(w["id"]))
                lbl_ru = _label_to_ru(lbl)
                sub = str(rec.get("sub_label") or "").strip()
                msg = str(w.get("message") or "").strip() or (
                    f"Камера {cam}: замечен {sub or lbl_ru}."
                )
                if int(w.get("notify_voice") or 0) == 1 and not self.scheduler.is_dnd_active():
                    try:
                        await self.scheduler._announce_with_optional_volume(
                            DEFAULT_SATELLITE,
                            DEFAULT_MEDIA_PLAYER,
                            message=msg,
                        )
                    except Exception as ex:
                        _LOGGER.warning("Frigate watch voice notify error: %s", ex)
                if int(w.get("notify_tg") or 0) == 1:
                    try:
                        img_bytes, _ = await self.fetch_snapshot(camera=cam, full_res=True)
                        if img_bytes:
                            await self.scheduler.send_telegram_photo(img_bytes, caption=f"🔔 {msg}", filename=f"{cam}.jpg")
                        else:
                            await self.scheduler.send_telegram_text(f"🔔 {msg}")
                    except Exception as ex:
                        _LOGGER.warning("Frigate watch TG notify error: %s", ex)
        except Exception as e:
            _LOGGER.warning("Frigate watch check error: %s", e)

    def build_brain_hint(self) -> str:
        """Compact 1-line camera awareness string for LLM context (0 network calls)."""
        cam = self._default_camera()
        p_cnt = int((self.live_counts.get(cam) or {}).get("person", 0))
        faces = [
            ev["sub_label"]
            for ev in self.active_events.values()
            if ev.get("camera") == cam and ev.get("sub_label")
        ]
        cloud_lbl = "облачный взгляд по команде разрешён" if is_cloud_vision_enabled(self.db) else "глаза закрыты (облако запрещено)"
        if faces:
            vis = f"в кадре {', '.join(dict.fromkeys(faces))}"
        elif p_cnt > 0:
            vis = f"в кадре людей: {p_cnt}"
        else:
            vis = "в кадре сейчас никого нет"
        return f"камера {cam} ({cloud_lbl}): {vis}"

    async def handle_voice_command(self, t_clean: str, raw_text: str) -> dict | None:
        """Fast handler for direct camera/privacy/snapshot commands."""
        norm = t_clean.replace("ё", "е")
        cam = self._default_camera()

        # 1. Privacy toggle ("закрой глаза" / "открой глаза" / "отключи зрение")
        if re.search(
            r"\b(?:закрой\s+глаза|не\s+смотри\s+в\s+камер\w*|(?:выключ|отключ)\w*\s+(?:облачн\w*\s+)?зрен\w*|приватност\w*\s+камер\w*)\b",
            norm,
        ):
            await set_cloud_vision_enabled(self.db, self.scheduler, False)
            return {"speech": "Глаза закрыты, сэр. Кадры больше не уходят в облако — работает только локальный Frigate."}

        if re.search(
            r"\b(?:открой\s+глаза|(?:включ|верн)\w*\s+(?:облачн\w*\s+)?зрен\w*)\b",
            norm,
        ):
            await set_cloud_vision_enabled(self.db, self.scheduler, True)
            return {"speech": "Облачный взгляд по голосовой команде снова включён, сэр."}

        # 1b. Live desk-watch mode ("смотри за столом" / "хватит смотреть")
        if re.search(r"\b(?:хватит\s+смотреть|выключ\w*\s+(?:живое\s+)?наблюден\w*|стоп\s+наблюден\w*|перестань\s+следить)\b", norm):
            return {"speech": await self.stop_desk_watch()}
        if re.search(r"\b(?:следи\s+за\s+столом|смотри\s+за\s+столом|включи\s+(?:живое\s+)?наблюден\w*|режим\w*\s+наблюдател\w*)\b", norm):
            dur_s = parse_duration_seconds(norm)
            mins = max(1, int(round(dur_s / 60))) if dur_s else 10
            return {"speech": await self.start_desk_watch(minutes=mins, camera=cam)}

        # 1c. One-shot Frigate event watches ("скажи, когда кто-то подойдёт / приедет машина")
        if re.search(
            r"\b(?:отмен\w*\s+ожидан\w*|не\s+следи\s+за\s+(?:двер\w*|камер\w*|машин\w*)|убер\w*\s+ожидан\w*\s+(?:с\s+)?камер\w*)\b",
            norm,
        ):
            cnt = self.db.clear_frigate_watches()
            return {
                "speech": (
                    "Убрал ожидание событий с камеры, сэр."
                    if cnt
                    else "Активных ожиданий по камере сейчас нет."
                )
            }

        if re.search(
            r"\b(?:скаж|сообщ|предупред|маякн|оповест)\w*\s*,?\s*(?:когда|как\s+только)\s+.*?(?:кто[\s\-]?(?:то|нибудь)|человек\w*|курьер\w*|гост\w*|машин\w*|авто\w*|кот\w*|кошк\w*|собак\w*|двер\w*|камер\w*|подойд|прид[её]т|приед|появит)\b",
            norm,
        ):
            if re.search(r"\b(?:машин\w*|авто\w*|автомобил\w*)\b", norm):
                w_lbl, w_ru = "car", "машина"
                msg = "На камере появилась машина."
            elif re.search(r"\b(?:кот\w*|кошк\w*)\b", norm):
                w_lbl, w_ru = "cat", "кот"
                msg = "На камере появился кот."
            elif re.search(r"\b(?:собак\w*|п[её]с)\b", norm):
                w_lbl, w_ru = "dog", "собака"
                msg = "На камере появилась собака."
            else:
                w_lbl, w_ru = "person", "человек"
                msg = "На камере кто-то появился."
            hrs = 6.0
            hm = re.search(r"на\s+(\d+)\s*час", norm)
            if hm:
                hrs = max(0.5, min(48.0, float(hm.group(1))))
            self.db.add_frigate_watch(label=w_lbl, camera=cam, message=msg, hours=hrs, notify_voice=True, notify_tg=True)
            return {
                "speech": f"Хорошо, слежу за камерой ({w_ru}) в течение {int(hrs)} ч. Сообщу голосом и в Telegram, как только появится."
            }

        # 2. Send camera photo to Telegram ONLY when user explicitly mentions camera / room / frame
        has_send_verb = bool(re.search(r"\b(?:пришл|отправ|скин|перешл|вышл)\w*\b", norm))
        has_cam_explicit = bool(
            re.search(
                r"\b(?:камер\w*|вебк\w*|наблюден\w*|кадр\w*|скрин\w*\s+с\s+камер\w*|"
                r"(?:сним\w*|фото\w*)\s+(?:с\s+камер\w*|дома|в\s+комнате|со\s+стола|на\s+столе|сейчас))\b",
                norm,
            )
        )
        if has_send_verb and has_cam_explicit:
            wants_describe = bool(
                re.search(r"\b(?:опиш\w*|расскаж\w*|что\s+(?:ты\s+)?(?:там\s+)?видишь|что\s+(?:на\s+н[её]м|происходит))\b", norm)
            )
            res = await self.send_snapshot_to_telegram(
                camera=cam,
                describe=wants_describe,
                question=raw_text or t_clean,
            )
            return {"speech": res["speech"]}

        # 3. Pure local occupancy / absence digest / recent visits query (0 cloud frames)
        if re.search(
            r"\b(?:дайджест\s+отсутств\w*|сводк\w*\s+(?:по\s+)?камер\w*|что\s+(?:было|происходило)\s+(?:на\s+камер\w*|пока\s+меня\s+не\s+было\s+(?:на\s+камер\w*)?))\b",
            norm,
        ):
            hrs_m = re.search(r"за\s+(\d+)\s*час", norm)
            days_m = re.search(r"за\s+(\d+)\s*д", norm)
            req_hrs: int | None = int(hrs_m.group(1)) if hrs_m else (int(days_m.group(1)) * 24 if days_m else None)
            if req_hrs is None and "вчера" in norm:
                req_hrs = 36
            elif req_hrs is None and "ночь" in norm:
                req_hrs = 10
            dig = await self.build_absence_digest_ru(hours=req_hrs, camera=cam)
            return {"speech": dig["speech"]}

        if re.search(
            r"\b(?:кто\s+(?:сегодня\s+|вчера\s+|за\s+день\s+|пока\s+меня\s+не\s+было\s+)?(?:приходил|заходил|был)(?:\s+на\s+камер\w*|\s+дома)?)\b",
            norm,
        ):
            vis = await self.build_absence_digest_ru(hours=16, camera=cam)
            return {"speech": vis["speech"]}

        if re.search(
            r"\b(?:кто\s+(?:сейчас\s+)?(?:в\s+кадре|перед\s+камерой|на\s+камере|перед\s+тобой|передо\s+мной|в\s+комнате|там\s+сидит|там\s+стоит|там)|кого\s+вид(?:ит\s+камера|но\s+на\s+камере)|сколько\s+человек\s+(?:в\s+кадре|на\s+камере))\b",
            norm,
        ):
            speech = await self.format_local_status_ru(cam)
            return {"speech": speech}

        # 3b. Russian CLIP semantic search in Frigate video archive
        m_arch = re.match(
            r"^(?:пожалуйста\s+|джарвис\s+)?(?:найд\w*|поищ\w*|покаж\w*)\s+(?:в\s+архиве\s+|на\s+камере\s+|по\s+камере\s+|видео\s+)?(?:где\s+|когда\s+|момент\s+)?(.+)$",
            norm,
        )
        if m_arch and re.search(r"\b(?:камер\w*|архив\w*|видео|заходи\w*|приходи\w*|в\s+кофте|в\s+куртке|с\s+коробк|с\s+кружк)\b", norm):
            q_arch = m_arch.group(1).strip(" .!?")
            sr = await self.search_events_ru(q_arch, limit=4, send_media=True)
            return {"speech": sr["speech"]}

        # 4. Direct on-demand visual analysis ("посмотри в камеру / что на столе / глянь на камеру / что ты видишь")
        if re.search(
            r"\b(?:посмотр\w*|глян\w*)\s+(?:в\s+камер\w*|на\s+камер\w*|через\s+камер\w*|по\s+камер\w*|что\s+(?:сейчас\s+)?(?:на\s+столе|в\s+комнате|происходит|там\s+у\s+меня|у\s+меня\s+в\s+руках)|на\s+стол)\b"
            r"|\bчто\s+(?:ты\s+)?(?:сейчас\s+)?видишь(?:\s+на\s+камере|\s+в\s+камере)?\b",
            norm,
        ):
            res = await self.analyze_live_frame(raw_text or t_clean, cam)
            return {"speech": res["speech"]}

        return None
