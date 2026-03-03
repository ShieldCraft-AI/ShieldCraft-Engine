"""Phase 6 — Unit tests for the deterministic clause splitter.

Validates:
- Single-obligation sentences are returned unchanged with original ptr.
- Colon-split sentences produce /clause_0, /clause_1 ptr suffixes.
- Coordinate-conjunction sentences ('; and', ', and') are split correctly.
- Empty and whitespace-only input is handled gracefully.
- Split clauses inherit all text without data loss.
"""

from shieldcraft.services.spec.clause_splitter import split_obligations


BASE_PTR = "/requirements/security/item_0"


# ---------------------------------------------------------------------------
# Single-obligation sentences — no split
# ---------------------------------------------------------------------------
def test_single_obligation_unchanged():
    text = "The system MUST store all events."
    result = split_obligations(text, BASE_PTR)
    assert len(result) == 1
    clause, ptr = result[0]
    assert clause == text
    assert ptr == BASE_PTR


def test_empty_string_no_crash():
    result = split_obligations("", BASE_PTR)
    # Must return at least one entry (graceful fallback)
    assert isinstance(result, list)
    assert len(result) >= 1


def test_whitespace_only_no_crash():
    result = split_obligations("   ", BASE_PTR)
    assert isinstance(result, list)


# ---------------------------------------------------------------------------
# Colon-split
# ---------------------------------------------------------------------------
def test_colon_split_two_clauses():
    text = "The system MUST validate inputs: it MUST reject any payload exceeding 1 MB."
    result = split_obligations(text, BASE_PTR)
    assert len(result) == 2
    ptrs = [ptr for _, ptr in result]
    assert ptrs[0].endswith("/clause_0")
    assert ptrs[1].endswith("/clause_1")


def test_colon_split_clauses_contain_content():
    text = "The system MUST validate inputs: it MUST reject oversized payloads."
    result = split_obligations(text, BASE_PTR)
    combined = " ".join(c for c, _ in result)
    # Both fragments must appear in the output
    assert "validate inputs" in combined
    assert "reject oversized payloads" in combined


# ---------------------------------------------------------------------------
# Coordinate-conjunction split
# ---------------------------------------------------------------------------
def test_semicolon_and_split():
    text = "The service MUST emit a metric; and MUST log the event."
    result = split_obligations(text, BASE_PTR)
    assert len(result) == 2
    for _, ptr in result:
        assert "/clause_" in ptr


def test_comma_and_split():
    text = "The system MUST encrypt data at rest, and MUST rotate keys annually."
    result = split_obligations(text, BASE_PTR)
    assert len(result) == 2


# ---------------------------------------------------------------------------
# Ptr suffix uniqueness
# ---------------------------------------------------------------------------
def test_ptr_suffixes_are_unique():
    text = "The system MUST validate inputs: MUST log all writes: MUST reject bad tokens."
    result = split_obligations(text, BASE_PTR)
    ptrs = [ptr for _, ptr in result]
    assert len(ptrs) == len(set(ptrs)), "All ptrs must be unique"


# ---------------------------------------------------------------------------
# Determinism: identical inputs → identical outputs
# ---------------------------------------------------------------------------
def test_deterministic_output():
    text = "The system MUST encrypt data at rest, and MUST rotate keys annually."
    first = split_obligations(text, BASE_PTR)
    second = split_obligations(text, BASE_PTR)
    assert first == second


# ---------------------------------------------------------------------------
# Base ptr preserved when no split point is found
# ---------------------------------------------------------------------------
def test_original_ptr_when_no_split():
    text = "The system MUST store events."
    result = split_obligations(text, BASE_PTR)
    assert result[0][1] == BASE_PTR
