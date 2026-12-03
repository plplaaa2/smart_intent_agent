"""Regressions for local correction without running Home Assistant actions."""

from dataclasses import dataclass
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch

from hassil import Intents
from homeassistant.components.conversation.default_agent import DefaultAgent
from homeassistant.helpers import intent

from custom_components.smart_intent_agent import conversation as agent_module
from custom_components.smart_intent_agent.conversation import KoreanIntentAgent
from custom_components.smart_intent_agent.correction import Target, action_spacing_candidate
from custom_components.smart_intent_agent.settings import DEBUG, MASTER


def recognition(name, slots, *, unmatched=None, targets=None):
    return {
        "match": not unmatched,
        "intent": {"name": name},
        "slots": slots,
        "details": {key: {"value": value, "text": value} for key, value in slots.items()},
        "targets": {key: {"matched": value} for key, value in (targets or {}).items()},
        "unmatched_slots": unmatched or {},
    }


@dataclass
class _ConversationInput:
    text: str
    language: str = "ko"
    context: object = None
    device_id: str | None = None
    satellite_id: str | None = None
    extra_system_prompt: str | None = None
    agent_id: str = "homeassistant"
    conversation_id: str | None = None


class SpacingTests(TestCase):
    def test_literal_spacing_preserves_the_name(self):
        definition = Intents.from_dict({
            "language": "ko",
            "intents": {"HassMediaPause": {"data": [{"sentences": ["{name} 잠깐 멈춰 줘"]}]}},
        })
        for raw in ("스피커 잠깐 멈 춰 줘", "스피커 잠깐 멈춰줘", "스피커 잠깐멈춰줘"):
            with self.subTest(raw=raw):
                candidate, reason, _ = action_spacing_candidate(raw, definition)
                self.assertEqual(reason, "candidate")
                self.assertEqual(candidate.text, "스피커 잠깐 멈춰 줘")
                self.assertEqual(candidate.slots, {"name": "스피커"})

        for raw in ("스피커잠깐 멈춰 줘", "스피커 잠깐 멍춰줘"):
            with self.subTest(raw=raw):
                self.assertIsNone(action_spacing_candidate(raw, definition)[0])

    def test_two_fixed_domains_make_one_spelling_ambiguous(self):
        definition = Intents.from_dict({
            "language": "ko",
            "intents": {"HassTurnOff": {"data": [
                {"sentences": ["{area} 기기 꺼 줘"], "slots": {"domain": domain}}
                for domain in ("light", "switch")
            ]}},
        })
        candidate, reason, _ = action_spacing_candidate("거실 기기 꺼줘", definition)
        self.assertIsNone(candidate)
        self.assertEqual(reason, "ambiguous_action_spacing")


class CorrectionTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.agent = KoreanIntentAgent(SimpleNamespace(entry_id="test", options={MASTER: True, DEBUG: True}))
        self.agent.hass = object()
        self.local = Mock(spec=DefaultAgent)
        self.areas = [
            SimpleNamespace(id="living_room", name="거실", aliases=["거실방"], floor_id="first"),
            SimpleNamespace(id="upstairs", name="다락", aliases=[], floor_id="second"),
        ]
        self.targets = [
            Target("area", area.id, (area.name, *area.aliases), frozenset({"light", "media_player"}),
                   area_id=area.id, floor_id=area.floor_id)
            for area in self.areas
        ] + [
            Target("name", "light.lamp", ("장스탠드",), frozenset({"light"}), area_id="living_room", floor_id="first"),
            Target("name", "light.same_name", ("장스탠드",), frozenset({"light"}), area_id="upstairs", floor_id="second"),
            Target("name", "light.ceiling", ("천장등",), frozenset({"light"}), area_id="living_room", floor_id="first"),
            Target("name", "media_player.speaker", ("스피커",), frozenset({"media_player"}), area_id="living_room", floor_id="first"),
            Target("name", "vacuum.robot", ("청소로봇",), frozenset({"vacuum"}), area_id="upstairs", floor_id="second"),
        ]
        floors = [
            SimpleNamespace(floor_id="first", name="1층", aliases=["일층"]),
            SimpleNamespace(floor_id="second", name="2층", aliases=[]),
        ]
        self.enterContext(patch.object(agent_module.area_registry, "async_get",
                                       return_value=SimpleNamespace(async_list_areas=lambda: self.areas)))
        self.enterContext(patch.object(agent_module.floor_registry, "async_get",
                                       return_value=SimpleNamespace(async_list_floors=lambda: floors)))
        self.enterContext(patch.object(self.agent, "_correction_targets", return_value=self.targets))
        self.enterContext(patch.object(agent_module, "async_conversation_trace_append"))

    async def corrected(self, original, fixed, before, after):
        previews = {original: before, fixed: after}
        self.local.async_debug_recognize = AsyncMock(side_effect=lambda message: previews.get(message.text))
        return await self.agent._async_check_correction(_ConversationInput(original), self.local, allow_name=True)

    async def test_area_accepts_entity_ids_only_and_rejects_out_of_area_targets(self):
        before = recognition("HassTurnOn", {"domain": "light"}, unmatched={"area": "거실ㄹ"})
        slots = {"domain": "light", "area": "거실"}
        for targets, expected in (
            ({"light.lamp": True, "light.ceiling": True}, True),
            ({"light.lamp": True, "light.same_name": True}, False),
            ({"light.unexposed": True}, False),
            ({}, False),
        ):
            with self.subTest(targets=targets):
                after = recognition("HassTurnOn", slots, targets=targets)
                result = await self.corrected("거실ㄹ 조명 켜줘", "거실 조명 켜줘", before, after)
                self.assertEqual(result["area_correction"]["verified_area"], expected)

    async def test_area_and_name_resolve_only_the_single_entity_in_area(self):
        before = recognition("HassTurnOn", {}, unmatched={"area": "거실ㄹ", "name": "장스탠드으"})
        after = recognition("HassTurnOn", {"name": "장스탠드", "area": "거실"}, targets={"light.lamp": True})
        result = await self.corrected("거실ㄹ 장스탠드으 켜줘", "거실 장스탠드 켜줘", before, after)
        self.assertTrue(result["verified_area"])

    async def test_name_correction_preserves_brightness_area_alias_and_floor(self):
        slots = {"area": "거실방", "floor": "1층", "brightness": 50}
        before = recognition("HassLightSet", slots, unmatched={"name": "장스탠드으"})
        for changes, targets, expected in (
            ({}, {"light.lamp": True}, True),
            ({"brightness": 60}, {"light.lamp": True}, False),
            ({"floor": "2층"}, {"light.lamp": True}, False),
            ({}, {"light.same_name": True}, False),
        ):
            with self.subTest(changes=changes, targets=targets):
                after = recognition("HassLightSet", {**slots, "name": "장스탠드", **changes}, targets=targets)
                result = await self.corrected("일층 거실방 장스탠드으 밝기 50퍼센트",
                                              "일층 거실방 장스탠드 밝기 50퍼센트", before, after)
                self.assertEqual(result["verified_entity"], expected)

    async def test_name_correction_applies_to_media_pause(self):
        before = recognition("HassMediaPause", {}, unmatched={"name": "스피커어"})
        after = recognition("HassMediaPause", {"name": "스피커"}, targets={"media_player.speaker": True})
        result = await self.corrected("스피커어 잠깐 멈춰 줘", "스피커 잠깐 멈춰 줘", before, after)
        self.assertTrue(result["verified_entity"])

    async def test_state_query_can_resolve_to_a_negative_answer(self):
        before = recognition("HassGetState", {"state": "on"}, unmatched={"name": "천장드응"})
        after = recognition("HassGetState", {"state": "on", "name": "천장등"}, targets={"light.ceiling": False})
        result = await self.corrected("천장드응 켜져 있어", "천장등 켜져 있어", before, after)
        self.assertTrue(result["verified_entity"])

    async def test_floor_limits_name_correction_without_an_area(self):
        before = recognition("HassLightSet", {"floor": "1층", "brightness": 50}, unmatched={"name": "장스탠드으"})
        after = recognition("HassLightSet", {"floor": "1층", "brightness": 50, "name": "장스탠드"},
                            targets={"light.lamp": True})
        result = await self.corrected("일층 장스탠드으 밝기 50퍼센트", "일층 장스탠드 밝기 50퍼센트", before, after)
        self.assertTrue(result["verified_entity"])

    async def test_vacuum_uses_cleaning_area_as_destination(self):
        before = recognition("HassVacuumCleanArea", {}, unmatched={"area": "거실ㄹ", "name": "청소로봇으"})
        after = recognition("HassVacuumCleanArea", {"name": "청소로봇", "area": "거실"})
        matches = SimpleNamespace(is_match=True, states=[SimpleNamespace(entity_id="vacuum.robot")])
        with patch.object(intent, "async_match_targets", return_value=matches) as match:
            result = await self.corrected("청소로봇으 거실ㄹ 청소해줘", "청소로봇 거실 청소해줘", before, after)
        self.assertTrue(result["verified_area"])
        self.assertEqual(match.call_args.args[1].domains, {"vacuum"})
        self.assertEqual(match.call_args.args[2].area_id, "living_room")

    async def test_action_spacing_retries_only_a_verified_entity(self):
        original = "스피커 잠깐 멈춰줘"
        corrected = "스피커 잠깐 멈춰 줘"
        template = "{name} 잠깐 멈춰 줘"
        definition = Intents.from_dict({
            "language": "ko",
            "intents": {"HassMediaPause": {"data": [{"sentences": [template]}]}},
        })
        self.agent.hass = SimpleNamespace(
            async_add_executor_job=AsyncMock(side_effect=lambda func, *args: func(*args))
        )
        self.local.async_get_or_load_intents = AsyncMock(return_value=SimpleNamespace(intents=definition))
        miss = Mock(response_type=intent.IntentResponseType.ERROR,
                    error_code=intent.IntentResponseErrorCode.NO_INTENT_MATCH, success_results=[])
        miss.as_dict.return_value = {"response_type": "error", "data": {}}
        miss.speech = {}
        hit = Mock(response_type=intent.IntentResponseType.ACTION_DONE, error_code=None, success_results=[])
        hit.as_dict.return_value = {"response_type": "action_done", "data": {}}
        hit.speech = {}
        for targets, expected in (({"media_player.speaker": True}, [original, corrected]), ({}, [original])):
            with self.subTest(targets=targets):
                preview = recognition("HassMediaPause", {"name": "스피커"}, targets=targets)
                preview["sentence_template"] = template
                self.local.async_debug_recognize = AsyncMock(
                    side_effect=lambda message: preview if message.text == corrected else None
                )
                converse = AsyncMock(side_effect=[SimpleNamespace(response=miss), SimpleNamespace(response=hit)])
                with (
                    patch.object(agent_module.conversation, "async_converse", converse),
                    patch.object(agent_module.conversation, "async_get_agent", return_value=self.local),
                ):
                    await self.agent._async_handle_message(
                        _ConversationInput(original), SimpleNamespace(conversation_id="test")
                    )
                self.assertEqual([call.kwargs["text"] for call in converse.await_args_list], expected)

    async def test_partial_success_never_retries(self):
        response = Mock(
            response_type=intent.IntentResponseType.ERROR,
            error_code=intent.IntentResponseErrorCode.NO_VALID_TARGETS,
            success_results=[object()],
        )
        response.as_dict.return_value = {"response_type": "error", "data": {"success": [{"id": "light.lamp"}]}}
        response.speech = {}
        original_result = SimpleNamespace(response=response)
        with patch.object(agent_module.conversation, "async_converse", AsyncMock(return_value=original_result)) as converse:
            with patch.object(agent_module.conversation, "async_get_agent") as get_agent:
                result = await self.agent._async_handle_message(
                    _ConversationInput("거실ㄹ 조명 켜줘"), SimpleNamespace(conversation_id="test")
                )
        self.assertIs(result, original_result)
        converse.assert_awaited_once()
        get_agent.assert_not_called()
