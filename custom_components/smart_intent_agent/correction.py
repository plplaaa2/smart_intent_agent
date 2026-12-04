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


def normalize_query_ending(text: str) -> str:
    """Return a standard read-only question ending when its meaning is clear."""
    ending = _QUERY_ENDING.search(text)
    if ending is None:
        return text
    prefix = text[:ending.start()]
    if ending.group() == "아니" and not _KNOW_QUERY.search(prefix):
        return text
    return prefix + _QUERY_ENDINGS[ending.group()] + text[ending.end():]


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
