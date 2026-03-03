"""Phase 6 — Unit tests for RFC 2119 modality classifier.

Validates that every RFC 2119 normative keyword is correctly mapped to the
expected modality label, that word-boundary anchoring prevents false positives,
and that the companion helpers (confidence, priority) return consistent values.
"""

import pytest
from shieldcraft.services.spec.modality import (
    classify_modality,
    modality_to_confidence,
    modality_to_priority,
)

# ---------------------------------------------------------------------------
# MUST
# ---------------------------------------------------------------------------
MUST_CASES = [
    "The system MUST store all events.",
    "The component must validate the input before processing.",
    "The service MUST emit a metric for each request.",
    "Implementations must record a hash for every write.",
]

@pytest.mark.parametrize("text", MUST_CASES)
def test_must_classified_correctly(text):
    assert classify_modality(text) == "MUST"


# ---------------------------------------------------------------------------
# MUST_NOT  (higher priority than MUST — must not shadow must)
# ---------------------------------------------------------------------------
MUST_NOT_CASES = [
    "The system MUST NOT store plaintext keys.",
    "The component must never log credentials.",
    "The service MUST NEVER expose internal stack traces.",
    "Implementations must not retain data beyond the retention window.",
    "The system MUST REFUSE unauthenticated requests.",
    "The system MUST REJECT tokens that are expired.",
]

@pytest.mark.parametrize("text", MUST_NOT_CASES)
def test_must_not_classified_correctly(text):
    assert classify_modality(text) == "MUST_NOT"


# ---------------------------------------------------------------------------
# SHOULD
# ---------------------------------------------------------------------------
SHOULD_CASES = [
    "The system SHOULD emit a health-check metric every 30 s.",
    "The component should implement exponential back-off.",
]

@pytest.mark.parametrize("text", SHOULD_CASES)
def test_should_classified_correctly(text):
    assert classify_modality(text) == "SHOULD"


# ---------------------------------------------------------------------------
# SHOULD_NOT
# ---------------------------------------------------------------------------
SHOULD_NOT_CASES = [
    "The service SHOULD NOT buffer more than 1 000 events.",
    "The component should not silently drop errors.",
]

@pytest.mark.parametrize("text", SHOULD_NOT_CASES)
def test_should_not_classified_correctly(text):
    assert classify_modality(text) == "SHOULD_NOT"


# ---------------------------------------------------------------------------
# MAY
# ---------------------------------------------------------------------------
MAY_CASES = [
    "The system MAY cache the result for up to 60 s.",
    "Implementations may expose a debug endpoint behind a feature flag.",
]

@pytest.mark.parametrize("text", MAY_CASES)
def test_may_classified_correctly(text):
    assert classify_modality(text) == "MAY"


# ---------------------------------------------------------------------------
# NONE  (no normative keyword)
# ---------------------------------------------------------------------------
NONE_CASES = [
    "The system stores events in a database.",
    "All timestamps are in UTC.",
    "This section describes the data model.",
    "",
]

@pytest.mark.parametrize("text", NONE_CASES)
def test_none_classified_correctly(text):
    assert classify_modality(text) == "NONE"


# ---------------------------------------------------------------------------
# Word-boundary: sub-word occurrences must NOT match
# ---------------------------------------------------------------------------
def test_must_word_boundary_no_false_positive():
    # "customer" contains "must" as a substring — must not trigger MUST
    result = classify_modality("A customer record is stored per user.")
    assert result == "NONE"


def test_should_word_boundary_no_false_positive():
    # "shouldered" contains "should" — must not trigger SHOULD
    result = classify_modality("The weight shouldered by the system is small.")
    assert result == "NONE"


# ---------------------------------------------------------------------------
# Precedence: MUST_NOT takes priority over MUST
# ---------------------------------------------------------------------------
def test_must_not_beats_must_in_same_sentence():
    result = classify_modality("The service MUST process events but MUST NOT expose raw payloads.")
    assert result == "MUST_NOT"


# ---------------------------------------------------------------------------
# Companion helpers
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("modality, expected_conf", [
    ("MUST", "high"),
    ("MUST_NOT", "high"),
    ("SHOULD", "medium"),
    ("SHOULD_NOT", "medium"),
    ("MAY", "low"),
    ("NONE", "low"),
])
def test_modality_to_confidence(modality, expected_conf):
    assert modality_to_confidence(modality) == expected_conf


@pytest.mark.parametrize("modality, expected_prio", [
    ("MUST", "P0"),
    ("MUST_NOT", "P0"),
    ("SHOULD", "P1"),
    ("SHOULD_NOT", "P1"),
    ("MAY", "P2"),
    ("NONE", "P2"),
])
def test_modality_to_priority(modality, expected_prio):
    assert modality_to_priority(modality) == expected_prio
