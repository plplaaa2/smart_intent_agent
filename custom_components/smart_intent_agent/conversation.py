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

from .correction import (
    Target,
    action_spacing_candidate,
    area_candidate,
    evaluate,
    exact_state_candidate,
    name_slot_candidate,
    spacing_candidate,
)
from .fallback import async_fallback_agents, is_weather_query
from .settings import (
    AREA,
    AREA_THRESHOLD,
    DEBUG,
    FALLBACK_AGENT,
    LLM_FIRST,
    MASTER,
    NAME,
    NAME_THRESHOLD,
    SPACING,
    SWITCH_DEFAULTS,
    WEATHER_QUERY,
    similarity_score,
    weather_priority_selected,
)
# Identify read-only intents for unique area matching. Related file: correction.py.
_AREA_QUERIES = {"HassClimateGetTemperature", "HassGetState", "HassTimerStatus"}
_AREA_DOMAINS = {
    "HassClimateSetTemperature": "climate",
    "HassFanSetSpeed": "fan",
    "HassLightSet": "light",
    "HassSetPosition": "cover",
    "HassSetVolume": "media_player",
    "HassSetVolumeRelative": "media_player",
}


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

    # Share options with the settings form. Related files: settings.py, config_flow.py.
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
        # Keep ordered request diagnostics in Assist response data. Related file: correction.py.
        steps: list[dict[str, object]] = []
        debug_enabled = bool(self.entry.options.get(DEBUG, False))

        async def traced_converse(*, text: str, agent_id: str | None = None):
            stage = "llm" if agent_id else ("local_original" if not steps else "local_retry")
            try:
                outcome = await converse(text=text, agent_id=agent_id)
            except Exception as err:
                steps.append({"stage": stage, "input": text, "exception": type(err).__name__})
                raise
            data = outcome.response.as_dict()
            steps.append({
                "stage": stage,
                "input": text,
                "response_type": data.get("response_type"),
                "data": data.get("data", {}),
            })
            return outcome

        def finish(outcome: conversation.ConversationResult, route: str):
            data = outcome.response.as_dict()
            steps.append({
                "stage": "final",
                "route": route,
                "response_type": data.get("response_type"),
                "data": data.get("data", {}),
            })
            if debug_enabled:
                self._add_correction_debug(
                    outcome.response, {"original_text": user_input.text, "steps": steps}
                )
            return outcome

        # Delegate failed local requests at most once; never replay partial actions.
        # Related files: fallback.py, correction.py.
        async def finish_local(outcome, route, diagnostics=None):
            if outcome.response.response_type != intent.IntentResponseType.ERROR:
                return finish(outcome, route)
            data = outcome.response.as_dict().get("data", {})
            if isinstance(data, dict) and data.get("success"):
                steps.append({"stage": "llm_fallback", "reason": "partial_success"})
                return finish(outcome, route)
            selected = self.entry.options.get(FALLBACK_AGENT)
            if not selected or selected not in async_fallback_agents(self.hass, self.entry.entry_id):
                steps.append({"stage": "llm_fallback", "reason": "agent_unavailable"})
                return finish(outcome, route)
            error = outcome.response.error_code
            reason = error.value if error else "local_error"
            async_conversation_trace_append(
                ConversationTraceEventType.AGENT_DETAIL,
                {"source": "smart_intent_agent", "mode": "llm_fallback", "reason": reason},
            )
            steps.append({"stage": "llm_fallback", "reason": reason})
            try:
                fallback_result = await traced_converse(text=user_input.text, agent_id=selected)
            except Exception:
                steps.append({"stage": "llm_fallback", "reason": "agent_error"})
                return finish(outcome, route)
            self._add_correction_debug(
                fallback_result.response, {**(diagnostics or {}), "llm_fallback": reason}
            )
            return finish(fallback_result, "llm_fallback")

        # Finish weather routing here to avoid a second LLM call. Related file: fallback.py.
        options = self.entry.options
        if (
            options.get(LLM_FIRST, False)
            and weather_priority_selected(options)
            and is_weather_query(user_input.text)
        ):
            selected = options.get(FALLBACK_AGENT)
            reason = "agent_unavailable"
            if selected and selected in async_fallback_agents(self.hass, self.entry.entry_id):
                try:
                    llm_result = await traced_converse(text=user_input.text, agent_id=selected)
                except TimeoutError:
                    reason = "api_timeout"
                except Exception:
                    reason = "agent_error"
                else:
                    speech = llm_result.response.speech.get("plain", {}).get("speech")
                    if llm_result.response.response_type == intent.IntentResponseType.ERROR:
                        reason = "agent_error"
                    elif not isinstance(speech, str) or not speech.strip():
                        reason = "empty_response"
                    else:
                        self._add_correction_debug(llm_result.response, {"llm_first": WEATHER_QUERY})
                        return finish(llm_result, "llm_first")
            steps.append({"stage": "llm_to_local_fallback", "reason": reason})
            result = await traced_converse(text=user_input.text)
            self._add_correction_debug(
                result.response, {"llm_first": WEATHER_QUERY, "llm_to_local_fallback": reason}
            )
            return finish(result, "local_fallback")
        result = await traced_converse(text=user_input.text)
        error_code = result.response.error_code
        if error_code not in (
            intent.IntentResponseErrorCode.NO_INTENT_MATCH,
            intent.IntentResponseErrorCode.NO_VALID_TARGETS,
        ):
            return await finish_local(result, "local")

        spacing_debug: dict[str, object] = {}
        # Only an executed retry consumes the retry budget. Related file: correction.py.
        spacing_retried = False
        local_text = user_input.text
        target_miss = error_code == intent.IntentResponseErrorCode.NO_VALID_TARGETS
        default_agent = conversation.async_get_agent(self.hass)
        # Resolve one exact state-query target before general spacing candidates.
        # Related file: correction.py.
        if (
            not target_miss
            and self.entry.options.get(MASTER, SWITCH_DEFAULTS[MASTER])
            and self.entry.options.get(NAME, SWITCH_DEFAULTS[NAME])
            and isinstance(default_agent, DefaultAgent)
        ):
            candidate, entity_id, reason = exact_state_candidate(
                user_input.text, self._correction_targets()
            )
            if candidate:
                preview = await default_agent.async_debug_recognize(
                    replace(
                        user_input, text=candidate,
                        agent_id=conversation.HOME_ASSISTANT_AGENT,
                        conversation_id=chat_log.conversation_id,
                    )
                )
                matched_targets = {
                    key for key, target in (preview or {}).get("targets", {}).items()
                    if target.get("matched") is True
                }
                verified = bool(
                    preview and preview.get("match")
                    and preview.get("intent", {}).get("name") == "HassGetState"
                    and set(preview.get("slots", {})) == {"name"}
                    and matched_targets == {entity_id}
                )
                state_debug = {
                    "reason": "verified_target" if verified else "preview_unverified",
                    "corrected_text": candidate,
                    "preview_details": preview,
                }
                # Preserve the candidate through later fallback paths. Related file: correction.py.
                spacing_debug["state_query"] = state_debug
                steps.append({"stage": "state_query_preview", "result": preview, **state_debug})
                if verified:
                    retry_result = await traced_converse(text=candidate)
                    self._add_correction_debug(retry_result.response, {"state_query": state_debug})
                    return await finish_local(retry_result, "local_retry", spacing_debug)
                steps.append({"stage": "state_query_decision", **state_debug})
        # Choose one spacing route from the original error. Related file: correction.py.
        if (
            self.entry.options.get(MASTER, SWITCH_DEFAULTS[MASTER])
            and self.entry.options.get(SPACING, SWITCH_DEFAULTS[SPACING])
        ):
            template_candidate = None
            spacing_conflicts: list[dict[str, object]] = []
            entity_id = expected = None
            reason = "recognizer_unavailable"
            if target_miss:
                reason = "name_correction_disabled"
                if self.entry.options.get(NAME, SWITCH_DEFAULTS[NAME]):
                    local_text, entity_id, expected, reason = spacing_candidate(
                        local_text, self._correction_targets()
                    )
            elif isinstance(default_agent, DefaultAgent):
                language_intents = await default_agent.async_get_or_load_intents(user_input.language)
                if language_intents is not None:
                    template_candidate, reason, spacing_conflicts = await self.hass.async_add_executor_job(
                        action_spacing_candidate, user_input.text, language_intents.intents
                    )
                    if template_candidate is not None:
                        local_text = template_candidate.text
                        expected = template_candidate.intent
            retry: dict[str, object] = {
                "reason": reason,
                "mode": "name" if target_miss else "action",
                "initial_error_code": error_code.value,
            }
            spacing_debug["spacing_retry"] = retry
            if spacing_conflicts and debug_enabled:
                retry["conflicting_candidates"] = spacing_conflicts
            steps.append({"stage": "spacing", **retry})
            if reason == "candidate":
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
                steps.append({"stage": "intent_preview", "input": local_text, "result": preview})
                if not preview or not preview.get("match"):
                    retry["reason"] = "preview_no_match"
                elif preview.get("intent", {}).get("name") != expected:
                    retry["reason"] = "unexpected_intent"
                elif template_candidate is not None:
                    # Compare each slot by role. Related file: correction.py.
                    slot_texts = {
                        name: detail["text"].strip()
                        for name, detail in preview.get("details", {}).items()
                        if isinstance(detail.get("text"), str) and detail["text"].strip()
                    }
                    if (
                        preview.get("sentence_template") != template_candidate.template
                        or slot_texts != template_candidate.slots
                    ):
                        retry["reason"] = "unexpected_slots"
                    else:
                        retry["reason"] = "verified_template"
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
            if retry["reason"] in {"verified_target", "verified_template"}:
                spacing_retried = True
                steps.append({"stage": "spacing_decision", **retry})
                retry_result = await traced_converse(text=local_text)
                error_code = retry_result.response.error_code
                retry.update({
                    "response_type": retry_result.response.response_type.value,
                    "error_code": error_code.value if error_code is not None else None,
                })
                # Preserve the original target error on an intent miss. Related file: correction.py.
                if target_miss and error_code == intent.IntentResponseErrorCode.NO_INTENT_MATCH:
                    retry["returned_original"] = True
                    self._add_correction_debug(result.response, spacing_debug)
                    return await finish_local(result, "local_original_error", spacing_debug)
                result = retry_result
                self._add_correction_debug(result.response, spacing_debug)
                if target_miss or error_code != intent.IntentResponseErrorCode.NO_INTENT_MATCH:
                    return await finish_local(result, "local_retry", spacing_debug)

            if retry["reason"] not in {"verified_target", "verified_template"}:
                steps.append({"stage": "spacing_decision", **retry})

        local_input = replace(
            user_input,
            text=user_input.text,
            agent_id=conversation.HOME_ASSISTANT_AGENT,
            conversation_id=chat_log.conversation_id,
        )
        correction_debug = None
        if not spacing_retried:
            correction_debug = await self._async_check_correction(
                local_input, default_agent, allow_name=target_miss
            )
            steps.append({"stage": "similarity", "result": correction_debug})
        # Execute a verified single-entity correction once. Related file: correction.py.
        if correction_debug and (correction_debug.get("verified_entity") or correction_debug.get("verified_area")):
            corrected = correction_debug.get("corrected_text")
            if isinstance(corrected, str):
                retry_result = await traced_converse(text=corrected)
                retry_error = retry_result.response.error_code
                steps.append({
                    "stage": "similarity_retry",
                    "error_code": retry_error.value if retry_error else None,
                })
                if target_miss and retry_error == intent.IntentResponseErrorCode.NO_INTENT_MATCH:
                    correction_debug["returned_original"] = True
                    self._add_correction_debug(
                        result.response, {**correction_debug, **spacing_debug}
                    )
                    return await finish_local(result, "local_original_error", {**correction_debug, **spacing_debug})
                self._add_correction_debug(
                    retry_result.response, {**correction_debug, **spacing_debug}
                )
                return await finish_local(retry_result, "local_retry", {**correction_debug, **spacing_debug})
        if correction_debug is not None or spacing_debug:
            self._add_correction_debug(result.response, {**(correction_debug or {}), **spacing_debug})
        return await finish_local(result, "local", {**(correction_debug or {}), **spacing_debug})

    # Preview the candidate without executing it. Related files: correction.py, settings.py.
    async def _async_check_correction(
        self,
        user_input: conversation.ConversationInput,
        default_agent: conversation.ConversationEntity | conversation.AbstractConversationAgent | None,
        *,
        allow_name: bool,
    ) -> dict[str, object] | None:
        """Return diagnostics without executing fuzzy corrections."""
        options = self.entry.options
        if not options.get(MASTER, SWITCH_DEFAULTS[MASTER]):
            return None

        enabled = {
            kind
            for kind, key in (("area", AREA), ("name", NAME))
            if (kind != "name" or allow_name) and options.get(key, SWITCH_DEFAULTS[key])
        }
        area_threshold = similarity_score(options, AREA_THRESHOLD)
        name_threshold = similarity_score(options, NAME_THRESHOLD)
        targets = self._correction_targets()
        legacy_targets = [
            target for target in targets
            if target.kind != "area" or "light" in target.domains
        ]
        original_query = None
        if "name" in enabled and isinstance(default_agent, DefaultAgent):
            original_query = await default_agent.async_debug_recognize(user_input)
        unmatched_query = (original_query or {}).get("unmatched_slots", {})
        # Restrict unresolved names to an explicitly recognized area when available.
        # Related file: correction.py.
        name_targets = targets
        matched_area = (original_query or {}).get("slots", {}).get("area")
        if isinstance(matched_area, str):
            areas = [target for target in targets if target.kind == "area" and matched_area.casefold() in {label.casefold() for label in target.labels if isinstance(label, str)}]
            if len(areas) == 1:
                name_targets = [target for target in targets if target.kind == "name" and target.area_id == areas[0].identity]
        if (
            (original_query or {}).get("intent", {}).get("name") == "HassGetState"
            and set(unmatched_query) == {"name"}
            and isinstance(unmatched_query["name"], str)
        ):
            correction = name_slot_candidate(
                user_input.text, unmatched_query["name"], name_targets, name_threshold
            )
        elif (
            (original_query or {}).get("intent", {}).get("name") == "HassTurnOn"
            and set(unmatched_query) == {"name"}
            and isinstance(unmatched_query["name"], str)
            and (original_query or {}).get("sentence_template")
            in {
                "{name} [장면|모드] [활성화|<turn>] [켜|작동|켜줘|켜줄래]",
                "{area}에서 {name} 장면 켜줘",
                "{area} {name} 장면으로 바꿔줘",
                "{name} 장면을 {area}에서 켜줘",
            }
        ):
            # Rank only scene entities for explicit scene requests. Related file: correction.py.
            scenes = [
                target for target in targets
                if target.kind == "name" and target.identity.startswith("scene.")
            ]
            correction = name_slot_candidate(
                user_input.text, unmatched_query["name"], scenes, name_threshold
            )
        else:
            correction = evaluate(
                user_input.text, [target for target in legacy_targets if target.kind == "name"], enabled, name_threshold,
                area_threshold=area_threshold,
            )
        preview = "not_attempted"
        preview_details = None
        if correction.candidate is not None:
            preview = "unavailable"
            if isinstance(default_agent, DefaultAgent):
                # Do not turn missing language data into a verified intent miss.
                if await default_agent.async_get_or_load_intents(user_input.language) is not None:
                    preview_details = await default_agent.async_debug_recognize(
                        replace(user_input, text=correction.candidate)
                    )
                    if preview_details is None:
                        preview = "no_match"
                    elif not preview_details.get("match"):
                        preview = "unresolved_target"
                    else:
                        preview = "matched"
        diagnostics: dict[str, object] = {
            "mode": "correction_preview",
            "intent_preview": preview,
            "corrected_text": correction.candidate,
            "preview_details": preview_details,
            **correction.details,
        }
        # Verify entity identity, intent and all slots before executing. Related file: correction.py.
        if correction.candidate is not None and correction.details.get("kind") == "name":
            original = original_query
            if original is None and isinstance(default_agent, DefaultAgent):
                original = await default_agent.async_debug_recognize(user_input)
            expected_id = correction.details.get("candidate_entity_id")
            expected_name = (preview_details or {}).get("intent", {}).get("name")
            original_name = (original or {}).get("intent", {}).get("name")
            matched_targets = {
                key for key, item in (preview_details or {}).get("targets", {}).items()
                if item.get("matched") is True
            }
            original_unmatched = (original or {}).get("unmatched_slots", {})
            original_slots = (original or {}).get("slots", {})
            candidate_slots = (preview_details or {}).get("slots", {})
            diagnostics["verified_entity"] = bool(
                preview_details and preview_details.get("match")
                and expected_id and matched_targets == {expected_id}
                and original_name and expected_name == original_name
                and set(original_unmatched) == {"name"}
                and {key: value for key, value in original_slots.items() if key != "name"}
                == {key: value for key, value in candidate_slots.items() if key != "name"}
                and set(candidate_slots) == set(original_slots) | {"name"}
            )
        # Try an area only after no entity candidate was verified. Related file: correction.py.
        if not diagnostics.get("verified_entity") and "area" in enabled and isinstance(default_agent, DefaultAgent):
            area_debug = await self._async_preview_area(
                user_input, default_agent, targets, area_threshold
            )
            if area_debug is not None:
                diagnostics["area_correction"] = area_debug
                if area_debug.get("verified_area"):
                    diagnostics["corrected_text"] = area_debug["corrected_text"]
                    diagnostics["verified_area"] = True
        async_conversation_trace_append(
            ConversationTraceEventType.AGENT_DETAIL,
            {
                "source": "smart_intent_agent",
                **(diagnostics if options.get(DEBUG, False) else self._summary_debug(diagnostics)),
            },
        )
        return diagnostics

    # Preview one area replacement and preserve all other slots. Related file: correction.py.
    async def _async_preview_area(
        self,
        user_input: conversation.ConversationInput,
        agent: DefaultAgent,
        targets: list[Target],
        threshold: int,
    ) -> dict[str, object] | None:
        """Check the area slot that HA could not resolve."""
        recognize = getattr(agent, "async_debug_recognize", None)
        if recognize is None:
            return None
        original = await recognize(user_input)
        if not original:
            return None
        unmatched = original.get("unmatched_slots", {})
        intent_name = original.get("intent", {}).get("name")
        if "area" not in unmatched or not intent_name:
            return None
        if not set(unmatched) <= {"area", "name"} or not isinstance(unmatched["area"], str):
            return {"reason": "other_unresolved_slots"}
        slots = original.get("slots", {})
        domain = slots.get("domain") or _AREA_DOMAINS.get(intent_name)
        if intent_name.startswith("HassMedia"):
            domain = domain or "media_player"
        domain_filter = {domain} if isinstance(domain, str) else set(domain or ())
        eligible = [
            target for target in targets
            if target.kind == "area"
            and (not domain_filter or domain_filter & target.domains)
            and (intent_name != "HassClimateGetTemperature" or target.has_temperature)
        ]
        correction, area = area_candidate(
            user_input.text, unmatched["area"], eligible, threshold,
            query=intent_name in _AREA_QUERIES,
            allow_exact="name" in unmatched,
        )
        diagnostics: dict[str, object] = {**correction.details, "intent": intent_name}
        if correction.candidate is None or area is None:
            return diagnostics
        corrected = correction.candidate
        expected_entity = None
        # Correct an unresolved entity only within the uniquely chosen area.
        # Related files: correction.py, settings.py.
        if "name" in unmatched:
            if not self.entry.options.get(NAME, SWITCH_DEFAULTS[NAME]) or not isinstance(unmatched["name"], str):
                return {**diagnostics, "reason": "name_correction_disabled_or_unclear"}
            names = [target for target in targets if target.kind == "name" and target.area_id == area.identity]
            name_correction = name_slot_candidate(
                corrected, unmatched["name"], names, similarity_score(self.entry.options, NAME_THRESHOLD),
                allow_exact=True,
            )
            diagnostics["name_correction"] = name_correction.details
            if name_correction.candidate is None:
                return diagnostics
            corrected = name_correction.candidate
            expected_entity = name_correction.details.get("candidate_entity_id")
        diagnostics["corrected_text"] = corrected
        confirmed = await recognize(replace(user_input, text=corrected))
        diagnostics["original_preview"] = original
        diagnostics["candidate_preview"] = confirmed
        confirmed_slots = confirmed.get("slots", {}) if confirmed else {}
        original_values = {
            key: slot["value"] for key, slot in original.get("details", {}).items()
            if key not in unmatched
        }
        confirmed_values = {
            key: slot["value"] for key, slot in (confirmed or {}).get("details", {}).items()
            if key not in unmatched
        }
        matched_targets = {
            key for key, item in (confirmed or {}).get("targets", {}).items()
            if isinstance(item, dict) and item.get("matched") is True
        }
        # Require an explicit matching area target; never infer a target from text alone.
        # Related files: correction.py, settings.py.
        matches = bool(
            confirmed
            and confirmed.get("match")
            and confirmed.get("intent", {}).get("name") == intent_name
            and confirmed_slots.get("area") == area.labels[0]
            and confirmed_values == original_values
            and area.identity in matched_targets
            and (expected_entity is None or matched_targets - {area.identity} == {expected_entity})
            and not confirmed.get("unmatched_slots")
        )
        diagnostics["intent_preview"] = "matched" if matches else "unverified"
        diagnostics["verified_area"] = matches
        return diagnostics

    @staticmethod
    def _summary_debug(diagnostics: dict[str, object]) -> dict[str, object]:
        """Keep numerical decisions while excluding detailed input and targets."""
        sensitive = {
            "original_text", "steps", "input", "corrected_text", "preview_details",
            "original_preview", "candidate_preview", "top_candidates", "candidates",
            "candidate_entity_id",
        }
        return {
            key: KoreanIntentAgent._summary_debug(value) if isinstance(value, dict) else value
            for key, value in diagnostics.items()
            if key not in sensitive or (key == "candidates" and isinstance(value, int))
        }

    def _add_correction_debug(
        self, response: intent.IntentResponse, diagnostics: dict[str, object]
    ) -> None:
        """Expose correction diagnostics in the Assist intent output."""
        if not self.entry.options.get(DEBUG, False):
            diagnostics = self._summary_debug(diagnostics)
        plain_speech = response.speech.get("plain")
        if plain_speech is None:
            return
        existing = plain_speech.get("extra_data")
        correction_data = {"smart_intent_agent": diagnostics}
        if isinstance(existing, dict):
            current = existing.get("smart_intent_agent")
            if isinstance(current, dict):
                correction_data["smart_intent_agent"] = {**current, **diagnostics}
            extra_data = {**existing, **correction_data}
        elif existing is None:
            extra_data = correction_data
        else:
            extra_data = {"original": existing, **correction_data}
        response.async_set_speech(plain_speech.get("speech", ""), extra_data=extra_data)

    @callback
    def _correction_targets(self) -> list[Target]:
        """Collect exposed names and capabilities of registered areas."""
        entities = entity_registry.async_get(self.hass)
        devices = device_registry.async_get(self.hass)
        areas = area_registry.async_get(self.hass)
        targets: list[Target] = []
        area_domains: dict[str, set[str]] = {}
        temperature_areas: set[str] = set()
        for state in self.hass.states.async_all():
            entry = entities.async_get(state.entity_id)
            if entry and entry.config_entry_id == self.entry.entry_id:
                continue
            if not async_should_expose(self.hass, "conversation", state.entity_id):
                continue
            # Resolve computed aliases before ranking. Related file: correction.py.
            aliases = entity_registry.async_get_entity_aliases(self.hass, entry) if entry else ()
            area_id = entry.area_id if entry else None
            if not area_id and entry and entry.device_id:
                device = devices.async_get(entry.device_id)
                area_id = device.area_id if device else None
            targets.append(Target("name", state.entity_id, (state.name, *aliases), area_id=area_id))
            if area_id:
                area_domains.setdefault(area_id, set()).add(state.domain)
                if state.domain == "climate" or (
                    state.domain == "sensor" and state.attributes.get("device_class") == "temperature"
                ):
                    temperature_areas.add(area_id)
        for area in areas.async_list_areas():
            targets.append(Target(
                "area",
                area.id,
                (area.name, *area.aliases),
                frozenset(area_domains.get(area.id, ())),
                area.id in temperature_areas,
            ))
        return targets
