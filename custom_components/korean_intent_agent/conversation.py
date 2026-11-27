"""Delegate Assist requests to the built-in agent. Related files: __init__.py, config_flow.py."""

from dataclasses import replace

from homeassistant.components import conversation
from homeassistant.components.conversation.default_agent import DefaultAgent
from homeassistant.components.conversation.trace import (
    ConversationTraceEventType,
    async_conversation_trace_append,
)
from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry, device_registry, entity_registry, intent
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .correction import Target, evaluate
from .fallback import async_fallback_agents, is_general_question
from .settings import (
    ACTION,
    AREA,
    DEFAULT_SCORE,
    FALLBACK_AGENT,
    MASTER,
    NAME,
    SWITCH_DEFAULTS,
    THRESHOLD,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Register the agent as an Assist conversation entity."""
    async_add_entities([KoreanIntentAgent(entry)])


class KoreanIntentAgent(conversation.ConversationEntity):
    """Forward the original request to the local Home Assistant agent."""

    _attr_name = "Korea Smart Intent Agent"
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    # Share controls with the platforms. Related files: settings.py, switch.py, number.py.
    def __init__(self, entry: ConfigEntry) -> None:
        self.entry = entry
        self._attr_unique_id = entry.entry_id

    @property
    def supported_languages(self) -> list[str]:
        """Return the language supported by this integration."""
        return ["ko"]

    # Execute locally first, then check fallback eligibility. Related files: fallback.py, settings.py.
    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        """Reuse the active conversation when delegating the original text."""
        result = await conversation.async_converse(
            self.hass,
            text=user_input.text,
            conversation_id=chat_log.conversation_id,
            context=user_input.context,
            language=user_input.language,
            device_id=user_input.device_id,
            satellite_id=user_input.satellite_id,
            extra_system_prompt=user_input.extra_system_prompt,
        )
        self._trace_correction(user_input.text, result.response.error_code)
        if result.response.error_code != intent.IntentResponseErrorCode.NO_INTENT_MATCH:
            return result

        selected = self.entry.options.get(FALLBACK_AGENT)
        if not selected or not is_general_question(user_input.text):
            return result

        default_agent = conversation.async_get_agent(self.hass)
        if not isinstance(default_agent, DefaultAgent):
            return result
        if await default_agent.async_get_or_load_intents(user_input.language) is None:
            return result
        local_input = replace(
            user_input,
            agent_id=conversation.HOME_ASSISTANT_AGENT,
            conversation_id=chat_log.conversation_id,
        )
        if await default_agent.async_recognize_intent(local_input) is not None:
            return result
        if (
            selected != self.entry.options.get(FALLBACK_AGENT)
            or selected not in async_fallback_agents(self.hass, self.entry.entry_id)
        ):
            return result

        async_conversation_trace_append(
            ConversationTraceEventType.AGENT_DETAIL,
            {
                "source": "korean_intent_agent",
                "mode": "llm_fallback",
                "reason": "general_question_without_local_intent",
            },
        )
        return await conversation.async_converse(
            self.hass,
            text=user_input.text,
            conversation_id=chat_log.conversation_id,
            context=user_input.context,
            language=user_input.language,
            agent_id=selected,
            device_id=user_input.device_id,
            satellite_id=user_input.satellite_id,
            extra_system_prompt=user_input.extra_system_prompt,
        )

    # Observe only; never dispatch a corrected intent. Related files: correction.py, settings.py.
    @callback
    def _trace_correction(
        self, text: str, error_code: intent.IntentResponseErrorCode | None
    ) -> None:
        options = self.entry.options
        if not options.get(MASTER, SWITCH_DEFAULTS[MASTER]):
            return
        if error_code not in (
            intent.IntentResponseErrorCode.NO_INTENT_MATCH,
            intent.IntentResponseErrorCode.NO_VALID_TARGETS,
        ):
            return

        enabled = {
            kind
            for kind, key in (("area", AREA), ("name", NAME))
            if options.get(key, SWITCH_DEFAULTS[key])
        }
        threshold = options.get(THRESHOLD, DEFAULT_SCORE)
        details = evaluate(text, self._correction_targets(), enabled, threshold)
        async_conversation_trace_append(
            ConversationTraceEventType.AGENT_DETAIL,
            {
                "source": "korean_intent_agent",
                "mode": "observation",
                "action_enabled": options.get(ACTION, SWITCH_DEFAULTS[ACTION]),
                **details,
            },
        )

    @callback
    def _correction_targets(self) -> list[Target]:
        """Collect active Assist names and areas that contain exposed lights."""
        entities = entity_registry.async_get(self.hass)
        devices = device_registry.async_get(self.hass)
        areas = area_registry.async_get(self.hass)
        targets: list[Target] = []
        light_areas: set[str] = set()
        for state in self.hass.states.async_all():
            entry = entities.async_get(state.entity_id)
            if entry and entry.config_entry_id == self.entry.entry_id:
                continue
            if not async_should_expose(self.hass, "conversation", state.entity_id):
                continue
            aliases = tuple(entry.aliases) if entry else ()
            targets.append(Target("name", state.entity_id, (state.name, *aliases)))
            if state.domain != "light":
                continue
            area_id = entry.area_id if entry else None
            if not area_id and entry and entry.device_id:
                device = devices.async_get(entry.device_id)
                area_id = device.area_id if device else None
            if area_id:
                light_areas.add(area_id)
        for area_id in light_areas:
            if area := areas.async_get_area(area_id):
                targets.append(Target("area", area_id, (area.name, *area.aliases)))
        return targets
