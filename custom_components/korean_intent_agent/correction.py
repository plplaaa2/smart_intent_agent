"""Rank Korean target names without running an intent.

Related files: conversation.py, settings.py.
"""

from dataclasses import dataclass
import re
import unicodedata

_ACTION = re.compile(r"(?P<target>.+?)\s+(?:켜|꺼|열어|닫아)(?:\s*(?:줘|주세요))?$")
_LIGHT = re.compile(r"(?:(?P<area>.+?)\s+)?(?:불|등|전등|조명)$")
_COMPOUND = re.compile(r"[\d,;!?]|(?:^|\s)(?:말고|말아|않게|않고|그리고|또는|전부|모두)(?:\s|$)")
_MIN_GAP = 5

# Build one spacing candidate from exposed names. Related file: conversation.py.
_SPACING_COMMAND = re.compile(
    r"(?P<name>.+?)\s+(?P<verb>켜|꺼|열어|닫아|틀어)(?:[ \t]*(?P<ending>줘|주세요))?"
)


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
    candidate = f"{label} {verb}{ending or ''}"
    expected = "HassTurnOff" if verb in ("꺼", "닫아") else "HassTurnOn"
    return candidate, entity_id, expected, "candidate" if candidate != text else "unchanged"


@dataclass(frozen=True)
class Target:
    """Group all labels for one area or entity under one identity."""

    kind: str
    identity: str
    labels: tuple[str, ...]
    domains: frozenset[str] = frozenset()
    has_temperature: bool = False


@dataclass(frozen=True)
class Correction:
    """Keep the candidate separate from metadata sent to Assist traces."""

    details: dict[str, str | int]
    candidate: str | None = None


# Rank only the area span identified by HA. Related file: conversation.py.
def area_candidate(
    text: str, unmatched: str, targets: list[Target], threshold: int, *, query: bool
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
    minimum = 70 if query else threshold
    eligible = sum(score >= minimum for score, _ in ranked)
    details = {
        "kind": "area",
        "top": top,
        "runner_up": runner_up,
        "threshold": minimum,
        "eligible_count": eligible,
    }
    if not eligible:
        return Correction({**details, "reason": "below_threshold" if ranked else "no_candidates"}), None
    if (query and eligible != 1) or (not query and top - runner_up < _MIN_GAP):
        return Correction({**details, "reason": "ambiguous_target"}), None
    if top == 100:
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
def evaluate(
    text: str, targets: list[Target], enabled: set[str], threshold: int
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
    if light := _LIGHT.fullmatch(target_text):
        if not light["area"]:
            return Correction({"decision": "skipped", "reason": "intent_area_context"})
        target_text = light["area"]
        end = start + light.end("area")
        kind_filter = "area"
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
    (kind, _), (top, label) = ranked[0]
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
        "candidates": len(ranked),
        "top": top,
        "runner_up": runner_up,
        "threshold": threshold,
    }
    candidate = text[:start] + label + text[end:] if reason == "eligible" else None
    return Correction(details, candidate)
