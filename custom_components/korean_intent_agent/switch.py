"""Expose correction switches. Related files: settings.py, __init__.py."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .settings import (
    ACTION,
    AREA,
    MASTER,
    NAME,
    SPACING,
    SWITCH_DEFAULTS,
    CorrectionSettingEntity,
)

SWITCH_NAMES = {
    MASTER: "STT 자동 보정",
    AREA: "영역 이름 보정",
    NAME: "기기 이름 보정",
    ACTION: "동작 표현 보정",
    SPACING: "띄어쓰기 보정",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Register the correction switches."""
    async_add_entities(
        CorrectionSwitch(entry, key, name) for key, name in SWITCH_NAMES.items()
    )


class CorrectionSwitch(CorrectionSettingEntity, SwitchEntity):
    """Read and update one persisted toggle."""

    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool:
        return self.entry.options.get(self.key, SWITCH_DEFAULTS[self.key])

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._update_value(self.hass, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._update_value(self.hass, False)
