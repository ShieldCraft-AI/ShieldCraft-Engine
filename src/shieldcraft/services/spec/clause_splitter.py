"""Deterministic clause splitter for normative requirement text.

Governance rationale
--------------------
A single sentence that expresses multiple independent obligations is an
atomicity failure in the audit trail.  Each obligation must be independently
verifiable and independently traceable to a unique pointer.  This module
decomposes compound normative sentences before they reach the checklist so
that every checklist item carries exactly one obligation.

Contract
--------
- Pure functions; no state; no external dependencies (stdlib ``re`` only).
- Deterministic: identical input always yields identical output regardless of
  Python hash seed, platform, or runtime environment.
- Graceful: if no split point is found the original text is returned in a
  length-1 list with the ptr unchanged.
- Ptr contract: split clauses receive ``{original_ptr}/clause_{N}`` as their
  ptr (0-indexed).  Single-clause items keep the original ptr unmodified.
"""
from __future__ import annotations

import re
from typing import List, Tuple

# ---------------------------------------------------------------------------
# Modal keyword pattern — used to confirm a split candidate actually contains
# an obligation (don't split non-normative sub-clauses).
# ---------------------------------------------------------------------------
_MODAL_RE = re.compile(
    r"\b(must|shall|should|may|required|requires|never|refuse|refused|reject)\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Pattern: COLON SPLIT
# Matches:  "... MODAL ... : sub-clause with another MODAL ..."
# Example:  "The endpoint MUST be idempotent: submitting the same id MUST
#            return 200, never create a duplicate."
# Strategy: split at the colon; reconstruct implied subject if the right-hand
#           side starts with a gerund/participle (e.g. "submitting…").
# ---------------------------------------------------------------------------
_COLON_RE = re.compile(r":\s+", re.IGNORECASE)

# ---------------------------------------------------------------------------
# Pattern: COORDINATE CONJUNCTION SPLIT
# Matches phrases like:
#   "... MODAL X ; MODAL Y"
#   "... MODAL X , and MODAL Y"
#   "... MODAL X , but MODAL Y"
#   "... MODAL X , nor MODAL Y"
# ---------------------------------------------------------------------------
_COORD_RE = re.compile(r"\s*(?:;\s*|,\s+(?:and|but|nor|or)\s+)", re.IGNORECASE)


def split_obligations(text: str, base_ptr: str = "") -> List[Tuple[str, str]]:
    """Split *text* into a list of (clause_text, ptr) pairs.

    Each pair represents a single, independently auditable obligation.

    Parameters
    ----------
    text:
        The source requirement sentence.
    base_ptr:
        The JSON-pointer path to the source leaf in the spec.  Split clauses
        receive ``base_ptr + "/clause_N"``; unsplit text keeps *base_ptr*.

    Returns
    -------
    List of ``(clause_text, ptr)`` tuples.  Always length ≥ 1.
    """
    if not text or not text.strip():
        return [(text or "", base_ptr)]

    clauses = _split(text)
    if len(clauses) == 1:
        return [(clauses[0], base_ptr)]

    return [(c, f"{base_ptr}/clause_{i}") for i, c in enumerate(clauses)]


# ---------------------------------------------------------------------------
# Internal splitting logic
# ---------------------------------------------------------------------------

def _split(text: str) -> List[str]:
    """Return a list of obligation strings from *text*.

    Applies colon-split first, then coordinate-conjunction split on any
    resulting sub-clauses that are still compound.
    """
    # Step 1: colon split — only when both sides contain a modal keyword
    colon_parts = _try_colon_split(text)
    if colon_parts:
        # Further split each part on coordinators
        result: List[str] = []
        for part in colon_parts:
            result.extend(_try_coord_split(part) or [part])
        return [p.strip() for p in result if p.strip()]

    # Step 2: coordinator split
    coord_parts = _try_coord_split(text)
    if coord_parts:
        return [p.strip() for p in coord_parts if p.strip()]

    return [text.strip()]


def _try_colon_split(text: str) -> List[str] | None:
    """Split at a colon boundary when both sides carry normative weight."""
    match = _COLON_RE.search(text)
    if not match:
        return None

    left = text[: match.start()].strip()
    right = text[match.end() :].strip()

    # Both sides must contain at least one modal keyword for the split to be
    # semantically meaningful.
    if not (_MODAL_RE.search(left) and _MODAL_RE.search(right)):
        return None

    # Reconstruct the implied subject in the right-hand clause when it starts
    # with a gerund/infinitive (e.g. "submitting …", "to store …").
    right = _reconstruct_subject(left, right)

    return [left, right]


def _try_coord_split(text: str) -> List[str] | None:
    """Split at a coordinating conjunction when both sub-clauses are normative."""
    parts = _COORD_RE.split(text)
    if len(parts) < 2:
        return None

    # Each split part must contain a modal keyword — discard splits that
    # produce a non-normative fragment.
    normative_parts = [p.strip() for p in parts if p.strip() and _MODAL_RE.search(p)]
    if len(normative_parts) < 2:
        return None

    # Reconstruct implied subject in parts 1..N
    reconstructed: List[str] = [normative_parts[0]]
    for part in normative_parts[1:]:
        reconstructed.append(_reconstruct_subject(normative_parts[0], part))

    return reconstructed


# ---------------------------------------------------------------------------
# Subject reconstruction heuristic
# ---------------------------------------------------------------------------

# Matches a leading gerund or bare infinitive phrase that indicates the
# subject is omitted: "submitting the same …", "to write …", "writing …"
_GERUND_RE = re.compile(
    r"^(?:to\s+)?[a-z]+ing\b", re.IGNORECASE
)
# Attempts to extract "The <noun>" or "<Noun>" from the start of the left side
_SUBJ_RE = re.compile(
    r"^(?:the\s+)?([A-Z][a-z]+(?:\s+[a-z]+){0,3})\b", re.IGNORECASE
)


def _reconstruct_subject(left: str, right: str) -> str:
    """Prepend the implied subject to *right* if it is missing.

    Only acts when *right* starts with a gerund ("submitting …") which
    signals that the grammatical subject was left implicit.
    """
    if not _GERUND_RE.match(right.strip()):
        return right

    m = _SUBJ_RE.match(left.strip())
    if not m:
        return right

    subject = m.group(0).rstrip()
    # Avoid double-prepending
    if right.lower().startswith(subject.lower()):
        return right

    return f"{subject} {right[0].lower()}{right[1:]}"
