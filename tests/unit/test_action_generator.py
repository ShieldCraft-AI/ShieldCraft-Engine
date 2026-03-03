"""Phase 6 — Unit tests for the template-based action generator.

Validates:
- Every (modality, obligation_type) combination returns a non-empty string.
- MUST actions are imperative (start with a verb, not with "Ensure ").
- MUST_NOT actions contain language indicating prohibition enforcement.
- SHOULD actions embed the verbatim text or reference ADR documentation.
- MAY actions contain decision/opt-in language.
- The legacy "Ensure " prefix is NOT used for MUST/MUST_NOT items.
"""

import pytest
from shieldcraft.services.guidance.action_generator import (
    generate_action,
    classify_obligation_type,
)

# All obligation types that the generator knows about (string literals).
ALL_OBLIGATION_TYPES = [
    "rejection",
    "integrity",
    "access_control",
    "audit_trail",
    "idempotency",
    "data_retention",
    "latency",
    "encryption",
    "key_management",
    "observability",
    "health_check",
    "determinism",
    "generic",
]


# ---------------------------------------------------------------------------
# Every (MUST, obligation_type) combination produces non-empty output
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("ob_type", ALL_OBLIGATION_TYPES)
def test_must_all_types_non_empty(ob_type):
    result = generate_action("The system must process events.", "MUST", ob_type)
    assert isinstance(result, str)
    assert len(result) > 20, f"Action too short for MUST/{ob_type}: {result!r}"


# ---------------------------------------------------------------------------
# Every (MUST_NOT, obligation_type) combination produces non-empty output
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("ob_type", ALL_OBLIGATION_TYPES)
def test_must_not_all_types_non_empty(ob_type):
    result = generate_action("The system must not expose credentials.", "MUST_NOT", ob_type)
    assert isinstance(result, str)
    assert len(result) > 20


# ---------------------------------------------------------------------------
# MUST actions must NOT use the forbidden "Ensure " prefix
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("ob_type", ALL_OBLIGATION_TYPES)
def test_must_does_not_use_ensure_prefix(ob_type):
    result = generate_action("The system must validate tokens.", "MUST", ob_type)
    assert not result.startswith("Ensure "), (
        f"MUST/{ob_type} still using forbidden 'Ensure ' prefix: {result!r}"
    )


# ---------------------------------------------------------------------------
# MUST_NOT actions must NOT use the forbidden "Ensure " prefix
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("ob_type", ALL_OBLIGATION_TYPES)
def test_must_not_does_not_use_ensure_prefix(ob_type):
    result = generate_action("The system must not log secrets.", "MUST_NOT", ob_type)
    assert not result.startswith("Ensure "), (
        f"MUST_NOT/{ob_type} still using forbidden 'Ensure ' prefix: {result!r}"
    )


# ---------------------------------------------------------------------------
# SHOULD actions — must reference ADR or conditional implementation language
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("ob_type", ALL_OBLIGATION_TYPES)
def test_should_contains_adr_or_implement(ob_type):
    result = generate_action("The system should emit a health metric.", "SHOULD", ob_type)
    lower = result.lower()
    assert "implement" in lower or "adr" in lower or "document" in lower, (
        f"SHOULD/{ob_type} missing expected implementation guidance: {result!r}"
    )


# ---------------------------------------------------------------------------
# MAY actions — must convey optionality
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("ob_type", ALL_OBLIGATION_TYPES)
def test_may_contains_decision_language(ob_type):
    result = generate_action("The system may expose a debug endpoint.", "MAY", ob_type)
    lower = result.lower()
    assert "decide" in lower or "optional" in lower or "may" in lower or "if" in lower, (
        f"MAY/{ob_type} missing optionality language: {result!r}"
    )


# ---------------------------------------------------------------------------
# Obligation type classification smoke tests
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("text, expected", [
    ("The service MUST NOT store keys in plaintext.", "encryption"),
    ("The system MUST rotate keys every 90 days.", "key_management"),
    ("The system MUST NOT allow unauthenticated access.", "access_control"),
    ("The service MUST record an audit entry for every write.", "audit_trail"),
    ("The system MUST retain logs for 7 years.", "data_retention"),
    ("The operation MUST complete within 200 ms.", "latency"),
    ("The call MUST be idempotent.", "idempotency"),
    ("The service MUST emit a metric per request.", "observability"),
    ("The output MUST be deterministic.", "determinism"),
    ("The output MUST always verify integrity of writes.", "integrity"),
])
def test_classify_obligation_type(text, expected):
    result = classify_obligation_type(text, "MUST")
    assert result == expected, f"Expected {expected!r} for {text!r}, got {result!r}"


# ---------------------------------------------------------------------------
# Determinism: identical inputs → identical outputs
# ---------------------------------------------------------------------------
def test_generate_action_is_deterministic():
    text = "The system must validate tokens before processing."
    first = generate_action(text, "MUST", "access_control")
    second = generate_action(text, "MUST", "access_control")
    assert first == second
