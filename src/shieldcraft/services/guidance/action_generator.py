"""Deterministic action generator for checklist items.

Governance rationale
--------------------
A checklist action whose text is ``"Ensure " + verbatim_requirement`` has no
definition of done.  An auditable action must specify:

  1. What to build or test.
  2. How to confirm it is complete.
  3. What constitutes a failure.

These three properties can be derived deterministically from the RFC 2119
modality and the obligation type — without any ML or probabilistic model.

Contract
--------
- Pure function ``generate_action(text, modality, obligation_type)`` is
  deterministic: identical inputs always produce identical outputs.
- Obligation type is derived by ``classify_obligation_type(text, modality)``
  using only regex pattern matching — no external dependencies.
- If no specific template matches, a well-formed fallback is returned that
  is still better than ``"Ensure " + text``.
- All inputs are treated as untrusted strings; no exception is raised for
  malformed input.
"""
from __future__ import annotations

import re
from typing import Literal

# ---------------------------------------------------------------------------
# Obligation type classifier
# ---------------------------------------------------------------------------

ObligationType = Literal[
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

# Each entry: (pattern, obligation_type)
# Evaluated in order; first match wins.
_OBLIGATION_PATTERNS: list[tuple[re.Pattern[str], ObligationType]] = [
    # Rejection / prohibition — covers rejected, refuses, refusal, …
    (re.compile(r"\b(reject\w*|refus\w*|denied|never\s+permit\w*|must\s+not\s+accept|must\s+not\s+be\s+permitted)\b", re.I), "rejection"),
    # Integrity — atomic writes, tamper detection, rollback, commit
    (re.compile(r"\b(atomic\w*|tamper\w*|never.*partial|partial.*never|rollback|commit\b|integrity)\b", re.I), "integrity"),
    # Data retention
    (re.compile(r"\bretain\w*|\bpurg\w*|\byears?\b|\barchiv\w*|\bretention\b", re.I), "data_retention"),
    # Access control — authentication, authorization, 401, 403
    (re.compile(r"\b(authenticat\w*|authoriz\w*|access\s+restrict\w*|restrict\w*\s+access|unauthenticated|401|403)\b", re.I), "access_control"),
    # Audit trail
    (re.compile(r"\b(audit\w*|event.*log|log.*event|trace_id|signed\s+record|record\s+signed)\b", re.I), "audit_trail"),
    # Idempotency
    (re.compile(r"\b(idempoten\w*|same.*twice|duplicate)\b", re.I), "idempotency"),
    # Latency / performance
    (re.compile(r"\b(latency|ms\b|millisecond|performance|response[\s-]time|time[\s-]response)\b", re.I), "latency"),
    # Encryption — encrypted, encryption, crypto, FIPS, AES, plaintext
    (re.compile(r"\b(encrypt\w*|aes\b|at[\s-]rest|plaintext|cipher\w*|crypto\w*|fips)\b", re.I), "encryption"),
    # Key management
    (re.compile(r"(?:\bkey\b.*\brot\w*|\brot\w+\s+keys?\b|\brotation\b|\bsigning\s+key\b|\bprivate\s+key\b|\bhmac\b)", re.I), "key_management"),
    # Health check
    (re.compile(r"\bhealth[\s-]+check\w*\b|/healthz|503\b|\breachable\b", re.I), "health_check"),
    # Observability
    (re.compile(r"\b(metric\w*|alert\w*|gauge\w*|trace\b|span\b|observ\w*)\b|/healthz", re.I), "observability"),
    # Determinism
    (re.compile(r"\bdetermin\w*", re.I), "determinism"),
]


def classify_obligation_type(text: str, modality: str = "") -> ObligationType:
    """Return the semantic obligation type for *text*.

    Uses ordered regex matching — first pattern wins.  Returns ``"generic"``
    when no pattern matches.
    """
    if not text:
        return "generic"
    for pattern, otype in _OBLIGATION_PATTERNS:
        if pattern.search(text):
            return otype
    return "generic"


# ---------------------------------------------------------------------------
# Subject extraction — used by action templates
# ---------------------------------------------------------------------------

_STRIP_MODAL_RE = re.compile(
    r"\b(must\s+not|shall\s+not|must\s+never|must|shall|should\s+not|should|may|never|required|requires)\b\s*(?:be\s+)?",
    re.IGNORECASE,
)
# BDD acceptance-criteria preamble: "Given X, " → strip so the obligation stands alone.
# Lazy match (.+?) stops at the first comma to avoid greedily consuming the predicate.
_GIVEN_PREAMBLE_RE = re.compile(r"^\s*Given\s+.+?,\s+", re.IGNORECASE)
_LEADING_SUBJ_RE = re.compile(
    r"^(?:the\s+|a\s+|an\s+)?([A-Za-z][a-z]+(?:\s+[a-z]+){0,4})\b",
    re.IGNORECASE,
)


def _extract_subject(text: str) -> str:
    """Extract a short noun phrase from the start of *text* (best-effort)."""
    m = _LEADING_SUBJ_RE.match(text.strip())
    if m:
        return m.group(0).strip()
    return "the system"


def _strip_modals(text: str) -> str:
    """Remove BDD preamble and modal verbs from *text* to leave the predicate.

    Step 1: Strip ``Given X, `` acceptance-criteria preamble.
    Step 2: Remove RFC 2119 modal verbs (must, should, may …).
    """
    text = _GIVEN_PREAMBLE_RE.sub("", text, count=1)
    return _STRIP_MODAL_RE.sub("", text).strip(" .,;:")


# ---------------------------------------------------------------------------
# Action template table
# key: (modality, obligation_type) — "*" in either position means any value
# ---------------------------------------------------------------------------

def _t(template: str) -> str:
    return template


_TEMPLATES: dict[tuple[str, str], str] = {
    # Rejection
    ("MUST_NOT", "rejection"): (
        "Implement a guard clause that rejects {action}. "
        "Write a negative test asserting the rejection response (status code and "
        "error message) is returned for every documented invalid input."
    ),
    ("MUST", "rejection"): (
        "Implement the rejection path for {action}. "
        "Write a test that exercises the boundary: valid input succeeds, "
        "invalid input returns the documented rejection response."
    ),
    # Integrity
    ("MUST", "integrity"): (
        "Implement an atomic write with rollback for {action}. "
        "Write a fault-injection test that interrupts the operation mid-way and "
        "asserts no partial state is committed after recovery."
    ),
    ("MUST_NOT", "integrity"): (
        "Implement a guard that prevents partial writes for {action}. "
        "Write a test that verifies the invariant holds after a simulated "
        "mid-operation failure (assert: either fully committed or fully rolled back)."
    ),
    # Access control
    ("MUST", "access_control"): (
        "Implement the access control check for {action}. "
        "Write a test with an unauthenticated caller asserting 401/403 is returned, "
        "and a second test with an authorised caller asserting success."
    ),
    ("MUST_NOT", "access_control"): (
        "Implement an access guard that explicitly denies {action}. "
        "Write a test confirming the denial response for every documented "
        "unauthorised caller scenario."
    ),
    # Audit trail
    ("MUST", "audit_trail"): (
        "Implement the event write path for {action}. "
        "Write a test that reads back the written record and verifies all required "
        "fields (signature, ptr, timestamp) match the input."
    ),
    ("MUST_NOT", "audit_trail"): (
        "Implement the audit guard that prevents {action}. "
        "Write a test asserting the guard produces a logged security event and "
        "returns the documented rejection response."
    ),
    # Idempotency
    ("MUST", "idempotency"): (
        "Implement idempotency for {action}: submitting the same request twice "
        "must produce the same response without side-effects. "
        "Write a test that submits an identical request twice and asserts "
        "the second response is identical to the first and no duplicate record exists."
    ),
    ("MUST_NOT", "idempotency"): (
        "Implement an idempotency guard for {action}: reject duplicate requests "
        "by checking a durable idempotency-key store before processing. "
        "Write a test that delivers the same request twice and asserts the "
        "side-effect is applied exactly once and the second response matches the first."
    ),
    # Data retention
    ("MUST", "data_retention"): (
        "Implement the data retention policy for {action}. "
        "Write a test asserting that records within the retention window are "
        "retrievable and that no automated purge runs before the policy period expires."
    ),
    ("MUST_NOT", "data_retention"): (
        "Configure storage to prevent early purge of {action}. "
        "Write a test asserting that records cannot be deleted before the "
        "minimum retention period and that any attempt to do so is rejected."
    ),
    # Latency
    ("MUST", "latency"): (
        "Instrument {action} with a latency measurement. "
        "Write a performance test that exercises the hot path and asserts "
        "p99 latency is within the documented bound under expected load."
    ),
    ("MUST_NOT", "latency"): (
        "Profile {action} to confirm it does not exceed the latency budget. "
        "Write a performance test that asserts the operation completes within "
        "the documented limit and add a CI gate that fails if this regresses."
    ),
    # Encryption
    ("MUST", "encryption"): (
        "Implement encryption for {action} using the specified algorithm. "
        "Write a test that reads the stored artefact and verifies it cannot be "
        "decoded without the key (assert: raw bytes are not plaintext)."
    ),
    ("MUST_NOT", "encryption"): (
        "Prohibit plaintext storage for {action}: configure the storage layer to "
        "reject writes that are not encrypted. "
        "Write a test that checks the storage location after a write and "
        "asserts that no plaintext value is present."
    ),
    # Key management
    ("MUST", "key_management"): (
        "Implement the key management procedure for {action}. "
        "Write a test covering the rotation path: generate a new key, rotate, "
        "and assert that data signed with the old key is still verifiable."
    ),
    ("MUST_NOT", "key_management"): (
        "Prohibit the storage of keys in the disallowed form for {action}. "
        "Write a test that inspects the storage location after a key write "
        "and asserts the prohibited form is absent."
    ),
    # Observability
    ("MUST", "observability"): (
        "Implement the observability instrumentation for {action}. "
        "Write a test that exercises the operation and asserts the expected "
        "metric/span/log entry is emitted with the correct fields."
    ),
    ("MUST_NOT", "observability"): (
        "Redact or suppress {action} from all observability output (spans, metrics, logs). "
        "Write a test that exercises the operation and asserts the prohibited "
        "data (e.g. PII, raw payload) does not appear in any emitted span or log."
    ),
    # Health check
    ("MUST", "health_check"): (
        "Implement the health check endpoint for {action}. "
        "Write two tests: one with a reachable backend asserting 200, "
        "one with an unreachable backend asserting 503."
    ),
    ("MUST_NOT", "health_check"): (
        "Guard the health check for {action} against write side-effects. "
        "Write a test that calls the health check endpoint and asserts "
        "no write to storage occurred (assert via mock or audit log inspection)."
    ),
    # Determinism
    ("MUST", "determinism"): (
        "Implement the deterministic build path for {action}. "
        "Write a regression test that runs the operation twice with different "
        "PYTHONHASHSEED values and asserts the outputs are byte-identical."
    ),
    ("MUST_NOT", "determinism"): (
        "Eliminate the non-deterministic behaviour in {action}. "
        "Identify and replace any use of random seeds, hash-ordered dicts, or "
        "PYTHONHASHSEED-sensitive structures. "
        "Write a regression test that runs the path twice with different PYTHONHASHSEED "
        "values and asserts the non-deterministic output never occurs."
    ),
    # SHOULD templates
    ("SHOULD", "*"): (
        "Implement {action}. "
        "Document in an ADR any conditions under which this requirement may be "
        "intentionally waived. Add a test for the nominal path."
    ),
    ("SHOULD_NOT", "*"): (
        "Avoid {action}. "
        "Document in an ADR any exceptions where this constraint cannot be met. "
        "Add a test that confirms the default path does not trigger the "
        "undesired behaviour."
    ),
    # MAY templates
    ("MAY", "*"): (
        "Decide whether to implement {action}. "
        "Record the decision as an ADR regardless of outcome. "
        "If implemented, add a test covering the nominal path."
    ),
}


def generate_action(text: str, modality: str, obligation_type: ObligationType) -> str:
    """Return a specific, auditable action string for the given parameters.

    Lookup order:
      1. (modality, obligation_type) — exact match
      2. (modality, "*")            — modality wildcard
      3. Formatted fallback          — still better than "Ensure {text}"

    Parameters
    ----------
    text:
        The verbatim requirement sentence.
    modality:
        RFC 2119 modality string (e.g. ``"MUST"``, ``"SHOULD"``).
    obligation_type:
        Semantic obligation type from ``classify_obligation_type()``.
    """
    if not text:
        return "Investigate unclear requirement and add an explicit invariant or test_ref."

    # For MUST/MUST_NOT: strip the modal verb so the remaining predicate
    # can be embedded naturally into an imperative template.
    # For SHOULD/MAY/NONE: use the verbatim text — advisory modalities need
    # the full sentence for context; stripping the modal makes them unreadable.
    if modality in ("MUST", "MUST_NOT"):
        action_subject = _strip_modals(text).strip(" .,;:") or text.strip()
    else:
        action_subject = text.strip()

    # Trim to a reasonable length for embedding in the template
    if len(action_subject) > 160:
        action_subject = action_subject[:157] + "..."

    # Lookup — exact first, then wildcard
    template = _TEMPLATES.get((modality, obligation_type)) or _TEMPLATES.get((modality, "*"))

    if template:
        return template.format(action=action_subject)

    # Structured fallback: better than "Ensure…" — still specifies both
    # implementation step and a test requirement.
    modality_verb = {
        "MUST": "implement and verify",
        "MUST_NOT": "enforce the prohibition against",
        "SHOULD": "implement (with documented exceptions for)",
        "SHOULD_NOT": "avoid, with a documented ADR for any exception to",
        "MAY": "optionally implement",
        "NONE": "review and clarify",
    }.get(modality, "review")

    return (
        f"Confirm: {modality_verb} the following requirement: \"{action_subject}\". "
        f"Add a test that exercises both the passing and failing path."
    )
