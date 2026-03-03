# ShieldCraft Fuzz Suite Report

**Date:** 2026-03-03 09:06 UTC
**Total specs:** 500
**Passed:** 499 (99%)
**Failed:** 1
**Duration:** 5.7s

## Pass rate by tier

| Tier | Label | Passed | Total | Rate |
|------|-------|--------|-------|------|
| 0 | prose | 57 | 58 | 98% |
| 1 | structured | 100 | 100 | 100% |
| 2 | partial-DSL | 163 | 163 | 100% |
| 3 | full-DSL | 179 | 179 | 100% |

## Failure categories

| Category | Count |
|----------|-------|
| `invalid_items_1` | 5 |
| `low_quality_ratio` | 1 |
| `grade_F` | 1 |
| `invalid_items_2` | 1 |

## Sample failures (up to 10)

- `fuzz_s000269_t0` tier=0 quality=0.50 complete=1.00 grade=F — low_quality_ratio, grade_F, invalid_items_2
