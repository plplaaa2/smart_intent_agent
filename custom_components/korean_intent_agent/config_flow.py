"""Set up a single local agent. Related files: manifest.json, __init__.py."""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig, SelectSelectorMode

from .fallback import async_fallback_agents
from .settings import FALLBACK_AGENT

DISABLED = "disabled"


class KoreanIntentConfigFlow(ConfigFlow, domain="korean_intent_agent"):
    """Create the local agent without credentials."""

    VERSION = 1

    # Open the saved fallback configuration. Related files: fallback.py, settings.py.
    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> FallbackOptionsFlow:
        """Allow the fallback selection to be changed after setup."""
        return FallbackOptionsFlow()

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        """Create the only configuration entry."""
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return self.async_create_entry(title="Korea Smart Intent Agent", data={})


class FallbackOptionsFlow(OptionsFlow):
    """Select or disable the conversation fallback."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Save the fallback choice alongside the current correction controls."""
        agents = async_fallback_agents(self.hass, self.config_entry.entry_id)
        errors = {}
        if user_input is not None:
            selected = user_input.get(FALLBACK_AGENT)
            if selected == DISABLED or selected in agents:
                options = dict(self.config_entry.options)
                if selected == DISABLED:
                    options.pop(FALLBACK_AGENT, None)
                else:
                    options[FALLBACK_AGENT] = selected
                return self.async_create_entry(title="", data=options)
            errors[FALLBACK_AGENT] = "invalid_agent"

        saved = self.config_entry.options.get(FALLBACK_AGENT)
        choices = [{"value": DISABLED, "label": "사용 안 함"}]
        choices.extend(
            {"value": agent_id, "label": label}
            for agent_id, label in sorted(agents.items(), key=lambda item: item[1])
        )
        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        FALLBACK_AGENT, default=saved if saved in agents else DISABLED
                    ): SelectSelector(
                        SelectSelectorConfig(options=choices, mode=SelectSelectorMode.DROPDOWN)
                    )
                }
            ),
            errors=errors,
        )
