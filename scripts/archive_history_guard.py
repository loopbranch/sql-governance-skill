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


TAIL = re.compile(r"sql/(upgrade|rollback)/([0-9]{8})/aigc_service_(ddl|dml)\.sql")
REGULAR = {"100644", "100755"}


def changes(root, common, head, mode):
    snapshots = [(common, head)] if mode == "head" else [("--cached", common), (common,)]
    changed, added, excluded = set(), set(), set()
    for refs in snapshots:
        raw = git(root, "diff", "--raw", "-z", "--no-renames", *refs, "--")
        entries = raw.split("\0")[:-1]
        if len(entries) % 2:
            raise ValueError("Incomplete Git raw diff")
        for header, path in zip(entries[::2], entries[1::2]):
            _, after, _, _, status = header.split()
            changed.add(path)
            if status == "A" and after in REGULAR:
                added.add(path)
            else:
                excluded.add(path)
    if mode == "worktree":
        untracked = set(git(root, "ls-files", "--others", "--exclude-standard", "-z").split("\0")) - {""}
        changed.update(untracked)
        excluded.update(untracked)
    return changed, added - excluded


def tree(root, oid, *paths):
    for entry in git(root, "ls-tree", "-r", "-t", "-z", oid, "--", *paths).split("\0"):
        if entry:
            header, path = entry.split("\t", 1)
            yield path, header.split()[0]


def vacant(root, oid, day):
    for path, mode in tree(root, oid, "sql/upgrade", "sql/rollback", "sql/archive"):
        parts = path.split("/")
        if len(parts) < 3:
            if mode != "040000":
                return False
            continue
        if parts[1] != "archive" and not re.fullmatch("[0-9]{8}", parts[2]):
            return False
        # Include nested archive directories even when no SQL survives below them.
        probe = path + "/batch.sql" if mode == "040000" and re.fullmatch(
            r"[0-9]{4}(?:[-_.]?[0-9]{2}){2}", parts[-1]) else path
        for value in archive_dates(probe):
            if datetime.strptime(value, "%Y%m%d").date() >= day:
                return False
    return True


def ancestor(root, older, newer):
    try:
        git(root, "merge-base", "--is-ancestor", older, newer)
        return True
    except ValueError as error:
        if isinstance(error.__cause__, subprocess.CalledProcessError) and error.__cause__.returncode == 1:
            return False
        raise


def branch_history(root, head, tips):
    for tip in tips:
        git(root, "merge-base", tip, head)
    log = git(root, "log", "--first-parent", "--no-show-signature", "--format=%H %P %at", head, "--not", *tips, "--")
    commits = [line.split() for line in reversed(log.splitlines())]
    if not commits or len(commits[0]) < 3:
        return []
    boundary = commits[0][1]
    if not any(ancestor(root, boundary, tip) for tip in tips):
        return []
    # A shallow side parent could hide a prior merge of this very addition.
    shallow = root / git(root, "rev-parse", "--git-path", "shallow").strip()
    if git(root, "rev-parse", "--is-shallow-repository").strip() == "true":
        for cut in shallow.read_text().splitlines():
            if any(ancestor(root, cut, tip) for tip in tips) and not ancestor(root, cut, boundary):
                return []
    return commits


def ambiguous_sources(root, parent, commit):
    raw = git(root, "diff-tree", "--no-commit-id", "-r", "-M", "--name-status", "-z", parent, commit, "--")
    entries = iter(raw.split("\0")[:-1])
    renamed = set()
    for status in entries:
        source = next(entries)
        if status.startswith("R"):
            renamed.add(next(entries))
        elif status in {"D", "T"} and source.lower().endswith(".sql"):
            return None
    return renamed


def eligible(root, head, paths, day, resolve_tips):
    target, main = resolve_tips()
    tips = {target, main}
    for tip in tips:
        if not isinstance(tip, str) or not re.fullmatch("[0-9a-f]{%d}" % len(head), tip):
            return set()
        if git(root, "cat-file", "-t", tip).strip() != "commit" or not vacant(root, tip, day):
            return set()
    commits = branch_history(root, head, tips)
    if not commits:
        return set()
    pending = paths - dict(tree(root, commits[0][1], *paths)).keys()
    accepted = set()
    for commit, *parents, timestamp in commits:
        modes = dict(tree(root, commit, *paths))
        accepted.intersection_update(path for path, mode in modes.items() if mode in REGULAR)
        first = pending.intersection(modes)
        pending -= first
        if not first or len(parents) != 1:
            continue
        if archive_today(datetime.fromtimestamp(int(timestamp), timezone.utc)) != day:
            continue
        renamed = ambiguous_sources(root, parents[0], commit)
        if renamed is not None:
            accepted.update(path for path in first - renamed if modes[path] in REGULAR)
    return accepted


def exceptions(root, head, candidates, resolve_tips):
    if not candidates or len(set(candidates.values())) != 1:
        return set()
    try:
        return eligible(root, head, set(candidates), next(iter(candidates.values())), resolve_tips)
    except (OSError, ValueError, TypeError, OverflowError, StopIteration, subprocess.SubprocessError, ZoneInfoNotFoundError):
        # Optional evidence can never replace the original per-file rejection.
        return set()


def read_tips(command, root):
    result = subprocess.run(command, cwd=root, check=True, capture_output=True, timeout=30)
    tips = json.loads(result.stdout)
    if not isinstance(tips, list) or len(tips) != 2:
        raise ValueError("Expected [target, main] commit IDs")
    return tips


def check_history(root: Path, base: str, *, today: date | None = None, mode: str = "worktree", resolve_tips=None) -> dict:
    root = root.resolve(strict=True)
    repository = Path(git(root, "rev-parse", "--show-toplevel").strip()).resolve()
    if root != repository:
        raise ValueError("Archive root must be the Git worktree root")
    refs = git(root, "rev-parse", "--revs-only", "--end-of-options", f"{base}^{{commit}}", "HEAD^{commit}").splitlines()
    if len(refs) != 2:
        raise ValueError("Cannot verify archive Git context: missing base or HEAD")
    target, head = refs
    common = git(root, "merge-base", target, head).strip()
    if mode not in {"worktree", "head"}:
        raise ValueError("Invalid archive comparison mode")
    changed, additions = changes(root, common, head, mode)
    candidates = {}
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
                if resolve_tips and path in additions and TAIL.fullmatch(path):
                    candidates[path] = archived
                problem = f"Historical archive {value} is immutable; add a new batch on {current:%Y%m%d}"
                break
            if archived > current:
                problem = f"Future archive {value} is prohibited; use the actual change date {current:%Y%m%d}"
                break
        if problem:
            findings.append({"file": path, "line": 1, "rule_id": RULE, "gate": "block", "message": problem})
    allowed = exceptions(root, head, candidates, resolve_tips)
    findings = [item for item in findings if item["file"] not in allowed]
    return {"checked_rules": [RULE], "mode": mode, "timezone": "Asia/Shanghai", "today": current.isoformat(),
            "base": common, "checked_files": checked, "findings": findings}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--base", required=True, help="Target commit/ref; compare against its merge-base with HEAD")
    parser.add_argument("--mode", choices=("worktree", "head"), default="worktree", help="Local index/worktree or committed PR tree")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--aigc-tail-resolver", nargs="+", help="Trusted command returning JSON [targetOID, mainOID]")
    args = parser.parse_args()
    try:
        resolver = None
        if args.aigc_tail_resolver:
            def resolver():
                return read_tips(args.aigc_tail_resolver, args.repo_root)
        result = check_history(args.repo_root, args.base, mode=args.mode, resolve_tips=resolver)
    except (ValueError, OSError, ZoneInfoNotFoundError) as error:
        print(f"ERROR {RULE}: {error}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(result, ensure_ascii=True))
    elif result["findings"]:
        for finding in result["findings"]:
            print(f"{finding['file']}:1: BLOCK {RULE} [common] {finding['message']}")
    elif resolver:
        print(f"PASS {RULE}: archive date check passed for {result['today']} (Asia/Shanghai)")
    else:
        print(f"PASS {RULE}: dated archives unchanged before {result['today']} (Asia/Shanghai)")
    return int(bool(result["findings"]))


if __name__ == "__main__":
    raise SystemExit(main())
