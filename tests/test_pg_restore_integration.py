"""Opt-in PostgreSQL integration coverage for verified varchar restoration."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "scripts/sql_guard.py"
RUN_INTEGRATION = os.environ.get("RUN_PG_INTEGRATION") == "1"


@unittest.skipUnless(RUN_INTEGRATION, "set RUN_PG_INTEGRATION=1 to start an isolated PostgreSQL cluster")
class PostgreSQLVarcharRestoreIntegrationTest(unittest.TestCase):
    """Execute the checked migration against a fresh, local-only PostgreSQL cluster."""

    def setUp(self):
        # A short private socket path avoids platform limits. Ignore ambient database
        # settings, do not bind TCP, and clean up the instance even on assertion failure.
        temporary = tempfile.TemporaryDirectory(prefix="pg_varchar_restore_", dir="/tmp")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        data = self.root / "data"
        self.environment = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
        self.environment.update(LC_ALL="C", PGHOST=str(self.root), PGUSER="postgres",
                                PGDATABASE="varchar_restore_lab", PGCLIENTENCODING="UTF8")
        self.run_pg("initdb", "-D", data, "-U", "postgres", "--auth=trust", "--encoding=UTF8", "--no-locale")
        self.run_pg("pg_ctl", "-D", data, "-l", self.root / "postgres.log",
                    "-o", f"-k {self.root} -h ''", "-w", "start")
        self.addCleanup(self.run_pg, "pg_ctl", "-D", data, "-m", "fast", "-w", "stop")
        self.run_pg("psql", "-X", "-d", "postgres", "-c", "CREATE DATABASE varchar_restore_lab")

    def run_pg(self, *args, error=None):
        result = subprocess.run(args, env=self.environment, capture_output=True, text=True, timeout=90)
        if error is None:
            self.assertEqual(0, result.returncode, result.stderr)
        else:
            self.assertNotEqual(0, result.returncode, result.stdout)
            self.assertIn(error, result.stderr)
        return result.stdout.strip()

    def query(self, sql):
        return self.run_pg("psql", "-XAt", "--set=ON_ERROR_STOP=1", "--command", sql)

    def execute(self, path, error=None):
        self.run_pg("psql", "-X", "--set=ON_ERROR_STOP=1", "--single-transaction", "--file", path, error=error)

    def rows(self) -> list[dict[str, object]]:
        output = self.query(
            "SELECT COALESCE(json_agg(to_json(t_asset) ORDER BY id), '[]'::json)::text FROM t_asset;",
        )
        return json.loads(output)

    def schema(self) -> dict[str, object]:
        output = self.query(
            """
            SELECT json_build_object(
                'relation_oid', c.oid::bigint,
                'columns', (
                    SELECT json_agg(json_build_object(
                        'attnum', a.attnum, 'name', a.attname,
                        'type', format_type(a.atttypid, a.atttypmod),
                        'not_null', a.attnotnull,
                        'default', pg_get_expr(d.adbin, d.adrelid)
                    ) ORDER BY a.attnum)
                    FROM pg_attribute AS a
                    LEFT JOIN pg_attrdef AS d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
                    WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
                ),
                'constraints', (
                    SELECT json_agg(json_build_object(
                        'name', con.conname, 'type', con.contype,
                        'definition', pg_get_constraintdef(con.oid)
                    ) ORDER BY con.conname)
                    FROM pg_constraint AS con
                    WHERE con.conrelid = c.oid
                )
            )
            FROM pg_class AS c
            WHERE c.oid = 't_asset'::regclass;
            """,
        )
        return json.loads(output)

    def state(self) -> tuple[dict[str, object], list[dict[str, object]]]:
        return self.schema(), self.rows()

    @staticmethod
    def catalog(schema):
        column = next(c for c in schema["columns"] if c["name"] == "name")
        return dict(relation_oid=schema["relation_oid"], attnum=column["attnum"], type=column["type"])

    def test_verified_widening_and_exact_restore(self):
        self.query(
            """
            CREATE TABLE t_asset (id bigint PRIMARY KEY, name varchar(255));
            INSERT INTO t_asset VALUES (1, 'short'), (2, repeat('旅', 255)), (3, NULL);
            """,
        )
        original_state = self.state()
        original_schema, original_rows = original_state
        original_catalog = self.catalog(original_schema)
        self.assertEqual("character varying(255)", original_catalog["type"])

        batch = "varchar-restore"
        upgrade_dir = self.root / "upgrade" / batch
        rollback_dir = self.root / "rollback" / batch
        upgrade_dir.mkdir(parents=True)
        rollback_dir.mkdir(parents=True)
        upgrade = upgrade_dir / "ddl.sql"
        rollback = rollback_dir / "ddl.sql"
        widening = "ALTER TABLE t_asset ALTER COLUMN name TYPE varchar(1024);"
        restoration = "ALTER TABLE t_asset ALTER COLUMN name TYPE varchar(255);"
        upgrade_sql = widening + "\n"
        rollback_sql = """LOCK TABLE t_asset IN ACCESS EXCLUSIVE MODE;
DO $varchar_restore$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_attribute
        WHERE attrelid = 't_asset'::regclass AND attname = 'name' AND NOT attisdropped
          AND format_type(atttypid, atttypmod) = 'character varying(1024)'
    ) THEN
        RAISE EXCEPTION 'Unexpected varchar restore source type';
    END IF;
    IF EXISTS (SELECT 1 FROM t_asset WHERE char_length(name) > 255) THEN
        RAISE EXCEPTION 'Varchar restore would truncate data';
    END IF;
END $varchar_restore$;
ALTER TABLE t_asset ALTER COLUMN name TYPE varchar(255);
"""
        upgrade.write_text(upgrade_sql, encoding="utf-8")
        rollback.write_text(rollback_sql, encoding="utf-8")

        self.execute(upgrade)
        widened_schema, widened_rows = self.state()
        widened_catalog = self.catalog(widened_schema)
        self.assertEqual("character varying(1024)", widened_catalog["type"])
        self.assertEqual(original_catalog["relation_oid"], widened_catalog["relation_oid"])
        self.assertEqual(original_catalog["attnum"], widened_catalog["attnum"])
        self.assertEqual(original_rows, widened_rows)

        self.execute(rollback)
        restored_schema, restored_rows = self.state()
        restored_catalog = self.catalog(restored_schema)
        self.assertEqual(original_schema, restored_schema)
        self.assertEqual(original_rows, restored_rows)

        self.execute(upgrade)
        self.execute(rollback)
        self.assertEqual(original_state, self.state())

        self.execute(upgrade)
        self.query("INSERT INTO t_asset VALUES (4, repeat('y', 256));")
        before_rejection = self.state()
        self.execute(rollback, error="Varchar restore would truncate data")
        self.assertEqual(before_rejection, self.state())
        self.query("DELETE FROM t_asset WHERE id = 4;")
        self.execute(rollback)

        self.execute(upgrade)
        self.query("ALTER TABLE t_asset ALTER COLUMN name TYPE varchar(2048);")
        before_drift_rejection = self.state()
        self.execute(rollback, error="Unexpected varchar restore source type")
        self.assertEqual(before_drift_rejection, self.state())
        self.query("ALTER TABLE t_asset ALTER COLUMN name TYPE varchar(1024);")
        self.execute(rollback)
        self.assertEqual(original_state, self.state())

        files = [
            {"path": str(upgrade), "direction": "upgrade", "kind": "ddl", "execution": "sql",
             "sha256": sha256(upgrade_sql.encode()).hexdigest()},
            {"path": str(rollback), "direction": "rollback", "kind": "ddl", "execution": "sql",
             "sha256": sha256(rollback_sql.encode()).hexdigest()},
        ]
        identity = {
            "table": "t_asset",
            "column": "name",
            "relation_oid": original_catalog["relation_oid"],
            "attnum": original_catalog["attnum"],
        }
        receipt = {
            "version": 1,
            "batches": [{
                "batch": batch,
                "dialect": "postgresql",
                "database_version": self.query("SHOW server_version;"),
                "files": files,
                "schema_equal": restored_schema == original_schema,
                "data_equal": restored_rows == original_rows,
                "syntax_verified": True,
                "operations": [],
                "widenings": [{**identity, "path": str(upgrade), "line": 1,
                                "sql": widening, "before": original_catalog["type"], "after": widened_catalog["type"]}],
                "restorations": [{**identity, "path": str(rollback), "line": rollback_sql.splitlines().index(restoration) + 1,
                                    "sql": restoration, "before": widened_catalog["type"],
                                    "after": restored_catalog["type"], "transactional": True}],
            }],
        }
        receipt_path = self.root / "receipt.json"
        receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(GUARD), "--format", "json", "--dialect", "postgresql",
             "--migration-evidence", str(receipt_path), str(upgrade), str(rollback)],
            capture_output=True, text=True, check=False,
        )
        report = json.loads(result.stdout)
        self.assertEqual(0, result.returncode, report)
        self.assertEqual("pass", report["result"], report)
        self.assertEqual("verified-widening", report["widenings"][0]["state"])
        self.assertEqual("verified-varchar-restore", report["restorations"][0]["state"])


if __name__ == "__main__":
    unittest.main()
