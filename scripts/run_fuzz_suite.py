#!/usr/bin/env python3
"""Fuzz evaluation suite for the ShieldCraft Engine.

Generates hundreds or thousands of random specs via :mod:`spec_synthesizer`,
runs the engine evaluation loop on each, and reports per-spec quality/
completeness results together with failure patterns.

This complements the parametric learning trial (``run_learning_trial.py``).
Where the learning trial runs a *fixed* 32-spec corpus to verify known
shapes, the fuzz suite explores the space by generating novel random specs
and checking that the engine's checklist quality and completeness hold.

Failure patterns are bucketed by root cause so you can see *why* specs
fail and prioritise engine fixes.

Usage
-----
    # Quick smoke run (100 specs, fast)
    PYTHONPATH=src python scripts/run_fuzz_suite.py --n 100

    # Full fuzz run (1 000 specs, multiple seeds)
    PYTHONPATH=src python scripts/run_fuzz_suite.py --n 1000 --seed 42

    # Run and regenerate tests/property/
    PYTHONPATH=src python scripts/run_fuzz_suite.py --n 500 --gen-tests

    # Fuzz over existing spec directory
    PYTHONPATH=src python scripts/run_fuzz_suite.py --spec-dir spec_trials/fuzz

Environment variables
---------------------
SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY  Set to "1" to bypass the sync gate.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import traceback
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_project_root = Path(__file__).resolve().parents[1]
if str(_project_root / "src") not in sys.path:
    sys.path.insert(0, str(_project_root / "src"))
if str(_project_root / "scripts") not in sys.path:
    sys.path.insert(0, str(_project_root / "scripts"))

os.environ.setdefault("SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY", "1")

# ---------------------------------------------------------------------------
# Import evaluation helpers from run_learning_trial (single source of truth)
# ---------------------------------------------------------------------------

from run_learning_trial import (  # noqa: E402
    _run_single_spec,
    _load_json,
    _safe_write,
    _produce_evaluation_artifacts,
    _build_minimal_completeness,
)

from spec_synthesizer import fuzz_corpus, write_fuzz_corpus  # noqa: E402

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Thresholds that a spec must meet to be considered "passed"
QUALITY_THRESHOLD = 0.80   # ≥80 % of items must be VALID
COMPLETE_THRESHOLD = 0.70  # ≥70 % of requirements covered (tier 2+)
GRADE_PASS = {"A", "B"}

# Tier label for display
_TIER_LABELS = {0: "prose", 1: "structured", 2: "partial-DSL", 3: "full-DSL"}


# ---------------------------------------------------------------------------
# Failure classifier
# ---------------------------------------------------------------------------

def _classify_failure(result: Dict[str, Any], spec_path: Path) -> List[str]:
    """Return a list of short failure-category strings for one spec result."""
    categories: List[str] = []

    if not result.get("checklist_emitted"):
        categories.append("no_checklist_emitted")
        return categories

    if result.get("quality_ratio", 1.0) < QUALITY_THRESHOLD:
        categories.append("low_quality_ratio")

    if result.get("readiness_grade", "F") not in GRADE_PASS:
        categories.append(f"grade_{result.get('readiness_grade','F')}")

    # Check tier — only enforce completeness for tier 2+
    tier = _infer_tier(spec_path)
    if tier >= 2 and result.get("complete_pct", 0.0) < COMPLETE_THRESHOLD:
        categories.append("low_completeness")

    # Look for INVALID items in the quality file
    spec_outdir = Path(result.get("spec_outdir", ""))
    if spec_outdir.exists():
        qf = spec_outdir / "checklist_quality.json"
        if qf.exists():
            q = _load_json(str(qf)) or {}
            invalid = int(q.get("invalid_items") or 0)
            if invalid > 0:
                categories.append(f"invalid_items_{invalid}")

    return categories if categories else []


def _infer_tier(spec_path: Path) -> int:
    name = spec_path.stem
    if name.startswith("t0_") or name.startswith("fuzz_s") and "_t0" in name:
        return 0
    if "_t1" in name or name.startswith("t1_"):
        return 1
    if "_t2" in name or name.startswith("t2_"):
        return 2
    if "_t3" in name or name.startswith("t3_"):
        return 3
    # Infer from file extension
    if spec_path.suffix == ".txt":
        return 0
    # Try to read the spec and check for DSL keys
    try:
        data = json.loads(spec_path.read_text())
        keys = set(data.keys())
        if "execution" in keys and "invariants" in keys:
            return 3
        if "invariants" in keys:
            return 2
        if "sections" in keys:
            return 1
    except Exception:
        pass
    return 1   # default


# ---------------------------------------------------------------------------
# Report renderer
# ---------------------------------------------------------------------------

def _render_report(
    results: List[Dict[str, Any]],
    duration_s: float,
    out_path: Path,
) -> str:
    """Write a Markdown summary report and return its path."""
    total = len(results)
    passed = sum(1 for r in results if r.get("passed"))
    failed = total - passed

    failure_cats: Counter = Counter()
    for r in results:
        for cat in r.get("failure_categories", []):
            failure_cats[cat] += 1

    tier_stats: Dict[int, Dict[str, int]] = defaultdict(lambda: {"total": 0, "passed": 0})
    for r in results:
        t = r.get("tier", -1)
        tier_stats[t]["total"] += 1
        if r.get("passed"):
            tier_stats[t]["passed"] += 1

    lines = [
        "# ShieldCraft Fuzz Suite Report",
        "",
        f"**Date:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"**Total specs:** {total}",
        f"**Passed:** {passed} ({100 * passed // max(1, total)}%)",
        f"**Failed:** {failed}",
        f"**Duration:** {duration_s:.1f}s",
        "",
        "## Pass rate by tier",
        "",
        "| Tier | Label | Passed | Total | Rate |",
        "|------|-------|--------|-------|------|",
    ]
    for t in sorted(tier_stats):
        s = tier_stats[t]
        rate = 100 * s["passed"] // max(1, s["total"])
        lines.append(f"| {t} | {_TIER_LABELS.get(t,'?')} | {s['passed']} | {s['total']} | {rate}% |")

    if failure_cats:
        lines += [
            "",
            "## Failure categories",
            "",
            "| Category | Count |",
            "|----------|-------|",
        ]
        for cat, cnt in failure_cats.most_common():
            lines.append(f"| `{cat}` | {cnt} |")

    # Top 5 failing specs
    failing = [r for r in results if not r.get("passed")]
    if failing:
        lines += ["", "## Sample failures (up to 10)", ""]
        for r in failing[:10]:
            cats = ", ".join(r.get("failure_categories", []))
            lines.append(
                f"- `{r.get('spec_stem','?')}` tier={r.get('tier','?')} "
                f"quality={r.get('quality_ratio',0):.2f} "
                f"complete={r.get('complete_pct',0):.2f} "
                f"grade={r.get('readiness_grade','?')} — {cats}"
            )

    report_path = out_path / "fuzz_report.md"
    report_path.write_text("\n".join(lines) + "\n")
    return str(report_path)


# ---------------------------------------------------------------------------
# Test generator
# ---------------------------------------------------------------------------

_TEST_HEADER = """\
\"\"\"Auto-generated fuzz property tests.

Generated by run_fuzz_suite.py — do not edit by hand.
Re-generate with:  PYTHONPATH=src python scripts/run_fuzz_suite.py --gen-tests
\"\"\"
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parents[{depth}]
if str(_PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT / "src"))
os.environ.setdefault("SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY", "1")


def _run_spec(spec_path: Path, outdir: Path) -> dict:
    \"\"\"Run the engine on *spec_path* and return the result dict.\"\"\"
    # Import lazily so the module is only loaded when a test actually runs
    from run_learning_trial import _run_single_spec  # type: ignore
    import sys as _sys
    _scripts = str(_PROJECT_ROOT / "scripts")
    if _scripts not in _sys.path:
        _sys.path.insert(0, _scripts)
    return _run_single_spec(spec_path, "", outdir)


"""

_PARAMETRIZE_ITEM = "    pytest.param({seed!r}, {tier!r}, {stem!r}, id={stem!r}),"

_TEST_BODY = '''
@pytest.mark.parametrize("seed,tier,stem", [
{params}
])
def test_fuzz_spec_quality(seed: int, tier: int, stem: str, tmp_path: Path) -> None:
    \"\"\"Engine must produce a quality checklist for every random spec.\"\"\"
    import sys as _sys
    _scripts = str(Path(__file__).resolve().parents[{depth}] / "scripts")
    if _scripts not in _sys.path:
        _sys.path.insert(0, _scripts)
    from spec_synthesizer import random_spec  # type: ignore

    _tier, _stem, content = random_spec(seed)
    assert _tier == tier, f"seed {{seed}} tier mismatch"

    spec_dir = tmp_path / "specs"
    spec_dir.mkdir()
    if isinstance(content, str):
        spec_path = spec_dir / f"{{stem}}.txt"
        spec_path.write_text(content)
    else:
        spec_path = spec_dir / f"{{stem}}.json"
        spec_path.write_text(json.dumps(content, indent=2))

    outdir = tmp_path / "out"
    outdir.mkdir()
    result = _run_spec(spec_path, outdir)

    # Every spec must emit at least one checklist item
    assert result.get("checklist_emitted"), (
        f"Engine produced no checklist items for seed={{seed}} ({{stem}})"
    )

    # Quality: ≥{quality_pct}% of items must be VALID
    qr = result.get("quality_ratio", 0.0)
    assert qr >= {quality_threshold:.2f}, (
        f"Quality ratio {{qr:.2f}} < {quality_threshold:.2f} for seed={{seed}} ({{stem}})"
    )

    # Completeness: tier 2+ specs must cover ≥{complete_pct}% of requirements
    if tier >= 2:
        cp = result.get("complete_pct", 0.0)
        assert cp >= {complete_threshold:.2f}, (
            f"Completeness {{cp:.2f}} < {complete_threshold:.2f} for seed={{seed}} ({{stem}})"
        )
'''


def _write_property_tests(
    entries: List[Tuple[int, str, Any]],
    base_seed: int,
    out_dir: Path,
    quality_threshold: float = QUALITY_THRESHOLD,
    complete_threshold: float = COMPLETE_THRESHOLD,
) -> str:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "__init__.py").write_text("")

    # depth from tests/property to project root is 2
    depth = 2

    params = "\n".join(
        _PARAMETRIZE_ITEM.format(seed=base_seed + i, tier=tier, stem=stem)
        for i, (tier, stem, _) in enumerate(entries)
    )

    content = (
        _TEST_HEADER.format(depth=depth)
        + _TEST_BODY.format(
            params=params,
            depth=depth,
            quality_threshold=quality_threshold,
            quality_pct=int(quality_threshold * 100),
            complete_threshold=complete_threshold,
            complete_pct=int(complete_threshold * 100),
        )
    )

    test_path = out_dir / "test_fuzz_property.py"
    test_path.write_text(content)
    return str(test_path)


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

def run_fuzz(
    n: int,
    base_seed: int = 0,
    spec_dir: Optional[str] = None,
    artifacts_dir: str = "fuzz_artifacts",
    gen_tests: bool = True,
    tests_dir: str = "tests/property",
    quality_threshold: float = QUALITY_THRESHOLD,
    complete_threshold: float = COMPLETE_THRESHOLD,
    schema: str = "",
) -> Dict[str, Any]:
    import time

    t_start = time.monotonic()

    artifacts_path = Path(artifacts_dir)
    artifacts_path.mkdir(parents=True, exist_ok=True)

    # Step 1: generate or load specs
    if spec_dir:
        spec_files = sorted(Path(spec_dir).glob("*.json")) + sorted(Path(spec_dir).glob("*.txt"))
        # Build a (tier, stem, content) list for test generation
        entries: List[Tuple[int, str, Any]] = []
        for sf in spec_files:
            tier = _infer_tier(sf)
            content: Any
            try:
                content = json.loads(sf.read_text())
            except Exception:
                content = sf.read_text()
            entries.append((tier, sf.stem, content))
        print(f"[fuzz] Loaded {len(spec_files)} specs from {spec_dir}")
    else:
        print(f"[fuzz] Generating {n} random specs (base_seed={base_seed}) …")
        entries = fuzz_corpus(n, base_seed)
        # Write specs to disk so _run_single_spec can read them
        spec_path_dir = artifacts_path / "specs"
        spec_path_dir.mkdir(exist_ok=True)
        spec_files = []
        for tier, stem, content in entries:
            if isinstance(content, str):
                p = spec_path_dir / f"{stem}.txt"
                p.write_text(content)
            else:
                p = spec_path_dir / f"{stem}.json"
                p.write_text(json.dumps(content, indent=2, sort_keys=True))
            spec_files.append(p)

    print(f"[fuzz] Running engine on {len(spec_files)} specs …")

    results: List[Dict[str, Any]] = []
    for idx, spec_path in enumerate(spec_files, 1):
        result = _run_single_spec(spec_path, schema, artifacts_path)

        # _run_single_spec creates artifacts_path / spec_stem
        spec_outdir = artifacts_path / spec_path.stem
        result["spec_outdir"] = str(spec_outdir)

        tier = _infer_tier(spec_path)
        result["tier"] = tier

        # Determine pass/fail
        quality_ok = result.get("quality_ratio", 0.0) >= quality_threshold
        grade_ok = result.get("readiness_grade", "F") in GRADE_PASS
        complete_ok = (
            tier < 2
            or result.get("complete_pct", 0.0) >= complete_threshold
        )
        result["passed"] = quality_ok and grade_ok and complete_ok
        result["failure_categories"] = _classify_failure(result, spec_path)

        if idx % 50 == 0 or idx == len(spec_files):
            passed_so_far = sum(1 for r in results if r.get("passed"))
            print(f"  [{idx:4d}/{len(spec_files)}] pass={passed_so_far}")

        results.append(result)

    duration = time.monotonic() - t_start

    # Step 2: aggregate
    total = len(results)
    passed = sum(1 for r in results if r.get("passed"))
    pass_rate = passed / max(1, total)

    # Step 3: report
    report_path = _render_report(results, duration, artifacts_path)

    # Step 4: write summary JSON
    summary = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "base_seed": base_seed,
        "total_specs": total,
        "passed": passed,
        "failed": total - passed,
        "pass_rate": round(pass_rate, 4),
        "duration_s": round(duration, 2),
        "quality_threshold": quality_threshold,
        "complete_threshold": complete_threshold,
        "results": results,
    }
    summary_path = artifacts_path / "fuzz_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, default=str))

    # Step 5: generate property tests
    if gen_tests:
        test_path = _write_property_tests(
            entries,
            base_seed=base_seed if not spec_dir else 0,
            out_dir=Path(tests_dir),
            quality_threshold=quality_threshold,
            complete_threshold=complete_threshold,
        )
        print(f"[fuzz] Property tests -> {test_path}")

    print(f"\n[fuzz] Results: {passed}/{total} passed ({100*pass_rate:.1f}%) in {duration:.1f}s")
    print(f"[fuzz] Report  -> {report_path}")
    print(f"[fuzz] Summary -> {summary_path}")

    return summary


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _cli(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="ShieldCraft fuzz evaluation suite")
    parser.add_argument("--n", type=int, default=100, metavar="N",
                        help="Number of random specs to generate (default: 100)")
    parser.add_argument("--seed", type=int, default=0, metavar="SEED",
                        help="Base random seed (default: 0)")
    parser.add_argument("--spec-dir", metavar="DIR",
                        help="Run against existing spec directory instead of generating")
    parser.add_argument("--out", default="fuzz_artifacts", metavar="DIR",
                        help="Artifacts output directory (default: fuzz_artifacts)")
    parser.add_argument("--gen-tests", action="store_true", default=True,
                        help="Generate tests/property/test_fuzz_property.py (default: on)")
    parser.add_argument("--no-gen-tests", dest="gen_tests", action="store_false")
    parser.add_argument("--tests-dir", default="tests/property", metavar="DIR",
                        help="Where to write property tests (default: tests/property)")
    parser.add_argument("--quality", type=float, default=QUALITY_THRESHOLD,
                        help=f"Quality pass threshold (default: {QUALITY_THRESHOLD})")
    parser.add_argument("--completeness", type=float, default=COMPLETE_THRESHOLD,
                        help=f"Completeness pass threshold (default: {COMPLETE_THRESHOLD})")
    args = parser.parse_args(argv)

    summary = run_fuzz(
        n=args.n,
        base_seed=args.seed,
        spec_dir=args.spec_dir,
        artifacts_dir=args.out,
        gen_tests=args.gen_tests,
        tests_dir=args.tests_dir,
        quality_threshold=args.quality,
        complete_threshold=args.completeness,
    )
    return 0 if summary["pass_rate"] >= 1.0 else 1


if __name__ == "__main__":
    sys.exit(_cli())
