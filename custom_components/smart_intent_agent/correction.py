"""Rank Korean target names without running an intent.

Related files: conversation.py, settings.py.
"""

from dataclasses import dataclass, replace
from itertools import islice
import re
import unicodedata

from hassil import Expression, Group, Intents, ListReference, sample_expression

_MIN_GAP = 5

# Normalize name and action spacing together. Related file: conversation.py.
_SPACING_COMMAND = re.compile(
    r"(?P<name>.+?)\s+(?P<verb>켜|꺼|열어|닫아|틀어)(?:[ \t]*(?P<ending>줘|주세요))?"
)

# Build one exact state query for an exposed entity. Related file: conversation.py.
_STATE_QUESTION = re.compile(r"(?P<name>.+?)\s+어때(?:요)?[?？.!。]?$")

# Normalize only documented query endings without changing question scope. Related file: conversation.py.
_QUERY_ENDINGS = {
    "있니": "있어",
    "있나요": "있어",
    "아니": "알아",
    "알어": "알아",
    "어떠니": "어때",
    "어때요": "어때",
    "어떤가요": "어때",
    "몇이니": "몇이야",
    "몇 도니": "몇 도야",
    "몇도니": "몇 도야",
    "몇도야": "몇 도야",
    "몇 시지": "몇 시야",
    "몇 시니": "몇 시야",
    "몇 시인가요": "몇 시야",
    "몇시야": "몇 시야",
    "며칠이지": "며칠이야",
    "며칠이니": "며칠이야",
    "며칠인가요": "며칠이야",
    "얼마니": "얼마야",
    "얼마나 남았나요": "얼마 남았어",
    "얼마 남았나요": "얼마 남았어",
}
_QUERY_ENDING = re.compile(
    r"(?:있니|있나요|(?<![가-힣])(?:"
    + "|".join(re.escape(ending) for ending in _QUERY_ENDINGS if ending not in {"있니", "있나요"})
    + r"))(?=[.!?。！？]*\s*$)"
)
_KNOW_QUERY = re.compile(r"(?:^|\s)(?:상태|온도|값)[가이은는]?\s+$")

# Join or shorten a request ending without changing the preceding verb. Related file: conversation.py.
_REQUEST_ENDING = re.compile(r"(?<=[가-힣])(?:[ \t]+줘|[ \t]*(?:주세요|줄래))(?=[.!?。！？]*\s*$)")


def normalize_request_ending(text: str) -> str:
    """Join a polite request ending to the preceding verb."""
    return _REQUEST_ENDING.sub("줘", text)


def normalize_query_ending(text: str) -> str:
    """Return a standard read-only question ending when its meaning is clear."""
    ending = _QUERY_ENDING.search(text)
    if ending is None:
        return text
    prefix = text[:ending.start()]
    if ending.group() == "아니" and not _KNOW_QUERY.search(prefix):
        return text
    return prefix + _QUERY_ENDINGS[ending.group()] + text[ending.end():]


# Parse Korean integers and identify explicit timer durations. Related file: conversation.py.
_SINO_DIGITS = {digit: value for value, digit in enumerate("영일이삼사오육칠팔구")}
_SINO_DIGITS["공"] = 0
_SINO_PLACES = {"십": 10, "백": 100, "천": 1000}
_SINO_GROUPS = {"만": 10**4, "억": 10**8, "조": 10**12, "경": 10**16}
_SINO_SECTION = re.compile(r"(?:[일이삼사오육칠팔구]?천)?(?:[일이삼사오육칠팔구]?백)?(?:[일이삼사오육칠팔구]?십)?[일이삼사오육칠팔구]?")
_NATIVE_ONES = dict(zip("하나 둘 셋 넷 다섯 여섯 일곱 여덟 아홉".split(), range(1, 10), strict=True))
_NATIVE_ONES.update({"한": 1, "두": 2, "세": 3, "네": 4, "석": 3, "넉": 4})
_NATIVE_TENS = dict(zip("열 스물 서른 마흔 쉰 예순 일흔 여든 아흔".split(), range(10, 100, 10), strict=True))
_NATIVE_TENS["스무"] = 20
_DURATION_SLOTS = {"시간": "hours", "분": "minutes", "초": "seconds"}
_DURATION_CHARACTERS = "".join(sorted(set("".join(
    [*_SINO_DIGITS, *_SINO_PLACES, *_SINO_GROUPS, *_NATIVE_ONES, *_NATIVE_TENS],
))))
_DURATION_NUMBER = rf"(?:[0-9]{{1,20}}|[{_DURATION_CHARACTERS}](?:[ \t]?[{_DURATION_CHARACTERS}]){{0,31}})"
_DURATION_PART = rf"{_DURATION_NUMBER}[ \t]*(?:시간|분|초)"
_DURATION = re.compile(rf"(?P<number>{_DURATION_NUMBER})[ \t]*(?P<unit>시간|분|초)")
_BEFORE_TIMER = re.compile(rf"(?<![가-힣0-9.+-]){_DURATION_PART}(?:[ \t]*{_DURATION_PART})*[ \t]*$")
_AFTER_TIMER = re.compile(rf"[ \t]*{_DURATION_PART}(?:[ \t]*{_DURATION_PART})*")
_TIMER_WORD = re.compile(r"(?<![가-힣])타이머(?:에서|를|는|에)?(?![가-힣])")
_DURATION_PREFIX = re.compile(r"(?:[+−-]|(?:^|[ \t])(?:마이너스|점|이름(?:이|은)?))[ \t]*$")


def _parse_sino_section(section: str) -> int:
    value = 0
    digit = 0
    for character in section:
        if character in _SINO_PLACES:
            value += (digit or 1) * _SINO_PLACES[character]
            digit = 0
        else:
            digit = _SINO_DIGITS[character]
    return value + digit


def parse_korean_integer(text: str) -> int | None:
    """Parse standard Korean cardinal numbers, including compounded units."""
    text = text.strip()
    if text.isascii() and text.isdecimal() and len(text) <= 20:
        return int(text)
    text = text.replace(" ", "").replace("\t", "")
    if text in _SINO_DIGITS:
        return _SINO_DIGITS[text]
    if text in _NATIVE_ONES:
        return _NATIVE_ONES[text]
    for stem, value in _NATIVE_TENS.items():
        if text.startswith(stem):
            remainder = text[len(stem):]
            if not remainder:
                return value
            if stem != "스무" and remainder in _NATIVE_ONES:
                return value + _NATIVE_ONES[remainder]
            return None

    groups = re.split(r"([만억조경])", text)
    total = 0
    previous = float("inf")
    for index in range(0, len(groups), 2):
        section = groups[index]
        if not _SINO_SECTION.fullmatch(section):
            return None
        if index == len(groups) - 1:
            return total + _parse_sino_section(section) if section or total else None
        group = _SINO_GROUPS[groups[index + 1]]
        if group >= previous or (not section and index):
            return None
        total += (_parse_sino_section(section) or 1) * group
        previous = group
    return None


def normalize_timer_duration(text: str) -> tuple[str, dict[str, int], dict[str, int]] | None:
    """Normalize duration groups immediately beside the explicit timer keyword."""
    timers = list(_TIMER_WORD.finditer(text))
    if len(timers) != 1:
        return None
    timer = timers[0]
    before = _BEFORE_TIMER.search(text, 0, timer.start())
    after = _AFTER_TIMER.match(text, timer.end())
    if before is not None and _DURATION_PREFIX.search(text, 0, before.start()):
        return None
    replacements: list[tuple[int, int, str]] = []
    durations: list[dict[str, int]] = []
    for group in (before, after):
        values: dict[str, int] = {}
        durations.append(values)
        if group is None:
            continue
        for duration in _DURATION.finditer(text, group.start(), group.end()):
            number = duration["number"]
            value = parse_korean_integer(number)
            unit = _DURATION_SLOTS[duration["unit"]]
            if value is None or unit in values:
                return None
            values[unit] = value
            if not number.isascii():
                replacements.append((duration.start(), duration.end(), f"{value}{duration['unit']}"))
    if not replacements:
        return None
    for start, end, replacement in reversed(replacements):
        text = text[:start] + replacement + text[end:]
    return text, durations[0], durations[1]


def exact_state_candidate(text: str, targets: list[Target]) -> tuple[str | None, str | None, str]:
    """Resolve a single entity and use a standard state-query sentence."""
    question = _STATE_QUESTION.fullmatch(text.strip())
    if question is None:
        return None, None, "unsupported_shape"
    name = question["name"].strip()
    matches: dict[str, str] = {}
    for target in targets:
        if target.kind != "name":
            continue
        for label in target.labels:
            if isinstance(label, str) and label.casefold() == name.casefold():
                matches[target.identity] = label
    if len(matches) != 1:
        return None, None, "ambiguous_name" if matches else "no_exact_name"
    entity_id, label = next(iter(matches.items()))
    return f"{label} 상태", entity_id, "candidate"

# Correct spacing in literal Hangul without moving slot boundaries. Related file: conversation.py.
_TEMPLATE_TOKEN = re.compile(r"\{[^{}]+\}|[가-힣]{2,}|\s+|.", re.DOTALL)
_HANGUL_WORD = re.compile(r"[가-힣]+")


@dataclass(frozen=True)
class ActionSpacingCandidate:
    text: str
    intent: str
    template: str | None
    slots: dict[str, str]
    fixed_slots: dict[str, object]


# Have HassIL sample output slot names instead of list names. Related file: conversation.py.
def _use_slot_names(expression: Expression) -> Expression:
    """Copy the expression paths used by sampling, leaving HA templates intact."""
    if isinstance(expression, ListReference):
        return replace(expression, list_name=expression.slot_name)
    if isinstance(expression, Group):
        return replace(expression, items=[_use_slot_names(item) for item in expression.items])
    return expression


def action_spacing_candidate(
    text: str, intents: Intents
) -> tuple[list[ActionSpacingCandidate], str, list[dict[str, object]]]:
    """Find one spelling and keep its templates for HA to resolve."""
    text = text.strip()
    if len(text) > 100 or not re.search(r"[가-힣][ \t]*[가-힣]", text):
        return [], "unsupported_shape", []

    candidates: list[ActionSpacingCandidate] = []
    shared_rules = {
        name: replace(rule, expression=_use_slot_names(rule.expression))
        for name, rule in intents.expansion_rules.items()
    }
    for intent_data in intents.intents.values():
        for data in intent_data.data:
            rules = {
                **shared_rules,
                **{
                    name: replace(rule, expression=_use_slot_names(rule.expression))
                    for name, rule in data.expansion_rules.items()
                },
            }
            for sentence in data.sentences:
                samples = sample_expression(
                    _use_slot_names(sentence.expression),
                    expansion_rules=rules,
                    expand_lists=False,
                )
                for sample in islice(samples, 1024):
                    match = _match_action_spacing(text, sample)
                    if match is None:
                        continue
                    corrected, slots = match
                    found = ActionSpacingCandidate(
                        corrected, intent_data.name, sentence.text, slots, data.slots
                    )
                    # Reject different edits, intents or fixed values for the same slots.
                    # Related file: conversation.py.
                    for candidate in candidates:
                        if (
                            candidate.text != found.text or candidate.intent != found.intent
                            or (candidate.slots == found.slots and candidate.fixed_slots != found.fixed_slots)
                        ):
                            return [], "ambiguous_action_spacing", [
                                {
                                    "corrected_text": item.text,
                                    "intent": item.intent,
                                    "template": item.template,
                                    "slots": item.slots,
                                    "fixed_slots": item.fixed_slots,
                                }
                                for item in (candidate, found)
                            ]
                    if found not in candidates:
                        candidates.append(found)
    return candidates, "candidate" if candidates else "no_action_spacing_match", []


def _match_action_spacing(text: str, sample: str) -> tuple[str, dict[str, str]] | None:
    """Restore spacing inside and between literal words."""
    pattern = []
    replacements: list[str] = []
    slot_names: list[str] = []
    parts = _TEMPLATE_TOKEN.findall(sample.strip())
    for index, part in enumerate(parts):
        if part.startswith("{") and part.endswith("}"):
            pattern.append(f"(?P<s{len(slot_names)}>.+?)")
            slot_names.append(part[1:-1])
        elif part.isspace():
            if _HANGUL_WORD.fullmatch(parts[index - 1]) and _HANGUL_WORD.fullmatch(parts[index + 1]):
                pattern.append(rf"(?P<w{len(replacements)}>[ \t]*)")
                replacements.append(" ")
            else:
                pattern.append(r"\s+")
        elif len(part) > 1:
            word = r"[ \t]*".join(part)
            pattern.append(f"(?P<w{len(replacements)}>{word})")
            replacements.append(part)
        else:
            pattern.append(re.escape(part))
    if not replacements or len(slot_names) > 4 or len(set(slot_names)) != len(slot_names):
        return None
    match = re.fullmatch("".join(pattern), text, re.IGNORECASE)
    if match is None:
        return None
    corrected = text
    for index in reversed(range(len(replacements))):
        start, end = match.span(f"w{index}")
        replacement = replacements[index]
        if replacement != " " or start == end:
            corrected = corrected[:start] + replacement + corrected[end:]
    if corrected == text:
        return None
    return corrected, {
        name: match[f"s{index}"].strip() for index, name in enumerate(slot_names)
    }


def spacing_candidate(
    text: str, targets: list[Target]
) -> tuple[str, str | None, str | None, str]:
    """Return the candidate, expected entity and intent, and decision reason."""
    command = _SPACING_COMMAND.fullmatch(text.strip())
    if command is None:
        return text, None, None, "unsupported_shape"
    name, verb, ending = command.groups()
    compact_name = "".join(name.split())
    matches: dict[str, str] = {}
    for target in targets:
        if target.kind != "name":
            continue
        for label in target.labels:
            if isinstance(label, str) and "".join(label.split()) == compact_name:
                if target.identity not in matches or label == name:
                    matches[target.identity] = label
    if len(matches) > 1:
        return text, None, None, "ambiguous_name"
    if not matches:
        return text, None, None, "no_exact_name"
    entity_id, label = next(iter(matches.items()))
    original = text.strip()
    candidate = f"{label} {verb}{ending or ''}"
    expected = "HassTurnOff" if verb in ("꺼", "닫아") else "HassTurnOn"
    return candidate, entity_id, expected, "candidate" if candidate != original else "unchanged"


@dataclass(frozen=True)
class Target:
    """Group all labels for one area or entity under one identity."""

    kind: str
    identity: str
    labels: tuple[str, ...]
    domains: frozenset[str] = frozenset()
    has_temperature: bool = False
    area_id: str | None = None
    floor_id: str | None = None


@dataclass(frozen=True)
class Correction:
    """Keep the candidate separate from metadata sent to Assist traces."""

    details: dict[str, object]
    candidate: str | None = None


# Rank only the area span identified by HA. Related file: conversation.py.
def area_candidate(
    text: str, unmatched: str, targets: list[Target], threshold: int, *,
    allow_exact: bool = False,
) -> tuple[Correction, Target | None]:
    """Return a single area replacement and the ranking diagnostics."""
    spans = list(re.finditer(re.escape(unmatched.strip()), text, re.IGNORECASE))
    if not unmatched.strip() or len(spans) != 1:
        return Correction({"reason": "area_span_unclear"}), None
    normalized = _normalized(unmatched)
    ranked = []
    for target in targets:
        labels = [label for label in target.labels if isinstance(label, str) and label.strip()]
        if labels:
            score = max(_score(normalized, _normalized(label)) for label in labels)
            ranked.append((score, target))
    ranked.sort(key=lambda item: item[0], reverse=True)
    top = ranked[0][0] if ranked else 0
    runner_up = ranked[1][0] if len(ranked) > 1 else 0
    minimum = threshold
    eligible = sum(score >= minimum for score, _ in ranked)
    details = {
        "kind": "area",
        "input": unmatched,
        "candidates": [
            {"name": target.labels[0], "score": score}
            for score, target in ranked[:3]
        ],
        "candidate_count": len(ranked),
        "top": top,
        "runner_up": runner_up,
        "threshold": minimum,
        "eligible_count": eligible,
    }
    if not eligible:
        return Correction({**details, "reason": "below_threshold" if ranked else "no_candidates"}), None
    if eligible != 1:
        return Correction({**details, "reason": "ambiguous_target"}), None
    if top == 100:
        if allow_exact:
            return Correction({**details, "reason": "exact_target"}, text), ranked[0][1]
        return Correction({**details, "reason": "exact_target"}), None
    target = ranked[0][1]
    start, end = spans[0].span()
    candidate = text[:start] + target.labels[0] + text[end:]
    return Correction({**details, "reason": "eligible"}, candidate), target


def _normalized(text: str) -> str:
    return unicodedata.normalize("NFD", "".join(text.casefold().split()))


def _score(left: str, right: str) -> int:
    """Compute normalized edit similarity over decomposed Hangul."""
    width = max(len(left), len(right))
    if not width:
        return 100
    row = list(range(len(right) + 1))
    for index, left_char in enumerate(left, 1):
        next_row = [index]
        for column, right_char in enumerate(right, 1):
            next_row.append(
                min(row[column] + 1, next_row[-1] + 1, row[column - 1] + (left_char != right_char))
            )
        row = next_row
    return 100 * (width - row[-1]) // width


# Build a local-only candidate and safe trace metadata. Related file: conversation.py.
def name_slot_candidate(
    text: str, unmatched: str, targets: list[Target], threshold: int, *, allow_exact: bool = False
) -> Correction:
    """Rank exposed entity names for a single unresolved query slot."""
    name = unmatched.strip()
    if not name:
        return Correction({"reason": "name_span_unclear"})
    spans = list(re.finditer(re.escape(name), text, re.IGNORECASE))
    if len(spans) != 1:
        return Correction({"reason": "name_span_unclear"})
    ranked: list[tuple[int, Target, str]] = []
    for target in targets:
        if target.kind != "name":
            continue
        labels = [label for label in target.labels if isinstance(label, str) and label.strip()]
        if not labels:
            continue
        label = max(labels, key=lambda value: _score(_normalized(name), _normalized(value)))
        ranked.append((_score(_normalized(name), _normalized(label)), target, label))
    ranked.sort(key=lambda item: item[0], reverse=True)
    top = ranked[0][0] if ranked else 0
    runner_up = ranked[1][0] if len(ranked) > 1 else 0
    details: dict[str, object] = {
        "kind": "name", "input": name, "top": top, "runner_up": runner_up,
        "threshold": threshold, "candidates": len(ranked),
        "top_candidates": [{"name": label, "score": score} for score, _, label in ranked[:3]],
    }
    if not ranked or top < threshold:
        return Correction({**details, "reason": "below_threshold" if ranked else "no_candidates"})
    if top - runner_up < _MIN_GAP:
        return Correction({**details, "reason": "ambiguous_target"})
    if top == 100 and not allow_exact:
        return Correction({**details, "reason": "exact_target"})
    _, target, label = ranked[0]
    start, end = spans[0].span()
    return Correction(
        {**details, "reason": "eligible", "decision": "candidate_only",
         "candidate_entity_id": target.identity},
        text[:start] + label + text[end:],
    )
