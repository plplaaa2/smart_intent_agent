"""Expose the minimum name similarity. Related files: settings.py, __init__.py."""

from homeassistant.components.number import NumberEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .settings import DEFAULT_SCORE, MAX_SCORE, MIN_SCORE, THRESHOLD, CorrectionSettingEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Register the minimum similarity control."""
    async_add_entities([SimilarityNumber(entry, THRESHOLD, "자동 보정 최소 이름 유사도")])


class SimilarityNumber(CorrectionSettingEntity, NumberEntity):
    """Store the configured similarity threshold as whole points."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = MIN_SCORE
    _attr_native_max_value = MAX_SCORE
    _attr_native_step = 1
    _attr_native_unit_of_measurement = "점"

    @property
    def native_value(self) -> int:
        return self.entry.options.get(THRESHOLD, DEFAULT_SCORE)

    async def async_set_native_value(self, value: float) -> None:
        self._update_value(self.hass, round(value))
