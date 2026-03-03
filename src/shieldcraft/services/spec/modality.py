"""RFC 2119 normative weight classifier.

Contract:
- ``classify_modality(text)`` is a pure function: identical input always
  produces identical output regardless of Python hash seed, platform, or
  runtime state.
- Only stdlib ``re`` is used — zero external dependencies.
- Precedence: MUST_NOT > MUST > SHOULD_NOT > SHOULD > MAY > NONE.
  (A sentence with both MUST and SHOULD resolves to MUST.)
"""
from __future__ import annotations

import re
from typing import Literal

# ---------------------------------------------------------------------------
# Compiled patterns — defined at module load so compile cost is paid once and
# the compiled objects are safely shared (re objects are thread-safe).
# Order inside each tier determines which variant is matched first; MUST_NOT
# must come before MUST so the two-word phrase is consumed before the one-word
# phrase can match.
# ---------------------------------------------------------------------------

_MUST_NOT = re.compile(
    r"\b(must\s+not|shall\s+not|must\s+never|required\s+not\s+to)\b",
    re.IGNORECASE,
)
_MUST = re.compile(
    r"\b(must|shall|required|requires)\b",
    re.IGNORECASE,
)
_SHOULD_NOT = re.compile(
    r"\b(should\s+not|not\s+recommended|ought\s+not)\b",
    re.IGNORECASE,
)
_SHOULD = re.compile(
    r"\b(should|recommended|ought\s+to)\b",
    re.IGNORECASE,
)
_MAY = re.compile(
    r"\b(may|optional|optionally)\b",
    re.IGNORECASE,
)
_NEVER = re.compile(r"\bnever\b", re.IGNORECASE)
_REFUSE = re.compile(r"\b(refuse|refused|refuses|reject|rejected|rejects)\b", re.IGNORECASE)

ModalityLiteral = Literal["MUST", "MUST_NOT", "SHOULD", "SHOULD_NOT", "MAY", "NONE"]


def classify_modality(text: str) -> ModalityLiteral:
    """Return the strongest RFC 2119 normative weight present in *text*.

    Precedence (highest → lowest):
        MUST_NOT  — "must not", "shall not", "must never", "never"
        MUST      — "must", "shall", "required", "requires"
        SHOULD_NOT — "should not", "not recommended"
        SHOULD    — "should", "recommended"
        MAY       — "may", "optional"
        NONE      — no normative keyword found
    """
    if not text:
        return "NONE"

    # NEVER and REFUSE both resolve to MUST_NOT semantics
    if _MUST_NOT.search(text) or _NEVER.search(text) or _REFUSE.search(text):
        return "MUST_NOT"
    if _MUST.search(text):
        return "MUST"
    if _SHOULD_NOT.search(text):
        return "SHOULD_NOT"
    if _SHOULD.search(text):
        return "SHOULD"
    if _MAY.search(text):
        return "MAY"
    return "NONE"


def modality_to_confidence(modality: ModalityLiteral) -> str:
    """Map an RFC 2119 modality to a checklist confidence level."""
    return {
        "MUST": "high",
        "MUST_NOT": "high",
        "SHOULD_NOT": "medium",
        "SHOULD": "medium",
        "MAY": "low",
        "NONE": "low",
    }.get(modality, "low")


def modality_to_priority(modality: ModalityLiteral) -> str:
    """Map an RFC 2119 modality to a checklist priority tier."""
    return {
        "MUST": "P0",
        "MUST_NOT": "P0",
        "SHOULD_NOT": "P1",
        "SHOULD": "P1",
        "MAY": "P2",
        "NONE": "P2",
    }.get(modality, "P2")
