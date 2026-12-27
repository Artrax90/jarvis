"""ConversationEntity delegating Russian voice/text turns to jarvis-brain."""

from __future__ import annotations

import logging
from typing import Literal

import aiohttp
from homeassistant.components import conversation
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import intent
from homeassistant.helpers.entity_platform import AddEntitiesCallback

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    url = str(entry.data.get("url") or "http://192.168.1.141:8787").rstrip("/")
    async_add_entities([JarvisBrainConversationEntity(entry, url)])


class JarvisBrainConversationEntity(conversation.ConversationEntity):
    """Conversation agent backed by jarvis-brain /api/ha_prod/converse."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, entry: ConfigEntry, url: str) -> None:
        self._entry = entry
        self._url = url
        self._attr_unique_id = f"{entry.entry_id}_conversation"

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return ["ru", "en"]

    async def async_process(
        self, user_input: conversation.ConversationInput
    ) -> conversation.ConversationResult:
        resp = intent.IntentResponse(language=user_input.language or "ru")
        payload = {
            "text": user_input.text,
            "conversation_id": user_input.conversation_id,
            "device_id": user_input.device_id,
            "language": user_input.language or "ru",
        }
        speech = ""
        continue_conv = False
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as sess:
                async with sess.post(f"{self._url}/api/ha_prod/converse", json=payload) as r:
                    if r.status < 300:
                        data = await r.json()
                        speech = str(data.get("speech") or "").strip()
                        continue_conv = bool(data.get("continue_conversation", False))
                    else:
                        _LOGGER.warning("jarvis_brain HTTP %s", r.status)
                        speech = "Сервер Джарвиса временно не ответил."
        except Exception as err:
            _LOGGER.warning("jarvis_brain request failed: %s", err)
            speech = "Нет связи с сервером Джарвиса."

        resp.async_set_speech(speech or "Готово, сэр.")
        return conversation.ConversationResult(
            response=resp,
            conversation_id=user_input.conversation_id,
            continue_conversation=continue_conv,
        )
