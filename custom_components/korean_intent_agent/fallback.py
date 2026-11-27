"""Gate LLM delegation to clear questions after a local intent miss.

Related files: config_flow.py, conversation.py, settings.py.
"""

import re

from homeassistant.components import conversation
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry

_QUESTION = re.compile(
    r"(?:^|\s)(?:왜|어떻게|무엇|뭐|언제|누가)(?=\s|[가-힣]{0,3}[?？.!]?$)"
    r"|(?:뭐야|뭔가요|무엇인가요|뭐예요|설명해\s*(?:줘|주세요))[?？.!]?$"
)
_CONTROL = re.compile(
    r"켜|꺼|끄|열어|닫|잠가|잠금|불\s|전등|조명|스위치|센서|온도|밝기"
    r"|틀어|켜짐|꺼짐|올려|내려|멈춰|작동|실행|설정해|재생|예약"
)


def is_general_question(text: str) -> bool:
    """Accept a small set of clear question forms for the first fallback."""
    text = text.strip()
    return bool(_QUESTION.search(text) and not _CONTROL.search(text))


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
