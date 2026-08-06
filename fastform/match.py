"""Match prepared answers to a form's questions by text, never by position.

Position matching breaks the moment a question is added or reordered. Text
matching degrades gracefully: a near miss still scores, and the score is what
decides whether firing is safe or the operator has to look.
"""

import difflib
import re
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from fastform.parse import BLOCKER_TYPES, CHOICE_TYPES, FormSpec, Question

DEFAULT_BANK_PATH = Path(__file__).resolve().parent.parent / "config" / "answers.toml"

#: Below this, a fuzzy hit is treated as no match at all.
FUZZY_FLOOR = 0.6

_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)


@dataclass
class FilledForm:
    pairs: list[tuple[str, str]] = field(default_factory=list)
    gaps: list[Question] = field(default_factory=list)
    blockers: list[Question] = field(default_factory=list)
    confidence: float = 1.0


def load_bank(path: Path | None = None) -> list[dict]:
    path = path or DEFAULT_BANK_PATH
    with path.open("rb") as fh:
        return tomllib.load(fh).get("answer", [])


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = _PUNCT_RE.sub(" ", text)
    return " ".join(text.split())


def score_question(question: Question, entry: dict) -> float:
    """How well does this bank entry match this question? 0.0 means no match."""
    pattern = entry.get("regex")
    if pattern and re.search(pattern, question.text, re.IGNORECASE):
        return 1.0

    target = normalize(question.text)
    target_tokens = set(target.split())
    best = 0.0

    for phrase in entry.get("match", []):
        candidate = normalize(phrase)
        if not candidate:
            continue
        if candidate == target:
            best = max(best, 0.95)
            continue
        if set(candidate.split()) <= target_tokens:
            best = max(best, 0.8)
            continue
        ratio = difflib.SequenceMatcher(None, candidate, target).ratio()
        if ratio >= FUZZY_FLOOR:
            best = max(best, ratio)

    return best


def _resolve_choice(value: str, options: list[str]) -> str | None:
    """A choice answer must be one of the offered options, or it will be rejected."""
    if not options:
        return value
    normalized = {normalize(o): o for o in options}
    return normalized.get(normalize(value))


def fill(spec: FormSpec, bank: list[dict]) -> FilledForm:
    filled = FilledForm()
    scores: list[float] = []

    for question in spec.questions:
        if question.type in BLOCKER_TYPES:
            filled.blockers.append(question)
            continue

        best_score, best_value = 0.0, None
        for entry in bank:
            score = score_question(question, entry)
            if score > best_score:
                best_score, best_value = score, entry["value"]

        if best_value is not None and question.type in CHOICE_TYPES:
            best_value = _resolve_choice(best_value, question.options)
            if best_value is None:
                best_score = 0.0

        if best_value is not None and best_score > 0.0:
            filled.pairs.append((question.entry_id, best_value))
            if question.required:
                scores.append(best_score)
        elif question.required:
            filled.gaps.append(question)
            scores.append(0.0)

    filled.confidence = min(scores) if scores else 1.0
    return filled
