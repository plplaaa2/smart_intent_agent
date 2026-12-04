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
from custom_components.smart_intent_agent.correction import (
    Target,
    action_spacing_candidate,
    normalize_query_ending,
    normalize_timer_duration,
    parse_korean_integer,
)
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
    def test_composes_korean_integer_units(self):
        for text, expected in (
            ("다섯", 5), ("스무", 20), ("스물 다섯", 25), ("아흔아홉", 99),
            ("십오", 15), ("백이십삼", 123), ("이천육", 2006), ("이만삼천사백오십육", 23456),
            ("일억이만삼", 100020003), ("십십", None), ("오 점 오", None), ("스무하나", None), ("1 2", None),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_korean_integer(text), expected)

    def test_normalizes_only_duration_groups_beside_timer(self):
        for text, expected in (
            ("타이머 오 분 설정", ("타이머 5분 설정", {}, {"minutes": 5})),
            ("한 시간 이십 분 타이머 설정", ("1시간 20분 타이머 설정", {"hours": 1, "minutes": 20}, {})),
            ("다섯 분 타이머에서 십오 초 늘려줘", ("5분 타이머에서 15초 늘려줘", {"minutes": 5}, {"seconds": 15})),
            ("오번 주방 타이머 스물 다섯 분 줄여줘", ("오번 주방 타이머 25분 줄여줘", {}, {"minutes": 25})),
            ("오후 다섯 시", None),
            ("타이머 5분 설정", None),
            ("타이머 오 분 십 분 설정", None),
            ("오 분 뒤에 조명 켜줘", None),
            ("타이머 마이너스 오 분 설정", None),
            ("마이너스 오 분 타이머 설정", None),
            ("영 점 오 분 타이머 설정", None),
            ("이름이 오 분 타이머 설정", None),
        ):
            with self.subTest(text=text):
                self.assertEqual(normalize_timer_duration(text), expected)

    def test_query_endings_preserve_scope_and_question_type(self):
        for original, expected in (
            ("어떤 커튼이 닫혀있니?", "어떤 커튼이 닫혀있어?"),
            ("커튼이 몇 개 열려 있나요?", "커튼이 몇 개 열려 있어?"),
            ("커튼 상태 아니?", "커튼 상태 알아?"),
            ("커튼 상태 알어?", "커튼 상태 알아?"),
            ("거실 조명 상태 어떤가요?", "거실 조명 상태 어때?"),
            ("센서 값 몇이니?", "센서 값 몇이야?"),
            ("거실 온도 몇도니?", "거실 온도 몇 도야?"),
            ("지금 몇시야?", "지금 몇 시야?"),
            ("오늘 며칠인가요?", "오늘 며칠이야?"),
            ("거실 온도 얼마니?", "거실 온도 얼마야?"),
            ("5분 타이머 얼마나 남았나요?", "5분 타이머 얼마 남았어?"),
            ("아니?", "아니?"),
            ("얼마나 많은 커튼이 열려 있어?", "얼마나 많은 커튼이 열려 있어?"),
        ):
            with self.subTest(original=original):
                self.assertEqual(normalize_query_ending(original), expected)

    def test_literal_spacing_preserves_the_name(self):
        definition = Intents.from_dict({
            "language": "ko",
            "intents": {"HassMediaPause": {"data": [{"sentences": ["{name} 잠깐 멈춰 줘"]}]}},
        })
        for raw in ("스피커 잠깐 멈 춰 줘", "스피커 잠깐 멈춰줘", "스피커 잠깐멈춰줘"):
            with self.subTest(raw=raw):
                candidates, reason, _ = action_spacing_candidate(raw, definition)
                self.assertEqual(reason, "candidate")
                self.assertEqual(len(candidates), 1)
                candidate = candidates[0]
                self.assertEqual(candidate.text, "스피커 잠깐 멈춰 줘")
                self.assertEqual(candidate.slots, {"name": "스피커"})

        for raw in ("스피커잠깐 멈춰 줘", "스피커 잠깐 멍춰줘"):
            with self.subTest(raw=raw):
                self.assertFalse(action_spacing_candidate(raw, definition)[0])

    def test_two_fixed_domains_make_one_spelling_ambiguous(self):
        definition = Intents.from_dict({
            "language": "ko",
            "intents": {"HassTurnOff": {"data": [
                {"sentences": ["{area} 기기 꺼 줘"], "slots": {"domain": domain}}
                for domain in ("light", "switch")
            ]}},
        })
        candidates, reason, _ = action_spacing_candidate("거실 기기 꺼줘", definition)
        self.assertFalse(candidates)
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

    async def test_timer_duration_retries_verified_intent_before_template_scan(self):
        original = "다섯 분 타이머에서 십오 초 늘려 주세요"
        fixed = "5분 타이머에서 15초 늘려줘"
        preview = recognition("HassIncreaseTimer", {"start_minutes": 5, "seconds": 15})
        self.local.async_debug_recognize = AsyncMock(
            side_effect=lambda message: preview if message.text == fixed else None
        )
        miss = Mock(response_type=intent.IntentResponseType.ERROR,
                    error_code=intent.IntentResponseErrorCode.NO_INTENT_MATCH, success_results=[], speech={})
        miss.as_dict.return_value = {"response_type": "error", "data": {}}
        hit = Mock(response_type=intent.IntentResponseType.ACTION_DONE, error_code=None, success_results=[], speech={})
        hit.as_dict.return_value = {"response_type": "action_done", "data": {}}
        converse = AsyncMock(side_effect=[SimpleNamespace(response=miss), SimpleNamespace(response=hit)])
        with (
            patch.object(agent_module.conversation, "async_converse", converse),
            patch.object(agent_module.conversation, "async_get_agent", return_value=self.local),
            patch.object(self.agent, "_async_action_spacing") as scan,
        ):
            outcome = await self.agent._async_handle_message(
                _ConversationInput(original), SimpleNamespace(conversation_id="test")
            )
        scan.assert_not_called()
        self.assertIs(outcome.response, hit)
        self.assertEqual([call.kwargs["text"] for call in converse.await_args_list], [original, fixed])

    async def test_timer_preview_rejects_wrong_slots_or_delayed_commands(self):
        original = "타이머 오 분 설정"
        for intent_name, selected, expected in (
            ("HassStartTimer", {"minutes": 5}, "타이머 5분 설정"),
            ("HassStartTimer", {"minutes": 15}, None),
            ("HassStartTimer", {"minutes": 5, "conversation_command": "조명 켜줘"}, None),
            ("HassTurnOn", {"minutes": 5}, None),
        ):
            with self.subTest(intent_name=intent_name, selected=selected):
                preview = recognition(intent_name, selected)
                self.local.async_debug_recognize = AsyncMock(
                    side_effect=lambda message: preview if message.text == "타이머 5분 설정" else None
                )
                corrected = await self.agent._async_preview_timer_duration(_ConversationInput(original), self.local)
                self.assertEqual(corrected, expected)

    async def test_joined_request_is_previewed_and_dispatched_before_original(self):
        verified = recognition("HassSetPosition", {"name": "커튼", "position": 50},
                               targets={"cover.curtain": True})
        unverified = recognition("HassSetPosition", {"position": 50}, unmatched={"name": "커튼"})
        wrong_scope = recognition("HassSetPosition", {"name": "커튼", "position": 50},
                                  targets={"cover.other": True})
        hit = Mock(response_type=intent.IntentResponseType.ACTION_DONE, error_code=None, success_results=[])
        hit.as_dict.return_value = {"response_type": "action_done", "data": {}}
        hit.speech = {}
        for original, corrected, preview, before, use_corrected in (
            ("커튼 50퍼센트 열어 줘", "커튼 50퍼센트 열어줘", verified, None, True),
            ("커튼 50퍼센트 열어 주세요", "커튼 50퍼센트 열어줘", verified, None, True),
            ("커튼 50퍼센트 열어 줄래", "커튼 50퍼센트 열어줘", unverified, None, False),
            ("커튼 50퍼센트 열어 줄래", "커튼 50퍼센트 열어줘", verified, wrong_scope, False),
        ):
            with self.subTest(original=original, use_corrected=use_corrected, before=before):
                self.local.async_debug_recognize = AsyncMock(
                    side_effect=lambda message: {corrected: preview, original: before}.get(message.text)
                )
                converse = AsyncMock(return_value=SimpleNamespace(response=hit))
                with (
                    patch.object(agent_module.conversation, "async_converse", converse),
                    patch.object(agent_module.conversation, "async_get_agent", return_value=self.local),
                ):
                    await self.agent._async_handle_message(
                        _ConversationInput(original), SimpleNamespace(conversation_id="test")
                    )
                self.assertEqual(self.local.async_debug_recognize.await_args_list[0].args[0].text, corrected)
                converse.assert_awaited_once()
                self.assertEqual(converse.await_args.kwargs["text"], corrected if use_corrected else original)

    async def test_request_ending_keeps_the_verb_and_terminal_punctuation(self):
        for original, expected in (
            ("로봇 청소 시작해주세요.", "로봇 청소 시작해줘."),
            ("로봇 청소 시작해줄래?", "로봇 청소 시작해줘?"),
            ("로봇 청소 시작해 주세요", "로봇 청소 시작해줘"),
            ("로봇 청소 시작해 줄래", "로봇 청소 시작해줘"),
            ("줄래가 들어간 기기 켜줘", None),
        ):
            with self.subTest(original=original):
                preview = recognition("HassVacuumStart", {"name": "로봇"}, targets={"vacuum.robot": True})
                self.local.async_debug_recognize = AsyncMock(
                    side_effect=lambda message: preview if message.text == expected else None
                )
                with patch.object(agent_module.conversation, "async_get_agent", return_value=self.local):
                    corrected = await self.agent._async_preview_normalized_request(_ConversationInput(original))
                self.assertEqual(corrected, expected)

    async def test_query_ending_allows_negative_answers_and_requires_read_only_intent(self):
        original = "커튼 닫혀 있니?"
        corrected = "커튼 닫혀 있어?"
        for intent_name, targets, expected in (
            ("HassGetState", {"cover.curtain": False}, corrected),
            ("HassGetState", {}, None),
            ("HassTurnOff", {"cover.curtain": True}, None),
        ):
            with self.subTest(intent_name=intent_name, targets=targets):
                preview = recognition(intent_name, {"name": "커튼", "state": "closed"}, targets=targets)
                self.local.async_debug_recognize = AsyncMock(
                    side_effect=lambda message: preview if message.text == corrected else None
                )
                with patch.object(agent_module.conversation, "async_get_agent", return_value=self.local):
                    outcome = await self.agent._async_preview_normalized_request(_ConversationInput(original))
                self.assertEqual(outcome, expected)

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

    async def check_action_retry(self, text, corrected, definition, before, after, *, error_code, expected_retry):
        self.agent.hass = SimpleNamespace(
            async_add_executor_job=AsyncMock(side_effect=lambda func, *args: func(*args))
        )
        self.local.async_get_or_load_intents = AsyncMock(return_value=SimpleNamespace(intents=definition))
        self.local.async_debug_recognize = AsyncMock(
            side_effect=lambda message: {text: before, corrected: after}.get(message.text)
        )
        miss = Mock(response_type=intent.IntentResponseType.ERROR, error_code=error_code, success_results=[])
        miss.as_dict.return_value = {"response_type": "error", "data": {}}
        miss.speech = {}
        hit = Mock(response_type=intent.IntentResponseType.ACTION_DONE, error_code=None, success_results=[])
        hit.as_dict.return_value = {"response_type": "action_done", "data": {}}
        hit.speech = {}
        converse = AsyncMock(side_effect=[SimpleNamespace(response=miss), SimpleNamespace(response=hit)])
        with (
            patch.object(self.agent, "_async_preview_normalized_request", return_value=None),
            patch.object(agent_module.conversation, "async_converse", converse),
            patch.object(agent_module.conversation, "async_get_agent", return_value=self.local),
        ):
            await self.agent._async_handle_message(
                _ConversationInput(text), SimpleNamespace(conversation_id="test")
            )
        self.local.async_get_or_load_intents.assert_awaited_once()
        self.assertEqual(
            [call.kwargs["text"] for call in converse.await_args_list],
            [text, corrected] if expected_retry else [text],
        )

    async def test_spacing_after_target_error_preserves_area_or_rejects_retry(self):
        area_template = "{area} <light> 꺼[줘]"
        name_template = "{name} 꺼[줘]"
        definition = Intents.from_dict({
            "language": "ko",
            "expansion_rules": {"light": "(조명|전등|등|불)"},
            "intents": {"HassTurnOff": {"data": [
                {"sentences": [area_template], "slots": {"domain": "light"}},
                {"sentences": ["{area} {name} 꺼[줘]", name_template]},
            ]}},
        })
        area_preview = recognition("HassTurnOff", {"area": "거실", "domain": "light"},
                                   targets={"light.lamp": True, "light.ceiling": True})
        area_preview["details"]["domain"]["text"] = ""
        area_preview["sentence_template"] = area_template
        named_preview = recognition("HassTurnOff", {"name": "거실 등"}, targets={"light.lamp": True})
        named_preview["sentence_template"] = name_template
        for label, after, expected in (("불", area_preview, True), ("등", named_preview, False)):
            with self.subTest(label=label):
                before = recognition("HassTurnOff", {"area": "거실"}, unmatched={"name": label})
                await self.check_action_retry(
                    f"거실 {label} 꺼 줘", f"거실 {label} 꺼줘", definition, before, after,
                    error_code=intent.IntentResponseErrorCode.NO_VALID_TARGETS, expected_retry=expected,
                )

    async def test_cover_spacing_uses_the_matching_ha_template(self):
        self.targets.append(Target("name", "cover.curtain", ("커튼",), frozenset({"cover"}),
                                   area_id="living_room", floor_id="first"))
        for verb, rule, expected in (
            ("열어", "open", "HassTurnOn"), ("닫아", "close", "HassTurnOff"),
            ("올려", "open", "HassTurnOn"), ("내려", "close", "HassTurnOff"),
        ):
            with self.subTest(verb=verb):
                template = f"{{name}} <{rule}>"
                definition = Intents.from_dict({
                    "language": "ko",
                    "expansion_rules": {rule: f"({verb}|{verb}줘)"},
                    "intents": {expected: {"data": [
                        {"sentences": [f"{{cover_classes:device_class}} <{rule}>"], "slots": {"domain": "cover"}},
                        {"sentences": [template]},
                    ]}},
                })
                after = recognition(expected, {"name": "커튼"}, targets={"cover.curtain": True})
                after["sentence_template"] = template
                await self.check_action_retry(
                    f"커튼 {verb} 줘", f"커튼 {verb}줘", definition, None, after,
                    error_code=intent.IntentResponseErrorCode.NO_INTENT_MATCH, expected_retry=True,
                )

    async def test_state_query_spacing_is_checked_but_action_execution_errors_are_not_retried(self):
        template = "{name} 상태 알려줘"
        definition = Intents.from_dict({
            "language": "ko",
            "intents": {"HassGetState": {"data": [{"sentences": [template]}]}},
        })
        after = recognition("HassGetState", {"name": "장스탠드"}, targets={"light.lamp": True})
        after["sentence_template"] = template
        for error_code, expected in ((intent.IntentResponseErrorCode.NO_INTENT_MATCH, True),
                                     (intent.IntentResponseErrorCode.FAILED_TO_HANDLE, False)):
            with self.subTest(error_code=error_code):
                await self.check_action_retry(
                    "장스탠드 상태 알려 줘", "장스탠드 상태 알려줘", definition, None, after,
                    error_code=error_code, expected_retry=expected,
                )
