"""Validate migration receipts supplied by a trusted migration test runner."""
from __future__ import annotations

import json
import os
import re
from hashlib import sha256
from pathlib import Path


# Require a complete supported statement; a receipt cannot cover a mixed action.
IDENTIFIER = r'(?:[^\W\d][\w$]*|"(?:[^"]|"")+"|`(?:[^`]|``)+`)'
TABLE = rf"{IDENTIFIER}(?:\s*\.\s*{IDENTIFIER})?"
ALTER_TABLE = rf"alter\s+table\s+(?:if\s+exists\s+)?(?:only\s+)?{TABLE}\s+"
DROP_COLUMN = rf"drop\s+column\s+(?:if\s+exists\s+)?{IDENTIFIER}"
INVERSE_RULES = (
    (rf"{DROP_COLUMN}(?:\s*,\s*{DROP_COLUMN})*", "GUPG-003"),
    (rf"alter\s+column\s+{IDENTIFIER}\s+(?:set\s+data\s+)?type\s+[^,;]+", "UPG-005"),
    (rf"alter\s+column\s+{IDENTIFIER}\s+set\s+not\s+null", "UPG-008"),
    (rf"add\s+constraint\s+{IDENTIFIER}\s+foreign\s+key\s*\([^)]+\)\s+references\s+{TABLE}\s*\([^)]+\)", "GTAB-004"),
)


PG_VARCHAR = r"(?:varchar|character\s+varying)\s*\(\s*([1-9][0-9]{0,7})\s*\)"
PG_TYPE_CHANGE = re.compile(
    rf"ALTER\s+TABLE\s+([a-z_][a-z0-9_]{{0,62}})\s+ALTER\s+(?:COLUMN\s+)?"
    rf"([a-z_][a-z0-9_]{{0,62}})\s+(?:SET\s+DATA\s+)?TYPE\s+(text|{PG_VARCHAR})\s*;",
    re.I | re.ASCII,
)


def pg_width(value: str) -> int:
    match = re.fullmatch(PG_VARCHAR, value, re.I | re.ASCII)
    if not match or int(match[1]) > 10485760:
        raise ValueError("expected bounded PostgreSQL varchar")
    return int(match[1])


def pg_type_change(action: dict, members: dict, batch: str, dialect: str, direction: str) -> tuple[str, str, str]:
    member, display, sql = members[Path(action["path"]).resolve()]
    if dialect != "postgresql" or (member["direction"], member["kind"], member["execution"]) != (direction, "ddl", "sql"):
        raise ValueError(f"{batch}: expected PostgreSQL {direction} DDL")
    line, statement = action["line"], action["sql"]
    source = sql.split("\n")
    match = PG_TYPE_CHANGE.fullmatch(statement)
    if (type(line) is not int or not 1 <= line <= len(source) or source[line - 1].strip() != statement
            or not match or (match[1].lower(), match[2].lower()) != (action["table"], action["column"])):
        raise ValueError(f"{batch}: type change does not match the exact column and statement")
    return display, sql, match[3]


def verified_widening(action: dict, members: dict, batch: str, dialect: str) -> dict:
    display, _, target = pg_type_change(action, members, batch, dialect, "upgrade")
    old = pg_width(action["before"])
    if target.lower() == "text":
        if action["after"] != "text":
            raise ValueError(f"{batch}: target type is not text")
    elif pg_width(action["after"]) != pg_width(target) or pg_width(target) <= old:
        raise ValueError(f"{batch}: expected strict varchar widening")
    return {"file": display, "line": action["line"], "rule_id": "POSTGRESQL-UPG-005", "batch": batch,
            "table": action["table"], "column": action["column"], "sql": action["sql"],
            "before": action["before"], "after": action["after"], "state": "verified-widening"}


def guarded_restore(sql: str, action: dict, wide: int, original: int) -> bool:
    """Accept only a dedicated LOCK + fail-closed DO + ALTER, not keyword matches inside arbitrary SQL."""
    # Table and column are already restricted to unquoted ASCII identifiers.
    table, column = action["table"], action["column"]
    fail = r"RAISE\s+EXCEPTION\s+'[^'$\\%\r\n]+'\s*;"
    guard = rf"""
        (?:[ \t]*(?:--[^\r\n]*)?\r?\n)*[ \t]*
        LOCK\s+TABLE\s+{table}\s+IN\s+ACCESS\s+EXCLUSIVE\s+MODE\s*;
        \s*DO\s+(?P<tag>\$(?:[a-z_][a-z0-9_]*)?\$)\s*
        BEGIN\s+
          IF\s+NOT\s+EXISTS\s*\(\s*SELECT\s+1\s+FROM\s+pg_attribute\s+
            WHERE\s+attrelid\s*=\s*'(?-i:{table})'\s*::\s*regclass\s+
            AND\s+attname\s*=\s*'(?-i:{column})'\s+AND\s+NOT\s+attisdropped\s+
            AND\s+format_type\s*\(\s*atttypid\s*,\s*atttypmod\s*\)\s*=\s*
            '(?-i:character[ ]varying\({wide}\))'\s*
          \)\s*THEN\s+{fail}\s*END\s+IF\s*;
          \s*IF\s+EXISTS\s*\(\s*SELECT\s+1\s+FROM\s+{table}\s+
            WHERE\s+char_length\s*\(\s*{column}\s*\)\s*>\s*{original}\s*
          \)\s*THEN\s+{fail}\s*END\s+IF\s*;
        \s*END(?:\s*;\s*|\s+)(?-i:(?P=tag))\s*;
        \s*(?-i:{re.escape(action["sql"])})\s*
    """
    return re.fullmatch(guard, sql, re.I | re.ASCII | re.VERBOSE) is not None


def pg_column_identity(action: dict) -> tuple[int, int]:
    oid, number = action["relation_oid"], action["attnum"]
    if type(oid) is not int or not 0 < oid < 2**32 or type(number) is not int or not 0 < number < 2**15:
        raise ValueError("invalid PostgreSQL column identity")
    return oid, number


def verified_restoration(action: dict, members: dict, batch: str, dialect: str, widenings: list[dict]) -> dict:
    display, sql, target = pg_type_change(action, members, batch, dialect, "rollback")
    pairs = [item for item in widenings if (item["table"], item["column"]) == (action["table"], action["column"])]
    if len(pairs) != 1 or pg_column_identity(pairs[0]) != pg_column_identity(action):
        raise ValueError(f"{batch}: restoration requires one widening of the same PostgreSQL column")
    original, wide = pg_width(pairs[0]["before"]), pg_width(pairs[0]["after"])
    if (pg_width(action["before"]), pg_width(action["after"]), pg_width(target)) != (wide, original, original):
        raise ValueError(f"{batch}: restoration must return to the measured original varchar width")
    if action.get("transactional") is not True or not guarded_restore(sql, action, wide, original):
        raise ValueError(f"{batch}: expected transactional lock, type and length guards before restoration")
    return {"file": display, "line": action["line"], "rule_id": "POSTGRESQL-UPG-005", "batch": batch,
            "table": action["table"], "column": action["column"], "sql": action["sql"],
            "before": action["before"], "after": action["after"], "state": "verified-varchar-restore"}


def verified_batch(record: dict, selected: dict[Path, tuple[str, str, str]]) -> tuple[str, list[dict]]:
    for key in ("batch", "dialect", "database_version"):
        if not isinstance(record.get(key), str) or not record[key].strip():
            raise ValueError(f"migration evidence is missing {key}")
    batch = record["batch"]
    dialect = record["dialect"]
    if not all(record.get(key) is True for key in ("schema_equal", "data_equal", "syntax_verified")):
        raise ValueError(f"{batch}: migration round-trip has not been verified")

    files = record["files"]
    if not isinstance(files, list) or not files:
        raise ValueError(f"{batch}: missing paired scripts")
    members = {}
    roots = set()
    kinds = {"upgrade": set(), "rollback": set()}
    for member in files:
        path = Path(member["path"])
        direction, kind = member["direction"], member["kind"]
        resolved = path.resolve()
        if direction not in kinds or kind not in {"ddl", "dml"} or resolved in members or kind in kinds[direction]:
            raise ValueError(f"{batch}: duplicate or invalid migration file {path}")
        if resolved.parent.name != batch or resolved.parent.parent.name != direction:
            raise ValueError(f"{batch}: unexpected migration location {path}")
        if member.get("execution") not in {"sql", "none"}:
            raise ValueError(f"{batch}: invalid execution marker for {path}")
        display, sql, actual_dialect = selected[resolved]
        if actual_dialect != dialect or sha256(sql.encode("utf-8")).hexdigest() != member["sha256"]:
            raise ValueError(f"{batch}: migration file has a different digest or dialect: {path}")
        kinds[direction].add(kind)
        roots.add(resolved.parent.parent.parent)
        members[resolved] = (member, display, sql)
    if len(roots) != 1 or not kinds["upgrade"] or kinds["upgrade"] != kinds["rollback"]:
        raise ValueError(f"{batch}: upgrade and rollback kinds do not match")
    for prerequisite in record.get("predecessors", []):
        path = Path(prerequisite["path"]).resolve()
        if path in members or path not in selected:
            raise ValueError(f"{batch}: missing predecessor file: {prerequisite['path']}")
        _, sql, prerequisite_dialect = selected[path]
        if prerequisite_dialect != dialect or sha256(sql.encode("utf-8")).hexdigest() != prerequisite["sha256"]:
            raise ValueError(f"{batch}: predecessor has a different digest or dialect: {prerequisite['path']}")

    prefix = {"mysql": "MYSQL", "postgresql": "POSTGRESQL"}[dialect]
    results = []
    seen = set()
    widenings = record.get("widenings", [])
    if not isinstance(widenings, list):
        raise ValueError(f"{batch}: expected a list of widenings")
    for action in widenings:
        item = verified_widening(action, members, batch, dialect)
        key = (item["file"], item["line"])
        if key in seen:
            raise ValueError(f"{batch}: duplicate widening")
        seen.add(key)
        results.append(item)
    restorations = record.get("restorations", [])
    if not isinstance(restorations, list):
        raise ValueError(f"{batch}: expected a list of restorations")
    for action in restorations:
        item = verified_restoration(action, members, batch, dialect, widenings)
        key = (item["file"], item["line"])
        if key in seen:
            raise ValueError(f"{batch}: duplicate restoration")
        seen.add(key)
        results.append(item)
    operations = record["operations"]
    if not isinstance(operations, list):
        raise ValueError(f"{batch}: expected a list of inverse operations")
    for action in operations:
        member, display, sql = members[Path(action["path"]).resolve()]
        line, statement = action["line"], action["sql"]
        if member["direction"] != "rollback" or member["execution"] != "sql":
            raise ValueError(f"{batch}: evidence cannot cover a non-rollback operation")
        source = sql.splitlines()
        if type(line) is not int or not 1 <= line <= len(source) or source[line - 1].strip() != statement:
            raise ValueError(f"{batch}: rollback operation does not match {display}:{line}")
        rule = next((rule for pattern, rule in INVERSE_RULES if re.fullmatch(ALTER_TABLE + pattern + r"\s*;", statement, re.I)), None)
        if rule is None or not statement.endswith(";") or statement.count(";") != 1 or (display, line) in seen:
            raise ValueError(f"{batch}: unsupported or duplicate inverse operation at {display}:{line}")
        if dialect == "postgresql" and rule == "UPG-005":
            raise ValueError(f"{batch}: normal rollback cannot directly change a PostgreSQL column type")
        seen.add((display, line))
        results.append({"file": display, "line": line, "rule_id": f"{prefix}-{rule}", "batch": batch,
                        "dialect": dialect, "database_version": record["database_version"], "state": "normal-rollback"})
    return batch, results


def read_migration_receipt(path: str, selected: dict[Path, tuple[str, str, str]]) -> list[dict]:
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("version") != 1 or not isinstance(document.get("batches"), list) or not document["batches"]:
        raise ValueError("expected a version 1 migration receipt with at least one batch")
    seen = set()
    operations = []
    for record in document["batches"]:
        try:
            batch, verified = verified_batch(record, selected)
        except (AttributeError, KeyError, TypeError) as error:
            raise ValueError(f"incomplete migration receipt or missing scanned file: {error}") from error
        key = (record["dialect"], batch)
        if key in seen:
            raise ValueError(f"{batch}: duplicate verified batch for {record['dialect']}")
        seen.add(key)
        operations.extend(verified)
    return operations


def historical_state(state: dict, date: str) -> tuple[str, str, str]:
    if (not isinstance(state, dict) or state.get("success") is not True
            or not isinstance(state.get("database"), str) or not state["database"].strip()
            or not all(isinstance(state.get(key), str) and re.fullmatch(r"[0-9a-f]{64}", state[key])
                       for key in ("schema_sha256", "data_sha256"))):
        raise ValueError(f"{date}: incomplete historical snapshot")
    return state["database"], state["schema_sha256"], state["data_sha256"]


def validate_historical_cases(batch: dict, date: str, direction: str) -> None:
    cases = batch.get("history")
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"{date}: missing historical backups")
    roles = []
    digests = set()
    successful_pair = False
    for case in cases:
        if not isinstance(case, dict) or case.get("date") != date or case.get("direction") != direction:
            raise ValueError(f"{date}: incorrect historical batch or direction")
        role = case.get("role")
        digest = case.get("backup_sha256")
        if role == "applied" and case.get("batch") == "initial":
            raise ValueError(f"{date}: initial source cannot be already-applied history")
        if (role not in ("previous", "applied") or not isinstance(digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", digest) or digest in digests
                or not isinstance(case.get("provenance"), str) or not case["provenance"].strip()
                or not isinstance(case.get("batch"), str) or not case["batch"].strip()):
            raise ValueError(f"{date}: invalid historical source")
        digests.add(digest)
        roles.append(role)
        runs, start = case.get("runs"), case.get("start")
        if not isinstance(runs, list) or len(runs) != 2:
            raise ValueError(f"{date}: historical replay requires two runs")
        initial = historical_state(start, date)
        snapshots = [historical_state(run, date) for run in runs]
        if snapshots[0] != snapshots[1]:
            raise ValueError(f"{date}: historical replay differs across runs")
        if initial[0] != snapshots[0][0]:
            raise ValueError(f"{date}: database changed during historical replay")
        if case.get("outcome") == "applied":
            successful_pair |= snapshots == [historical_state(run, date) for run in batch["runs"]]
        elif (direction != "rollback" or case.get("outcome") != "rejected-unchanged"
              or not isinstance(case.get("guard"), str) or not case["guard"].strip() or snapshots[0] != initial):
            raise ValueError(f"{date}: invalid historical refusal")
    if roles.count("previous") != 1 or "applied" not in roles or not successful_pair:
        raise ValueError(f"{date}: missing previous, already-applied, or successful history")


def validate_reconstruction(batch: dict, date: str, direction: str, root: Path) -> None:
    """Repository reconstruction is a distinct source, never a backup identity."""
    source = batch.get("reconstruction")
    if not isinstance(source, dict) or source.get("date") != date or source.get("direction") != direction:
        raise ValueError(f"{date}: missing reconstruction source")
    expected = []
    previous_batch = "initial"
    upgrade_root = root / "sql" / "upgrade"
    for directory in sorted(upgrade_root.iterdir()):
        if not directory.is_dir() or not re.fullmatch(r"\d{8}", directory.name) or directory.name >= date:
            continue
        for name in ("aigc_service_ddl.sql", "aigc_service_dml.sql"):
            file = directory / name
            if not file.is_file():
                continue
            contents = file.read_bytes()
            identity = re.search(rb"^-- migration-id: (V\d+)$", contents, re.M)
            if identity is None:
                raise ValueError(f"{date}: predecessor has no batch identity")
            previous_batch = identity.group(1).decode("ascii")
            expected.append({"path": file.relative_to(root).as_posix(), "sha256": sha256(contents).hexdigest()})
    digest = sha256(json.dumps(expected, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    if source.get("files") != expected or source.get("source_sha256") != digest or source.get("previous_batch") != previous_batch:
        raise ValueError(f"{date}: reconstruction does not match the complete predecessor script prefix")
    fixture = source.get("fixture")
    if not isinstance(fixture, dict) or not isinstance(fixture.get("path"), str):
        raise ValueError(f"{date}: missing reconstruction fixture identity")
    fixture_file = (root / fixture["path"]).resolve()
    if (not fixture_file.is_relative_to(root.resolve()) or not fixture_file.is_file()
            or fixture.get("sha256") != sha256(fixture_file.read_bytes()).hexdigest()):
        raise ValueError(f"{date}: reconstruction fixture differs from the checked source")
    start = historical_state(source.get("start"), date)
    runs = [historical_state(run, date) for run in batch["runs"]]
    if start[0] != runs[0][0] or runs[0] != runs[1]:
        raise ValueError(f"{date}: reconstruction changed database or replay snapshots")


def git_worktree_root(anchor: Path) -> Path | None:
    for parent in (anchor, *anchor.parents):
        if (parent / ".git").exists():
            return parent
    return None


def archive_project_root(explicit: str | None = None) -> Path:
    invocation = Path.cwd().resolve()
    anchor = Path(explicit).resolve() if explicit is not None else invocation
    if not anchor.is_dir():
        raise ValueError("archive root must be an existing project directory")
    workspace = git_worktree_root(invocation) or git_worktree_root(anchor)
    if workspace is not None:
        if explicit is not None and anchor != workspace:
            raise ValueError("archive root must be the current Git worktree root")
        return workspace
    if explicit is None:
        for parent in (anchor, *anchor.parents):
            if parent.name in ("upgrade", "rollback"):
                raise ValueError("ambiguous non-Git invocation; declare --archive-root")
    return anchor


def archive_relative_path(path: Path, project_root: Path, directory_entries: dict[Path, set[str]]) -> Path:
    entry = Path(os.path.abspath(path))
    if entry.resolve() != path.resolve() or not entry.is_file():
        raise ValueError("archived entry must identify an existing ordinary file")
    for ancestor in (entry, *entry.parents):
        if ancestor.is_symlink():
            raise ValueError("archived entry cannot use symbolic links")
        if ancestor.resolve() == project_root:
            return entry.relative_to(ancestor)
        parent = ancestor.parent
        if parent not in directory_entries:
            try:
                directory_entries[parent] = {member.name for member in parent.iterdir()}
            except PermissionError as error:
                raise ValueError(f"directory listing permission required to verify archive entry identity: {parent}") from error
        if ancestor.name not in directory_entries[parent]:
            raise ValueError("archived entry spelling must match the filesystem directory entry")
    raise ValueError("archived entry is outside the project root")


def read_archive_replay_receipt(path: str, selected: dict[Path, tuple[str, str, str]], *,
                                archive_root: str | None = None) -> set[Path]:
    """Validate file coverage and two consecutive snapshots from a trusted runner."""
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(document, dict) or type(document.get("version")) is not int or document["version"] != 1:
        raise ValueError("expected a version 1 archive replay receipt")
    batches = document.get("batches")
    if not isinstance(batches, list) or not batches:
        raise ValueError("archive replay receipt is missing batches")
    project_root = archive_project_root(archive_root)
    directory_entries: dict[Path, set[str]] = {}
    covered: set[Path] = set()
    for index, batch in enumerate(batches, 1):
        label = f"archive replay batch {index}"
        if not isinstance(batch, dict):
            raise ValueError(f"{label}: expected an object")
        files, runs = batch.get("files"), batch.get("runs")
        if not isinstance(files, list) or not files or not isinstance(runs, list) or len(runs) != 2:
            raise ValueError(f"{label}: expected ordered files and two runs")
        hashes = ("schema_sha256", "data_sha256")
        for run in runs:
            if (
                not isinstance(run, dict) or run.get("success") is not True
                or not isinstance(run.get("database"), str) or not run["database"].strip()
                or not all(isinstance(run.get(key), str) and re.fullmatch(r"[0-9a-f]{64}", run[key]) for key in hashes)
            ):
                raise ValueError(f"{label}: unsuccessful run or incomplete snapshot")
        if any(runs[0][key] != runs[1][key] for key in ("database", *hashes)):
            raise ValueError(f"{label}: database, schema or data differs across runs")
        dates = set()
        for member in files:
            if not isinstance(member, dict) or not isinstance(member.get("path"), str) or not member["path"].strip():
                raise ValueError(f"{label}: invalid file")
            file = Path(member["path"]).resolve()
            if file not in selected or file in covered:
                raise ValueError(f"{label}: unscanned or duplicate file: {member['path']}")
            display, sql, dialect = selected[file]
            if batch.get("dialect") != dialect or member.get("sha256") != sha256(sql.encode("utf-8")).hexdigest():
                raise ValueError(f"{label}: digest or dialect mismatch: {display}")
            try:
                file.relative_to(project_root)
                relative = archive_relative_path(Path(display), project_root, directory_entries)
                if archive_relative_path(Path(member["path"]), project_root, directory_entries) != relative:
                    raise ValueError("receipt and scanned entry identities differ")
            except ValueError as error:
                raise ValueError(f"{label}: invalid archived entry {display}: {error}") from error
            for ancestor in relative.parents:
                if ancestor.parent.name in ("upgrade", "rollback") and re.fullmatch(r"(?:\d{8}|v\d{4})", ancestor.name):
                    dates.add((ancestor.name, ancestor.parent.name))
            covered.add(file)
        if len(dates) > 1:
            raise ValueError(f"{label}: mixed historical batches")
        for date, direction in dates:
            if "reconstruction" in batch:
                validate_reconstruction(batch, date, direction, project_root)
            else:
                validate_historical_cases(batch, date, direction)
    return covered


def read_column_retirement(path: str, selected: dict[Path, tuple[str, str, str]], covered: set[Path],
                           replay_path: str | None, *, archive_root: str | None = None) -> dict:
    """Bind a separately reviewed approval to one complete forward statement.

    Human approval and execution preflight are external evidence, never inferred
    from a replay receipt. Historical validation does not renew that approval.
    """
    from datetime import datetime
    from sql_guard import mask_literals_and_comments

    record = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(record, dict) or type(record.get("version")) is not int or record["version"] != 1:
        raise ValueError("expected a version 1 column retirement approval")
    for key in ("date", "id", "change", "path", "sha256", "table", "column", "preflight_record"):
        if not isinstance(record.get(key), str) or not record[key].strip():
            raise ValueError(f"column retirement is missing {key}")
    if not re.fullmatch(r"[0-9]{8}", record["date"]):
        raise ValueError("column retirement date must use YYYYMMDD")
    datetime.strptime(record["date"], "%Y%m%d")
    if not re.fullmatch(r"V[0-9]+", record["id"]) or not re.fullmatch(r"[0-9a-f]{64}", record["sha256"]):
        raise ValueError("column retirement has an invalid batch or digest")
    if record.get("environment") not in ("development", "test", "staging"):
        raise ValueError("column retirement requires an explicitly non-production environment")
    if record.get("never_deployed") is not True or record.get("irreversible") is not True:
        raise ValueError("column retirement requires never-deployed and irreversible decisions")
    target, approval = record.get("target"), record.get("approval")
    for value, keys in ((target, ("instance", "database", "schema")),
                        (approval, ("by", "role", "source", "text", "approved_at", "expires_at"))):
        if not isinstance(value, dict) or any(not isinstance(value.get(key), str) or not value[key].strip() for key in keys):
            raise ValueError("column retirement is missing target identity or explicit approval evidence")
    moments = [datetime.fromisoformat(approval[key].replace("Z", "+00:00")) for key in ("approved_at", "expires_at")]
    if any(moment.utcoffset() is None for moment in moments) or moments[0] >= moments[1]:
        raise ValueError("column retirement approval requires an ordered window with explicit time zones")
    for key in ("table", "column"):
        if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", record[key]):
            raise ValueError("column retirement supports only ordinary lowercase unqualified identifiers")
    relative = Path(record["path"])
    if (relative.is_absolute() or relative.as_posix() != record["path"]
            or any(part in (".", "..") for part in record["path"].split("/"))
            or relative.parent.name != record["date"] or relative.parent.parent.name != "upgrade"):
        raise ValueError("column retirement path must identify its exact forward date under the project root")
    root = archive_project_root(archive_root)
    file = root / relative
    if archive_relative_path(file, root, {}) != relative or file.resolve() not in selected:
        raise ValueError("column retirement file is not the scanned project entry")
    file = file.resolve()
    display, sql, dialect = selected[file]
    if dialect != "postgresql" or sha256(sql.encode("utf-8")).hexdigest() != record["sha256"]:
        raise ValueError("column retirement digest or dialect differs from the scanned file")
    if re.findall(r"^-- migration-id: (V[0-9]+)\s*$", sql, re.M) != [record["id"]]:
        raise ValueError("column retirement migration identity differs from the approved batch")
    sql = sql.replace("\r\n", "\n")
    if "\r" in sql:
        raise ValueError("column retirement requires LF or CRLF line endings")
    # Only real line comments can bind an approval, even inside a file with nested block comments.
    comments: set[int] = set()
    statement = mask_literals_and_comments(sql, "postgresql", preserve_identifiers=True, mark_strings=True,
                                          line_comment_offsets=comments)
    changes = [
        match.group(2).strip(" \t")
        for match in re.finditer(r"^[ \t]*(--)[ \t]*change-id[ \t]*:(.*)$", sql, re.M)
        if match.start(1) in comments
    ]
    if changes != [record["change"]] or "," in record["change"]:
        raise ValueError("column retirement requires exactly one change-id matching the approved change")
    expected = (rf"\s*ALTER\s+TABLE\s+{re.escape(record['table'])}\s+DROP\s+COLUMN\s+"
                rf"IF\s+EXISTS\s+{re.escape(record['column'])}\s+RESTRICT\s*;\s*")
    if not re.fullmatch(expected, statement, re.I | re.ASCII):
        raise ValueError("column retirement requires exactly one approved DROP COLUMN IF EXISTS RESTRICT statement")
    if not replay_path or file not in covered:
        raise ValueError("column retirement requires matching verified archive replay evidence")
    replay = json.loads(Path(replay_path).read_text(encoding="utf-8"))
    matches = [batch for batch in replay["batches"] if any(Path(member["path"]).resolve() == file for member in batch["files"])]
    if len(matches) != 1 or len(matches[0]["files"]) != 1:
        raise ValueError("column retirement must be an independent single-file forward replay batch")
    return {"file": display, "rule_id": "POSTGRESQL-GUPG-003", "date": record["date"],
            "batch": record["id"], "change": record["change"], "table": record["table"],
            "column": record["column"], "sha256": record["sha256"], "state": "approved-column-retirement"}
