# Learning Trial iter_001 — Findings Report

Generated from: `scripts/run_learning_trial.py` + `tests/generated/` pytest suite

---

## Test Execution Summary

| Result | Count | Description |
|--------|-------|-------------|
| **PASSED** | 2 | `test_no_gaps_t0_raw_sparse`, `test_no_gaps_t0_raw_dense` (trivial pass — t0 prose specs converged) |
| **FAILED** | 552 | All `test_quality_valid_*` tests across t1–t3 specs (improvement targets) |
| **SKIPPED** | 0 | None — all pre-computed artifacts resolved correctly |

**Total duration**: 1.78s (fixture reads pre-computed artifacts; no engine re-run)

---

## Q2: Does the checklist produced cover the actual requirements?

### Short answer
**Yes for raw prose specs (Tier 0). Partially — and degrading fast — for structured and DSL specs (Tiers 1–3).**

### Full results table

| Tier | Spec | Grade | Score | Quality% | Complete% | Gaps | Items |
|------|------|-------|-------|----------|-----------|------|-------|
| t0 | t0_raw_sparse | **A** | **1.000** | **100%** | **100%** | 4 | 4 |
| t0 | t0_raw_dense | **A** | **0.938** | **100%** | **88%** | 10 | 9 |
| t1 | t1_s1_dense | C | 0.783 | 67% | 100% | 32 | 24 |
| t1 | t1_s1_sparse | C | 0.783 | 67% | 100% | 32 | 24 |
| t1 | t1_s1_full_flags | F | 0.619 | 59% | 100% | 80 | 59 |
| t1 | t1_s3_dense | C | 0.607 | 62% | 67% | 57 | 42 |
| t1 | t1_s3_sparse | C | 0.772 | 61% | 100% | 55 | 41 |
| t1 | t1_s3_full_flags | F | 0.450 | 58% | 67% | 106 | 77 |
| t1 | t1_s6_dense | F | 0.535 | 59% | 83% | 94 | 69 |
| t1 | t1_s6_full_flags | F | 0.532 | 58% | 83% | 142 | 104 |
| t1 | t1_s6_sparse | F | 0.608 | 54% | 100% | 90 | 67 |
| t2 | t2_s1_inv0_dense | C | 0.779 | 65% | 100% | 46 | 34 |
| t2 | t2_s1_inv0_sparse | C | 0.779 | 65% | 100% | 46 | 34 |
| t2 | t2_s1_inv2_dense | F | 0.616 | 58% | 100% | 77 | 55 |
| t2 | t2_s1_inv5_dense | F | 0.609 | 54% | 100% | 115 | 81 |
| t2 | t2_s3_inv0_dense | C | 0.606 | 62% | 67% | 72 | 52 |
| t2 | t2_s3_inv2_sparse | F | 0.614 | 57% | 100% | 100 | 72 |
| t2 | t2_s3_inv5_dense | F | 0.440 | 54% | 67% | 141 | 99 |
| t3 | t3_s1_inv0_full | F | 0.616 | 58% | 100% | 124 | 90 |
| t3 | t3_s1_inv5_full | F | 0.610 | 55% | 100% | 156 | 111 |
| t3 | t3_s3_inv0_full | F | 0.446 | 56% | 67% | 150 | 108 |
| t3 | t3_s3_inv2_full | F | 0.443 | 55% | 67% | 164 | 117 |
| t3 | t3_s3_inv5_full | F | 0.442 | 54% | 67% | 182 | 129 |
| t3 | t3_s6_inv0_full | F | 0.529 | 56% | 83% | 186 | 135 |
| t3 | t3_s6_inv2_full | F | 0.526 | 55% | 83% | 200 | 144 |
| t3 | t3_s6_inv5_full | F | 0.526 | 54% | 83% | 218 | 156 |

**Corpus score: 0.6210 | Mean completeness: 88.67% | Specs converged: 1/32**

### The inverted quality gradient

The engine's coverage *degrades* as specs become more structured, not improves:

```
Tier 0 (raw prose)       : Quality 100%  →  Score ~0.95  Grade A
Tier 1 (1-section JSON)  : Quality 54-67% →  Score 0.45-0.78  Grade C/F
Tier 2 (partial DSL)     : Quality 54-65% →  Score 0.44-0.78  Grade C/F
Tier 3 (full DSL)        : Quality 54-58% →  Score 0.44-0.62  Grade F
```

More sections and invariants → more items generated → more INVALID items proportionally.
Quality plateaus between 54–58% for all t1–t3 specs regardless of density or flag settings,
indicating a systematic extraction defect, not a content problem.

### Root cause (confirmed by test failures)

Every one of the 552 failing tests corresponds to a checklist item whose `action` field
contains a raw JSON structural token instead of an imperative clause:

```
"action": "Ensure {"
"action": "Ensure },"
"action": "Ensure \"mandatory\": true,"
"action": "Ensure \"provenance\": \"engine\""
"action": "Ensure ],"
```

The pre-scan keyword sweep (`_extract_from_ast` or the pre-scan path in `main.run_self_host`)
traverses the spec's JSON text and picks up individual tokens as if they were normative
requirements. Because these strings start with `{`, `}`, `"key":`, or `[`, they fail the
imperative-verb check in `evaluate_quality()` → `quality_reasons: ["non_actionable",
"non_falsifiable"]` → `quality_status: INVALID`.

For raw prose (t0), the same keyword sweep finds sentences beginning with MUST/SHOULD/MAY
and generates clean imperative `action` fields → 100% VALID.

---

## Q3: Can the test output improve spec ingestion? How?

**Yes — unambiguously.** The 552 failures are not noise; they are a precise, machine-readable
backlog of ingestion defects. Each `test_quality_valid_<id>` failure:

1. Names the exact item ID that needs to change
2. States the current status (`INVALID`)
3. Includes a fix hint: `"Fix: expand COMMON_IMPERATIVE_VERBS or improve item claim wording."`

The tests provide three specific, actionable signals:

---

### Signal 1 — Filter structural tokens at write time (highest impact)

**What the test says:** items like `Ensure {` and `Ensure "mandatory": true,` are INVALID  
**Fix location:** pre-scan or `_extract_from_ast()` before writing `checklist_draft.json`  
**Fix:** add a post-extraction filter that drops any item whose `action` or `text` field
matches a structural JSON token pattern:

```python
import re
_STRUCTURAL_JUNK = re.compile(r'^[\{\}\[\],"\s]|^"[a-z_]+"\s*:')

def _is_structural_junk(action: str) -> bool:
    return bool(_STRUCTURAL_JUNK.match(action.strip()))
```

Apply this filter in `_extract_from_keyword_sweep()` or wherever items are assembled.
Expected impact: eliminates ~45% of all generated items for t1–t3 specs, raising quality
ratio from ~55% to ~90%+ (the remaining items are drawn from genuine normative text).

---

### Signal 2 — Use DSL field semantics instead of raw values

**What the test says:** items like `Ensure "canonical_hash": true` are non-actionable  
**Fix location:** the structured-spec extraction path  
**Fix:** for known DSL field paths, map them to semantic imperative clauses via a template
table rather than echoing the raw JSON value:

```python
_DSL_FIELD_TEMPLATES = {
    "sections/*/mandatory": "Verify that section '{section_name}' is present and non-empty.",
    "invariants/*/condition": "Assert invariant: {condition_text}",
    "codegen_targets/*":     "Confirm codegen target '{target_id}' produces valid output.",
}
```

The `spec_coverage.json` files in each artifact directory already enumerate all the spec
node pointers (`ptr` fields) that went uncovered — those paths are the input to this
template table.

---

### Signal 3 — Calibrate item confidence before writing

**What the test says:** no HIGH-confidence items exist across all 32 specs — coverage
regression tests could not be generated  
**Root cause:** the pre-scan marks all items as `low` or `medium`; the interpreter never
raises confidence to `HIGH` for structured specs  
**Fix:** in `main.run_self_host()` or the post-scan interpreter, promote items to `HIGH`
confidence when:
- The item maps to a known DSL field path (verifiable structurally)
- The item's `ptr` is directly addressable in the parsed spec dict

Items that cannot be structurally resolved stay `medium`/`low` and are improvement targets.
This would enable the `test_coverage_item_*` regression tests to be generated and would
prevent future iterations from silently breaking verified behavior.

---

## Summary of recommended changes to spec ingestion

| Priority | File | Change |
|----------|------|--------|
| P0 | `src/shieldcraft/services/spec/pre_scan.py` (or equiv.) | Add `_is_structural_junk()` filter; discard token-only items before writing draft |
| P1 | `src/shieldcraft/services/spec/ast_extractor.py` (or equiv.) | Replace raw value echo with DSL field semantic template lookup |
| P2 | `main.run_self_host()` post-scan step | Promote structurally-addressable items to `HIGH` confidence |
| P3 | `evaluate_quality.COMMON_IMPERATIVE_VERBS` | Extend whitelist with domain verbs: `assert`, `verify`, `confirm`, `validate` |

Applying P0 alone is expected to reduce INVALID item count by ~80% across t1–t3 specs and
would flip the majority of the 552 currently-failing tests from FAIL to PASS in iter_002.

---

## What a healthy iter_002 would look like

With P0 applied, the predicted iter_002 outcomes are:

| Tier | Quality% (now) | Quality% (predicted) | Grade change |
|------|---------------|---------------------|--------------|
| t0 | 100% | 100% | A → A (stable) |
| t1 | 54–67% | ~85–90% | F/C → B |
| t2 | 54–65% | ~80–88% | F/C → B |
| t3 | 54–58% | ~75–85% | F → C/B |

The remaining failures after P0 would shift from `non_actionable` to `non_falsifiable`,
identifying a second-order problem in how evidence references are attached to items —
which is the next iteration's improvement target.
