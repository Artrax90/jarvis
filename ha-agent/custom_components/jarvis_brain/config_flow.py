"""Config flow for J.A.R.V.I.S. Brain integration."""

from __future__ import annotations

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from . import DOMAIN

DEFAULT_URL = "http://192.168.1.141:8787"


class JarvisBrainConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            url = str(user_input.get("url") or DEFAULT_URL).strip().rstrip("/")
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as sess:
                    async with sess.get(f"{url}/health") as r:
                        if r.status < 300:
                            await self.async_set_unique_id(f"jarvis_brain_{url}")
                            self._abort_if_unique_id_configured()
                            return self.async_create_entry(
                                title="J.A.R.V.I.S. Brain",
                                data={"url": url},
                            )
                        errors["base"] = "cannot_connect"
            except Exception:
                errors["base"] = "cannot_connect"

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required("url", default=DEFAULT_URL): str}),
            errors=errors,
        )
