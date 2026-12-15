"""Exercise the public CLI, including receipt identity and rollback isolation."""
import json
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path


GUARD = Path(__file__).resolve().parents[1] / "scripts/sql_guard.py"


class VarcharWideningTest(unittest.TestCase):
    def scan(self, old="character varying(64)", target="varchar(256)", *, reverse=False,
             action=None, extra="", evidence=True, dialect="postgresql", **updates):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            statement = action or f"ALTER TABLE t_asset ALTER COLUMN name TYPE {target};"
            files = []
            for direction in ("upgrade", "rollback"):
                path = root / "sql" / direction / "20261215" / "ddl.sql"
                path.parent.mkdir(parents=True)
                selected = (direction == "rollback") == reverse
                sql = f"-- header\n{statement}\n{extra}" if selected else "-- no other changes\n"
                path.write_bytes(sql.encode())
                files.append(dict(path=str(path), direction=direction, kind="ddl", execution="sql",
                                  sha256=sha256(sql.encode()).hexdigest()))
            change = dict(path=files[int(reverse)]["path"], line=2, sql=statement, table="t_asset",
                          column="name", before=old, after=target)
            change.update(updates)
            batch = dict(batch="20261215", dialect=dialect, database_version="16.15", files=files,
                         schema_equal=True, data_equal=True, syntax_verified=True,
                         operations=[change] if reverse else [], widenings=[] if reverse else [change])
            command = [sys.executable, str(GUARD), "--format", "json", "--dialect", dialect]
            if evidence:
                receipt = root / "receipt.json"
                receipt.write_text(json.dumps({"version": 1, "batches": [batch]}))
                command.extend(["--migration-evidence", str(receipt)])
            result = subprocess.run(command + [f["path"] for f in files], capture_output=True, text=True)
            report = json.loads(result.stdout)
            self.assertEqual(result.returncode, 0 if report["result"] == "pass" else 1)
            return report

    def test_forward_only(self):
        for target in ("varchar(256)", "text", "character varying(65)"):
            with self.subTest(target=target):
                report = self.scan(target=target)
                self.assertEqual("pass", report["result"], report)
                self.assertEqual([], report["normal_rollbacks"])
                self.assertEqual("name", report["widenings"][0]["column"])

    def test_unverified_or_unsafe(self):
        for changes in (dict(old="varchar(512)"), dict(old="varchar(256)"), dict(old="text"),
                        dict(old="varchar"), dict(old="integer", target="text"), dict(evidence=False),
                        dict(after="text"), dict(line=1), dict(column="other"), dict(table="other"),
                        dict(target="text USING name::text"), dict(target="text, ALTER COLUMN id TYPE text"),
                        dict(target="varchar(128)", reverse=True), dict(old="text", reverse=True),
                        dict(dialect="mysql"), dict(extra="ALTER TABLE t_asset ALTER COLUMN id TYPE text;")):
            with self.subTest(changes=changes):
                report = self.scan(**changes)
                self.assertEqual("fail", report["result"], report)
                self.assertTrue(any(f["rule_id"].endswith("UPG-005") for f in report["findings"]))

    def test_quoted_identifiers_are_not_actions(self):
        for action in ('ALTER TABLE t ALTER COLUMN U&"name" TYPE text;',
                       'ALTER TABLE t ALTER COLUMN "name"TYPE text;',
                       'ALTER TABLE t ALTER "name" SET DATA TYPE text;',
                       'ALTER TABLE t ADD COLUMN IF NOT EXISTS x text, ALTER name TYPE text;'):
            with self.subTest(action=action):
                report = self.scan(action=action, reverse=True, evidence=False)
                self.assertIn("POSTGRESQL-UPG-005", [item["rule_id"] for item in report["findings"]])
        rename = 'ALTER TABLE t RENAME COLUMN "alter a type" TO b;'
        self.assertEqual("pass", self.scan(action=rename, evidence=False)["result"])
