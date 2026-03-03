# SE Self-Build

This document describes the SE self-build (self-host) process and current status.

## Overview

The engine can run on its own spec — this is the "self-host" mode.  The production path is:

```
main.run_self_host(spec_file, schema_path)
    → _scan(spec)          # keyword sweep over all leaf nodes
    → _dsl_items(spec)     # semantic item generation from DSL fields
    → enrich_with_confidence_and_evidence()
    → .selfhost_outputs/checklist_draft.json
```

## Invocation

```bash
# Self-host dry run via the learning trial runner (bypasses sync gate)
SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY=1 \
    python scripts/run_learning_trial.py spec_trials/generated

# Single-spec run (direct)
SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY=1 \
    PYTHONPATH=src python -c "
from shieldcraft.main import run_self_host
run_self_host('demos/valid.json', '')
"
```

## Sync Gate

`Engine.run_self_host()` (the class method) is blocked by a repo sync gate that checks `repo_state_sync.json` and requires a clean work tree.  During development and learning trials, this gate is bypassed by setting `SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY=1`, which redirects to `main.run_self_host()` instead.

## Outputs

All artifacts are written to `.selfhost_outputs/`:

| File | Contents |
|---|---|
| `checklist_draft.json` | Draft checklist items with confidence and evidence |
| `checklist_quality.json` | Quality evaluation per item |
| `requirement_completeness.json` | Per-requirement coverage |
| `spec_coverage.json` | Per-spec-pointer coverage |
| `manifest.json` | Run-level manifest with readiness grade |

## Failure Modes

| Code | Cause |
|---|---|
| `sync_not_performed` | `SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY` not set and repo not in sync |
| `schema_error` | Input spec fails JSON schema validation |
| `no_items_generated` | Spec produced zero checklist items (often an empty spec) |

See also: `docs/self_hosting/self_hosting_failure_triage.md`
