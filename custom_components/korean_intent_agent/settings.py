"""Persist correction controls in config entry options.

Related files: config_flow.py, conversation.py, __init__.py.
"""

from collections.abc import Mapping

MASTER = "correction_enabled"
AREA = "area_correction"
NAME = "name_correction"
ACTION = "action_correction"
SPACING = "spacing_correction"
DEBUG = "detailed_debug"
LEGACY_THRESHOLD = "minimum_similarity"
AREA_THRESHOLD = "area_similarity"
NAME_THRESHOLD = "name_similarity"
ACTION_THRESHOLD = "action_similarity"
FALLBACK_AGENT = "fallback_agent"
LLM_FIRST = "llm_first"
LLM_FIRST_QUERIES = "llm_first_queries"
WEATHER_QUERY = "weather"
SCORE_CHOICES = tuple(range(70, 96, 5))
DEFAULT_SCORE = 90

# Keep spacing retries enabled for existing entries. Related files: config_flow.py, conversation.py.
SWITCH_DEFAULTS = {MASTER: False, AREA: True, NAME: True, ACTION: False, SPACING: True}


# Read old and new weather options. Related files: config_flow.py, conversation.py.
def weather_priority_selected(options: Mapping[str, object]) -> bool:
    """Keep weather enabled for entries that selected an Assist Weather provider."""
    selected = options.get(LLM_FIRST_QUERIES)
    return isinstance(selected, (list, tuple)) and any(
        isinstance(item, str) and (item == WEATHER_QUERY or item.startswith("assist_weather_"))
        for item in selected
    )


# Migrate the shared score on read. Related files: config_flow.py, conversation.py.
def similarity_score(options: Mapping[str, object], key: str) -> int:
    """Use the saved score or the nearest supported legacy value."""
    value = options.get(key, options.get(LEGACY_THRESHOLD, DEFAULT_SCORE))
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return DEFAULT_SCORE
    return min(SCORE_CHOICES, key=lambda score: abs(score - value))
