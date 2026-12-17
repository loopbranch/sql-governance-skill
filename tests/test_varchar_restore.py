"""CLI contract for returning a widened PostgreSQL column to its original width."""
import json
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path


GUARD = Path(__file__).resolve().parents[1] / "scripts/sql_guard.py"
UP = "ALTER TABLE t_item ALTER COLUMN title TYPE varchar(256);"
DOWN = "ALTER TABLE t_item ALTER COLUMN title TYPE character varying(64);"
PROTECTION = """-- rollback
LOCK TABLE t_item IN ACCESS EXCLUSIVE MODE;
DO $restore$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_attribute
        WHERE attrelid = 't_item'::regclass AND attname = 'title' AND NOT attisdropped
          AND format_type(atttypid, atttypmod) = 'character varying(256)'
    ) THEN
        RAISE EXCEPTION 'unexpected type';
    END IF;
    IF EXISTS (SELECT 1 FROM t_item WHERE char_length(title) > 64) THEN
        RAISE EXCEPTION 'too long';
    END IF;
END $restore$;
"""


class VarcharRestoreTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def scan(self, *, up=UP, down=DOWN, guard=PROTECTION, prefix="", suffix="",
             change=None, reverse=None, mode="", **updates):
        files = []
        for direction, sql in (("upgrade", prefix + up + "\n"), ("rollback", guard + down + "\n" + suffix)):
            path = self.root / direction / "test" / "ddl.sql"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(sql.encode())
            files.append(dict(path=str(path), direction=direction, kind="ddl", execution="sql",
                              sha256=sha256(sql.encode()).hexdigest()))
        identity = dict(table="t_item", column="title", relation_oid=32768, attnum=3)
        forward = dict(identity, path=files[0]["path"], line=prefix.count("\n") + 1, sql=up,
                       before="character varying(64)", after="character varying(256)")
        restore = dict(identity, path=files[1]["path"], line=guard.count("\n") + 1, sql=down,
                       before="varchar(256)", after="varchar(64)", transactional=True)
        forward.update(change or {})
        restore.update(reverse or {})
        batch = dict(batch="test", dialect="postgresql", database_version="16.16", files=files,
                     schema_equal=True, data_equal=True, syntax_verified=True,
                     widenings=[forward], restorations=[restore], operations=[])
        batch.update(updates)
        if mode == "stale":
            Path(files[1]["path"]).write_bytes((guard + down + "\n-- changed\n").encode())
        elif mode == "normal":
            batch["operations"] = batch.pop("restorations")
        elif mode == "duplicate":
            batch["restorations"].append(restore)
        elif mode == "wrong-file":
            restore["path"] = forward["path"]
        elif mode == "missing-identity":
            del forward["attnum"]
        elif mode == "non-ddl":
            for member in files:
                member["kind"] = "dml"
        receipt = self.root / "receipt.json"
        receipt.write_text(json.dumps({"version": 1, "batches": [batch]}), encoding="utf-8")
        command = [sys.executable, str(GUARD), "--format", "json", "--dialect", batch["dialect"],
                   "--migration-evidence", str(receipt), *(item["path"] for item in files)]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertIn(result.returncode, (0, 1), result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0 if report["result"] == "pass" else 1)
        return report

    def test_explicit_paired_restore(self):
        for guard in (PROTECTION, PROTECTION.replace("\n", "\r\n"),
                      PROTECTION.replace("$restore$", "$$").replace("END $$", "END; $$")):
            report = self.scan(guard=guard, prefix="-- upgrade\n")
            self.assertEqual("pass", report["result"], report)
            self.assertEqual("verified-widening", report["widenings"][0]["state"])
            self.assertEqual("verified-varchar-restore", report["restorations"][0]["state"])
            self.assertEqual([], report["normal_rollbacks"])

    def assert_blocked(self, **options):
        report = self.scan(**options)
        self.assertEqual("fail", report["result"], report)
        self.assertTrue(report["migration_evidence_errors"], report)
        self.assertEqual([], report["restorations"])

    def test_pair_and_receipt_binding(self):
        for mode in ("stale", "normal", "duplicate", "wrong-file", "missing-identity", "non-ddl"):
            with self.subTest(mode=mode):
                self.assert_blocked(mode=mode)
        for options in (
            dict(widenings=[]), dict(restorations={}), dict(dialect="mysql"),
            dict(data_equal=False), dict(schema_equal=False), dict(syntax_verified=False),
            dict(change={"before": "varchar(32)"}), dict(change={"relation_oid": 32770}),
            dict(up=UP.replace("varchar(256)", "text"), change={"after": "text"}),
            dict(down=DOWN.replace("(64)", "(32)"), reverse={"after": "varchar(32)"}),
            dict(down=DOWN.replace("t_item", "t_other"), reverse={"table": "t_other"}),
            dict(down=DOWN.replace("title", "other"), reverse={"column": "other"}),
        ):
            with self.subTest(options=options):
                self.assert_blocked(**options)
        for attr, value in (
            ("attnum", 4), ("relation_oid", True), ("line", 1), ("line", 15.0),
            ("transactional", False), ("transactional", 1), ("after", "varchar(32)"),
            ("before", "varchar(512)"), ("sql", UP), ("column", "other"),
        ):
            with self.subTest(attr=attr, value=value):
                self.assert_blocked(reverse={attr: value})

    def test_guard_is_executable_and_fail_closed(self):
        for original, replacement in (
            ("LOCK TABLE", "-- LOCK TABLE"), ("ACCESS EXCLUSIVE", "ROW EXCLUSIVE"),
            ("LOCK TABLE t_item", "LOCK TABLE other"), ("MODE;", "MODE;\nCOMMIT;"),
            ("IF NOT EXISTS", "IF EXISTS"), ("'t_item'", "'other'"), ("'title'", "'Title'"),
            ("character varying(256)", "character varying(128)"),
            ("FROM t_item", "FROM other"), ("char_length(title)", "char_length(other)"),
            (" > 64", " > 65"), (" > 64", " > 64 AND false"),
            ("RAISE EXCEPTION", "RAISE NOTICE"), ("RAISE EXCEPTION 'too long';", "NULL;"),
            ("BEGIN", "BEGIN RETURN;"), ("END $restore$;", "END $restore$;\nUPDATE t_item SET title = LEFT(title, 64);"),
        ):
            with self.subTest(replacement=replacement):
                self.assert_blocked(guard=PROTECTION.replace(original, replacement))
        for guard in ("", "/*\n" + PROTECTION + "*/\n", "SELECT $q$\n" + PROTECTION + "$q$;\n",
                      "-- guard\rCOMMIT;\n" + PROTECTION):
            with self.subTest(guard=guard):
                self.assert_blocked(guard=guard)
        for extra in (" USING LEFT(title, 64)", ", ALTER COLUMN id TYPE text", "; DROP TABLE t_item"):
            with self.subTest(extra=extra):
                self.assert_blocked(down=DOWN[:-1] + extra + ";")
        self.assert_blocked(suffix="ALTER TABLE t_item ALTER COLUMN id TYPE text;")

    def test_unrelated_type_changes_remain_blocked(self):
        for options in (dict(restorations=[]), dict(prefix="ALTER TABLE other ALTER COLUMN x TYPE int; -- note\n")):
            with self.subTest(options=options):
                report = self.scan(**options)
                self.assertEqual("fail", report["result"], report)
                self.assertEqual([], report["migration_evidence_errors"])
                self.assertEqual(["POSTGRESQL-UPG-005"], [item["rule_id"] for item in report["findings"]])
