"""Set up a single local agent. Related files: manifest.json, __init__.py."""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .fallback import async_fallback_agents, async_query_providers
from .settings import (
    ACTION,
    ACTION_THRESHOLD,
    AREA,
    AREA_THRESHOLD,
    FALLBACK_AGENT,
    LEGACY_THRESHOLD,
    LLM_FIRST,
    LLM_FIRST_QUERIES,
    MASTER,
    NAME,
    NAME_THRESHOLD,
    SCORE_CHOICES,
    SPACING,
    SWITCH_DEFAULTS,
    similarity_score,
)

DISABLED = "disabled"

# Use Korean form labels without a translation bundle. Related file: settings.py.
_SWITCH_FIELDS = {
    MASTER: "STT 자동 보정",
    SPACING: "띄어쓰기 보정",
    AREA: "영역 이름 보정",
    NAME: "기기 이름 보정",
    ACTION: "동작 표현 보정 (준비 중)",
}
_SCORE_FIELDS = {
    AREA_THRESHOLD: "영역 이름 최소 유사도",
    NAME_THRESHOLD: "기기 이름 최소 유사도",
    ACTION_THRESHOLD: "동작 표현 최소 유사도 (준비 중)",
}
_FALLBACK_FIELD = "LLM 폴백 에이전트"
_LLM_FIRST_FIELD = "LLM 우선 사용"
_LLM_FIRST_QUERIES_FIELD = "LLM 우선 조회 항목"


class KoreanIntentConfigFlow(ConfigFlow, domain="korean_intent_agent"):
    """Create the local agent without credentials."""

    VERSION = 1

    # Open the agent settings. Related files: fallback.py, settings.py.
    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> FallbackOptionsFlow:
        """Allow the agent settings to be changed after setup."""
        return FallbackOptionsFlow()

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        """Create the only configuration entry."""
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return self.async_create_entry(title="Korea Smart Intent Agent", data={})


class FallbackOptionsFlow(OptionsFlow):
    """Configure correction and fallback for the Korean agent."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Save correction settings and the fallback choice together."""
        agents = async_fallback_agents(self.hass, self.config_entry.entry_id)
        options = dict(self.config_entry.options)
        saved = options.get(FALLBACK_AGENT)
        errors = {}
        if user_input is not None:
            selected = user_input.get(_FALLBACK_FIELD)
            if selected and (selected == DISABLED or selected == saved or selected in agents):
                options.update({key: user_input[field] for key, field in _SWITCH_FIELDS.items()})
                options.update({key: int(user_input[field]) for key, field in _SCORE_FIELDS.items()})
                options[LLM_FIRST] = user_input[_LLM_FIRST_FIELD]
                options[LLM_FIRST_QUERIES] = user_input[_LLM_FIRST_QUERIES_FIELD]
                options.pop(LEGACY_THRESHOLD, None)
                if selected == DISABLED:
                    options.pop(FALLBACK_AGENT, None)
                else:
                    options[FALLBACK_AGENT] = selected
                return self.async_create_entry(title="", data=options)
            errors[_FALLBACK_FIELD] = "invalid_agent"

        choices = [{"value": DISABLED, "label": "사용 안 함"}]
        choices.extend(
            {"value": agent_id, "label": label}
            for agent_id, label in sorted(agents.items(), key=lambda item: item[1])
        )
        if saved and saved not in agents:
            choices.append({"value": saved, "label": f"{saved} (현재 사용할 수 없음)"})
        score_choices = [{"value": str(score), "label": f"{score}%"} for score in SCORE_CHOICES]
        # Keep saved providers visible during temporary outages. Related file: fallback.py.
        selected_queries = options.get(LLM_FIRST_QUERIES, [])
        query_choices = {
            provider: label
            for provider, (_, label) in async_query_providers(self.hass).items()
        }
        for provider in selected_queries:
            query_choices.setdefault(provider, f"{provider} (현재 사용할 수 없음)")
        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(
                {
                    **{
                        probatio.Required(
                            field, default=options.get(key, SWITCH_DEFAULTS[key])
                        ): BooleanSelector()
                        for key, field in _SWITCH_FIELDS.items()
                    },
                    **{
                        probatio.Required(
                            field, default=str(similarity_score(options, key))
                        ): SelectSelector(
                            SelectSelectorConfig(
                                options=score_choices, mode=SelectSelectorMode.DROPDOWN
                            )
                        )
                        for key, field in _SCORE_FIELDS.items()
                    },
                    probatio.Required(
                        _FALLBACK_FIELD, default=saved or DISABLED
                    ): SelectSelector(
                        SelectSelectorConfig(options=choices, mode=SelectSelectorMode.DROPDOWN)
                    ),
                    probatio.Required(
                        _LLM_FIRST_FIELD, default=options.get(LLM_FIRST, False)
                    ): BooleanSelector(),
                    probatio.Required(
                        _LLM_FIRST_QUERIES_FIELD, default=selected_queries
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                {"value": provider, "label": label}
                                for provider, label in query_choices.items()
                            ],
                            multiple=True,
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
            errors=errors,
        )
