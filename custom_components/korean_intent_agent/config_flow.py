"""Set up a single local agent. Related files: manifest.json, __init__.py."""

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult


class KoreanIntentConfigFlow(ConfigFlow, domain="korean_intent_agent"):
    """Create the local agent without credentials."""

    VERSION = 1

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        """Create the only configuration entry."""
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return self.async_create_entry(title="Korea Smart Intent Agent", data={})
