"""Rank Korean target names without running an intent.

Related files: conversation.py, settings.py.
"""

from dataclasses import dataclass, replace
from itertools import islice
import re
import unicodedata

from hassil import Expression, Group, Intents, ListReference, sample_expression

_ACTION = re.compile(r"(?P<target>.+?)\s+(?:켜|꺼|열어|닫아)(?:\s*(?:줘|주세요))?$")
_LIGHT = re.compile(r"(?:(?P<area>.+?)\s+)?(?:불|등|전등|조명)$")
_COMPOUND = re.compile(r"[\d,;!?]|(?:^|\s)(?:말고|말아|않게|않고|그리고|또는|전부|모두)(?:\s|$)")
_MIN_GAP = 5

# Normalize name and action spacing together. Related file: conversation.py.
_SPACING_COMMAND = re.compile(
    r"(?P<name>.+?)\s+(?P<verb>켜|꺼|열어|닫아|틀어)(?:[ \t]*(?P<ending>줘|주세요))?"
)

# Build one exact state query for an exposed entity. Related file: conversation.py.
_STATE_QUESTION = re.compile(r"(?P<name>.+?)\s+어때(?:요)?[?？.!。]?$")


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

# Relax spaces inside literal Hangul words only. Related file: conversation.py.
_TEMPLATE_TOKEN = re.compile(r"\{[^{}]+\}|[가-힣]{2,}|\s+|.", re.DOTALL)


@dataclass(frozen=True)
class ActionSpacingCandidate:
    text: str
    intent: str
    template: str | None
    slots: dict[str, str]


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
) -> tuple[ActionSpacingCandidate | None, str, list[dict[str, object]]]:
    """Find one correction using the loaded sentence templates."""
    text = text.strip()
    if len(text) > 100 or not re.search(r"[가-힣][ \t]+[가-힣]", text):
        return None, "unsupported_shape", []

    candidate = None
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
                        corrected, intent_data.name, sentence.text, slots
                    )
                    if candidate is not None and candidate != found:
                        if (
                            candidate.text != found.text
                            or candidate.intent != found.intent
                            or candidate.slots != found.slots
                        ):
                            # Record the first distinct interpretations. Related file: conversation.py.
                            return None, "ambiguous_action_spacing", [
                                {
                                    "corrected_text": item.text,
                                    "intent": item.intent,
                                    "template": item.template,
                                    "slots": item.slots,
                                }
                                for item in (candidate, found)
                            ]
                        continue
                    candidate = found
    return candidate, "candidate" if candidate else "no_action_spacing_match", []


def _match_action_spacing(text: str, sample: str) -> tuple[str, dict[str, str]] | None:
    """Capture slots verbatim and join split words in the literal template."""
    pattern = []
    words = []
    slot_names: list[str] = []
    for part in _TEMPLATE_TOKEN.findall(sample.strip()):
        if part.startswith("{") and part.endswith("}"):
            pattern.append(f"(?P<s{len(slot_names)}>.+?)")
            slot_names.append(part[1:-1])
        elif part.isspace():
            pattern.append(r"\s+")
        elif len(part) > 1:
            word = r"[ \t]*".join(part)
            pattern.append(f"(?P<w{len(words)}>{word})")
            words.append(part)
        else:
            pattern.append(re.escape(part))
    if not words or len(slot_names) > 4 or len(set(slot_names)) != len(slot_names):
        return None
    match = re.fullmatch("".join(pattern), text, re.IGNORECASE)
    if match is None:
        return None
    corrected = text
    for index in reversed(range(len(words))):
        start, end = match.span(f"w{index}")
        corrected = corrected[:start] + "".join(text[start:end].split()) + corrected[end:]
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


@dataclass(frozen=True)
class Correction:
    """Keep the candidate separate from metadata sent to Assist traces."""

    details: dict[str, object]
    candidate: str | None = None


# Rank only the area span identified by HA. Related file: conversation.py.
def area_candidate(
    text: str, unmatched: str, targets: list[Target], threshold: int, *, query: bool,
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


def evaluate(
    text: str,
    targets: list[Target],
    enabled: set[str],
    threshold: int,
    *,
    area_threshold: int | None = None,
) -> Correction:
    """Replace only the target span when one candidate clears both score limits."""
    text = text.strip()
    if len(text) > 100 or _COMPOUND.search(text):
        return Correction({"decision": "skipped", "reason": "unsupported_shape"})
    if not (command := _ACTION.fullmatch(text)):
        return Correction({"decision": "skipped", "reason": "action_unclear"})

    target_text = command["target"]
    start, end = command.span("target")
    kind_filter = None
    # Preserve the full spoken name when ranking entity-only targets first.
    # Related file: conversation.py.
    if any(target.kind == "area" for target in targets) and (light := _LIGHT.fullmatch(target_text)):
        if not light["area"]:
            return Correction({"decision": "skipped", "reason": "intent_area_context"})
        target_text = light["area"]
        end = start + light.end("area")
        kind_filter = "area"
    input_text = target_text
    target_text = _normalized(target_text)

    scores: dict[tuple[str, str], tuple[int, str]] = {}
    for target in targets:
        if kind_filter and target.kind != kind_filter:
            continue
        for label in target.labels:
            # Only text can be normalized. Related file: conversation.py.
            if not isinstance(label, str):
                continue
            normalized = _normalized(label)
            if not normalized or normalized == target_text:
                if normalized:
                    return Correction({"decision": "skipped", "reason": "exact_target"})
                continue
            key = (target.kind, target.identity)
            score = _score(target_text, normalized)
            if key not in scores or score > scores[key][0]:
                scores[key] = (score, label)

    if not scores:
        return Correction({"decision": "skipped", "reason": "no_candidates"})
    ranked = sorted(scores.items(), key=lambda item: item[1][0], reverse=True)
    (kind, identity), (top, label) = ranked[0]
    if kind == "area" and area_threshold is not None:
        threshold = area_threshold
    runner_up = ranked[1][1][0] if len(ranked) > 1 else 0
    reason = "eligible"
    if kind not in enabled:
        reason = "category_disabled"
    elif top < threshold:
        reason = "below_threshold"
    elif top - runner_up < _MIN_GAP:
        reason = "ambiguous_target"
    details = {
        "decision": "candidate_only" if reason == "eligible" else "skipped",
        "reason": reason,
        "kind": kind,
        "candidate_entity_id": identity if kind == "name" else None,
        "candidates": len(ranked),
        "input": input_text,
        "top_candidates": [
            {"name": candidate_label, "score": score}
            for _, (score, candidate_label) in ranked[:3]
        ],
        "top": top,
        "runner_up": runner_up,
        "threshold": threshold,
    }
    candidate = text[:start] + label + text[end:] if reason == "eligible" else None
    return Correction(details, candidate)
