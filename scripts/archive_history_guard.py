#!/usr/bin/env python3
"""Freeze dated archive changes using Git context, independently of SQL replay."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

RULE = "G.KOO.04"
ARCHIVE_DIRECTORIES = {"upgrade", "rollback", "archive"}


def archive_today(now: datetime | None = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("Asia/Shanghai")).date()


def git(root: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True,
            encoding="utf-8", errors="surrogateescape", timeout=30, check=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        detail = error.stderr.strip() if isinstance(error, subprocess.CalledProcessError) else str(error)
        raise ValueError(f"Cannot verify archive Git context: {detail}") from error
    return result.stdout


def archive_dates(path: str) -> list[str]:
    parts = PurePosixPath(path).parts
    # Date-directory symlinks are Git entries too; they cannot introduce old batches.
    date_like = r"[0-9]{4}(?:[-_.]?[0-9]{2}){2}"
    if not parts or (PurePosixPath(path).suffix.lower() != ".sql" and not re.fullmatch(date_like, parts[-1])):
        return []
    for index, part in enumerate(parts[:-1]):
        if part in {"upgrade", "rollback"} and not re.fullmatch(r"[0-9]{8}", parts[index + 1]):
            raise ValueError("Archive batch directory must use YYYYMMDD")
    archived = False
    dates = []
    for part in parts:
        if archived and re.fullmatch(date_like, part) and not re.fullmatch(r"[0-9]{8}", part):
            raise ValueError("Archive date components must use YYYYMMDD, including nested batches")
        if archived and re.fullmatch(r"\d{8}", part):
            dates.append(part)
        if part in ARCHIVE_DIRECTORIES:
            archived = True
    if archived and not dates:
        raise ValueError("Archived SQL has no verifiable YYYYMMDD batch directory")
    return dates


def check_history(root: Path, base: str, *, today: date | None = None, mode: str = "worktree") -> dict:
    root = root.resolve(strict=True)
    repository = Path(git(root, "rev-parse", "--show-toplevel").strip()).resolve()
    if root != repository:
        raise ValueError("Archive root must be the Git worktree root")
    target = git(root, "rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}").strip()
    common = git(root, "merge-base", target, "HEAD").strip()
    if mode not in {"worktree", "head"}:
        raise ValueError("Invalid archive comparison mode")
    # PRs inspect the committed tree; local checks inspect both index and worktree.
    # Restoring both to the target must allow a corrective commit after an old bad HEAD.
    comparisons = (("diff", "--name-only", "-z", "--no-renames", common, "HEAD", "--"),) if mode == "head" else (
        ("diff", "--cached", "--name-only", "-z", "--no-renames", common, "--"),
        ("diff", "--name-only", "-z", "--no-renames", common, "--"),
        ("ls-files", "--others", "--exclude-standard", "-z"),
    )
    changed = set()
    for args in comparisons:
        changed.update(path for path in git(root, *args).split("\0") if path)
    current = today or archive_today()
    findings = []
    checked = []
    for path in sorted(changed):
        try:
            dates = archive_dates(path)
            problem = None
        except ValueError as error:
            dates, problem = [], str(error)
        if not dates and not problem:
            continue
        checked.append(path)
        for value in dates:
            try:
                archived = datetime.strptime(value, "%Y%m%d").date()
            except ValueError:
                problem = f"Invalid archive date {value}"
                break
            if archived < current:
                problem = f"Historical archive {value} is immutable; add a new batch on {current:%Y%m%d}"
                break
            if archived > current:
                problem = f"Future archive {value} is prohibited; use the actual change date {current:%Y%m%d}"
                break
        if problem:
            findings.append({"file": path, "line": 1, "rule_id": RULE, "gate": "block", "message": problem})
    return {"checked_rules": [RULE], "mode": mode, "timezone": "Asia/Shanghai", "today": current.isoformat(),
            "base": common, "checked_files": checked, "findings": findings}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--base", required=True, help="Target commit/ref; compare against its merge-base with HEAD")
    parser.add_argument("--mode", choices=("worktree", "head"), default="worktree", help="Local index/worktree or committed PR tree")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args()
    try:
        result = check_history(args.repo_root, args.base, mode=args.mode)
    except (ValueError, OSError, ZoneInfoNotFoundError) as error:
        print(f"ERROR {RULE}: {error}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(result, ensure_ascii=True))
    elif result["findings"]:
        for finding in result["findings"]:
            print(f"{finding['file']}:1: BLOCK {RULE} [common] {finding['message']}")
    else:
        print(f"PASS {RULE}: dated archives unchanged before {result['today']} (Asia/Shanghai)")
    return int(bool(result["findings"]))


if __name__ == "__main__":
    raise SystemExit(main())
