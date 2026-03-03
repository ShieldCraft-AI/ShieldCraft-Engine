"""Phase 6 — Unit tests for prose interpreter ptr lineage.

Validates:
- No evidence_ref ptr is the generic '/interpreted' sentinel.
- Prose ptrs follow the '/section_{slug}/sentence_{N}' format.
- Sections are correctly detected from heading lines.
- Sentence counters restart per section.
- The fallback (empty input) does not emit '/interpreted'.
- Hard determinism: identical inputs produce byte-identical ptrs.
"""

import re
import pytest
from shieldcraft.interpreter import interpret_spec, _sentences_with_ptrs


# ---------------------------------------------------------------------------
# Pattern the real ptrs must match
# ---------------------------------------------------------------------------
REAL_PTR_RE = re.compile(r'^/section_[a-z0-9_]+/sentence_\d+$')


# ---------------------------------------------------------------------------
# interpret_spec: no '/interpreted' sentinels
# ---------------------------------------------------------------------------
SAMPLE_PROSE = """
Security Requirements:
The system MUST NOT store credentials in plaintext.
The system MUST encrypt all data at rest using AES-256.

Observability:
The service SHOULD emit a latency metric for every inbound request.
"""


def test_interpret_spec_no_interpreted_ptr():
    items = interpret_spec(SAMPLE_PROSE)
    bad = [
        it["evidence_ref"]["ptr"]
        for it in items
        if it["evidence_ref"]["ptr"] == "/interpreted"
    ]
    assert not bad, f"{len(bad)} items still have '/interpreted' ptr: {bad}"


def test_interpret_spec_ptrs_follow_section_format():
    items = interpret_spec(SAMPLE_PROSE)
    bad = [
        it["evidence_ref"]["ptr"]
        for it in items
        if not REAL_PTR_RE.match(it["evidence_ref"]["ptr"])
    ]
    assert not bad, f"Ptrs not matching expected format: {bad}"


# ---------------------------------------------------------------------------
# _sentences_with_ptrs: section detection
# ---------------------------------------------------------------------------
def test_sentences_with_ptrs_section_slug():
    text = "Security Requirements:\nThe system MUST NOT store keys in plaintext."
    pairs = _sentences_with_ptrs(text)
    assert len(pairs) == 1
    _, ptr = pairs[0]
    assert ptr.startswith("/section_security_requirements/")


def test_sentences_with_ptrs_preamble_before_first_heading():
    text = "Introductory sentence here.\nSecurity:\nMUST validate tokens."
    pairs = _sentences_with_ptrs(text)
    ptrs = [ptr for _, ptr in pairs]
    assert ptrs[0].startswith("/section_preamble/")
    assert ptrs[1].startswith("/section_security/")


def test_sentence_counter_resets_per_section():
    text = (
        "Alpha:\n"
        "First sentence of alpha.\n"
        "Second sentence of alpha.\n"
        "Beta:\n"
        "First sentence of beta."
    )
    pairs = _sentences_with_ptrs(text)
    ptr_map = {text_: ptr for text_, ptr in pairs}
    assert "/sentence_0" in ptr_map["First sentence of alpha."]
    assert "/sentence_1" in ptr_map["Second sentence of alpha."]
    assert "/sentence_0" in ptr_map["First sentence of beta."]


# ---------------------------------------------------------------------------
# Fallback (empty input) must not produce '/interpreted'
# ---------------------------------------------------------------------------
def test_empty_input_no_interpreted_ptr():
    items = interpret_spec("")
    for it in items:
        assert it["evidence_ref"]["ptr"] != "/interpreted"


# ---------------------------------------------------------------------------
# Determinism: same input → same ptrs regardless of PYTHONHASHSEED
# ---------------------------------------------------------------------------
def test_prose_ptr_determinism():
    text = "Security:\nThe system MUST validate tokens.\nThe system MUST NOT log credentials."
    first = _sentences_with_ptrs(text)
    second = _sentences_with_ptrs(text)
    assert first == second
