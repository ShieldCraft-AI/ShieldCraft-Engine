"""Gap analyzer — reads per-spec pipeline output and classifies quality gaps.

Each gap names the engine module and function that produced the deficient output,
giving a precise improvement target rather than a generic "checklist is incomplete"
signal.

Gap type taxonomy
-----------------
MISSING_DIMENSION       A mandatory requirement has uncovered dimensions.
                        Source: requirements/completion.py  evaluate_completeness()
ORPHAN_SPEC_CLAUSE      A spec pointer has no covering checklist item.
                        Source: services/checklist/generator.py  _extract_from_ast()
LOW_SIGNAL_ITEM         A checklist item scored as low-signal / invalid.
                        Source: checklist/quality.py  evaluate_quality()
MANDATORY_UNCOVERED     A MUST-level requirement has MISSING coverage.
                        Source: requirements/coverage.py  compute_coverage()
INVALID_ACTIONABILITY   An item failed the imperative-verb actionability check.
                        Source: checklist/quality.py  evaluate_quality()  (verb set)
HEURISTIC_OVERRIDE      Sufficiency was granted only via the volume heuristic,
                        masking a genuine completeness shortfall.
                        Source: sufficiency/evaluator.py  evaluate_from_files()
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict, field
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class Gap:
    gap_id: str
    gap_type: str
    evidence: str
    engine_module: str                # dotted import path
    engine_function: str              # function / method name
    suggested_action: str             # short imperative suggestion


@dataclass
class GapReport:
    spec_path: str
    outdir: str
    total_score: float                # 0.0–1.0 composite
    complete_pct: float               # raw from evaluator
    readiness_grade: str              # A/B/C/F  (from guidance/readiness)
    quality_ratio: float              # valid_items / total_items
    gaps: List[Gap] = field(default_factory=list)
    convergence_status: str = "not_met"   # "met" | "not_met"

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["gaps"] = [asdict(g) for g in self.gaps]
        return d


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load_json(path: str) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _grade_to_numeric(grade: str) -> float:
    return {"A": 1.0, "B": 0.75, "C": 0.5, "F": 0.0}.get(str(grade).upper(), 0.0)


# ---------------------------------------------------------------------------
# Gap extraction helpers
# ---------------------------------------------------------------------------

def _gaps_from_sufficiency(suf: Dict[str, Any]) -> List[Gap]:
    gaps: List[Gap] = []

    # Blocking requirements (P0/P1 with PARTIAL or UNBOUND completeness state)
    for rid in suf.get("blocking_requirements", []):
        gaps.append(Gap(
            gap_id=f"mandatory_uncovered:{rid}",
            gap_type="MANDATORY_UNCOVERED",
            evidence=f"Requirement '{rid}' is P0/P1 and PARTIAL or UNBOUND",
            engine_module="shieldcraft.requirements.coverage",
            engine_function="compute_coverage",
            suggested_action=(
                f"Ensure compute_coverage() emits a FULL-confidence match for requirement '{rid}'. "
                "Check pointer matching, token-overlap threshold (currently 60%), and evidence hash linking."
            ),
        ))

    # Missing dimensions per requirement
    for rid, dims in (suf.get("missing_dimensions") or {}).items():
        gaps.append(Gap(
            gap_id=f"missing_dimension:{rid}:{','.join(sorted(dims))}",
            gap_type="MISSING_DIMENSION",
            evidence=f"Requirement '{rid}' missing dimensions: {dims}",
            engine_module="shieldcraft.requirements.completion",
            engine_function="evaluate_completeness",
            suggested_action=(
                f"Add checklist items that cover dimensions {dims} for requirement '{rid}'. "
                "Consider expanding the dimension inference keywords in evaluate_completeness()."
            ),
        ))

    # Heuristic override
    if "heuristic_item_volume_override" in " ".join(suf.get("reasons", [])):
        gaps.append(Gap(
            gap_id="heuristic_override:volume",
            gap_type="HEURISTIC_OVERRIDE",
            evidence=(
                "Sufficiency was granted via heuristic_item_volume_override. "
                "complete_pct was below threshold but masked by item volume."
            ),
            engine_module="shieldcraft.sufficiency.evaluator",
            engine_function="evaluate_from_files",
            suggested_action=(
                "Investigate whether the checklist items genuinely satisfy requirements or merely "
                "inflate item count. Consider tightening the volume threshold or adding semantic "
                "validation before the override is applied."
            ),
        ))

    return gaps


def _gaps_from_quality(qual: Dict[str, Any]) -> List[Gap]:
    gaps: List[Gap] = []

    for item_id in qual.get("low_signal_item_ids", []):
        gaps.append(Gap(
            gap_id=f"low_signal:{item_id}",
            gap_type="LOW_SIGNAL_ITEM",
            evidence=f"Item '{item_id}' flagged as low-signal",
            engine_module="shieldcraft.checklist.quality",
            engine_function="evaluate_quality",
            suggested_action=(
                f"Review why item '{item_id}' is low-signal. Potential causes: "
                "no artifact reference (no_artifact_and_no_execution), "
                "prose restatement without obligation (prose_restatement_low_conf), "
                "or missing requirement coverage pointer/hash."
            ),
        ))

    # Invalid items with actionability failures
    for iq in qual.get("items", []):
        if isinstance(iq, dict) and iq.get("quality_status") == "INVALID":
            reasons = iq.get("quality_reasons", [])
            actionability_failed = any("actionable" in r.lower() for r in reasons)
            if actionability_failed:
                gaps.append(Gap(
                    gap_id=f"invalid_actionability:{iq.get('item_id', 'unknown')}",
                    gap_type="INVALID_ACTIONABILITY",
                    evidence=(
                        f"Item '{iq.get('item_id')}' failed actionability check. "
                        f"Reasons: {reasons}"
                    ),
                    engine_module="shieldcraft.checklist.quality",
                    engine_function="evaluate_quality",
                    suggested_action=(
                        "Expand COMMON_IMPERATIVE_VERBS in quality.py to include domain-specific "
                        "imperative verbs, or rewrite the item claim to begin with an imperative verb."
                    ),
                ))

    return gaps


def _gaps_from_spec_coverage(cov: Dict[str, Any]) -> List[Gap]:
    gaps: List[Gap] = []
    for unit in cov.get("uncovered_units", []):
        if unit.get("structural_dump"):
            continue
        uid = unit.get("id", "unknown")
        gaps.append(Gap(
            gap_id=f"orphan_spec_clause:{uid}",
            gap_type="ORPHAN_SPEC_CLAUSE",
            evidence=f"Spec pointer '{uid}' has no covering checklist item",
            engine_module="shieldcraft.services.checklist.generator",
            engine_function="_extract_from_ast",
            suggested_action=(
                f"Add a checklist item whose ptr equals or is a child of '{uid}'. "
                "Check that get_spec_id_map() in services/ast/lineage.py correctly "
                "enumerates this pointer from the AST."
            ),
        ))
    return gaps


# ---------------------------------------------------------------------------
# Readiness grade
# ---------------------------------------------------------------------------

def _infer_readiness_grade(manifest: Dict[str, Any]) -> str:
    """Extract readiness grade from manifest if present, else infer from status."""
    readiness = (manifest or {}).get("readiness") or {}
    grade = readiness.get("grade")
    if grade:
        return str(grade).upper()
    status = readiness.get("status")
    if status == "pass":
        return "A"
    if status == "fail":
        return "F"
    return "F"


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def analyze_gaps(spec_outdir: str, spec_path: str) -> GapReport:
    """Analyze pipeline output files in *spec_outdir* and return a GapReport.

    Parameters
    ----------
    spec_outdir : str
        Directory containing the engine's output files (checklist_sufficiency.json,
        checklist_quality.json, spec_coverage.json, manifest.json, etc.).
    spec_path : str
        Path to the original spec file (for reporting only).
    """
    suf   = _load_json(os.path.join(spec_outdir, "checklist_sufficiency.json")) or {}
    qual  = _load_json(os.path.join(spec_outdir, "checklist_quality.json")) or {}
    cov   = _load_json(os.path.join(spec_outdir, "spec_coverage.json")) or {}
    man   = _load_json(os.path.join(spec_outdir, "manifest.json")) or {}

    # ---- Scores ----
    complete_pct = float(suf.get("complete_pct") or 0.0)
    readiness_grade = _infer_readiness_grade(man)
    grade_numeric = _grade_to_numeric(readiness_grade)

    total_items = int((qual.get("total_items") or 0))
    invalid_items = int((qual.get("invalid_items") or 0))
    quality_ratio = (total_items - invalid_items) / max(1, total_items)

    total_score = (complete_pct * 0.5) + (grade_numeric * 0.3) + (quality_ratio * 0.2)

    # ---- Convergence ----
    sufficient = bool(suf.get("sufficient", False))
    grade_ok = readiness_grade in ("A", "B")
    convergence_status = "met" if (sufficient and grade_ok) else "not_met"

    # ---- Collect gaps ----
    gaps: List[Gap] = []
    gaps.extend(_gaps_from_sufficiency(suf))
    gaps.extend(_gaps_from_quality(qual))
    gaps.extend(_gaps_from_spec_coverage(cov))

    # Deduplicate by gap_id
    seen: set = set()
    unique_gaps: List[Gap] = []
    for g in gaps:
        if g.gap_id not in seen:
            seen.add(g.gap_id)
            unique_gaps.append(g)

    report = GapReport(
        spec_path=spec_path,
        outdir=spec_outdir,
        total_score=round(total_score, 4),
        complete_pct=round(complete_pct, 4),
        readiness_grade=readiness_grade,
        quality_ratio=round(quality_ratio, 4),
        gaps=unique_gaps,
        convergence_status=convergence_status,
    )

    # Persist
    out_path = os.path.join(spec_outdir, "gap_report.json")
    try:
        tmp = out_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(report.to_dict(), f, indent=2, sort_keys=True)
        os.replace(tmp, out_path)
    except Exception:
        pass

    return report
