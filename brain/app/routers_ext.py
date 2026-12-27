"""Modular FastAPI APIRouter for Live Widgets, Travel Routing, Display Brightness, Adaptive Schedule, and HA Entities."""

from __future__ import annotations

import os

import aiohttp
from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse

from .live_features import (
    DISP_BRI_ENTITY,
    call_pc_agent,
    estimate_travel,
    fetch_live_hud,
    get_adaptive_display_config,
)


def build_live_router(db, scheduler) -> APIRouter:
    router = APIRouter()

    @router.get("/api/travel")
    async def api_travel(to: str = "", mode: str = "driving", origin: str = "") -> dict:
        if not to.strip():
            return {"ok": False, "error": "Укажите пункт назначения"}
        m = "walking" if mode.strip().lower() == "walking" else "driving"
        return await estimate_travel(db, to.strip(), mode=m, origin=origin.strip())

    @router.get("/api/live/hud")
    async def api_live_hud() -> dict:
        return await fetch_live_hud(db, scheduler)

    @router.post("/api/live/addresses")
    async def api_live_addresses(payload: dict) -> dict:
        if "home_address" in payload:
            db.set_setting("home_address", str(payload.get("home_address") or "").strip())
        if "work_address" in payload:
            db.set_setting("work_address", str(payload.get("work_address") or "").strip())
        return {
            "ok": True,
            "home_address": db.get_setting("home_address") or "",
            "work_address": db.get_setting("work_address") or "",
        }

    @router.post("/api/live/traffic_key")
    async def api_live_traffic_key(payload: dict) -> dict:
        key = str(payload.get("api_key") or "").strip()
        if payload.get("clear"):
            db.set_setting("tomtom_api_key", "")
        elif key:
            db.set_setting("tomtom_api_key", key)
        has_key = bool((db.get_setting("tomtom_api_key") or os.environ.get("TOMTOM_API_KEY", "")).strip())
        return {"ok": True, "has_tomtom_key": has_key}

    @router.get("/api/live/snapshot")
    async def api_live_snapshot():
        fr_url = (db.get_setting("frigate_url") or "http://192.168.1.142:5000").rstrip("/")
        cam = (db.get_setting("frigate_camera") or "avtech").strip()
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4.0)) as session:
                async with session.get(f"{fr_url}/api/{cam}/latest.jpg") as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        return Response(content=data, media_type="image/jpeg")
        except Exception:
            pass
        return JSONResponse({"ok": False, "error": "Camera snapshot unavailable"}, status_code=503)

    @router.post("/api/live/pc/app")
    async def api_live_pc_app(payload: dict) -> dict:
        app_key = str(payload.get("app") or "").strip().lower()
        return await call_pc_agent(db, "POST", "/app/open", {"app": app_key}, timeout_sec=2.5)

    @router.post("/api/live/pc/project")
    async def api_live_pc_project(payload: dict) -> dict:
        name = str(payload.get("name") or "").strip()
        return await call_pc_agent(db, "POST", "/project/create", {"name": name}, timeout_sec=3.0)

    @router.get("/api/display_brightness")
    async def api_get_display_brightness() -> dict:
        st = await scheduler._ha_get(f"/api/states/{DISP_BRI_ENTITY}")
        if not isinstance(st, dict):
            return {"ok": False, "value": 100}
        try:
            val = int(round(float(st.get("state", 100))))
        except Exception:
            val = 100
        return {"ok": True, "value": max(0, min(100, val))}

    @router.post("/api/display_brightness")
    async def api_set_display_brightness(payload: dict) -> dict:
        try:
            val = max(0, min(100, int(round(float(payload.get("value", 100))))))
        except Exception:
            return {"ok": False, "error": "Invalid value"}
        res = await scheduler._ha_post(
            "/api/services/number/set_value",
            {"entity_id": DISP_BRI_ENTITY, "value": val},
        )
        return {"ok": res is not None, "value": val}

    @router.get("/api/adaptive_display")
    async def api_get_adaptive_display() -> dict:
        return {"ok": True, **get_adaptive_display_config(db)}

    @router.post("/api/adaptive_display")
    async def api_set_adaptive_display(payload: dict) -> dict:
        was_enabled = db.get_setting("adaptive_disp_enabled", "0") == "1"
        now_enabled = bool(payload.get("enabled"))
        db.set_setting("adaptive_disp_enabled", "1" if now_enabled else "0")
        if payload.get("night_start"):
            db.set_setting("adaptive_disp_night_start", str(payload["night_start"]).strip()[:5])
        if payload.get("night_end"):
            db.set_setting("adaptive_disp_night_end", str(payload["night_end"]).strip()[:5])
        for k, lo, hi in (
            ("night_bri", 0, 100),
            ("day_bri", 0, 100),
            ("night_vol", 0, 100),
            ("day_vol", 0, 100),
        ):
            if k in payload:
                try:
                    v = max(lo, min(hi, int(round(float(payload[k])))))
                    db.set_setting(f"adaptive_disp_{k}", str(v))
                except Exception:
                    pass
        # Reset phase so scheduler applies immediately on next tick if enabled
        db.set_setting("adaptive_disp_last_phase", "")
        cfg = get_adaptive_display_config(db)
        # When turning auto-schedule OFF, restore daytime brightness and volume right away
        if was_enabled and not now_enabled:
            await scheduler._ha_post("/api/services/number/set_value", {"entity_id": DISP_BRI_ENTITY, "value": cfg["day_bri"]})
            await scheduler._ha_post("/api/services/number/set_value", {"entity_id": "number.dzharvis_kolonka_test_gromkost_kolonki", "value": cfg["day_vol"]})
        return {"ok": True, **cfg}

    @router.get("/api/ha/entities")
    async def api_ha_entities() -> dict:
        """Return all useful HA entities for the visual IF -> THEN automation builder."""
        states = await scheduler._ha_get("/api/states")
        if not isinstance(states, list):
            return {"ok": False, "error": "HA unavailable", "entities": []}
        allowed_domains = {
            "light", "switch", "binary_sensor", "sensor", "climate", "cover",
            "fan", "media_player", "person", "script", "scene", "input_boolean",
            "vacuum", "lock", "device_tracker", "button",
        }
        out: list[dict] = []
        for s in states:
            if not isinstance(s, dict):
                continue
            eid = str(s.get("entity_id") or "")
            if "." not in eid:
                continue
            dom = eid.split(".", 1)[0]
            if dom not in allowed_domains:
                continue
            if "_sda" in eid or "favorite_current_song" in eid:
                continue
            attrs = s.get("attributes") or {}
            name = str(attrs.get("friendly_name") or eid).strip()
            out.append({
                "entity_id": eid,
                "domain": dom,
                "name": name,
                "state": str(s.get("state") or ""),
                "unit": str(attrs.get("unit_of_measurement") or ""),
            })
        out.sort(key=lambda x: (x["domain"], x["name"].lower()))
        return {"ok": True, "count": len(out), "entities": out}

    # --- Parts & Electronics Inventory ---
    @router.get("/api/inventory")
    def api_list_inventory(status: str = "", q: str = "") -> dict:
        items = db.list_parts(status=status, q=q)
        return {"ok": True, "count": len(items), "items": items}

    @router.post("/api/inventory")
    def api_add_inventory(payload: dict) -> dict:
        name = str(payload.get("name") or "").strip()
        if len(name) < 2:
            return {"ok": False, "error": "Укажите название детали"}
        item = db.add_part(
            name=name,
            category=str(payload.get("category") or "электроника"),
            qty=int(payload.get("qty") or 1),
            location=str(payload.get("location") or ""),
            status=str(payload.get("status") or "stock"),
            notes=str(payload.get("notes") or ""),
        )
        return {"ok": True, "item": item, "items": db.list_parts()}

    @router.put("/api/inventory/{pid}")
    def api_update_inventory(pid: int, payload: dict) -> dict:
        item = db.update_part(
            pid,
            name=payload.get("name"),
            category=payload.get("category"),
            qty=payload.get("qty"),
            location=payload.get("location"),
            status=payload.get("status"),
            notes=payload.get("notes"),
        )
        if not item:
            return JSONResponse({"ok": False, "error": "Позиция не найдена"}, status_code=404)
        return {"ok": True, "item": item, "items": db.list_parts()}

    @router.post("/api/inventory/{pid}/qty")
    def api_adjust_inventory_qty(pid: int, payload: dict) -> dict:
        delta = int(payload.get("delta") or 0)
        item = db.adjust_part_qty(pid, delta)
        if not item:
            return JSONResponse({"ok": False, "error": "Позиция не найдена"}, status_code=404)
        return {"ok": True, "item": item, "items": db.list_parts()}

    @router.delete("/api/inventory/{pid}")
    def api_delete_inventory(pid: int) -> dict:
        return {"ok": db.delete_part(pid), "items": db.list_parts()}

    return router
