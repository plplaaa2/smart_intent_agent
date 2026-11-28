"""Delegate Assist requests to the built-in agent. Related files: __init__.py, config_flow.py."""

from dataclasses import replace
from functools import partial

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

from .correction import Target, evaluate, spacing_candidate
from .fallback import async_fallback_agents
from .settings import (
    ACTION,
    AREA,
    DEFAULT_SCORE,
    FALLBACK_AGENT,
    MASTER,
    NAME,
    SPACING,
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

    # Check the original and corrected text before LLM fallback. Related files: correction.py, fallback.py.
    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        """Reuse the active conversation when delegating the original text."""
        converse = partial(
            conversation.async_converse,
            self.hass,
            conversation_id=chat_log.conversation_id,
            context=user_input.context,
            language=user_input.language,
            device_id=user_input.device_id,
            satellite_id=user_input.satellite_id,
            extra_system_prompt=user_input.extra_system_prompt,
        )
        result = await converse(text=user_input.text)
        error_code = result.response.error_code
        if error_code not in (
            intent.IntentResponseErrorCode.NO_INTENT_MATCH,
            intent.IntentResponseErrorCode.NO_VALID_TARGETS,
        ):
            return result

        spacing_debug: dict[str, object] = {}
        spacing_preview_attempted = False
        local_text = user_input.text
        default_agent = conversation.async_get_agent(self.hass)
        if (
            error_code == intent.IntentResponseErrorCode.NO_INTENT_MATCH
            and self.entry.options.get(MASTER, SWITCH_DEFAULTS[MASTER])
            and self.entry.options.get(SPACING, SWITCH_DEFAULTS[SPACING])
        ):
            local_text, entity_id, expected, reason = spacing_candidate(
                local_text, self._correction_targets()
            )
            retry: dict[str, object] = {"reason": reason}
            spacing_debug["spacing_retry"] = retry
            if reason == "candidate":
                spacing_preview_attempted = True
                retry["corrected_text"] = local_text
                preview = None
                if isinstance(default_agent, DefaultAgent):
                    preview = await default_agent.async_debug_recognize(
                        replace(
                            user_input,
                            text=local_text,
                            agent_id=conversation.HOME_ASSISTANT_AGENT,
                            conversation_id=chat_log.conversation_id,
                        )
                    )
                if not preview or not preview.get("match"):
                    retry["reason"] = "preview_no_match"
                elif preview.get("intent", {}).get("name") != expected:
                    retry["reason"] = "unexpected_intent"
                elif (
                    set(preview.get("slots", {})) != {"name"}
                    or {
                        key for key, target in preview.get("targets", {}).items()
                        if target.get("matched") is True
                    } != {entity_id}
                ):
                    retry["reason"] = "unexpected_target"
                else:
                    retry["reason"] = "verified_target"
            if retry["reason"] == "verified_target":
                result = await converse(text=local_text)
                error_code = result.response.error_code
                retry.update({
                    "response_type": result.response.response_type.value,
                    "error_code": error_code.value if error_code is not None else None,
                })
                self._add_correction_debug(result.response, spacing_debug)
                if error_code != intent.IntentResponseErrorCode.NO_INTENT_MATCH:
                    return result

        local_input = replace(
            user_input,
            text=local_text,
            agent_id=conversation.HOME_ASSISTANT_AGENT,
            conversation_id=chat_log.conversation_id,
        )
        correction_debug = None
        if not spacing_preview_attempted:
            correction_debug = await self._async_check_correction(local_input, default_agent)
        if correction_debug is not None or spacing_debug:
            self._add_correction_debug(result.response, {**(correction_debug or {}), **spacing_debug})
        # Delegate only the final local intent miss. Related file: fallback.py.
        if error_code != intent.IntentResponseErrorCode.NO_INTENT_MATCH:
            return result

        selected = self.entry.options.get(FALLBACK_AGENT)
        if not selected or selected not in async_fallback_agents(self.hass, self.entry.entry_id):
            return result

        async_conversation_trace_append(
            ConversationTraceEventType.AGENT_DETAIL,
            {
                "source": "korean_intent_agent",
                "mode": "llm_fallback",
                "reason": "no_intent_match",
            },
        )
        result = await converse(
            text=user_input.text,
            agent_id=selected,
        )
        self._add_correction_debug(
            result.response,
            {**(correction_debug or {}), **spacing_debug, "llm_fallback": "no_intent_match"},
        )
        return result

    # Preview the candidate without executing it. Related files: correction.py, settings.py.
    async def _async_check_correction(
        self,
        user_input: conversation.ConversationInput,
        default_agent: conversation.ConversationEntity | conversation.AbstractConversationAgent | None,
    ) -> dict[str, object] | None:
        """Return correction diagnostics and whether the result stays local."""
        options = self.entry.options
        if not options.get(MASTER, SWITCH_DEFAULTS[MASTER]):
            return None

        enabled = {
            kind
            for kind, key in (("area", AREA), ("name", NAME))
            if options.get(key, SWITCH_DEFAULTS[key])
        }
        threshold = options.get(THRESHOLD, DEFAULT_SCORE)
        correction = evaluate(user_input.text, self._correction_targets(), enabled, threshold)
        preview = "not_attempted"
        if correction.candidate is not None:
            preview = "unavailable"
            if isinstance(default_agent, DefaultAgent):
                # Do not turn missing language data into a verified intent miss.
                if await default_agent.async_get_or_load_intents(user_input.language) is not None:
                    recognized = await default_agent.async_recognize_intent(
                        replace(user_input, text=correction.candidate)
                    )
                    if recognized is None:
                        preview = "no_match"
                    elif recognized.unmatched_entities:
                        preview = "unresolved_target"
                    else:
                        preview = "matched"
        diagnostics: dict[str, object] = {
            "mode": "correction_preview",
            "action_enabled": options.get(ACTION, SWITCH_DEFAULTS[ACTION]),
            "intent_preview": preview,
            **correction.details,
        }
        async_conversation_trace_append(
            ConversationTraceEventType.AGENT_DETAIL,
            {
                "source": "korean_intent_agent",
                **diagnostics,
            },
        )
        return diagnostics

    @staticmethod
    def _add_correction_debug(
        response: intent.IntentResponse, diagnostics: dict[str, object]
    ) -> None:
        """Expose correction diagnostics in the Assist intent output."""
        plain_speech = response.speech.get("plain")
        if plain_speech is None:
            return
        existing = plain_speech.get("extra_data")
        correction_data = {"korean_intent_agent": diagnostics}
        if isinstance(existing, dict):
            extra_data = {**existing, **correction_data}
        elif existing is None:
            extra_data = correction_data
        else:
            extra_data = {"original": existing, **correction_data}
        response.async_set_speech(plain_speech.get("speech", ""), extra_data=extra_data)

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
            # Resolve computed aliases before ranking. Related file: correction.py.
            aliases = entity_registry.async_get_entity_aliases(self.hass, entry) if entry else ()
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
