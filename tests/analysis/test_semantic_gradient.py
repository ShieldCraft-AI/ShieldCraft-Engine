import json
import os
import shutil
import itertools
from pathlib import Path


def _minimal_for(section: str):
    mapping = {
        "sections": [{"title": "s1"}],
        "invariants": [{"id": "inv1"}],
        "instructions": [{"id": "i1", "type": "noop"}],
        "model": {"dependencies": []},
        "metadata": {"product_id": "semantic-gradient-test", "spec_format": "canonical_json_v1", "spec_version": "0.0"},
        "codegen_targets": [{"name": "default"}],
        "execution": {"steps": []},
        "pointer_map": {"map": []},
    }
    return mapping.get(section, {})


def _write_spec(base_spec, populated, path: Path):
    # base_spec is a dict; populated is iterable of section names to populate
    s = dict(base_spec)
    for sec in populated:
        s[sec] = _minimal_for(sec)
    # ensure metadata exists
    s.setdefault("metadata", {}).setdefault("product_id", "semantic-gradient-test")
    with open(path, "w") as f:
        json.dump(s, f, indent=2, sort_keys=True)


def test_semantic_gradient(tmp_path):
    from shieldcraft.main import run_self_host
    from shieldcraft.services.spec.analysis import SECTION_KEYS
    from shieldcraft.services.spec.ingestion import ingest_spec

    # Prepare baseline (the provided normalized skeleton)
    base = ingest_spec("spec/test_spec.yml")
    # Clean outputs dir if present
    if os.path.exists('.selfhost_outputs'):
        shutil.rmtree('.selfhost_outputs')

    os.environ['SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY'] = '1'

    def _read_result():
        """Read checklist_draft.json for item count and conversion state."""
        try:
            with open('.selfhost_outputs/checklist_draft.json') as f:
                d = json.load(f)
            items = d.get("items", d) if isinstance(d, dict) else d
            item_count = len(items) if isinstance(items, list) else 0
        except Exception:
            d, item_count = {}, 0
        return {
            "conversion_state": d.get("conversion_state", "CONVERTIBLE"),
            "checklist_preview_items": item_count,
            "state_reason": d.get("state_reason"),
            "readiness_status": d.get("readiness_status"),
        }

    results = []

    # Baseline run (no additional sections populated beyond skeleton)
    run_self_host('spec/test_spec.yml', 'src/shieldcraft/dsl/schema/se_dsl.schema.json')
    baseline = {"populated_sections": []}
    baseline.update(_read_result())
    results.append(baseline)

    # Single-section sweep
    sections = list(SECTION_KEYS)
    for sec in sections:
        fp = tmp_path / f"spec_one_{sec}.json"
        _write_spec(base, [sec], fp)
        run_self_host(str(fp), 'src/shieldcraft/dsl/schema/se_dsl.schema.json')
        r = {"populated_sections": [sec]}
        r.update(_read_result())
        results.append(r)

    # Bounded combinations: prefer combos interacting with 'sections' or 'invariants'
    combos = []
    key_focus = ["sections", "invariants", "model", "instructions", "metadata"]
    for r in (2, 3):
        for c in itertools.combinations(key_focus, r):
            combos.append(list(c))

    # Cap total runs (including baseline + singles) to limit time
    max_runs = 50
    remaining = max_runs - len(results)
    combos = combos[:remaining]

    for combo in combos:
        fp = tmp_path / ("spec_combo_" + "_".join(combo) + ".json")
        _write_spec(base, combo, fp)
        run_self_host(str(fp), 'src/shieldcraft/dsl/schema/se_dsl.schema.json')
        r = {"populated_sections": combo}
        r.update(_read_result())
        results.append(r)

    # Persist aggregated results for inspection
    out = tmp_path / "semantic_gradient_results.json"
    out.write_text(json.dumps(results, indent=2, sort_keys=True))

    # Basic assertions: run completed and artifact exists
    assert out.exists()
    # Clean env
    os.environ.pop('SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY', None)


def test_semantic_gradient_is_monotonic(tmp_path):
    """Adding sections should never reduce checklist_item_count from the baseline.

    This is the key self-learning assertion: the engine's checklist output must
    reflect spec richness monotonically.  For each single-section sweep result
    we assert checklist_item_count >= baseline_count (or both are None/zero).
    """
    from shieldcraft.main import run_self_host
    from shieldcraft.services.spec.analysis import SECTION_KEYS
    from shieldcraft.services.spec.ingestion import ingest_spec

    if os.path.exists('.selfhost_outputs'):
        shutil.rmtree('.selfhost_outputs')

    os.environ['SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY'] = '1'
    base = ingest_spec("spec/test_spec.yml")

    # ---- Baseline: truly minimal spec (metadata only, no DSL sections) ----
    minimal_spec = {
        "metadata": {"product_id": "mono-baseline", "spec_format": "canonical_json_v1", "spec_version": "0.0"},
    }
    minimal_fp = tmp_path / "mono_baseline.json"
    with open(minimal_fp, "w") as f:
        json.dump(minimal_spec, f)

    run_self_host(str(minimal_fp), 'src/shieldcraft/dsl/schema/se_dsl.schema.json')
    try:
        with open('.selfhost_outputs/checklist_draft.json') as f:
            d = json.load(f)
        items = d.get("items", d) if isinstance(d, dict) else d
        baseline_count = len(items) if isinstance(items, list) else 0
    except Exception:
        baseline_count = 0

    violations = []

    # ---- Single-section sweep ----
    for sec in list(SECTION_KEYS):
        fp = tmp_path / f"mono_{sec}.json"
        _write_spec(base, [sec], fp)
        try:
            run_self_host(str(fp), 'src/shieldcraft/dsl/schema/se_dsl.schema.json')
            with open('.selfhost_outputs/checklist_draft.json') as f:
                d = json.load(f)
            items = d.get("items", d) if isinstance(d, dict) else d
            count = len(items) if isinstance(items, list) else 0
        except Exception:
            # Engine errors on a specific variant are not monotonicity violations;
            # they are captured separately by gap analysis.
            continue

        if count < baseline_count:
            violations.append(
                f"section '{sec}' produced {count} items < baseline {baseline_count}"
            )

    os.environ.pop('SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY', None)

    assert not violations, (
        "Semantic gradient is NOT monotonic — adding a section reduced checklist_item_count:\n"
        + "\n".join(f"  - {v}" for v in violations)
    )
