#!/usr/bin/env python3
"""
Prepare a safe, reviewed revert plan for unintended edits to critical orchestration files.

This script is conservative and does NOT apply any git reverts by default. It
produces a diagnostics bundle and writes a commented revert script that an
operator can review and run manually.

USAGE (dry-run, default):
  python3 scripts/prepare_revert.py --path src/shieldcraft/engine.py

To write artifacts to a custom location:
  python3 scripts/prepare_revert.py --diagnostics-dir /tmp/diag --out-script /tmp/revert.sh

DO NOT set --apply unless you explicitly intend to run `git revert` commands
from this script (not recommended without manual review).
"""
from __future__ import annotations

import argparse
import logging
import os
import shlex
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import List, Set, Tuple


# Symbols that indicate the orchestration edits we want to locate
TARGET_SYMBOLS = [
    "sync_not_performed",
    "_last_sync_verified",
    "_last_validated_spec_fp",
    "verify_repo_state_authoritative",
    "preflight(",
    "run_self_host(",
]


logger = logging.getLogger("prepare_revert")


def run_cmd(cmd: List[str], capture: bool = True) -> Tuple[int, str]:
    """Run a shell command and return (returncode, output).

    This wrapper does not raise; callers decide how to handle failures.
    """
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE if capture else None,
                              stderr=subprocess.STDOUT if capture else None, text=True)
        out = proc.stdout or ""
        return proc.returncode, out
    except FileNotFoundError:
        return 127, f"command not found: {cmd[0]}"


def ensure_repo_root():
    if not (Path(".") / ".git").exists():
        raise RuntimeError("This script must be run at the repository root (contains .git)")


def warn_if_dirty():
    code, out = run_cmd(["git", "status", "--porcelain"])  # short status
    if code == 0 and out.strip():
        logger.warning("Working tree has uncommitted changes; script will remain dry-run by default.")
        logger.debug("Uncommitted changes:\n%s", out)


def fetch_origin():
    code, out = run_cmd(["git", "fetch", "origin"])
    if code != 0:
        logger.warning("`git fetch origin` failed (rc=%s). Diagnostics may be incomplete. Output:\n%s", code, out)
    return code == 0


def collect_commits_for_symbol(path: str, symbol: str) -> List[str]:
    # Try -S search (string) first, then fallback to -G (regex) if nothing found
    commits: List[str] = []
    code, out = run_cmd(["git", "log", f"-S{symbol}", "--pretty=format:%H", "--", path])
    if code == 0 and out.strip():
        commits = [line.strip() for line in out.splitlines() if line.strip()]
        return commits
    # fallback to -G if -S returned nothing
    code, out = run_cmd(["git", "log", f"-G{symbol}", "--pretty=format:%H", "--", path])
    if code == 0 and out.strip():
        commits = [line.strip() for line in out.splitlines() if line.strip()]
    return commits


def collect_commits_for_symbols(path: str, symbols: List[str]) -> List[str]:
    commits: Set[str] = set()
    for s in symbols:
        found = collect_commits_for_symbol(path, s)
        for c in found:
            commits.add(c)
    # return as list
    return sorted(list(commits))


def commit_dates(commits: List[str]) -> List[Tuple[str, str]]:
    results: List[Tuple[str, str]] = []
    for c in commits:
        code, out = run_cmd(["git", "show", "-s", "--format=%ci", c])
        date = out.strip().splitlines()[0].strip() if out.strip() else ""
        results.append((c, date))
    # sort newest first by date (ISO-like)
    results.sort(key=lambda x: x[1] or "", reverse=True)
    return results


def write_diagnostics(path: Path, engine_path: str):
    path.mkdir(parents=True, exist_ok=True)
    logger.info("Writing diagnostics to %s", path)
    # origin/main version
    code, origin = run_cmd(["git", "show", f"origin/main:{engine_path}"])
    if code == 0 and origin:
        (path / "engine_origin_main.py").write_text(origin, encoding="utf8")
    else:
        logger.debug("Could not read origin/main:%s (rc=%s); continuing", engine_path, code)
    # current workspace version
    try:
        (path / "engine_current.py").write_text(Path(engine_path).read_text(encoding="utf8"), encoding="utf8")
    except Exception as e:
        logger.warning("Failed to read %s: %s", engine_path, e)
    # diff origin...HEAD
    code, diff = run_cmd(["git", "--no-pager", "diff", "origin/main...HEAD", "--", engine_path])
    (path / "engine_diff_origin_main.patch").write_text(diff, encoding="utf8")
    # git log
    code, log = run_cmd(["git", "--no-pager", "log", "--oneline", "-n", "50", "--", engine_path])
    (path / "engine_git_log.txt").write_text(log, encoding="utf8")
    logger.info("Diagnostics bundle written: %s", path)


def generate_revert_script(commits_ordered: List[Tuple[str, str]], outpath: Path):
    lines: List[str] = []
    lines.append("#!/usr/bin/env bash")
    lines.append("# Revert plan (commands are commented out for safety). Review before running.")
    lines.append("")
    if not commits_ordered:
        lines.append("# No commits found matching target symbols. Nothing to revert.")
    else:
        lines.append("# Recommended workflow:")
        lines.append("# 1) Create backup tag: git tag -a before-revert-YYYYMMDD -m 'backup' && git push origin --tags")
        lines.append("# 2) Create remediation branch: git checkout -b remediation/remove-unintended-edits")
        lines.append("# 3) Review the commands below, uncomment in order, and run them.")
        lines.append("")
        lines.append("# Revert commands (apply in shown order):")
        for commit, date in commits_ordered:
            lines.append(f"# git revert --no-edit {commit}   # authored: {date}")
        lines.append("")
        lines.append("# After reverts complete, run: ")
        lines.append("# pytest -q --maxfail=1")
        lines.append("# python3 -m shieldcraft.main --self-host spec/test_spec.yml --schema src/shieldcraft/dsl/schema/se_dsl_v1_enhanced.schema.json")

    outpath.write_text("\n".join(lines), encoding="utf8")
    outpath.chmod(0o644)
    logger.info("Wrote commented revert script to %s", outpath)


def parse_args():
    p = argparse.ArgumentParser(description="Prepare conservative revert plan for engine orchestration edits.")
    p.add_argument("--path", default="src/shieldcraft/engine.py", help="Path to the orchestration file to inspect.")
    p.add_argument("--diagnostics-dir", default=None, help="Directory for diagnostics artifacts. Defaults to a timestamped /tmp dir.")
    p.add_argument("--out-script", default=None, help="Output path for the commented revert script (default /tmp/revert_commands.sh)")
    p.add_argument("--apply", action="store_true", help="UNSAFE: if set, the script will attempt to run git revert commands. Not recommended.")
    p.add_argument("--verbose", action="store_true", help="Enable debug logging")
    return p.parse_args()


def main():
    args = parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s: %(message)s")
    try:
        ensure_repo_root()
    except Exception as e:
        logger.error("%s", e)
        sys.exit(1)

    warn_if_dirty()
    fetch_origin()

    engine_path = args.path
    diagnostics_dir = Path(args.diagnostics_dir) if args.diagnostics_dir else Path(tempfile.gettempdir()) / f"shieldcraft_revert_diag_{datetime.utcnow().strftime('%Y%m%d%H%M%S')}"
    out_script = Path(args.out_script) if args.out_script else Path(tempfile.gettempdir()) / "revert_commands.sh"

    logger.info("Collecting commits that reference target symbols in %s", engine_path)
    commits = collect_commits_for_symbols(engine_path, TARGET_SYMBOLS)
    commits_with_dates = commit_dates(commits)

    logger.info("Found %d matching commits", len(commits_with_dates))

    write_diagnostics(diagnostics_dir, engine_path)

    generate_revert_script(commits_with_dates, out_script)

    logger.info("Summary:")
    logger.info("  inspected file: %s", engine_path)
    logger.info("  diagnostics: %s", diagnostics_dir)
    logger.info("  revert script: %s", out_script)
    logger.info("IMPORTANT: This tool does NOT apply reverts by default. Review outputs before taking action.")

    if args.apply:
        logger.warning("--apply was requested, but automatic apply is disabled by policy. Exiting without making changes.")


if __name__ == "__main__":
    main()
