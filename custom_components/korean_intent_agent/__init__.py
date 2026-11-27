"""Korea Smart Intent Agent integration."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

# Manage the agent and its controls. Related files: conversation.py, switch.py, number.py.
PLATFORMS = [Platform.CONVERSATION, Platform.SWITCH, Platform.NUMBER]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the conversation platform."""
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the conversation platform."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
