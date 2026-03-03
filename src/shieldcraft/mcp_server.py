"""ShieldCraft Engine — MCP Server

Exposes the security-DSL engine as Model Context Protocol tools so any MCP
client (e.g. Claude Desktop, VS Code extension, CLI) can drive the engine
without subprocess wrappers.

Entry point (after ``pip install -e .``):
    shieldcraft-mcp

Or run directly:
    python -m shieldcraft.mcp_server
"""
from __future__ import annotations

import json
import os
import pathlib
import tempfile
from typing import Any

from mcp.server.fastmcp import FastMCP

mcp = FastMCP(
    "ShieldCraft Engine",
    instructions=(
        "Tools for analysing security specs using the ShieldCraft Engine. "
        "Use run_self_host to process a spec file end-to-end, or use the "
        "individual classify_obligation / generate_action tools for quick "
        "requirement analysis."
    ),
)

_DEFAULT_SCHEMA = str(
    pathlib.Path(__file__).parent / "dsl" / "schema" / "se_dsl.schema.json"
)


# ---------------------------------------------------------------------------
# Tool: classify_obligation
# ---------------------------------------------------------------------------


@mcp.tool()
def classify_obligation(text: str, modality: str = "MUST") -> dict[str, str]:
    """Classify the semantic obligation type for a requirement sentence.

    Parameters
    ----------
    text:
        The verbatim requirement text (e.g. 'All audit events must be signed').
    modality:
        RFC 2119 modality hint (MUST, MUST_NOT, SHOULD, MAY). Defaults to MUST.

    Returns a dict with ``obligation_type`` and the input ``text``.
    """
    from shieldcraft.services.guidance.action_generator import classify_obligation_type

    otype = classify_obligation_type(text, modality)
    return {"obligation_type": otype, "text": text, "modality": modality}


# ---------------------------------------------------------------------------
# Tool: generate_action
# ---------------------------------------------------------------------------


@mcp.tool()
def generate_action(
    text: str,
    modality: str = "MUST",
    obligation_type: str | None = None,
) -> dict[str, str]:
    """Generate a specific, auditable action for a requirement.

    Parameters
    ----------
    text:
        The verbatim requirement text.
    modality:
        RFC 2119 modality (MUST, MUST_NOT, SHOULD, SHOULD_NOT, MAY).
    obligation_type:
        Optional semantic type override. If omitted, the type is derived
        automatically from ``text``.

    Returns a dict with ``action``, resolved ``obligation_type``, ``modality``,
    and source ``text``.
    """
    from shieldcraft.services.guidance.action_generator import (
        classify_obligation_type,
        generate_action as _gen,
    )

    otype = obligation_type or classify_obligation_type(text, modality)
    action = _gen(text, modality, otype)  # type: ignore[arg-type]
    return {
        "action": action,
        "obligation_type": otype,
        "modality": modality,
        "text": text,
    }


# ---------------------------------------------------------------------------
# Tool: validate_spec
# ---------------------------------------------------------------------------


@mcp.tool()
def validate_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Validate a spec dict against the ShieldCraft DSL schema.

    Parameters
    ----------
    spec:
        The spec as a Python / JSON dict.

    Returns ``{"valid": bool, "errors": list[str]}``.
    """
    from shieldcraft.services.spec.schema_validator import validate_spec_against_schema

    valid, errors = validate_spec_against_schema(spec, _DEFAULT_SCHEMA)
    return {"valid": valid, "errors": errors}


# ---------------------------------------------------------------------------
# Tool: run_engine
# ---------------------------------------------------------------------------


@mcp.tool()
def run_engine(spec_path: str, schema_path: str = _DEFAULT_SCHEMA) -> dict[str, Any]:
    """Run the full ShieldCraft engine pipeline on a spec file.

    Parameters
    ----------
    spec_path:
        Absolute or workspace-relative path to the spec JSON/YAML file.
    schema_path:
        Path to the JSON schema. Defaults to the bundled SE DSL schema.

    Returns the engine result dict (same shape as
    ``Engine(schema_path).run(spec_path)``).
    """
    from shieldcraft.engine import Engine

    engine = Engine(schema_path=schema_path)
    return engine.run(spec_path)


# ---------------------------------------------------------------------------
# Tool: run_self_host
# ---------------------------------------------------------------------------


@mcp.tool()
def run_self_host(
    spec_file: str,
    schema_path: str = _DEFAULT_SCHEMA,
    output_dir: str | None = None,
) -> dict[str, Any]:
    """Run the self-host pipeline and return the generated checklist.

    This is the highest-level tool — it mirrors the ``--self-host`` CLI flag.
    It writes outputs to ``.selfhost_outputs/`` (or ``output_dir`` if given)
    and returns the checklist JSON.

    Parameters
    ----------
    spec_file:
        Path to the feature/product spec file.
    schema_path:
        Path to the DSL schema.
    output_dir:
        Override the output directory (defaults to ``.selfhost_outputs``).

    Returns the parsed checklist_draft JSON dict.
    """
    from shieldcraft.main import run_self_host as _run

    os.environ.setdefault("SHIELDCRAFT_SELFBUILD_ALLOW_DIRTY", "1")

    if output_dir:
        # run_self_host doesn't accept output_dir directly; redirect via chdir
        original_cwd = os.getcwd()
        os.makedirs(output_dir, exist_ok=True)
        os.chdir(output_dir)
        try:
            _run(spec_file, schema_path)
        finally:
            os.chdir(original_cwd)
        draft_path = pathlib.Path(output_dir) / ".selfhost_outputs" / "checklist_draft.json"
    else:
        _run(spec_file, schema_path)
        draft_path = pathlib.Path(".selfhost_outputs") / "checklist_draft.json"

    if draft_path.exists():
        return json.loads(draft_path.read_text())
    return {"error": f"checklist_draft.json not written to {draft_path}"}


# ---------------------------------------------------------------------------
# Tool: analyse_requirements
# ---------------------------------------------------------------------------


@mcp.tool()
def analyse_requirements(
    requirements: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Batch-classify and generate actions for a list of requirements.

    Each entry should have at minimum a ``text`` key and optionally a
    ``modality`` key (defaults to MUST).

    Returns the same list augmented with ``obligation_type`` and ``action``.
    """
    from shieldcraft.services.guidance.action_generator import (
        classify_obligation_type,
        generate_action as _gen,
    )

    results = []
    for req in requirements:
        text = req.get("text", "")
        modality = req.get("modality", "MUST")
        otype = classify_obligation_type(text, modality)
        action = _gen(text, modality, otype)  # type: ignore[arg-type]
        results.append(
            {
                **req,
                "obligation_type": otype,
                "action": action,
            }
        )
    return results


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """Run the MCP server (stdio transport by default)."""
    mcp.run()


if __name__ == "__main__":
    main()
