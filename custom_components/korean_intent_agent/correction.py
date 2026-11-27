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


@dataclass(frozen=True)
class Target:
    """Group all labels for one area or entity under one identity."""

    kind: str
    identity: str
    labels: tuple[str, ...]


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


def evaluate(
    text: str, targets: list[Target], enabled: set[str], threshold: int
) -> dict[str, str | int]:
    """Return diagnostic metadata without including utterances or target identities."""
    text = text.strip()
    if len(text) > 100 or _COMPOUND.search(text):
        return {"decision": "skipped", "reason": "unsupported_shape"}
    if not (command := _ACTION.fullmatch(text)):
        return {"decision": "skipped", "reason": "action_unclear"}

    target_text = command["target"]
    kind_filter = None
    if light := _LIGHT.fullmatch(target_text):
        if not light["area"]:
            return {"decision": "skipped", "reason": "intent_area_context"}
        target_text = light["area"]
        kind_filter = "area"
    target_text = _normalized(target_text)

    scores: dict[tuple[str, str], int] = {}
    for target in targets:
        if kind_filter and target.kind != kind_filter:
            continue
        for label in target.labels:
            normalized = _normalized(label)
            if not normalized or normalized == target_text:
                if normalized:
                    return {"decision": "skipped", "reason": "exact_target"}
                continue
            key = (target.kind, target.identity)
            scores[key] = max(scores.get(key, 0), _score(target_text, normalized))

    if not scores:
        return {"decision": "skipped", "reason": "no_candidates"}
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    (kind, _), top = ranked[0]
    runner_up = ranked[1][1] if len(ranked) > 1 else 0
    reason = "eligible"
    if kind not in enabled:
        reason = "category_disabled"
    elif top < threshold:
        reason = "below_threshold"
    elif top - runner_up < _MIN_GAP:
        reason = "ambiguous_target"
    return {
        "decision": "candidate_only" if reason == "eligible" else "skipped",
        "reason": reason,
        "kind": kind,
        "candidates": len(ranked),
        "top": top,
        "runner_up": runner_up,
        "threshold": threshold,
    }
