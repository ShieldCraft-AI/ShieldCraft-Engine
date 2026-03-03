#!/usr/bin/env python3
"""Synthesize a parametric corpus of spec variants for learning trials.

Generates specs across four maturity tiers and multiple structural variants,
writing them under a target directory with a manifest.

Tiers
-----
0  raw         Plain prose text (non-DSL)
1  structured  Minimal JSON skeleton: metadata + empty sections + empty model
2  partial     Adds invariants and instructions; leaves codegen/execution/pointer_map absent
3  full        All 8 DSL keys populated; mirrors demos/valid.json

Within each tier the synthesizer varies:
  - section_count   : 1, 3, 6 sections
  - invariant_count : 0, 2, 5 invariants
  - prose_density   : sparse | dense  (normative keyword density)
  - structural_flags: agents present/absent, artifact_contract present/absent,
                      pipeline present/absent

Random/fuzz mode
----------------
    python scripts/spec_synthesizer.py --fuzz 500 --fuzz-seed 42 --out spec_trials/fuzz
    → generates 500 randomly seeded specs across all tiers

Usage
-----
    python scripts/spec_synthesizer.py --out spec_trials/generated
    python scripts/spec_synthesizer.py --out spec_trials/generated --tiers 0 1 2 3
"""
from __future__ import annotations

import argparse
import json
import os
import random as _random_module
import sys
import textwrap
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Rich vocabulary for random spec generation
# ---------------------------------------------------------------------------

# Requirements grouped by domain.  Each is a complete normative sentence.
_REQUIREMENT_VOCAB: Dict[str, List[str]] = {
    "auth": [
        "The system must enforce authentication on every API request.",
        "Users must authenticate using multi-factor authentication before accessing sensitive data.",
        "The engine shall reject requests that lack a valid session token.",
        "Authentication tokens must expire after 30 minutes of inactivity.",
        "The system must never store plaintext passwords.",
        "All service-to-service calls must carry a signed JWT credential.",
        "Failed authentication attempts must be rate-limited to prevent brute-force attacks.",
        "The system must revoke all sessions on password change.",
        "OAuth 2.0 scopes must be validated on every resource access.",
        "Session identifiers must be regenerated after privilege escalation.",
    ],
    "data": [
        "Every run must produce a deterministic output artifact.",
        "The output must never contain personally identifiable information.",
        "All data written to disk must be encrypted at rest using AES-256.",
        "The engine must validate all input data against the canonical schema before processing.",
        "Sensitive fields must be redacted from all log output.",
        "Data exports must include a SHA-256 integrity hash.",
        "The system must reject payloads exceeding the configured size limit.",
        "All database writes must be wrapped in a transaction with rollback on failure.",
        "The engine must produce canonical JSON output with sorted keys.",
        "Intermediate artifacts must be deleted after successful pipeline completion.",
    ],
    "api": [
        "All public API endpoints must be versioned.",
        "The system must return structured error responses with a machine-readable error code.",
        "API responses must include a request-id header for traceability.",
        "Deprecated endpoints must respond with a Deprecation header and sunset date.",
        "The API must enforce rate limits and return HTTP 429 when exceeded.",
        "All API calls must be logged with timestamp, caller identity, and response code.",
        "The system must validate Content-Type on all POST and PUT requests.",
        "CORS headers must only allow pre-approved origins.",
        "The API must return HTTP 400 for malformed request bodies.",
        "Pagination must be supported for all list endpoints.",
    ],
    "governance": [
        "Governance contracts must be honoured at all times.",
        "All mandatory requirements must be covered by checklist items.",
        "The engine shall refuse to execute without a valid spec.",
        "Every change to the spec must be reviewed and approved before deployment.",
        "Audit logs must be retained for a minimum of 90 days.",
        "Policy violations must trigger an automated alert to the governance team.",
        "All checklist items must reference a requirement identifier.",
        "The system must generate a compliance report on every build.",
        "Spec changes must be accompanied by a version bump.",
        "The governance module must verify the spec signature before processing.",
    ],
    "reliability": [
        "The pipeline requires a passing sync before finalizing.",
        "Every build must pass all unit tests before being promoted.",
        "The system must retry failed operations up to three times with exponential backoff.",
        "Health check endpoints must respond within 200 ms.",
        "The system must produce a status report when any step exits with a non-zero code.",
        "Critical failures must be captured in a structured incident record.",
        "The engine must complete within the configured execution timeout.",
        "Build artifacts must be reproducible from the same inputs.",
        "The system must emit a heartbeat signal every 60 seconds during long-running operations.",
        "Database connections must be pooled and must not exceed the configured maximum.",
    ],
    "privacy": [
        "The system must comply with GDPR data minimisation principles.",
        "User consent must be recorded before collecting any personal data.",
        "Data subjects must be able to request deletion of their data within 30 days.",
        "The system must not transfer personal data outside the approved regions.",
        "Privacy impact assessments must be completed before launching new data features.",
        "Anonymised data must be irreversibly de-identified.",
        "The system must provide an audit trail of all access to personal data.",
        "Marketing communications must include an unsubscribe mechanism.",
        "Cookies must be classified and disclosed in the privacy notice.",
        "The retention policy must automatically purge expired personal data.",
    ],
    "security": [
        "All dependencies must be scanned for known vulnerabilities before each release.",
        "Secrets must never be committed to version control.",
        "The system must enforce HTTPS for all external communication.",
        "SQL queries must use parameterised statements to prevent injection attacks.",
        "The system must apply the principle of least privilege to all service accounts.",
        "Security headers (CSP, HSTS, X-Frame-Options) must be set on all HTTP responses.",
        "Penetration testing must be performed at least once per quarter.",
        "Input validation must be performed server-side for all user-supplied values.",
        "The system must detect and block requests containing common attack payloads.",
        "Encryption keys must be rotated on a defined schedule.",
    ],
    "performance": [
        "The system must process 99% of requests within 500 ms under normal load.",
        "Memory usage must not exceed the configured limit under peak throughput.",
        "The engine must complete spec validation in under 2 seconds.",
        "Batch operations must not block the main request thread.",
        "The system must scale horizontally to handle increased load without manual intervention.",
        "Cache hit rates must be monitored and must not fall below 80%.",
        "Background jobs must not consume more than 20% of available CPU.",
        "The system must shed load gracefully when throughput exceeds capacity.",
        "Slow query logs must be enabled and reviewed weekly.",
        "The system must pre-warm caches on startup to avoid cold-start latency.",
    ],
    "errors": [
        "Errors must be reported with structured error codes.",
        "The system must distinguish between client errors (4xx) and server errors (5xx).",
        "All unhandled exceptions must be captured and reported to the error tracking system.",
        "Error messages must not expose internal stack traces to end users.",
        "The system must provide a human-readable explanation for every error code.",
        "Transient errors must be retried automatically; permanent errors must be surfaced immediately.",
        "The system must log the full error context including input values on validation failure.",
        "Errors in background jobs must not silently fail; they must be recorded and alerted.",
        "The system must emit a counter metric for each distinct error type.",
        "Recovery procedures must be documented and tested for each critical error scenario.",
    ],
    "observability": [
        "The system should log all events.",
        "Structured logs must be emitted in JSON format for machine parsing.",
        "Distributed traces must be propagated across all service calls.",
        "Metrics must be exported to the configured observability backend every 30 seconds.",
        "Dashboards must display real-time error rate, latency, and throughput.",
        "The system must emit an alert when error rate exceeds 1% over a 5-minute window.",
        "Log levels must be configurable at runtime without a service restart.",
        "The system must provide a correlation ID that links logs, traces, and metrics for a single request.",
        "Audit events must be forwarded to the SIEM platform within 60 seconds.",
        "The system must expose a /metrics endpoint in Prometheus exposition format.",
    ],
}

# Section names and descriptions drawn from across the domains
_SECTION_NAMES: List[str] = [
    "authentication", "logging", "authorization", "session management",
    "data validation", "error handling", "governance", "privacy",
    "observability", "reliability", "security", "performance",
    "api design", "dependency management", "configuration", "testing",
    "deployment", "incident response", "compliance", "data retention",
]

_SECTION_DESCRIPTIONS: List[str] = [
    "Users must authenticate before accessing any protected resource.",
    "The system must log all security-relevant events.",
    "Users may configure settings via the admin panel.",
    "All data must be validated before processing.",
    "Errors must be handled gracefully and reported to the caller.",
    "Governance rules must be enforced on every build.",
    "Personal data must be handled in accordance with the privacy policy.",
    "The system should emit metrics for all observable operations.",
    "The pipeline must complete reliably under normal and degraded conditions.",
    "All external communication must use encrypted channels.",
    "Service performance must be monitored continuously.",
    "The API must follow the versioning contract.",
    "Dependencies must be kept up to date and free of known vulnerabilities.",
    "Configuration values must never be hardcoded in source code.",
    "All code changes must be covered by automated tests.",
    "Deployments must be automated and repeatable.",
    "Incident response procedures must be documented and rehearsed.",
    "Compliance reports must be generated on every release.",
    "Retention schedules must be defined and enforced for all data classes.",
    "The system must support horizontal scaling without data loss.",
]

_AGENT_ROLES: List[Dict[str, Any]] = [
    {"id": "agent.reviewer",     "role": "code_reviewer",       "mandatory": True},
    {"id": "agent.validator",    "role": "spec_validator",       "mandatory": True},
    {"id": "agent.auditor",      "role": "compliance_auditor",   "mandatory": True},
    {"id": "agent.security",     "role": "security_scanner",     "mandatory": True},
    {"id": "agent.deployer",     "role": "deployment_manager",   "mandatory": False},
    {"id": "agent.observer",     "role": "observability_agent",  "mandatory": False},
    {"id": "agent.tester",       "role": "test_runner",          "mandatory": True},
    {"id": "agent.governance",   "role": "governance_enforcer",  "mandatory": True},
]

_ARTIFACT_TYPES: List[Dict[str, Any]] = [
    {"id": "checklist.json",     "canonical_hash": True,  "provenance": "engine"},
    {"id": "manifest.json",      "canonical_hash": True,  "provenance": "engine"},
    {"id": "audit_log.json",     "canonical_hash": False, "provenance": "engine"},
    {"id": "coverage_report.json","canonical_hash": True,  "provenance": "engine"},
    {"id": "compliance_report.json","canonical_hash": True,"provenance": "governance"},
    {"id": "sbom.json",          "canonical_hash": True,  "provenance": "security"},
    {"id": "gap_report.json",    "canonical_hash": False, "provenance": "engine"},
]

_EXECUTION_COMMANDS: List[Dict[str, Any]] = [
    {"id": "step.test",     "command": "pytest tests/"},
    {"id": "step.lint",     "command": "ruff check src/"},
    {"id": "step.typecheck","command": "mypy src/"},
    {"id": "step.build",    "command": "python -m build"},
    {"id": "step.scan",     "command": "trivy fs ."},
    {"id": "step.verify",   "command": "python scripts/verify_determinism.py"},
    {"id": "step.docs",     "command": "mkdocs build"},
    {"id": "step.release",  "command": "python scripts/cut_release.py"},
]

_INVARIANT_RULES: List[Dict[str, Any]] = [
    {"id": "inv.no_empty_sections",  "rule": "sections[*].tasks > 0"},
    {"id": "inv.determinism",        "rule": "output.hash == replay.hash"},
    {"id": "inv.no_pii",             "rule": "output[*].pii == false"},
    {"id": "inv.auth_required",      "rule": "every_request.authenticated == true"},
    {"id": "inv.log_all_events",     "rule": "events[*].logged == true"},
    {"id": "inv.encryption_at_rest", "rule": "storage[*].encrypted == true"},
    {"id": "inv.no_plaintext_secrets","rule": "config[*].secret_plaintext == false"},
    {"id": "inv.schema_valid",       "rule": "spec.schema_version >= 1"},
    {"id": "inv.coverage_complete",  "rule": "checklist.coverage_pct == 1.0"},
    {"id": "inv.test_pass",          "rule": "tests.exit_code == 0"},
    {"id": "inv.retention_enforced", "rule": "data[*].age <= retention.max_days"},
    {"id": "inv.rate_limit_active",  "rule": "api.rate_limit_enabled == true"},
]

_CODEGEN_LANGS: List[str] = ["python", "typescript", "go", "rust", "java"]

_SPARSE_PROSE = textwrap.dedent("""\
    This product requires authentication.
    The system should log all events.
    Users may configure settings.
""")

_DENSE_PROSE = textwrap.dedent("""\
    The system must enforce authentication on every request.
    Every run must produce a deterministic output artifact.
    The engine shall refuse to execute without a valid spec.
    Governance contracts must be honoured at all times.
    The pipeline requires a passing sync before finalizing.
    All mandatory requirements must be covered by checklist items.
    The output must never contain personally identifiable information.
    Errors must be reported with structured error codes.
""")

_TASK_TEMPLATES = [
    "authentication",
    "logging",
    "authorization",
    "session management",
    "data validation",
    "error handling",
]

_INVARIANT_TEMPLATES = [
    {"id": "inv.no_empty_sections", "rule": "sections[*].tasks > 0"},
    {"id": "inv.determinism", "rule": "output.hash == replay.hash"},
    {"id": "inv.no_pii", "rule": "output[*].pii == false"},
    {"id": "inv.auth_required", "rule": "every_request.authenticated == true"},
    {"id": "inv.log_all_events", "rule": "events[*].logged == true"},
]

_INSTRUCTION_TEMPLATES = [
    {"id": "i.run_tests", "type": "command", "steps": ["pytest tests/"]},
    {"id": "i.lint", "type": "command", "steps": ["ruff check src/"]},
    {"id": "i.verify_determinism", "type": "command", "steps": ["python scripts/verify_determinism.py"]},
]

_AGENT_TEMPLATES = [
    {"id": "agent.reviewer", "role": "code_reviewer", "mandatory": True},
    {"id": "agent.validator", "role": "spec_validator", "mandatory": True},
]

_ARTIFACT_CONTRACT_TEMPLATES = {
    "artifacts": [
        {"id": "checklist.json", "canonical_hash": True, "provenance": "engine"},
        {"id": "manifest.json", "canonical_hash": True, "provenance": "engine"},
    ]
}

_PIPELINE_TEMPLATE = {
    "states": ["accepted", "validated", "ready"],
    "initial": "accepted",
    "terminal": "ready",
}


def _make_sections(count: int, prose: str) -> List[Dict[str, Any]]:
    tasks = [_TASK_TEMPLATES[i % len(_TASK_TEMPLATES)] for i in range(max(1, count))]
    return [
        {
            "id": f"section_{i + 1}",
            "name": tasks[i % len(tasks)],
            "tasks": [tasks[i % len(tasks)]],
            "description": prose.strip().splitlines()[i % max(1, len(prose.strip().splitlines()))],
        }
        for i in range(count)
    ]


def _make_invariants(count: int) -> List[Dict[str, Any]]:
    return [_INVARIANT_TEMPLATES[i % len(_INVARIANT_TEMPLATES)] for i in range(count)]


def _make_instructions(count: int = 1) -> List[Dict[str, Any]]:
    return [_INSTRUCTION_TEMPLATES[i % len(_INSTRUCTION_TEMPLATES)] for i in range(count)]


def _make_metadata(product_id: str) -> Dict[str, Any]:
    return {
        "product_id": product_id,
        "spec_format": "canonical_json_v1",
        "spec_version": "0.0",
        "self_host": True,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


# ---------------------------------------------------------------------------
# Tier constructors
# ---------------------------------------------------------------------------

def _tier0_raw(product_id: str, prose: str) -> str:
    """Plain prose — not valid DSL. Returned as string, not JSON."""
    return prose.strip()


def _tier1_structured(
    product_id: str,
    section_count: int,
    prose: str,
    with_agents: bool = False,
    with_artifact_contract: bool = False,
    with_pipeline: bool = False,
) -> Dict[str, Any]:
    spec: Dict[str, Any] = {
        "metadata": _make_metadata(product_id),
        "sections": _make_sections(section_count, prose),
        "model": {"components": [], "nodes": {}},
    }
    if with_agents:
        spec["agents"] = _AGENT_TEMPLATES
    if with_artifact_contract:
        spec["artifact_contract"] = _ARTIFACT_CONTRACT_TEMPLATES
    if with_pipeline:
        spec["pipeline"] = _PIPELINE_TEMPLATE
    return spec


def _tier2_partial(
    product_id: str,
    section_count: int,
    invariant_count: int,
    prose: str,
    with_agents: bool = False,
    with_artifact_contract: bool = False,
    with_pipeline: bool = False,
) -> Dict[str, Any]:
    spec = _tier1_structured(product_id, section_count, prose, with_agents, with_artifact_contract, with_pipeline)
    spec["invariants"] = _make_invariants(invariant_count)
    spec["instructions"] = _make_instructions()
    return spec


def _tier3_full(
    product_id: str,
    section_count: int,
    invariant_count: int,
    prose: str,
    with_agents: bool = True,
    with_artifact_contract: bool = True,
    with_pipeline: bool = True,
) -> Dict[str, Any]:
    spec = _tier2_partial(
        product_id,
        section_count,
        invariant_count,
        prose,
        with_agents,
        with_artifact_contract,
        with_pipeline,
    )
    spec["codegen_targets"] = [{"name": "default", "language": "python"}]
    spec["execution"] = {"steps": [{"id": "step1", "command": "pytest"}]}
    spec["pointer_map"] = {"map": []}
    if "determinism" not in spec:
        spec["determinism"] = {"canonical_json": True, "snapshot_runs": 1}
    return spec


# ---------------------------------------------------------------------------
# Random / fuzz spec generation
# ---------------------------------------------------------------------------

def random_spec(seed: int) -> Tuple[int, str, Any]:
    """Generate a random spec from *seed*.

    Returns ``(tier, stem, content)`` where *content* is either a ``str``
    (raw prose, tier 0) or a ``dict`` (JSON spec, tiers 1-3).
    The stem is deterministic for the seed so results are reproducible.
    """
    rng = _random_module.Random(seed)

    # Weighted towards higher tiers (more structure = more interesting failures)
    tier = rng.choices([0, 1, 2, 3], weights=[1, 2, 3, 4])[0]
    stem = f"fuzz_s{seed:06d}_t{tier}"

    all_reqs: List[str] = [r for reqs in _REQUIREMENT_VOCAB.values() for r in reqs]

    # ---- Tier 0: prose ----
    if tier == 0:
        # Pick 3-8 random requirements as prose lines
        n_lines = rng.randint(3, 8)
        lines = rng.sample(all_reqs, min(n_lines, len(all_reqs)))
        prose = "\n".join(lines)
        return tier, stem, prose

    # ---- Tier 1-3: JSON DSL ----
    section_count  = rng.choices([1, 2, 3, 4, 6], weights=[2, 3, 4, 2, 1])[0]
    invariant_count = rng.choices([0, 1, 2, 3, 5], weights=[2, 3, 4, 3, 1])[0]
    with_agents    = rng.random() < 0.6
    with_contract  = rng.random() < 0.5
    with_pipeline  = rng.random() < 0.4

    # Build sections with varied names and descriptions
    section_names = rng.sample(_SECTION_NAMES, min(section_count, len(_SECTION_NAMES)))
    section_descs = rng.sample(_SECTION_DESCRIPTIONS, min(section_count, len(_SECTION_DESCRIPTIONS)))
    sections = [
        {
            "id": f"section_{i + 1}",
            "name": section_names[i],
            "tasks": [section_names[i]],
            "description": section_descs[i],
        }
        for i in range(section_count)
    ]

    # Pick invariants from the rich pool
    invariant_pool = _INVARIANT_RULES.copy()
    rng.shuffle(invariant_pool)
    invariants = invariant_pool[:invariant_count]

    # Build metadata
    metadata = _make_metadata(stem)
    metadata["spec_version"] = f"0.{rng.randint(0, 9)}"

    spec: Dict[str, Any] = {
        "metadata": metadata,
        "sections": sections,
        "model": {"components": [], "nodes": {}},
    }

    if tier >= 2:
        # Instructions: pick 1-3 random commands
        cmd_pool = _EXECUTION_COMMANDS.copy()
        rng.shuffle(cmd_pool)
        spec["invariants"] = invariants
        spec["instructions"] = [
            {"id": c["id"] + "_instr", "type": "command", "steps": [c["command"]]}
            for c in cmd_pool[:rng.randint(1, 3)]
        ]

    if tier >= 3:
        # Execution steps
        cmd_pool2 = _EXECUTION_COMMANDS.copy()
        rng.shuffle(cmd_pool2)
        spec["execution"] = {
            "steps": [
                {"id": c["id"], "command": c["command"]}
                for c in cmd_pool2[:rng.randint(1, 4)]
            ]
        }
        spec["determinism"] = {"canonical_json": True, "snapshot_runs": rng.randint(1, 3)}
        spec["pointer_map"] = {"map": []}
        # Codegen targets (optional)
        if rng.random() < 0.7:
            lang = rng.choice(_CODEGEN_LANGS)
            spec["codegen_targets"] = [{"name": "default", "language": lang}]

    if with_agents:
        agent_pool = _AGENT_ROLES.copy()
        rng.shuffle(agent_pool)
        spec["agents"] = agent_pool[:rng.randint(1, 3)]

    if with_contract:
        artifact_pool = _ARTIFACT_TYPES.copy()
        rng.shuffle(artifact_pool)
        spec["artifact_contract"] = {
            "artifacts": artifact_pool[:rng.randint(1, 3)]
        }

    if with_pipeline:
        states = ["accepted", "validated", "ready"]
        spec["pipeline"] = {
            "states": states,
            "initial": "accepted",
            "terminal": "ready",
        }

    return tier, stem, spec


def fuzz_corpus(
    n: int,
    base_seed: int = 0,
) -> List[Tuple[int, str, Any]]:
    """Generate *n* random specs starting from *base_seed*.

    Returns a list of ``(tier, stem, content)`` tuples as produced by
    :func:`random_spec`.
    """
    return [random_spec(base_seed + i) for i in range(n)]


def write_fuzz_corpus(
    n: int,
    out_dir: str,
    base_seed: int = 0,
) -> str:
    """Write *n* random specs to *out_dir*, return path to manifest."""
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    entries = fuzz_corpus(n, base_seed)
    manifest_entries = []

    for tier, stem, content in entries:
        if isinstance(content, str):
            fname = f"{stem}.txt"
            fpath = out_path / fname
            fpath.write_text(content)
        else:
            fname = f"{stem}.json"
            fpath = out_path / fname
            fpath.write_text(json.dumps(content, indent=2, sort_keys=True))

        manifest_entries.append({
            "tier": tier,
            "stem": stem,
            "filename": fname,
            "path": str(fpath),
        })

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "fuzz",
        "base_seed": base_seed,
        "total_specs": len(manifest_entries),
        "tier_counts": {
            str(t): sum(1 for e in manifest_entries if e["tier"] == t)
            for t in sorted({e["tier"] for e in manifest_entries})
        },
        "specs": manifest_entries,
    }
    manifest_path = out_path / "specs_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True))
    print(f"  [fuzz-synth] {len(entries)} specs -> {out_path}  (base_seed={base_seed})")
    return str(manifest_path)


# ---------------------------------------------------------------------------
# Corpus definition
# ---------------------------------------------------------------------------

def _corpus_entries() -> List[Tuple[int, str, Dict[str, Any]]]:
    """Returns list of (tier, filename_stem, spec_kwargs)."""
    entries: List[Tuple[int, str, Any]] = []

    # Tier 0: raw prose
    for density, prose in [("sparse", _SPARSE_PROSE), ("dense", _DENSE_PROSE)]:
        entries.append((0, f"t0_raw_{density}", {"prose": prose}))

    # Tier 1: structured skeleton
    for section_count in (1, 3, 6):
        for density, prose in [("sparse", _SPARSE_PROSE), ("dense", _DENSE_PROSE)]:
            pid = f"t1_s{section_count}_{density}"
            entries.append((1, pid, {
                "product_id": pid,
                "section_count": section_count,
                "prose": prose,
                "with_agents": False,
                "with_artifact_contract": False,
                "with_pipeline": False,
            }))
        # variant with all structural flags
        pid = f"t1_s{section_count}_full_flags"
        entries.append((1, pid, {
            "product_id": pid,
            "section_count": section_count,
            "prose": _DENSE_PROSE,
            "with_agents": True,
            "with_artifact_contract": True,
            "with_pipeline": True,
        }))

    # Tier 2: partial DSL
    for section_count in (1, 3):
        for invariant_count in (0, 2, 5):
            for density, prose in [("sparse", _SPARSE_PROSE), ("dense", _DENSE_PROSE)]:
                pid = f"t2_s{section_count}_inv{invariant_count}_{density}"
                entries.append((2, pid, {
                    "product_id": pid,
                    "section_count": section_count,
                    "invariant_count": invariant_count,
                    "prose": prose,
                    "with_agents": invariant_count > 0,
                    "with_artifact_contract": invariant_count > 2,
                    "with_pipeline": False,
                }))

    # Tier 3: full DSL
    for section_count in (1, 3, 6):
        for invariant_count in (0, 2, 5):
            pid = f"t3_s{section_count}_inv{invariant_count}_full"
            entries.append((3, pid, {
                "product_id": pid,
                "section_count": section_count,
                "invariant_count": invariant_count,
                "prose": _DENSE_PROSE,
                "with_agents": True,
                "with_artifact_contract": True,
                "with_pipeline": True,
            }))

    return entries


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def synthesize_corpus(
    out_dir: str,
    tiers: Optional[List[int]] = None,
) -> str:
    """Synthesize specs into `out_dir`, return path to manifest."""
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    allow_tiers = set(tiers) if tiers is not None else {0, 1, 2, 3}
    entries = _corpus_entries()

    manifest_entries = []

    for tier, stem, kwargs in entries:
        if tier not in allow_tiers:
            continue

        if tier == 0:
            fname = f"{stem}.txt"
            fpath = out_path / fname
            fpath.write_text(kwargs["prose"])
        else:
            fname = f"{stem}.json"
            fpath = out_path / fname
            constructors = {1: _tier1_structured, 2: _tier2_partial, 3: _tier3_full}
            spec = constructors[tier](**kwargs)
            fpath.write_text(json.dumps(spec, indent=2, sort_keys=True))

        manifest_entries.append({
            "tier": tier,
            "stem": stem,
            "filename": fname,
            "path": str(fpath),
            "kwargs": {k: v for k, v in kwargs.items() if k != "prose"},
        })
        print(f"  [synth] tier={tier}  {fname}")

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_specs": len(manifest_entries),
        "tier_counts": {
            str(t): sum(1 for e in manifest_entries if e["tier"] == t)
            for t in sorted(allow_tiers)
        },
        "specs": manifest_entries,
    }
    manifest_path = out_path / "specs_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True))
    print(f"  [synth] manifest -> {manifest_path}  ({len(manifest_entries)} specs)")
    return str(manifest_path)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _cli(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Synthesize a parametric spec corpus for ShieldCraft learning trials."
    )
    parser.add_argument("--out", default="spec_trials/generated",
                        help="Output directory (default: spec_trials/generated)")
    parser.add_argument("--tiers", nargs="*", type=int, choices=[0, 1, 2, 3],
                        help="Which tiers to generate (default: all)")
    parser.add_argument("--fuzz", type=int, metavar="N",
                        help="Generate N random fuzz specs instead of the fixed corpus")
    parser.add_argument("--fuzz-seed", type=int, default=0, metavar="SEED",
                        help="Base seed for random spec generation (default: 0)")
    args = parser.parse_args(argv)

    if args.fuzz:
        print(f"Generating {args.fuzz} fuzz specs (base_seed={args.fuzz_seed}) -> {args.out}")
        manifest_path = write_fuzz_corpus(args.fuzz, args.out, base_seed=args.fuzz_seed)
        print(f"Done. Manifest: {manifest_path}")
    else:
        print(f"Synthesizing corpus -> {args.out}")
        manifest_path = synthesize_corpus(args.out, args.tiers)
        print(f"Done. Manifest: {manifest_path}")
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
