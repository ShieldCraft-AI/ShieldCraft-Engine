# Self-Host Status

## Current status (2026-03-03)

**Production path**: `main.run_self_host()` (the `main.py` function, not `Engine.run_self_host()`).  
**Sync gate**: active on `Engine.run_self_host()`; bypassed via `SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY=1` for development and CI learning trials.

## What is operational

| Capability | Status |
|---|---|
| Pre-scan (`_scan`) | ✓ Operational |
| DSL item generation (`_dsl_items`) | ✓ Operational |
| Quality evaluation (`evaluate_quality`) | ✓ Operational |
| Completeness evaluation | ✓ Operational |
| Sufficiency gate | ✓ Operational |
| Gap analysis (learning loop) | ✓ Operational |
| Fuzz suite (random spec evaluation) | ✓ Operational |
| `Engine.run_self_host()` (class method) | ⚠ Blocked by sync gate |

## Constraints

- Self-host output must not redefine the DSL, checklist semantics, or engine contracts.
- Self-host may only consume canonical outputs as defined in `docs/SE_STATE.md`.
- All self-host artifacts must pass the quality gate (`invalid_items == 0`) before being promoted.
