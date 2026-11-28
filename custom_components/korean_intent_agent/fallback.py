"""List conversation agents eligible for LLM fallback.

Related files: config_flow.py, conversation.py, settings.py.
"""

from homeassistant.components import conversation
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry

@callback
def async_fallback_agents(hass: HomeAssistant, entry_id: str) -> dict[str, str]:
    """List available fallback entities for the options flow and dispatch."""
    registry = entity_registry.async_get(hass)
    default_agent = conversation.async_get_agent(hass)
    agents = {}
    for state in hass.states.async_all(conversation.DOMAIN):
        if state.state == STATE_UNAVAILABLE:
            continue
        entry = registry.async_get(state.entity_id)
        if entry is not None and entry.config_entry_id == entry_id:
            continue
        agent = conversation.async_get_agent(hass, state.entity_id)
        if not isinstance(agent, conversation.ConversationEntity) or agent is default_agent:
            continue
        # Keep selector labels textual. Related file: config_flow.py.
        name = state.name
        agents[state.entity_id] = name if isinstance(name, str) and name else state.entity_id
    return agents
