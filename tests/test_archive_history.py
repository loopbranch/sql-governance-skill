from datetime import date, datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import archive_history_guard as guard


DAY = date(2026, 12, 10)
NEXT_DAY = date(2026, 12, 11)
BEFORE_SHANGHAI_DAY = "2026-12-09T15:59:59+00:00"
START_OF_SHANGHAI_DAY = "2026-12-09T16:00:00+00:00"
START_OF_NEXT_DAY = "2026-12-10T16:00:00+00:00"
UPGRADE = "sql/upgrade/20261210/aigc_service_ddl.sql"
ROLLBACK = "sql/rollback/20261210/aigc_service_ddl.sql"
OTHER = "sql/upgrade/20261210/aigc_service_dml.sql"


def git_at(root, *args, env=None):
    return subprocess.check_output(
        ["git", "-C", str(root), *args],
        env={**os.environ, **(env or {})}, text=True,
    ).strip()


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


class PendingTailTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="sql-pending-tail-")
        self.addCleanup(self.temp.cleanup)
        self.parent = Path(self.temp.name)
        self.root = self.parent / "source"
        self.root.mkdir()
        self.git("init", "-q", "-b", "target")
        self.git("config", "user.name", "Archive Test")
        self.git("config", "user.email", "archive@example.invalid")
        self.write("README.md")
        self.commit("earlier history", author=BEFORE_SHANGHAI_DAY, committer=BEFORE_SHANGHAI_DAY)
        self.old = "sql/upgrade/20261209/aigc_service_ddl.sql"
        self.write(self.old)
        self.base = self.commit("baseline", author=BEFORE_SHANGHAI_DAY, committer=BEFORE_SHANGHAI_DAY)

    def git(self, *args, env=None):
        return git_at(self.root, *args, env=env)

    def write(self, path, content="CREATE TABLE example (id int);\n"):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")

    def commit(self, message, *, author=START_OF_NEXT_DAY, committer=START_OF_NEXT_DAY):
        self.git("add", "--all")
        self.git("commit", "-qm", message, env={"GIT_AUTHOR_DATE": author, "GIT_COMMITTER_DATE": committer})
        return self.git("rev-parse", "HEAD")

    def begin_tail(self, *paths, author=START_OF_SHANGHAI_DAY):
        self.git("checkout", "-qb", "candidate")
        for path in paths or (UPGRADE, ROLLBACK):
            self.write(path)
        return self.commit("initial SQL", author=author, committer=author)

    def check(self, *, mode="worktree", today=NEXT_DAY, target=None, main=None, base=None, root=None):
        return guard.check_history(
            root or self.root, base or self.base, today=today, mode=mode,
            resolve_tips=lambda: (target or self.base, main or self.base),
        )

    def assert_findings(self, expected=(), **kwargs):
        result = self.check(**kwargs)
        self.assertEqual(set(expected), {finding["file"] for finding in result["findings"]}, result)

    def clone(self, *options, name="copy"):
        copy = self.parent / name
        self.git("clone", "-q", *options, "--branch", "candidate", self.root.as_uri(), str(copy))
        return copy

    def test_cross_day_edits_in_each_snapshot_and_restoring_the_base(self):
        self.begin_tail()
        self.assert_findings(today=DAY)
        self.assertEqual(
            {UPGRADE, ROLLBACK},
            {finding["file"] for finding in guard.check_history(self.root, self.base, today=NEXT_DAY)["findings"]},
        )
        self.write("business.txt", "business update")
        self.commit("business only")
        self.assert_findings(mode="head")
        self.write(UPGRADE, "-- unstaged\n")
        self.assert_findings()
        self.git("add", UPGRADE)
        self.assert_findings()
        self.write(ROLLBACK, "-- unstaged rollback\n")
        self.assert_findings()
        self.commit("SQL edits")
        self.assert_findings(mode="head")
        self.write(UPGRADE, "-- another day\n")
        self.commit("third day edits", author="2026-12-12T12:00:00+08:00")
        self.assert_findings(mode="head", today=date(2026, 12, 12))
        self.git("restore", "--source", self.base, "--staged", "--worktree", "--", UPGRADE, ROLLBACK)
        self.assert_findings()
        self.commit("withdraw both additions")
        self.assert_findings(mode="head")

    def test_rebases_and_independent_clone_need_only_current_history(self):
        original = self.begin_tail()
        for index in range(2):
            self.git("checkout", "-q", "target")
            self.write(f"business-{index}.txt")
            target = self.commit("unrelated target advancement")
            self.git("checkout", "-q", "candidate")
            self.git("rebase", "--quiet", "target", env={"GIT_COMMITTER_DATE": START_OF_NEXT_DAY})
            self.assert_findings(mode="head", target=target, main=target, base=target)
        copy = self.clone("--single-branch")
        present = subprocess.run(
            ["git", "-C", str(copy), "cat-file", "-e", original], capture_output=True,
        )
        self.assertNotEqual(0, present.returncode)
        self.assert_findings(mode="head", root=copy, target=target, main=target, base=target)

    def test_cherry_pick_and_squash_use_the_current_first_addition_date(self):
        original = self.begin_tail(UPGRADE)
        self.git("checkout", "-q", "target")
        self.write("business.txt")
        target = self.commit("unrelated target advancement")
        self.git("checkout", "-qb", "picked")
        self.git("cherry-pick", original, env={"GIT_COMMITTER_DATE": START_OF_NEXT_DAY})
        self.assert_findings(mode="head", base=target, target=target)
        self.write(UPGRADE, "-- revised after cherry-pick\n")
        self.commit("follow-up")
        self.git("reset", "--soft", target)
        self.commit("squash with matching author date", author=START_OF_SHANGHAI_DAY)
        self.assert_findings(mode="head", base=target, target=target)
        self.git("commit", "--amend", "--no-edit", "--date", BEFORE_SHANGHAI_DAY)
        self.assert_findings((UPGRADE,), mode="head", base=target, target=target)

    def test_amend_uses_author_date_on_both_sides_of_shanghai_midnight(self):
        for name, author, committer, expected in (
            ("matching", START_OF_SHANGHAI_DAY, START_OF_NEXT_DAY, ()),
            ("mismatching", BEFORE_SHANGHAI_DAY, START_OF_SHANGHAI_DAY, (UPGRADE,)),
        ):
            with self.subTest(name=name):
                self.git("checkout", "-qb", name, self.base)
                self.write("business.txt")
                self.commit("business", author=author, committer=committer)
                self.write(UPGRADE)
                self.git("add", UPGRADE)
                self.git("commit", "--amend", "-q", "--no-edit", env={"GIT_COMMITTER_DATE": committer})
                self.assert_findings(expected, mode="head")

    def test_unqualified_paths_do_not_share_a_qualified_paths_exception(self):
        self.begin_tail(UPGRADE)
        self.write(UPGRADE, "-- legitimate edit\n")
        self.write(OTHER)
        self.assert_findings((OTHER,))
        self.git("add", OTHER)
        (self.root / OTHER).unlink()
        self.assert_findings((OTHER,))
        self.write(OTHER)
        self.commit("second SQL file first committed on the next day")
        self.assert_findings((OTHER,), mode="head")
        self.git("restore", "--source", self.base, "--staged", "--worktree", "--", OTHER)
        self.assert_findings()
        self.assert_findings((OTHER,), mode="head")

    def test_merge_introduced_file_is_rejected(self):
        side = self.begin_tail(UPGRADE)
        self.git("checkout", "-q", "target")
        self.git("merge", "-q", "--no-ff", "--no-edit", side)
        self.assert_findings((UPGRADE,), mode="head")

    def test_detected_rename_does_not_block_an_independent_addition(self):
        self.git("checkout", "-qb", "candidate")
        (self.root / UPGRADE).parent.mkdir(parents=True)
        self.git("mv", self.old, UPGRADE)
        self.write(OTHER, "INSERT INTO example (id) VALUES (1);\n")
        added = self.commit("rename old SQL and add independent SQL", author=START_OF_SHANGHAI_DAY)
        self.assertIn(f"R100\t{self.old}\t{UPGRADE}", self.git(
            "diff-tree", "--no-commit-id", "-r", "-M", "--name-status", self.base, added,
        ).splitlines())
        self.assert_findings((self.old, UPGRADE), mode="head")

    def test_removal_rename_and_type_round_trips_break_path_continuity(self):
        added = self.begin_tail(UPGRADE)
        for operation in ("delete", "rename", "symlink"):
            with self.subTest(operation=operation):
                self.git("reset", "--hard", added)
                path = self.root / UPGRADE
                if operation == "rename":
                    self.git("mv", UPGRADE, "moved.sql")
                else:
                    path.unlink()
                    if operation == "symlink":
                        path.symlink_to("../20261209/aigc_service_ddl.sql")
                        self.assert_findings((UPGRADE,))
                        self.git("add", UPGRADE)
                        path.unlink()
                        self.write(UPGRADE)
                        self.assert_findings((UPGRADE,))
                        self.git("restore", "--worktree", "--", UPGRADE)
                self.commit(f"{operation} original SQL path")
                if operation == "rename":
                    self.git("mv", "moved.sql", UPGRADE)
                elif operation == "symlink":
                    path.unlink()
                self.write(UPGRADE)
                self.commit("restore ordinary file")
                self.assert_findings((UPGRADE,), mode="head")

    def test_legacy_archive_existing_files_and_bad_dates_stay_blocked(self):
        self.git("checkout", "-qb", "candidate")
        future = "sql/upgrade/20261212/aigc_service_ddl.sql"
        invalid = "sql/rollback/20260230/aigc_service_ddl.sql"
        archive = "sql/archive/20261210/aigc_service_dml.sql"
        wrong_name = "sql/upgrade/20261210/other.sql"
        symlink = "sql/rollback/20261210/aigc_service_dml.sql"
        for path in (UPGRADE, future, invalid, archive, wrong_name):
            self.write(path)
        (self.root / symlink).parent.mkdir(parents=True)
        (self.root / symlink).symlink_to("../../upgrade/20261210/aigc_service_ddl.sql")
        self.commit("initial archives", author=START_OF_SHANGHAI_DAY)
        self.write(self.old, "-- modified historical file\n")
        blocked = (self.old, future, invalid, archive, wrong_name, symlink)
        self.assert_findings(blocked)
        (self.root / self.old).unlink()
        self.assert_findings(blocked)

    def test_current_target_and_main_trees_override_the_explicit_base(self):
        self.begin_tail(UPGRADE)
        for direction, batch, occupied in (
            ("upgrade", "20261209", False),
            ("rollback", "20261210", True),
            ("archive", "20261211", True),
        ):
            with self.subTest(direction=direction, batch=batch):
                self.git("checkout", "-q", "--detach", self.base)
                filename = ".keep" if direction == "archive" else "aigc_service_dml.sql"
                self.write(f"sql/{direction}/{batch}/{filename}")
                advanced = self.commit(f"advance {direction}")
                self.git("checkout", "-q", "candidate")
                expected = (UPGRADE,) if occupied else ()
                self.assert_findings(expected, mode="head", target=advanced)
                self.assert_findings(expected, mode="head", main=advanced)

    def test_withdrawn_archive_date_can_be_used_by_an_independent_addition(self):
        self.write(UPGRADE, "-- old batch\n")
        occupied = self.commit("previous batch", author=START_OF_SHANGHAI_DAY)
        self.git("revert", "--no-edit", occupied)
        withdrawn = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "--detach", self.base)
        self.begin_tail(UPGRADE)
        self.assert_findings((UPGRADE,), mode="head", target=occupied, main=withdrawn)
        with patch.object(guard, "git", wraps=guard.git) as git:
            self.assert_findings(mode="head", target=withdrawn, main=withdrawn)
        for call in git.call_args_list:
            _, command, *args = call.args
            self.assertNotIn(occupied, args)
            if command in {"log", "rev-list"}:
                positive_revisions = args[:args.index("--not")] if "--not" in args else args
                self.assertNotIn(withdrawn, positive_revisions)
        self.assert_findings((UPGRADE,), mode="head", target="0" * 40, main=withdrawn)

    def test_shallow_boundary_at_the_common_ancestor_keeps_the_first_addition_visible(self):
        self.begin_tail(UPGRADE)
        self.write("candidate.txt")
        self.commit("candidate follow-up")
        self.git("checkout", "-q", "target")
        self.write("business.txt")
        target = self.commit("target advancement")
        self.git("checkout", "-q", "candidate")
        self.assert_findings(mode="head", target=target, main=target, base=target)
        copy = self.clone("--depth=3", "--no-single-branch")
        self.assertEqual("true", git_at(copy, "rev-parse", "--is-shallow-repository"))
        self.assertEqual(self.base, git_at(copy, "merge-base", target, "HEAD"))
        self.assert_findings(mode="head", root=copy, target=target, main=target, base=target)
        missing_tip = self.clone("--depth=3", "--single-branch", name="missing-tip")
        self.assert_findings((UPGRADE,), mode="head", root=missing_tip, target=target, main=target)

    def test_shallow_first_parent_cut_hides_the_first_additions_parent(self):
        first = self.begin_tail(UPGRADE)
        self.write("candidate.txt")
        self.commit("candidate follow-up")
        self.git("checkout", "-q", "target")
        self.write("business.txt")
        self.commit("target advancement")
        self.git("checkout", "-q", "candidate")
        self.git("merge", "-q", "--no-ff", "--no-edit", "target")
        self.assert_findings(mode="head")
        copy = self.clone("--depth=3", "--single-branch")
        self.assertIn(first, (copy / ".git" / "shallow").read_text().splitlines())
        self.assertEqual(self.base, git_at(copy, "merge-base", self.base, "HEAD"))
        self.assert_findings((UPGRADE,), mode="head", root=copy)

    def test_shallow_second_parent_can_hide_a_merged_then_withdrawn_first_addition(self):
        first = self.begin_tail(UPGRADE)
        self.write("candidate.txt")
        self.commit("candidate follow-up")
        self.git("checkout", "-qb", "integration", first)
        self.write("integration.txt")
        side = self.commit("second-parent tip")
        self.git("checkout", "-q", "target")
        self.git("merge", "-q", "--no-ff", "--no-edit", side)
        self.git("revert", "-m", "1", "--no-edit", "HEAD")
        target = self.git("rev-parse", "HEAD")
        self.git("branch", "-D", "integration")
        self.git("checkout", "-q", "candidate")
        self.assert_findings((UPGRADE,), mode="head", target=target, main=target, base=self.base)
        copy = self.clone("--depth=3", "--no-single-branch")
        self.assertEqual(self.base, git_at(copy, "merge-base", target, "HEAD"))
        self.assertIn(side, (copy / ".git" / "shallow").read_text().splitlines())
        self.assertNotIn(first, git_at(copy, "rev-list", target).splitlines())
        self.assert_findings((UPGRADE,), mode="head", root=copy, target=target, main=target, base=target)

    def test_disabled_and_ineligible_checks_keep_original_git_queries(self):
        resolver = Mock(side_effect=ValueError("cannot resolve trusted tips"))
        self.write("sql/upgrade/20261210/other.sql")
        with patch.object(guard, "git", wraps=guard.git) as git:
            disabled = guard.check_history(self.root, self.base, today=NEXT_DAY)
            original_queries = git.call_args_list.copy()
            git.reset_mock()
            self.assertEqual(disabled, guard.check_history(
                self.root, self.base, today=NEXT_DAY, resolve_tips=resolver,
            ))
            self.assertEqual(original_queries, git.call_args_list)
        resolver.assert_not_called()
        self.begin_tail(UPGRADE)
        disabled = guard.check_history(self.root, self.base, today=NEXT_DAY, mode="head")
        self.assertEqual(disabled, guard.check_history(
            self.root, self.base, today=NEXT_DAY, mode="head", resolve_tips=resolver,
        ))
        resolver.assert_called_once_with()
        self.assertEqual(disabled, guard.check_history(self.root, self.base, today=NEXT_DAY, mode="head"))


if __name__ == "__main__":
    unittest.main()
