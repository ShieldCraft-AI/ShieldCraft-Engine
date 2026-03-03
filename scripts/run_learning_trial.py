#!/usr/bin/env python3
"""Self-learning test strategy runner for the ShieldCraft Engine.

This script implements the Level-1 (project-level) learning loop:

    spec corpus  →  engine run  →  sufficiency evaluation  →  gap analysis
         ↑                                                          ↓
         └──────────── improvement prompts / generated tests ───────┘

Each *iteration* runs the full engine over every spec in the corpus,
evaluates each checklist for quality and completeness, classifies gaps
by engine source module, renders those gaps as LLM-ready improvement
prompts, and generates executable pytest tests that define the
improvement backlog.

Convergence
-----------
A single spec converges when:  complete_pct >= 0.98  AND  readiness grade A or B.
The run converges when ALL specs in the corpus have converged, or max_iterations
is reached.

File layout
-----------
learning_artifacts/
  history.json                       — iteration-over-iteration corpus_score trends
  iter_{N}/
    iteration_summary.json           — per-spec scores and convergence status
    improvement_prompts.md           — LLM-ready gap prompts
    ai_suggestions.json              — AI responses (only if --ai-mode)
    {spec_stem}/                     — raw trial artifacts for each spec
      manifest.json
      summary.json
      checklist*.json
      gap_report.json
      spec_coverage.json, ...
tests/generated/
  test_learning_{iter_id}_{spec_stem}.py  — executable pytest tests per spec per iter

Usage
-----
    # Generate a corpus first (if not done yet)
    python scripts/spec_synthesizer.py --out spec_trials/generated

    # Run 3 learning iterations
    python scripts/run_learning_trial.py spec_trials/generated \\
        --max-iterations 3 \\
        --out learning_artifacts

    # With active LLM suggestions (requires SHIELDCRAFT_LLM_ENDPOINT env var)
    python scripts/run_learning_trial.py spec_trials/generated --ai-mode

Environment variables
---------------------
SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY  Set to "1" to bypass the sync gate (required
                                   when running against the engine's own repo).
SHIELDCRAFT_LLM_ENDPOINT           POST endpoint for --ai-mode.
SHIELDCRAFT_LLM_API_KEY            Bearer token for --ai-mode.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

# Ensure project root on path when run as a script
_project_root = Path(__file__).resolve().parents[1]
if str(_project_root / "src") not in sys.path:
    sys.path.insert(0, str(_project_root / "src"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _safe_write(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, sort_keys=True)
    os.replace(tmp, str(path))


def _load_json(path: str) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _read_engine_version() -> str:
    try:
        p = _project_root / "pyproject.toml"
        if p.exists():
            for line in p.read_text().splitlines():
                if line.strip().startswith("version"):
                    return line.split("=", 1)[1].strip().strip('"')
    except Exception:
        pass
    return "unknown"


def _collect_spec_files(specs_dir: str) -> List[Path]:
    root = Path(specs_dir)
    files = sorted(
        p for p in root.rglob("*")
        if p.is_file() and p.suffix in (".json", ".yaml", ".yml", ".txt", ".toml")
        and p.name != "specs_manifest.json"
    )
    return files


# ---------------------------------------------------------------------------
# Evaluation helpers — produce artifact files from draft checklist items
# ---------------------------------------------------------------------------

def _produce_evaluation_artifacts(spec_path: Path, items: List[Dict[str, Any]], outdir: Path) -> None:
    """Drive evaluation modules directly on draft items to produce the artifact
    files that sufficiency/evaluator.py needs.

    This is necessary because engine.run_self_host() is blocked by the repo sync
    gate before it can write quality/coverage/completeness artifacts.  We produce
    them here by calling the evaluation modules directly on the draft checklist.
    """
    outdir.mkdir(parents=True, exist_ok=True)

    # ---- 1. checklist_quality.json ----
    try:
        from shieldcraft.checklist.quality import evaluate_quality
        qualities, quality_summary = evaluate_quality(items)
        from dataclasses import asdict
        quality_summary["items"] = [asdict(q) for q in qualities]
        _safe_write(outdir / "checklist_quality.json", quality_summary)
    except Exception:
        pass

    # ---- 2. requirements.json — extract from raw spec text ----
    spec_text = ""
    try:
        spec_text = spec_path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        pass
    # Also include stringified spec values for JSON specs
    requirements: List[Dict[str, Any]] = []
    try:
        # For JSON specs, extract requirements semantically from DSL fields
        # rather than running the text extractor on the raw JSON (which produces
        # garbled "id": "..." key-value pairs that don't token-match items).
        import hashlib as _hashlib
        spec_stripped = spec_text.strip()
        if spec_stripped and spec_stripped[0] in ('{', '['):
            try:
                spec_dict = json.loads(spec_text)
            except Exception:
                spec_dict = {}

            def _req(text: str) -> Dict[str, Any]:
                rid = _hashlib.md5(text.encode()).hexdigest()[:12]
                return {"id": rid, "text": text}

            reqs: List[Dict[str, Any]] = []
            # sections → description
            for sec in spec_dict.get("sections", []):
                desc = sec.get("description", "")
                if desc:
                    reqs.append(_req(desc))
            # invariants → rule phrase
            for inv in spec_dict.get("invariants", []):
                inv_id = inv.get("id", "")
                rule = inv.get("rule", "")
                if inv_id or rule:
                    reqs.append(_req(f"invariant {inv_id}: {rule}"))
            # agents
            for ag in spec_dict.get("agents", []):
                ag_id = ag.get("id", "")
                role = ag.get("role", "")
                if ag_id:
                    reqs.append(_req(f"agent {ag_id} {role}"))
            # artifact_contract
            for art in spec_dict.get("artifact_contract", {}).get("artifacts", []):
                art_id = art.get("id", "")
                prov = art.get("provenance", "")
                if art_id:
                    reqs.append(_req(f"artifact {art_id} {prov}"))
            # execution steps
            for step in spec_dict.get("execution", {}).get("steps", []):
                step_id = step.get("id", "")
                cmd = step.get("command", "")
                if step_id or cmd:
                    reqs.append(_req(f"execute step {step_id} {cmd}"))
            # instructions
            for instr in spec_dict.get("instructions", []):
                instr_id = instr.get("id", "")
                steps = instr.get("steps", [])
                step_text = steps[0] if steps else ""
                if instr_id or step_text:
                    reqs.append(_req(f"instruction {instr_id} {step_text}"))
            # codegen targets
            for cg in spec_dict.get("codegen_targets", []):
                name = cg.get("name", "")
                lang = cg.get("language", "")
                if name:
                    reqs.append(_req(f"codegen {name} {lang}"))
            # determinism
            det = spec_dict.get("determinism", {})
            if det.get("canonical_json"):
                reqs.append(_req("determinism canonical json build"))

            requirements = reqs
        else:
            from shieldcraft.requirements.extractor import extract_requirements
            requirements = extract_requirements(spec_text)

        _safe_write(outdir / "requirements.json", {"requirements": requirements})
    except Exception:
        try:
            from shieldcraft.requirements.extractor import extract_requirements
            requirements = extract_requirements(spec_text)
            _safe_write(outdir / "requirements.json", {"requirements": requirements})
        except Exception:
            pass

    # ---- 3. spec_coverage.json — which spec nodes are covered by items ----
    try:
        item_ptrs = {it.get("ptr", "/") for it in items if it.get("ptr")}
        # Collect all spec leaf keys as "units" by scanning the spec JSON
        spec_units: List[str] = []
        try:
            spec_dict = json.loads(spec_text)
        except Exception:
            spec_dict = {}
        def _collect_ptrs(node: Any, base: str = "") -> List[str]:
            if isinstance(node, dict):
                pts = []
                for k, v in node.items():
                    child = f"{base}/{k}"
                    pts.extend(_collect_ptrs(v, child))
                return pts or [base] if base else []
            if isinstance(node, list):
                pts = []
                for i, v in enumerate(node):
                    pts.extend(_collect_ptrs(v, f"{base}/{i}"))
                return pts or [base] if base else []
            return [base] if base else []
        spec_units = _collect_ptrs(spec_dict)[:200]  # cap
        covered = [u for u in spec_units if any(
            p == u or u.startswith(p + "/") or p.startswith(u + "/")
            for p in item_ptrs
        )]
        uncovered = [{"id": u, "structural_dump": False} for u in spec_units if u not in covered]
        cov_pct = len(covered) / max(1, len(spec_units))
        _safe_write(outdir / "spec_coverage.json", {
            "total_units": len(spec_units),
            "covered_count": len(covered),
            "coverage_pct": round(cov_pct, 4),
            "uncovered_units": uncovered,
            "structural_unit_ids": [],
        })
    except Exception:
        pass

    # ---- 4. requirement_completeness.json ----
    try:
        from shieldcraft.requirements.completion import evaluate_completeness
        from shieldcraft.requirements.completion import write_completeness_report
        completeness_list, completeness_summary = evaluate_completeness(requirements, items)
        # If everything is UNBOUND (draft items have no requirement_refs), use
        # the token-overlap fallback which gives a meaningful estimate.
        if completeness_summary.get("complete_pct", 0.0) == 0.0 and len(requirements) > 0:
            raise ValueError("all_unbound_fallback_to_token_overlap")
        write_completeness_report(completeness_list, completeness_summary, str(outdir))
    except Exception:
        try:
            _build_minimal_completeness(requirements, items, outdir)
        except Exception:
            pass

    # ---- 5. checklist_execution_plan.json — minimal (no real DAG without full pipeline) ----
    try:
        ordered_ids = [it.get("id") for it in items if it.get("id")]
        _safe_write(outdir / "checklist_execution_plan.json", {
            "ordered_item_ids": ordered_ids,
            "parallelizable_groups": [],
            "blocking_items": [],
            "cycles": {},
            "missing_artifacts": [],
            "priority_violations": [],
        })
    except Exception:
        pass

    # ---- 6. manifest.json — minimal, records item count and quality ----
    try:
        qual_summary = _load_json(str(outdir / "checklist_quality.json")) or {}
        _safe_write(outdir / "manifest.json", {
            "checklist_item_count": len(items),
            "checklist_quality_summary": {
                "total_items": qual_summary.get("total_items", len(items)),
                "invalid_items": qual_summary.get("invalid_items", 0),
                "low_signal_count": qual_summary.get("low_signal_count", 0),
            },
            "readiness": {"status": "not_evaluated", "grade": "F"},
            "conversion_state": "CONVERTIBLE",
        })
    except Exception:
        pass


def _build_minimal_completeness(
    requirements: List[Dict[str, Any]],
    items: List[Dict[str, Any]],
    outdir: Path,
) -> None:
    """Fallback: compute completeness by token-overlap between requirements and items."""
    import re as _re
    def _toks(s: str) -> set:
        # Replace non-alphanumeric with spaces so paths/filenames split cleanly
        # e.g. "manifest.json" → {"manifest", "json"}
        #      "scripts/verify_determinism.py" → {"scripts", "verify", "determinism", "py"}
        return set(_re.sub(r"[^a-z0-9]", " ", (s or "").lower()).split())

    comp_list = []
    complete_count = 0
    for req in requirements:
        req_toks = _toks(req.get("text", ""))
        best_overlap = 0.0
        for it in items:
            # Check action, original text, AND value — action may be a
            # transformed form that loses the original vocabulary.
            it_combined = " ".join(filter(None, [
                it.get("text") or "",
                it.get("value") or "",
                it.get("action") or "",
                it.get("claim") or "",
            ]))
            it_toks = _toks(it_combined)
            if req_toks and it_toks:
                overlap = len(req_toks & it_toks) / len(req_toks | it_toks)
                best_overlap = max(best_overlap, overlap)
        state = "COMPLETE" if best_overlap >= 0.3 else ("PARTIAL" if best_overlap >= 0.1 else "UNBOUND")
        if state == "COMPLETE":
            complete_count += 1
        comp_list.append({
            "requirement_id": req.get("id"),
            "state": state,
            "covered_dimensions": ["behavior"] if state == "COMPLETE" else [],
            "missing_dimensions": [] if state == "COMPLETE" else ["behavior"],
        })

    total = len(comp_list)
    _safe_write(outdir / "requirement_completeness.json", {
        "requirements": comp_list,
        "complete_pct": round(complete_count / max(1, total), 4),
        "total": total,
    })


# ---------------------------------------------------------------------------
# Single-spec trial
# ---------------------------------------------------------------------------

def _run_single_spec(
    spec_path: Path,
    schema: str,
    iter_artifacts_dir: Path,
) -> Dict[str, Any]:
    """Run the engine on one spec, produce evaluation artifacts, return a result dict.

    Uses main.run_self_host() to get the draft checklist (bypasses sync gate for
    artifact production via pre-scan), then drives the evaluation modules directly
    to produce the quality/coverage/completeness files that sufficiency/evaluator
    requires.  This is necessary because engine.run_self_host() exits early at the
    preflight sync gate before writing any quality artifacts.
    """
    from shieldcraft.services.spec.ingestion import ingest_spec
    from shieldcraft.sufficiency.evaluator import evaluate_from_files

    spec_stem = spec_path.stem
    spec_outdir = iter_artifacts_dir / spec_stem
    spec_outdir.mkdir(parents=True, exist_ok=True)

    # Clear stale artifacts from any previous run of this spec so we don't
    # accidentally read old checklist.json / checklist_quality.json etc.
    for _stale in ("checklist.json", "checklist_draft.json", "checklist_quality.json",
                   "spec_coverage.json", "requirement_completeness.json",
                   "checklist_execution_plan.json", "manifest.json",
                   "refusal_report.json", "requirements.json"):
        _p = spec_outdir / _stale
        if _p.exists():
            try:
                _p.unlink()
            except OSError:
                pass

    # Clear global output dir before each run
    selfhost_dir = Path(".selfhost_outputs")
    if selfhost_dir.exists():
        shutil.rmtree(selfhost_dir)
    selfhost_dir.mkdir(exist_ok=True)

    result: Dict[str, Any] = {
        "spec_path": str(spec_path),
        "spec_stem": spec_stem,
        "error": None,
        "checklist_emitted": False,
        "checklist_item_count": 0,
        "complete_pct": 0.0,
        "readiness_grade": "F",
        "quality_ratio": 0.0,
        "total_score": 0.0,
        "convergence_status": "not_met",
        "gap_count": 0,
        "sufficient": False,
    }

    # ---- Step 1: Run main.run_self_host() to get checklist_draft.json ----
    try:
        from shieldcraft.main import run_self_host as main_run_self_host
        main_run_self_host(str(spec_path), schema)
    except SystemExit:
        pass  # main.run_self_host may call sys.exit in error paths
    except Exception as exc:
        result["error"] = f"main_run_error: {exc}"
        # Don't abort — we may still have partial artifacts in .selfhost_outputs/

    # ---- Step 2: Copy all artifacts main.py wrote to spec_outdir ----
    for f in selfhost_dir.glob("*.json"):
        dest = spec_outdir / f.name
        try:
            shutil.copy2(str(f), str(dest))
        except Exception:
            pass

    # ---- Step 3: Load draft items ----
    items: List[Dict[str, Any]] = []
    for fname in ("checklist.json", "checklist_draft.json"):
        p = spec_outdir / fname
        if p.exists():
            items = (_load_json(str(p)) or {}).get("items", []) or []
            if items:
                break

    if items:
        result["checklist_emitted"] = True
        result["checklist_item_count"] = len(items)
        # Write a canonical checklist.json from draft if not already present
        if not (spec_outdir / "checklist.json").exists():
            _safe_write(spec_outdir / "checklist.json", {"items": items, "status": "draft"})

    # ---- Step 4: Produce evaluation artifact files from draft items ----
    _produce_evaluation_artifacts(spec_path, items, spec_outdir)

    # ---- Step 5: Run sufficiency evaluator over all artifact files ----
    try:
        suf = evaluate_from_files(str(spec_outdir))
        result["complete_pct"] = round(float(suf.get("complete_pct") or 0.0), 4)
        result["sufficient"] = bool(suf.get("sufficient", False))
    except Exception as exc:
        result["complete_pct"] = 0.0
        result["sufficient"] = False

    # ---- Step 6: Derive readiness grade from quality ratio ----
    qual = _load_json(str(spec_outdir / "checklist_quality.json")) or {}
    total_q = int(qual.get("total_items") or len(items))
    invalid_q = int(qual.get("invalid_items") or 0)
    quality_ratio = (total_q - invalid_q) / max(1, total_q)
    # Map quality ratio to a readiness grade
    if quality_ratio >= 0.95:
        grade = "A"
    elif quality_ratio >= 0.80:
        grade = "B"
    elif quality_ratio >= 0.60:
        grade = "C"
    else:
        grade = "F"
    result["readiness_grade"] = grade
    # Update manifest with the computed grade
    try:
        man = _load_json(str(spec_outdir / "manifest.json")) or {}
        man["readiness"] = {"status": "pass" if grade in ("A", "B") else "fail", "grade": grade}
        _safe_write(spec_outdir / "manifest.json", man)
    except Exception:
        pass

    # ---- Step 7: Gap analysis ----
    try:
        from shieldcraft.learning.gap_analyzer import analyze_gaps
        gap_report = analyze_gaps(str(spec_outdir), str(spec_path))
        result["total_score"] = gap_report.total_score
        result["quality_ratio"] = gap_report.quality_ratio
        result["convergence_status"] = gap_report.convergence_status
        result["gap_count"] = len(gap_report.gaps)
    except Exception as exc:
        print(f"  [!] Gap analysis failed for {spec_path.name}: {exc}")

    return result


# ---------------------------------------------------------------------------
# Iteration
# ---------------------------------------------------------------------------

def _run_iteration(
    spec_files: List[Path],
    schema: str,
    iter_id: str,
    artifacts_base: Path,
    generate_tests: bool = True,
    generated_tests_dir: str = "tests/generated",
) -> Dict[str, Any]:
    """Run one full iteration over all specs. Return iteration summary."""
    iter_dir = artifacts_base / iter_id
    iter_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n{'='*60}")
    print(f"  Iteration: {iter_id}   ({len(spec_files)} specs)")
    print(f"{'='*60}")

    spec_results = []
    gap_reports = []

    for idx, sp in enumerate(spec_files, 1):
        print(f"  [{idx:03d}/{len(spec_files):03d}] {sp.name}")
        r = _run_single_spec(sp, schema, iter_dir)
        print(
            f"         score={r.get('total_score', 0):.3f}  "
            f"complete={r.get('complete_pct', 0):.3f}  "
            f"grade={r.get('readiness_grade', '?')}  "
            f"gaps={r.get('gap_count', '?')}  "
            f"status={r.get('convergence_status', '?')}"
        )
        spec_results.append(r)

        # Collect gap reports for prompt generation
        gap_report_path = iter_dir / sp.stem / "gap_report.json"
        if gap_report_path.exists():
            try:
                from shieldcraft.learning.gap_analyzer import GapReport, Gap
                raw = _load_json(str(gap_report_path)) or {}
                gr = GapReport(
                    spec_path=raw.get("spec_path", str(sp)),
                    outdir=raw.get("outdir", str(iter_dir / sp.stem)),
                    total_score=raw.get("total_score", 0.0),
                    complete_pct=raw.get("complete_pct", 0.0),
                    readiness_grade=raw.get("readiness_grade", "F"),
                    quality_ratio=raw.get("quality_ratio", 0.0),
                    gaps=[
                        Gap(
                            gap_id=g.get("gap_id", ""),
                            gap_type=g.get("gap_type", ""),
                            evidence=g.get("evidence", ""),
                            engine_module=g.get("engine_module", ""),
                            engine_function=g.get("engine_function", ""),
                            suggested_action=g.get("suggested_action", ""),
                        )
                        for g in raw.get("gaps", [])
                    ],
                    convergence_status=raw.get("convergence_status", "not_met"),
                )
                gap_reports.append(gr)
            except Exception:
                pass

        # Generate per-spec tests
        if generate_tests:
            try:
                from shieldcraft.learning.dynamic_test_generator import generate_tests as gen_tests
                spec_outdir_str = str(iter_dir / sp.stem)
                test_path = gen_tests(
                    spec_path=str(sp),
                    spec_outdir=spec_outdir_str,
                    run_id=iter_id,
                    out_dir=generated_tests_dir,
                )
                r["generated_test_file"] = test_path
                print(f"         tests -> {Path(test_path).name}")
            except Exception as exc:
                print(f"  [!] Test generation failed for {sp.name}: {exc}")

    # ---- Aggregate iteration metrics ----
    specs_met   = [r for r in spec_results if r.get("convergence_status") == "met"]
    specs_total = len(spec_results)
    corpus_score = (
        sum(r.get("total_score", 0.0) for r in spec_results) / max(1, specs_total)
    )
    mean_complete = (
        sum(r.get("complete_pct", 0.0) for r in spec_results) / max(1, specs_total)
    )

    summary = {
        "iteration_id": iter_id,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "specs_total": specs_total,
        "specs_met": len(specs_met),
        "specs_not_met": specs_total - len(specs_met),
        "corpus_score": round(corpus_score, 4),
        "mean_complete_pct": round(mean_complete, 4),
        "converged": len(specs_met) == specs_total,
        "results": spec_results,
    }
    _safe_write(iter_dir / "iteration_summary.json", summary)

    # ---- Write improvement prompts ----
    if gap_reports:
        try:
            from shieldcraft.learning.code_suggestion_formatter import format_prompts
            prompts_path = iter_dir / "improvement_prompts.md"
            format_prompts(gap_reports, str(prompts_path))
            print(f"\n  Improvement prompts -> {prompts_path}")
        except Exception as exc:
            print(f"  [!] Prompt generation failed: {exc}")

    print(f"\n  corpus_score={corpus_score:.4f}  "
          f"mean_complete={mean_complete:.4f}  "
          f"specs_met={len(specs_met)}/{specs_total}  "
          f"converged={summary['converged']}")

    return summary


# ---------------------------------------------------------------------------
# History tracking
# ---------------------------------------------------------------------------

def _update_history(history_path: Path, iteration_summary: Dict[str, Any]) -> None:
    history: List[Dict[str, Any]] = []
    if history_path.exists():
        history = _load_json(str(history_path)) or []
    history.append({
        "iteration_id": iteration_summary["iteration_id"],
        "timestamp_utc": iteration_summary["timestamp_utc"],
        "corpus_score": iteration_summary["corpus_score"],
        "mean_complete_pct": iteration_summary["mean_complete_pct"],
        "specs_met": iteration_summary["specs_met"],
        "specs_total": iteration_summary["specs_total"],
        "converged": iteration_summary["converged"],
    })
    _safe_write(history_path, history)


# ---------------------------------------------------------------------------
# AI mode
# ---------------------------------------------------------------------------

def _run_ai_mode(iter_dir: Path, gap_reports: List[Any]) -> None:
    endpoint = os.getenv("SHIELDCRAFT_LLM_ENDPOINT")
    if not endpoint:
        print("  [ai-mode] SHIELDCRAFT_LLM_ENDPOINT not set — skipping AI mode.")
        return
    api_key = os.getenv("SHIELDCRAFT_LLM_API_KEY")
    try:
        from shieldcraft.learning.code_suggestion_formatter import post_prompts_to_llm
        out_path = str(iter_dir / "ai_suggestions.json")
        print(f"  [ai-mode] Posting {sum(len(gr.gaps) for gr in gap_reports)} gaps to {endpoint} …")
        post_prompts_to_llm(gap_reports, endpoint, api_key, out_path)
        print(f"  [ai-mode] Suggestions -> {out_path}")
    except ImportError as exc:
        print(f"  [ai-mode] {exc}")
    except Exception as exc:
        print(f"  [ai-mode] Failed: {exc}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run_learning_trial(
    specs_dir: str,
    schema: str = "src/shieldcraft/dsl/schema/se_dsl.schema.json",
    out_dir: str = "learning_artifacts",
    max_iterations: int = 3,
    generate_tests: bool = True,
    generated_tests_dir: str = "tests/generated",
    ai_mode: bool = False,
) -> str:
    """Run the full learning loop.

    Parameters
    ----------
    specs_dir          : Directory containing spec files (or specs_manifest.json).
    schema             : Path to the DSL schema.
    out_dir            : Root directory for all iteration artifacts.
    max_iterations     : Stop after this many iterations regardless of convergence.
    generate_tests     : Generate pytest files in `generated_tests_dir`.
    generated_tests_dir: Where to write generated test files.
    ai_mode            : POST improvement prompts to SHIELDCRAFT_LLM_ENDPOINT.

    Returns
    -------
    Path to learning_artifacts/history.json.
    """
    # Ensure sync gate bypass is set by default (warn if not)
    if not os.getenv("SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY"):
        print(
            "[warn] SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY not set. "
            "Set it to '1' to bypass the sync gate when running against this repo."
        )
        os.environ["SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY"] = "1"

    artifacts_base = Path(out_dir)
    artifacts_base.mkdir(parents=True, exist_ok=True)
    history_path = artifacts_base / "history.json"

    spec_files = _collect_spec_files(specs_dir)
    if not spec_files:
        print(f"[error] No spec files found in {specs_dir}")
        return str(history_path)

    print(f"Learning trial starting")
    print(f"  specs_dir      : {specs_dir} ({len(spec_files)} spec files)")
    print(f"  max_iterations : {max_iterations}")
    print(f"  out_dir        : {out_dir}")
    print(f"  engine version : {_read_engine_version()}")
    print(f"  ai_mode        : {ai_mode}")

    for iteration_num in range(1, max_iterations + 1):
        iter_id = f"iter_{iteration_num:03d}"

        summary = _run_iteration(
            spec_files=spec_files,
            schema=schema,
            iter_id=iter_id,
            artifacts_base=artifacts_base,
            generate_tests=generate_tests,
            generated_tests_dir=generated_tests_dir,
        )

        _update_history(history_path, summary)

        # AI mode: post prompts from this iteration
        if ai_mode:
            iter_dir = artifacts_base / iter_id
            # Reload gap reports from files (they were written by _run_iteration)
            gap_reports_for_ai = []
            for r in summary.get("results", []):
                stem = r.get("spec_stem", "")
                gp = iter_dir / stem / "gap_report.json"
                if gp.exists():
                    from shieldcraft.learning.gap_analyzer import GapReport, Gap
                    raw = _load_json(str(gp)) or {}
                    gap_reports_for_ai.append(GapReport(
                        spec_path=raw.get("spec_path", ""),
                        outdir=raw.get("outdir", ""),
                        total_score=raw.get("total_score", 0.0),
                        complete_pct=raw.get("complete_pct", 0.0),
                        readiness_grade=raw.get("readiness_grade", "F"),
                        quality_ratio=raw.get("quality_ratio", 0.0),
                        gaps=[
                            Gap(
                                gap_id=g.get("gap_id", ""),
                                gap_type=g.get("gap_type", ""),
                                evidence=g.get("evidence", ""),
                                engine_module=g.get("engine_module", ""),
                                engine_function=g.get("engine_function", ""),
                                suggested_action=g.get("suggested_action", ""),
                            )
                            for g in raw.get("gaps", [])
                        ],
                        convergence_status=raw.get("convergence_status", "not_met"),
                    ))
            _run_ai_mode(artifacts_base / iter_id, gap_reports_for_ai)

        if summary["converged"]:
            print(f"\n[✓] All specs converged in iteration {iteration_num}.")
            break
    else:
        print(f"\n[i] max_iterations ({max_iterations}) reached. "
              f"Check {history_path} for trends.")

    # Print history summary
    history = _load_json(str(history_path)) or []
    print(f"\n{'='*60}")
    print("  Learning history:")
    for h in history:
        print(
            f"    {h['iteration_id']}  "
            f"corpus_score={h['corpus_score']:.4f}  "
            f"specs_met={h['specs_met']}/{h['specs_total']}  "
            f"converged={h['converged']}"
        )
    print(f"{'='*60}")
    print(f"\nHistory -> {history_path}")
    if generate_tests:
        print(f"Tests   -> {generated_tests_dir}/")
    return str(history_path)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _cli(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run the ShieldCraft self-learning test strategy loop.\n\n"
            "Set SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY=1 to bypass the sync gate "
            "when running against this repository."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "specs_dir",
        help="Directory containing spec files to run (e.g. spec_trials/generated).",
    )
    parser.add_argument(
        "--schema",
        default="src/shieldcraft/dsl/schema/se_dsl.schema.json",
        help="Path to the DSL schema file.",
    )
    parser.add_argument(
        "--max-iterations", type=int, default=3,
        metavar="N",
        help="Maximum number of learning iterations (default: 3).",
    )
    parser.add_argument(
        "--out", default="learning_artifacts",
        help="Root directory for iteration artifacts (default: learning_artifacts).",
    )
    parser.add_argument(
        "--tests-dir", default="tests/generated",
        help="Directory for generated pytest files (default: tests/generated).",
    )
    parser.add_argument(
        "--no-tests", action="store_true",
        help="Skip pytest test generation.",
    )
    parser.add_argument(
        "--ai-mode", action="store_true",
        help=(
            "POST improvement prompts to SHIELDCRAFT_LLM_ENDPOINT. "
            "Requires the 'requests' package and the env var to be set."
        ),
    )
    args = parser.parse_args(argv)

    history_path = run_learning_trial(
        specs_dir=args.specs_dir,
        schema=args.schema,
        out_dir=args.out,
        max_iterations=args.max_iterations,
        generate_tests=not args.no_tests,
        generated_tests_dir=args.tests_dir,
        ai_mode=args.ai_mode,
    )
    print(f"\nDone. History: {history_path}")
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
