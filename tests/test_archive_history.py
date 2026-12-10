from datetime import date, datetime, timezone
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import archive_history_guard as guard


class ArchiveHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="sql-archive-history-")
        self.root = Path(self.temp.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Archive Test")
        self.git("config", "user.email", "archive@example.invalid")
        self.old = "sql/upgrade/20261209/service.sql"
        self.rollback = "sql/rollback/20261209/service.sql"
        self.write(self.old)
        self.write(self.rollback)
        self.write("sql/upgrade/20261210/service.sql")
        self.write("sql/baseline/service.sql")
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")
        self.base = self.git("rev-parse", "HEAD").strip()

    def tearDown(self):
        self.temp.cleanup()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args], text=True)

    def write(self, name, content="CREATE TABLE t_example (id int);\n"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def violations(self):
        return guard.check_history(self.root, self.base, today=date(2026, 12, 10))["findings"]

    def test_reading_and_replaying_unchanged_historical_files_is_allowed(self):
        self.assertEqual([], self.violations())

    def test_unstaged_and_committed_historical_changes_are_blocked(self):
        self.write(self.old, "-- changed\n")
        self.assertEqual([self.old], [f["file"] for f in self.violations()])
        self.git("add", self.old)
        self.git("commit", "-qm", "historical change")
        self.assertEqual([self.old], [f["file"] for f in self.violations()])

    def test_index_change_cannot_be_hidden_by_restoring_the_worktree(self):
        original = (self.root / self.old).read_text()
        self.write(self.old, "-- changed in index\n")
        self.git("add", self.old)
        self.write(self.old, original)
        self.assertEqual([self.old], [f["file"] for f in self.violations()])

    def test_historical_delete_and_rename_are_blocked_for_both_directions(self):
        self.git("mv", self.old, "sql/upgrade/20261210/moved.sql")
        (self.root / self.rollback).unlink()
        self.assertEqual({self.old, self.rollback}, {f["file"] for f in self.violations()})

    def test_backdated_new_files_and_legacy_archive_files_are_blocked(self):
        paths = ["sql/upgrade/20261209/new.sql", "sql/archive/legacy/20261201/old.SQL"]
        for path in paths:
            self.write(path)
        self.assertEqual(set(paths), {f["file"] for f in self.violations()})

    def test_today_and_baseline_can_change_but_future_and_invalid_dates_cannot(self):
        self.write("sql/upgrade/20261210/service.sql", "-- today\n")
        self.write("sql/baseline/service.sql", "-- final shape\n")
        self.assertEqual([], self.violations())
        paths = ["sql/upgrade/20261211/new.sql", "sql/rollback/20260230/new.sql"]
        for path in paths:
            self.write(path)
        self.assertEqual(set(paths), {f["file"] for f in self.violations()})

    def test_noncanonical_archive_dates_cannot_silently_pass(self):
        paths = ["sql/upgrade/2026-12-09/new.sql", "sql/archive/legacy/unknown/new.sql"]
        for path in paths:
            self.write(path)
        self.assertEqual(set(paths), {f["file"] for f in self.violations()})

    def test_outer_today_cannot_hide_noncanonical_nested_history(self):
        paths = [f"sql/archive/20261210/{value}/old.sql" for value in ("2026-12-09", "2026_12_09", "2026.12.09")]
        for path in paths:
            self.write(path)
        self.assertEqual(set(paths), {f["file"] for f in self.violations()})
        self.git("add", ".")
        self.git("commit", "-qm", "nested archive spelling")
        result = guard.check_history(self.root, self.base, today=date(2026, 12, 10), mode="head")
        self.assertEqual(set(paths), {f["file"] for f in result["findings"]})

    def test_restoring_originals_can_be_committed_but_does_not_validate_bad_head(self):
        self.write(self.old, "-- bad old HEAD\n")
        self.git("add", self.old)
        self.git("commit", "-qm", "bad archive change")
        self.git("restore", "--source", self.base, "--staged", "--worktree", "--", self.old)
        self.assertEqual([], self.violations())
        result = guard.check_history(self.root, self.base, today=date(2026, 12, 10), mode="head")
        self.assertEqual([self.old], [f["file"] for f in result["findings"]])
        self.git("commit", "-qm", "restore original")
        self.assertEqual([], guard.check_history(self.root, self.base, today=date(2026, 12, 10), mode="head")["findings"])

    def test_branch_divergence_uses_the_merge_base(self):
        self.git("checkout", "-qb", "target")
        self.write("sql/upgrade/20261208/target-only.sql")
        self.git("add", ".")
        self.git("commit", "-qm", "target-only archive")
        self.git("checkout", "-q", "--detach", self.base)
        self.assertEqual([], guard.check_history(self.root, "target", today=date(2026, 12, 10))["findings"])

    def test_new_backdated_directory_symlink_is_not_a_date_bypass(self):
        (self.root / "sql/upgrade/20261208").symlink_to("20261210", target_is_directory=True)
        self.assertEqual(["sql/upgrade/20261208"], [f["file"] for f in self.violations()])

    def test_missing_base_or_non_git_root_fails_closed(self):
        with self.assertRaises(ValueError):
            guard.check_history(self.root, "missing-base", today=date(2026, 12, 10))
        with tempfile.TemporaryDirectory() as other:
            with self.assertRaises(ValueError):
                guard.check_history(Path(other), self.base, today=date(2026, 12, 10))

    def test_shanghai_midnight_is_independent_of_utc_date(self):
        self.assertEqual(date(2026, 12, 9), guard.archive_today(datetime(2026, 12, 9, 15, 59, tzinfo=timezone.utc)))
        self.assertEqual(date(2026, 12, 10), guard.archive_today(datetime(2026, 12, 9, 16, 0, tzinfo=timezone.utc)))


if __name__ == "__main__":
    unittest.main()
