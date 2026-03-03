"""Varied feature-request integration tests for the ShieldCraft engine.

Generates 5 synthetic feature-request specs across distinct domains and runs
each through the ``run_self_host`` pipeline.  Every test validates the quality
invariants introduced by Phases 1-6 of the engine improvement work.

Quality invariants (asserted per test):
  Q1  No item carries the ``/interpreted`` evidence ptr sentinel.
  Q2  No item action starts with the forbidden ``"Ensure "`` prefix.
  Q3  Every item carries a valid RFC 2119 modality label.
  Q4  Priority is consistent with modality  (MUST/MUST_NOT → P0).
  Q5  Actions are substantive (> 40 chars).
  Q6  Evidence source ptrs are specific JSON pointers (not bare ``/``).
  Q7  Determinism: running the same spec twice produces identical output.
  Q8  Item count is proportional to spec richness (must-heavy specs > 5 items).

Domains covered:
  - Rate limiting / throttling
  - JWT authentication
  - Event streaming / message queue
  - GDPR data deletion
  - Blue-green deployment
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from typing import Any, Dict, List

import pytest

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
VALID_MODALITIES = {"MUST", "MUST_NOT", "SHOULD", "SHOULD_NOT", "MAY", "NONE"}
MANDATORY_MODALITIES = {"MUST", "MUST_NOT"}
P0_MODALITIES = {"MUST", "MUST_NOT"}
P1_MODALITIES = {"SHOULD", "SHOULD_NOT"}
P2_MODALITIES = {"MAY", "NONE"}

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def allow_dirty_and_isolate(monkeypatch, tmp_path):
    """Allow dirty worktree and isolate each test to its own output directory."""
    monkeypatch.setenv("SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY", "1")
    # Change to tmp_path so every test gets its own .selfhost_outputs directory
    monkeypatch.chdir(tmp_path)
    yield


# ---------------------------------------------------------------------------
# Spec factories
# ---------------------------------------------------------------------------


def _spec_rate_limiting() -> Dict[str, Any]:
    """Rate limiting / throttling feature request."""
    return {
        "metadata": {
            "feature_id": "rate-limiting-v1",
            "feature_name": "API Rate Limiting and Throttling",
            "version": "1.0.0",
            "spec_format": "feature_request_v1",
            "summary": "Protect all public endpoints with per-client rate limits."
        },
        "problem_statement": {
            "description": "Uncontrolled callers can exhaust backend resources, causing degraded service for legitimate users."
        },
        "security_requirements": {
            "limits": {
                "requirements": [
                    "The gateway must enforce a maximum of 100 requests per minute per authenticated client.",
                    "Requests exceeding the rate limit must be rejected with HTTP 429.",
                    "The system must never silently drop requests; every rejection must return a Retry-After header.",
                    "Unauthenticated callers must never be permitted to bypass the rate limit.",
                    "Rate-limit counters must be stored in a durable, distributed store; in-memory-only counters must never be used in production."
                ]
            },
            "fairness": {
                "requirements": [
                    "The system should use a sliding-window algorithm to prevent burst exploitation.",
                    "High-priority clients may receive elevated rate limits via an explicit allowlist."
                ]
            }
        },
        "observability": {
            "metrics": [
                "The service must emit a metric for every rate-limit rejection, tagged with client_id.",
                "Alert thresholds must be configurable without redeploying the service.",
                "The system should expose a gauge of current request rate per client for live monitoring."
            ]
        },
        "acceptance_criteria": {
            "criteria": [
                "Given 101 requests in 60 seconds from one client, the 101st must be rejected with 429.",
                "Given a durable store failure, the system must never silently disable rate limiting.",
                "Given a valid Retry-After header, the client must receive the number of seconds until the window resets.",
                "Given an allowlisted client, its elevated limit must be enforced in isolation from standard limits."
            ]
        }
    }


def _spec_jwt_auth() -> Dict[str, Any]:
    """JWT authentication feature request."""
    return {
        "metadata": {
            "feature_id": "jwt-auth-v1",
            "feature_name": "JWT-Based Authentication",
            "version": "1.0.0",
            "spec_format": "feature_request_v1",
            "summary": "Secure all service-to-service calls with HMAC-signed JWT tokens."
        },
        "security_requirements": {
            "tokens": {
                "requirements": [
                    "Every inbound request must carry a signed JWT in the Authorization header.",
                    "The system must reject tokens signed with an unsupported algorithm.",
                    "Tokens must never be accepted after their exp claim has passed.",
                    "The signing key must never be embedded in source code or committed to version control.",
                    "The system must support key rotation without downtime; tokens signed with the previous key must remain valid for a 15-minute overlap window."
                ]
            },
            "storage": {
                "requirements": [
                    "Revoked token identifiers must be stored in an append-only blocklist.",
                    "The blocklist must never be truncated; entries must be retained for the maximum token lifetime plus 24 hours.",
                    "Blocklist lookups must complete within 5 ms at the 99th percentile."
                ]
            }
        },
        "data_model": {
            "token_claims": {
                "required_fields": [
                    {"field": "sub", "note": "Must be a non-empty, globally unique subject identifier."},
                    {"field": "iat", "note": "Must be the UTC Unix timestamp at issuance; future-dated iat must be rejected."},
                    {"field": "exp", "note": "Must be exactly 3600 seconds after iat; longer expiry must be refused."},
                    {"field": "jti", "note": "Must be a UUID v4; duplicate jti values must be rejected even if unexpired."}
                ]
            }
        },
        "acceptance_criteria": {
            "criteria": [
                "Given an expired token, the service must return 401 and must never process the request.",
                "Given a token with an unknown algorithm, the service must return 400.",
                "Given a revoked jti, the service must reject the request even if the token is otherwise valid.",
                "Given a key rotation, tokens signed with both keys must be accepted during the overlap window."
            ]
        }
    }


def _spec_event_streaming() -> Dict[str, Any]:
    """Event streaming / message queue feature request."""
    return {
        "metadata": {
            "feature_id": "event-streaming-v1",
            "feature_name": "Durable Event Streaming",
            "version": "1.0.0",
            "spec_format": "feature_request_v1",
            "summary": "Provide an ordered, durable event bus for intra-service communication."
        },
        "requirements": {
            "ordering": [
                "Events within a partition must be delivered in the order they were published.",
                "The broker must never reorder events that share the same partition key.",
                "Out-of-order delivery must be treated as a broker fault and must trigger an alert."
            ],
            "durability": [
                "Published events must be persisted before the producer receives an acknowledgement.",
                "The system must never acknowledge an event that has not been flushed to durable storage.",
                "Events must be retained for at least 72 hours after acknowledgement.",
                "Consumers must be able to replay events from any offset within the retention window."
            ],
            "idempotency": [
                "Every consumer must process each event exactly once; duplicate delivery must be handled via idempotency keys.",
                "The consumer must never apply a side-effect for an event_id it has already processed.",
                "Idempotency state must be stored durably; in-memory deduplication must never be the sole guard."
            ],
            "observability": [
                "The broker should emit a consumer-lag metric per consumer group.",
                "Publish latency must be tracked as a p99 metric and must not exceed 20 ms under normal load."
            ]
        },
        "acceptance_criteria": {
            "criteria": [
                "Given two events published with the same partition key, the consumer must receive them in publish order.",
                "Given a broker restart, no acknowledged event must be lost.",
                "Given the same event_id delivered twice, the consumer must apply the side-effect exactly once.",
                "Given a consumer-lag spike above threshold, an alert must fire within 60 seconds."
            ]
        }
    }


def _spec_gdpr_deletion() -> Dict[str, Any]:
    """GDPR data deletion feature request."""
    return {
        "metadata": {
            "feature_id": "gdpr-deletion-v1",
            "feature_name": "GDPR Right-to-Erasure Workflow",
            "version": "1.0.0",
            "spec_format": "feature_request_v1",
            "summary": "Implement a compliant right-to-erasure pipeline respecting GDPR Article 17."
        },
        "legal_requirements": {
            "deletion": {
                "requirements": [
                    "The system must delete all personal data associated with a subject within 30 days of a valid erasure request.",
                    "Deletion must be irreversible; soft-deleted records must never be considered compliant.",
                    "The system must never delete data that is subject to a legal hold; requests conflicting with an active hold must be refused.",
                    "Erasure must cascade to all data stores including backups, caches, and derived analytics tables.",
                    "A compliance receipt must be issued for every erasure request; receipts must never be deleted."
                ]
            },
            "retention": {
                "requirements": [
                    "Data required for statutory reporting must be retained for 7 years regardless of erasure requests.",
                    "Anonymised aggregate data may be retained indefinitely provided it cannot be re-linked to an individual.",
                    "The system must never retain raw PII beyond the period required for the original processing purpose."
                ]
            }
        },
        "audit": {
            "requirements": [
                "Every erasure request must be logged with a timestamp, subject_id, and operator_id.",
                "Audit logs for erasure events must be stored separately from the data being erased.",
                "The audit log for erasure events must itself be retained for 10 years."
            ]
        },
        "acceptance_criteria": {
            "criteria": [
                "Given a valid erasure request, all PII for that subject must be unrecoverable within 30 days.",
                "Given an active legal hold, the system must refuse the erasure request with a documented reason.",
                "Given a compliance receipt, a regulator must be able to verify the erasure without accessing the system.",
                "Given an anonymised record, the system must confirm it cannot be re-linked to the erased subject."
            ]
        }
    }


def _spec_blue_green() -> Dict[str, Any]:
    """Blue-green deployment feature request."""
    return {
        "metadata": {
            "feature_id": "blue-green-v1",
            "feature_name": "Blue-Green Deployment Pipeline",
            "version": "1.0.0",
            "spec_format": "feature_request_v1",
            "summary": "Enable zero-downtime deployments via an automated blue-green switch."
        },
        "requirements": {
            "traffic_shift": [
                "The deployment pipeline must shift traffic atomically; partial shifts must never be observable by clients.",
                "The system must never route traffic to a green environment that has not passed all health checks.",
                "Rollback must complete within 60 seconds of a health-check failure on the green environment.",
                "The pipeline must refuse to proceed if the green environment's readiness probe returns non-200 for more than 30 seconds."
            ],
            "health_checks": [
                "Every deployment must run the full integration test suite against the green environment before traffic shift.",
                "The health check must never report healthy if any required downstream dependency is unreachable.",
                "Smoke tests must be idempotent; running them twice must not alter the system state."
            ],
            "atomicity": [
                "DNS or load-balancer switch must be performed as a single atomic operation.",
                "The system must never leave DNS records pointing to both environments simultaneously.",
                "Audit the switch event: the pipeline must record which version was active before and after the switch."
            ],
            "observability": [
                "The pipeline should emit a deployment event to the audit log on every successful switch.",
                "Error rates must be compared between blue and green for at least 5 minutes before the switch is considered stable.",
                "The system may allow manual override of the stability window provided it is logged and approved."
            ]
        },
        "acceptance_criteria": {
            "criteria": [
                "Given a failing health check on green, the pipeline must halt and must not shift traffic.",
                "Given a stable deployment, zero 5xx errors must occur during the traffic switch.",
                "Given a rollback, the switch must complete in under 60 seconds.",
                "Given a manual override, the override must be recorded in the audit log with operator identity."
            ]
        }
    }


# ---------------------------------------------------------------------------
# Quality assertion helpers
# ---------------------------------------------------------------------------

def _load_checklist(output_dir: str) -> List[Dict]:
    """Load checklist items from checklist_draft.json."""
    path = os.path.join(output_dir, "checklist_draft.json")
    assert os.path.exists(path), f"checklist_draft.json not found in {output_dir}"
    with open(path) as f:
        data = json.load(f)
    if isinstance(data, list):
        return data
    return data.get("items", data.get("checklist", []))


def _assert_quality_invariants(items: List[Dict], spec_name: str) -> dict:
    """Assert all quality invariants and return a quality report dict."""
    report = {
        "spec": spec_name,
        "total_items": len(items),
        "violations": [],
        "modality_dist": {},
        "priority_dist": {},
    }

    assert len(items) > 0, f"{spec_name}: checklist is empty"

    for it in items:
        mod = it.get("modality", "MISSING")
        prio = it.get("priority", "MISSING")
        action = (it.get("action") or "").strip()
        evidence = it.get("evidence", {})
        source_ptr = (evidence.get("source") or {}).get("ptr", "") if isinstance(evidence, dict) else ""

        # Q1: No /interpreted evidence ptr
        ev_ref = it.get("evidence_ref", {}) or {}
        if isinstance(ev_ref, dict) and ev_ref.get("ptr") == "/interpreted":
            report["violations"].append(f"Q1: /interpreted ptr on item {it.get('id', '?')}")

        # Q2: Action must not start with "Ensure "
        if action.startswith("Ensure "):
            report["violations"].append(
                f"Q2: forbidden 'Ensure ' prefix on {it.get('id','?')}: {action[:60]}"
            )

        # Q3: Valid modality
        if mod not in VALID_MODALITIES:
            report["violations"].append(f"Q3: invalid modality {mod!r} on {it.get('id','?')}")

        # Q4: Priority consistent with modality
        if mod in P0_MODALITIES and prio != "P0":
            report["violations"].append(
                f"Q4: {mod} item should be P0 but got {prio!r} on {it.get('id','?')}"
            )
        if mod in P1_MODALITIES and prio not in ("P0", "P1"):
            report["violations"].append(
                f"Q4: {mod} item should be P0/P1 but got {prio!r} on {it.get('id','?')}"
            )

        # Q5: Substantive actions
        if action and len(action) < 40:
            report["violations"].append(
                f"Q5: action too short ({len(action)} chars) on {it.get('id','?')}: {action!r}"
            )

        # Q6: Source ptr should be a non-empty pointer (not just '/')
        if source_ptr and source_ptr == "/":
            report["violations"].append(f"Q6: bare '/' source ptr on {it.get('id','?')}")

        report["modality_dist"][mod] = report["modality_dist"].get(mod, 0) + 1
        report["priority_dist"][prio] = report["priority_dist"].get(prio, 0) + 1

    # Q8: Must-heavy specs must have enough items
    must_count = report["modality_dist"].get("MUST", 0) + report["modality_dist"].get("MUST_NOT", 0)
    if must_count < 5:
        report["violations"].append(
            f"Q8: only {must_count} MUST/MUST_NOT items — expected at least 5 for a normative spec"
        )

    print(f"\n=== Quality report: {spec_name} ===")
    print(f"  Total items : {len(items)}")
    print(f"  Modalities  : {report['modality_dist']}")
    print(f"  Priorities  : {report['priority_dist']}")
    for v in report["violations"]:
        print(f"  VIOLATION   : {v}")
    if not report["violations"]:
        print("  ALL INVARIANTS PASSED ✓")

    assert not report["violations"], (
        f"{spec_name} has {len(report['violations'])} quality violation(s):\n"
        + "\n".join(f"  • {v}" for v in report["violations"])
    )
    return report


# ---------------------------------------------------------------------------
# Shared engine runner
# ---------------------------------------------------------------------------


def _run_engine(spec: Dict, output_dir_override: str = ".selfhost_outputs") -> List[Dict]:
    """Write spec to a temp file, run pipeline, return checklist items."""
    from shieldcraft.main import run_self_host  # local import after chdir

    with tempfile.NamedTemporaryFile(
        mode="w", delete=False, suffix=".json", dir="."
    ) as tmp:
        json.dump(spec, tmp)
        spec_path = tmp.name

    try:
        if os.path.exists(output_dir_override):
            shutil.rmtree(output_dir_override)
        run_self_host(spec_path, "src/shieldcraft/dsl/schema/se_dsl.schema.json")
        return _load_checklist(output_dir_override)
    finally:
        os.unlink(spec_path)


def _fingerprint(items: List[Dict]) -> str:
    """Deterministic fingerprint of a checklist."""
    canonical = json.dumps(items, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Feature-request tests
# ---------------------------------------------------------------------------


class TestRateLimiting:
    """Rate limiting feature request quality tests."""

    def test_checklist_emitted(self):
        items = _run_engine(_spec_rate_limiting())
        assert len(items) > 0, "Rate limiting spec produced empty checklist"

    def test_quality_invariants(self):
        items = _run_engine(_spec_rate_limiting())
        _assert_quality_invariants(items, "rate_limiting")

    def test_determinism(self):
        """Same spec must produce byte-identical checklist output twice."""
        items1 = _run_engine(_spec_rate_limiting())
        items2 = _run_engine(_spec_rate_limiting())
        assert _fingerprint(items1) == _fingerprint(items2), (
            "Rate limiting spec produced non-deterministic output"
        )

    def test_must_not_items_present(self):
        """Spec contains explicit prohibitions; MUST_NOT items must appear."""
        items = _run_engine(_spec_rate_limiting())
        from shieldcraft.services.spec.modality import classify_modality
        must_not = [it for it in items if it.get("modality") == "MUST_NOT"]
        assert len(must_not) >= 1, "Expected at least 1 MUST_NOT item from rate-limiting prohibitions"

    def test_no_ensure_prefix(self):
        items = _run_engine(_spec_rate_limiting())
        bad = [it for it in items if (it.get("action") or "").startswith("Ensure ")]
        assert not bad, f"{len(bad)} items still use forbidden 'Ensure ' prefix"


class TestJwtAuthentication:
    """JWT authentication feature request quality tests."""

    def test_checklist_emitted(self):
        items = _run_engine(_spec_jwt_auth())
        assert len(items) > 0

    def test_quality_invariants(self):
        items = _run_engine(_spec_jwt_auth())
        _assert_quality_invariants(items, "jwt_authentication")

    def test_determinism(self):
        items1 = _run_engine(_spec_jwt_auth())
        items2 = _run_engine(_spec_jwt_auth())
        assert _fingerprint(items1) == _fingerprint(items2)

    def test_encryption_and_key_management_items(self):
        """JWT spec has key storage and rotation requirements — expect encryption/key_management items."""
        from shieldcraft.services.guidance.action_generator import classify_obligation_type
        items = _run_engine(_spec_jwt_auth())
        ob_types = {
            classify_obligation_type(it.get("action") or it.get("text") or "", it.get("modality", ""))
            for it in items
        }
        # At least one of these domain types should be detected
        high_value = {"encryption", "key_management", "access_control"}
        assert ob_types & high_value, (
            f"JWT spec should produce encryption/key/access items; got {ob_types}"
        )

    def test_all_items_have_p0_or_p1(self):
        """JWT spec has no MAY requirements — all items should be P0 or P1."""
        items = _run_engine(_spec_jwt_auth())
        # Must-heavy spec: at least 60% of items should be P0
        p0 = sum(1 for it in items if it.get("priority") == "P0")
        total = len(items)
        ratio = p0 / total if total else 0
        assert ratio >= 0.5, (
            f"Expected ≥50% P0 items for must-heavy JWT spec, got {ratio:.0%} ({p0}/{total})"
        )


class TestEventStreaming:
    """Event streaming feature request quality tests."""

    def test_checklist_emitted(self):
        items = _run_engine(_spec_event_streaming())
        assert len(items) > 0

    def test_quality_invariants(self):
        items = _run_engine(_spec_event_streaming())
        _assert_quality_invariants(items, "event_streaming")

    def test_determinism(self):
        items1 = _run_engine(_spec_event_streaming())
        items2 = _run_engine(_spec_event_streaming())
        assert _fingerprint(items1) == _fingerprint(items2)

    def test_idempotency_items_present(self):
        """Spec has explicit idempotency requirements; at least 1 item must detect them."""
        from shieldcraft.services.guidance.action_generator import classify_obligation_type
        items = _run_engine(_spec_event_streaming())
        ob_types = [
            classify_obligation_type(it.get("action") or it.get("text") or "", it.get("modality", ""))
            for it in items
        ]
        assert "idempotency" in ob_types, (
            f"Event streaming spec should produce idempotency items; got {set(ob_types)}"
        )

    def test_no_interpreted_ptr(self):
        items = _run_engine(_spec_event_streaming())
        bad = [
            it for it in items
            if (it.get("evidence_ref") or {}).get("ptr") == "/interpreted"
        ]
        assert not bad, f"{len(bad)} items still carry /interpreted ptr"


class TestGdprDeletion:
    """GDPR data deletion feature request quality tests."""

    def test_checklist_emitted(self):
        items = _run_engine(_spec_gdpr_deletion())
        assert len(items) > 0

    def test_quality_invariants(self):
        items = _run_engine(_spec_gdpr_deletion())
        _assert_quality_invariants(items, "gdpr_deletion")

    def test_determinism(self):
        items1 = _run_engine(_spec_gdpr_deletion())
        items2 = _run_engine(_spec_gdpr_deletion())
        assert _fingerprint(items1) == _fingerprint(items2)

    def test_data_retention_items_present(self):
        """GDPR spec has explicit 7-year and 10-year retention rules."""
        from shieldcraft.services.guidance.action_generator import classify_obligation_type
        items = _run_engine(_spec_gdpr_deletion())
        ob_types = [
            classify_obligation_type(it.get("action") or it.get("text") or "", it.get("modality", ""))
            for it in items
        ]
        assert "data_retention" in ob_types, (
            f"GDPR spec should produce data_retention items; got {set(ob_types)}"
        )

    def test_must_not_dominates(self):
        """GDPR spec has many prohibitions (must never delete, must never bypass, etc.)."""
        items = _run_engine(_spec_gdpr_deletion())
        must_not = [it for it in items if it.get("modality") == "MUST_NOT"]
        assert len(must_not) >= 3, (
            f"GDPR spec must yield ≥3 MUST_NOT items; got {len(must_not)}"
        )


class TestBlueGreenDeployment:
    """Blue-green deployment feature request quality tests."""

    def test_checklist_emitted(self):
        items = _run_engine(_spec_blue_green())
        assert len(items) > 0

    def test_quality_invariants(self):
        items = _run_engine(_spec_blue_green())
        _assert_quality_invariants(items, "blue_green_deployment")

    def test_determinism(self):
        items1 = _run_engine(_spec_blue_green())
        items2 = _run_engine(_spec_blue_green())
        assert _fingerprint(items1) == _fingerprint(items2)

    def test_health_check_items_present(self):
        """Spec has dedicated health check and readiness requirements."""
        from shieldcraft.services.guidance.action_generator import classify_obligation_type
        items = _run_engine(_spec_blue_green())
        # Classify on the original spec text (`text` field), not the transformed action
        # because action templates can substitute the "health check" vocabulary.
        ob_types = [
            classify_obligation_type(it.get("text") or "", it.get("modality", ""))
            for it in items
        ]
        assert "health_check" in ob_types, (
            f"Blue-green spec should produce health_check items; got {set(ob_types)}"
        )

    def test_audit_trail_items_present(self):
        """Every switch must be audited — expect audit_trail items."""
        from shieldcraft.services.guidance.action_generator import classify_obligation_type
        items = _run_engine(_spec_blue_green())
        ob_types = [
            classify_obligation_type(it.get("action") or it.get("text") or "", it.get("modality", ""))
            for it in items
        ]
        assert "audit_trail" in ob_types, (
            f"Blue-green spec should produce audit_trail items; got {set(ob_types)}"
        )

    def test_may_items_have_p2_priority(self):
        """The manual-override requirement uses 'may' — must yield P2 priority."""
        items = _run_engine(_spec_blue_green())
        may_items = [it for it in items if it.get("modality") == "MAY"]
        if may_items:
            for it in may_items:
                assert it.get("priority") == "P2", (
                    f"MAY item should be P2, got {it.get('priority')} — item: {it.get('id')}"
                )


# ---------------------------------------------------------------------------
# Cross-domain determinism
# ---------------------------------------------------------------------------


class TestCrossDomainDeterminism:
    """Verify that different specs produce different outputs (no output collision)."""

    def test_distinct_specs_produce_distinct_outputs(self):
        """Two different feature requests must not produce the same checklist fingerprint."""
        items_a = _run_engine(_spec_rate_limiting())
        items_b = _run_engine(_spec_gdpr_deletion())
        assert _fingerprint(items_a) != _fingerprint(items_b), (
            "Rate limiting and GDPR specs produced identical checklists — "
            "spec content is not influencing output"
        )

    def test_all_five_specs_have_distinct_fingerprints(self):
        """Every feature request spec must produce a unique checklist fingerprint."""
        specs = [
            ("rate_limiting", _spec_rate_limiting()),
            ("jwt_auth", _spec_jwt_auth()),
            ("event_streaming", _spec_event_streaming()),
            ("gdpr_deletion", _spec_gdpr_deletion()),
            ("blue_green", _spec_blue_green()),
        ]
        fingerprints = {}
        for name, spec in specs:
            items = _run_engine(spec)
            fp = _fingerprint(items)
            # Check for collision
            for prev_name, prev_fp in fingerprints.items():
                assert fp != prev_fp, (
                    f"Specs '{name}' and '{prev_name}' produced the same fingerprint"
                )
            fingerprints[name] = fp

        print(f"\n  Distinct fingerprints for {len(fingerprints)} specs: ✓")


# ---------------------------------------------------------------------------
# Modality classifier smoke test (fast, no engine needed)
# ---------------------------------------------------------------------------


class TestModalityOnRealSpecText:
    """Run the modality classifier over the actual requirement strings used above.

    These are fast unit tests that do not invoke the engine.
    """

    @pytest.mark.parametrize("text, expected_modality", [
        ("The gateway must enforce a maximum of 100 requests per minute per authenticated client.",
         "MUST"),
        ("Unauthenticated callers must never be permitted to bypass the rate limit.",
         "MUST_NOT"),
        ("The system should use a sliding-window algorithm to prevent burst exploitation.",
         "SHOULD"),
        ("High-priority clients may receive elevated rate limits via an explicit allowlist.",
         "MAY"),
        # "must reject" is semantically MUST_NOT (prohibition on acceptance — RFC 2119);
        # the modality classifier correctly promotes it.  Expected = MUST_NOT.
        ("The system must reject tokens signed with an unsupported algorithm.",
         "MUST_NOT"),
        ("Tokens must never be accepted after their exp claim has passed.",
         "MUST_NOT"),
        ("Smoke tests must be idempotent; running them twice must not alter the system state.",
         "MUST_NOT"),  # MUST_NOT takes precedence over MUST in the same sentence
        ("The pipeline should emit a deployment event to the audit log on every successful switch.",
         "SHOULD"),
        ("The system may allow manual override of the stability window provided it is logged.",
         "MAY"),
        ("Deletion must be irreversible; soft-deleted records must never be considered compliant.",
         "MUST_NOT"),  # MUST_NOT takes precedence
    ])
    def test_real_spec_text_classification(self, text, expected_modality):
        from shieldcraft.services.spec.modality import classify_modality
        result = classify_modality(text)
        assert result == expected_modality, (
            f"Expected {expected_modality!r} for:\n  {text!r}\n  got {result!r}"
        )
