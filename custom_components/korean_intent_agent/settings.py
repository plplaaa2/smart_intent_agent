"""Persist correction controls in config entry options.

Related files: switch.py, number.py, conversation.py.
"""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import Entity

MASTER = "correction_enabled"
AREA = "area_correction"
NAME = "name_correction"
ACTION = "action_correction"
SPACING = "spacing_correction"
THRESHOLD = "minimum_similarity"
FALLBACK_AGENT = "fallback_agent"
MIN_SCORE = 80
MAX_SCORE = 95
DEFAULT_SCORE = 90

# Keep spacing retries enabled for existing entries. Related files: switch.py, conversation.py.
SWITCH_DEFAULTS = {MASTER: False, AREA: True, NAME: True, ACTION: False, SPACING: True}


class CorrectionSettingEntity(Entity):
    """Share config entry persistence between correction controls."""

    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, key: str, name: str) -> None:
        self.entry = entry
        self.key = key
        self._attr_name = name
        self._attr_unique_id = f"{entry.entry_id}_{key}"

    @callback
    def _update_value(self, hass: HomeAssistant, value: bool | int) -> None:
        hass.config_entries.async_update_entry(
            self.entry, options={**self.entry.options, self.key: value}
        )
        self.async_write_ha_state()
