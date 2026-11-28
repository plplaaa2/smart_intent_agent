"""Select conversation agents and identify weather lookup requests.

Related files: config_flow.py, conversation.py, settings.py.
"""

import re

from homeassistant.components import conversation
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry, llm

from .settings import HISTORY_QUERY, WEATHER_QUERY


# Route only stand-alone weather queries. Related file: conversation.py.
_WEATHER_QUERY = re.compile(
    r"(?:(?:지금|현재|오늘|내일|모레|이번\s*주(?:말)?|다음\s*주)\s*)?"
    r"(?:날씨|일기\s*예보|날씨\s*예보|기상\s*예보)"
    r"(?:\s*(?:어때(?:요)?|어떤가요|알려\s*(?:줘|주세요)|"
    r"말해\s*(?:줘|주세요)|보여\s*(?:줘|주세요)|궁금해(?:요)?))?[?？.!。]?"
)


def is_weather_query(text: str) -> bool:
    """Return whether the utterance is a standalone weather lookup."""
    return _WEATHER_QUERY.fullmatch(text.strip()) is not None


# Restrict history routing to explicit lookup wording. Related files: settings.py, config_flow.py.
_HISTORY_PERIOD = re.compile(
    r"어제|그제|지난|최근|아까|오늘.+(?:몇\s*시|동안|평균|최고|최저)"
    r"|(?:오늘|이번\s*주).*(?:기록|이력|통계)|기록|이력"
)
_HISTORY_QUESTION = re.compile(
    r"(?:열렸|닫혔|켜졌|꺼졌|켜졌었|꺼졌었|했|됐|였|었|았)(?:어(?:요)?|나요|니)"
    r"|(?:알려|보여|말해)\s*(?:줘|주세요)|어땠(?:어(?:요)?|나요)"
    r"|몇\s*(?:도|번)(?:야|이야|인가요)"
)
_HISTORY_ACTION = re.compile(
    r"[,;]|그리고|다음에|동시에|예약|실행|취소|삭제"
    r"|(?:켜|꺼|열어|닫아|설정해|틀어)\s*(?:줘|주세요)"
)


@callback
def async_query_providers(hass: HomeAssistant) -> dict[str, tuple[str, str]]:
    """Discover supported read-only API providers by their registered IDs."""
    providers = {WEATHER_QUERY: (WEATHER_QUERY, "날씨 조회 (기존 설정)")}
    for api in llm.async_get_apis(hass):
        if api.id.startswith("assist_weather_"):
            providers[api.id] = (WEATHER_QUERY, api.name)
        elif api.id == "assist_history":
            providers[api.id] = (HISTORY_QUERY, api.name)
    return providers


@callback
def async_priority_query(
    hass: HomeAssistant, text: str, selected: list[str]
) -> tuple[str, str] | None:
    """Return a single query category and its selected provider."""
    text = text.strip().rstrip("?？.!。")
    if is_weather_query(text):
        category = WEATHER_QUERY
    elif (
        len(text) <= 100
        and _HISTORY_PERIOD.search(text)
        and not _HISTORY_ACTION.search(text)
        and any(match.end() == len(text) for match in _HISTORY_QUESTION.finditer(text))
    ):
        category = HISTORY_QUERY
    else:
        return None
    providers = async_query_providers(hass)
    for provider in selected:
        if (option := providers.get(provider)) and option[0] == category:
            return category, provider
    return None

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
