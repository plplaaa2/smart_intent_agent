"""Delegate Assist requests to the built-in agent. Related files: __init__.py, config_flow.py."""

from homeassistant.components import conversation
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Register the agent as an Assist conversation entity."""
    async_add_entities([KoreanIntentAgent(entry.entry_id)])


class KoreanIntentAgent(conversation.ConversationEntity):
    """Forward the original request to the local Home Assistant agent."""

    _attr_name = "Korea Smart Intent Agent"
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(self, entry_id: str) -> None:
        self._attr_unique_id = entry_id

    @property
    def supported_languages(self) -> list[str]:
        """Return the language supported by this integration."""
        return ["ko"]

    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        """Reuse the active conversation when delegating the original text."""
        return await conversation.async_converse(
            self.hass,
            text=user_input.text,
            conversation_id=chat_log.conversation_id,
            context=user_input.context,
            language=user_input.language,
            device_id=user_input.device_id,
            satellite_id=user_input.satellite_id,
            extra_system_prompt=user_input.extra_system_prompt,
        )
