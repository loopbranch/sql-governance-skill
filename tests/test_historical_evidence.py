import json
import os
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from migration_evidence import read_archive_replay_receipt


class HistoricalEvidenceTest(unittest.TestCase):
    def check_receipt(self, mutate, nested=False, outer_dated=False, subdirectory=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'upgrade/20261203/repo' if outer_dated else Path(directory)
            root.mkdir(parents=True, exist_ok=True)
            if outer_dated or subdirectory:
                (root / ".git").mkdir()
            relative = 'rollback/manual/one.sql' if outer_dated else ('upgrade/20261203/schema/ddl.sql' if nested else 'upgrade/20261203/ddl.sql')
            path = root / relative
            path.parent.mkdir(parents=True)
            path.write_text('INSERT INTO example VALUES (1);')
            state = {'database': 'copy', 'success': True, 'schema_sha256': 'a'*64, 'data_sha256': 'b'*64}
            previous = {'date': '20261203', 'direction': 'upgrade', 'role': 'previous', 'batch': 'V06',
                        'backup_sha256': 'c'*64, 'provenance': 'archived V06', 'start': dict(state),
                        'runs': [dict(state), dict(state)], 'outcome': 'applied'}
            applied = {**previous, 'role': 'applied', 'batch': 'V07', 'backup_sha256': 'd'*64,
                       'start': dict(state), 'runs': [dict(state), dict(state)]}
            batch = {'dialect': 'postgresql', 'files': [{'path': str(path), 'sha256': sha256(path.read_bytes()).hexdigest()}],
                     'runs': [dict(state), dict(state)], 'history': [previous, applied]}
            mutate(batch)
            receipt = root / 'receipt.json'
            receipt.write_text(json.dumps({'version': 1, 'batches': [batch]}))
            prior = Path.cwd()
            try:
                os.chdir(path.parent if subdirectory == "date" else root / "upgrade" if subdirectory else root)
                return read_archive_replay_receipt(str(receipt), {path.resolve(): (str(path), path.read_text(), 'postgresql')})
            finally:
                os.chdir(prior)

    def test_nested_dated_file_still_requires_history(self):
        with self.assertRaises(ValueError):
            self.check_receipt(lambda batch: batch.pop('history'), nested=True)

    def test_capture_metadata_does_not_change_persistent_state(self):
        def change(batch):
            for case in batch['history']:
                for attempt, run in enumerate(case['runs']):
                    run['attempt'] = attempt
        self.assertEqual(1, len(self.check_receipt(change)))

    def test_parent_directories_are_enumerated_once_per_receipt(self):
        enumerated = []
        original = Path.iterdir
        def track(path):
            enumerated.append(path)
            return original(path)
        with patch.object(Path, 'iterdir', track):
            self.assertEqual(1, len(self.check_receipt(lambda batch: None)))
        self.assertTrue(enumerated)
        self.assertEqual(len(enumerated), len(set(enumerated)))

    def test_traverse_only_directory_reports_required_listing_permission(self):
        if os.geteuid() == 0:
            self.skipTest('root bypasses directory read permissions')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.git').mkdir()
            source = root / 'ordinary/one.sql'
            source.parent.mkdir()
            source.write_text('INSERT INTO t_sample (id) VALUES (1);')
            for dialect in ('mysql', 'postgresql'):
                command = self.cli_receipt(root, source, dialect)
                try:
                    source.parent.chmod(0o111)
                    result = subprocess.run(command, cwd=root, capture_output=True)
                    self.assertEqual(1, result.returncode, result.stdout)
                    self.assertIn(b'directory listing permission required', result.stdout)
                finally:
                    source.parent.chmod(0o700)

    def test_every_history_success_is_a_boolean(self):
        def change(batch):
            batch['history'][1]['runs'][1]['success'] = 1
        with self.assertRaises(ValueError):
            self.check_receipt(change)

    def test_initial_source_uses_previous_role(self):
        def initial(batch):
            batch['history'][0].update(batch='initial', provenance='derived from archived V01; original SHA and inverse commit recorded')
        self.assertEqual(1, len(self.check_receipt(initial)))
        def wrong(batch):
            initial(batch)
            batch['history'][0]['role'] = 'initial'
        with self.assertRaises(ValueError):
            self.check_receipt(wrong)

    def test_checkout_parent_is_not_an_archive_directory(self):
        self.assertEqual(1, len(self.check_receipt(lambda batch: batch.pop('history'), outer_dated=True)))

    def test_initial_source_cannot_impersonate_applied_history(self):
        def wrong(batch):
            batch['history'][1]['batch'] = 'initial'
        with self.assertRaises(ValueError):
            self.check_receipt(wrong)

    def test_git_project_root_is_stable_from_archive_subdirectories(self):
        for subdirectory in ('direction', 'date'):
            with self.subTest(subdirectory=subdirectory), self.assertRaises(ValueError):
                self.check_receipt(lambda batch: batch.pop('history'), subdirectory=subdirectory)

    def test_cli_root_and_subdirectories_reject_missing_dated_history(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.git').mkdir()
            source = root / 'upgrade/20261203/schema/ddl.sql'
            source.parent.mkdir(parents=True)
            source.write_text('INSERT INTO t_sample (id) VALUES (1);')
            for dialect in ('mysql', 'postgresql'):
                command = self.cli_receipt(root, source, dialect)
                for cwd in (root, root / 'upgrade', source.parent.parent, source.parent):
                    with self.subTest(dialect=dialect, cwd=cwd):
                        result = subprocess.run(command, cwd=cwd, capture_output=True)
                        self.assertEqual(1, result.returncode, result.stdout)

    def test_non_git_ambiguous_invocation_can_bind_an_explicit_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'one.sql'
            source.write_text('INSERT INTO t_sample (id) VALUES (1);')
            cwd = root / 'upgrade/20261203/schema'
            cwd.mkdir(parents=True)
            command = self.cli_receipt(root, source, 'postgresql')
            self.assertEqual(1, subprocess.run(command, cwd=cwd, capture_output=True).returncode)
            result = subprocess.run(command + ['--archive-root', str(root)], cwd=cwd, capture_output=True)
            self.assertEqual(0, result.returncode, result.stdout)

    def test_explicit_root_cannot_enlarge_current_git_worktree(self):
        with tempfile.TemporaryDirectory() as directory:
            outside = Path(directory)
            root = outside / 'repo'
            root.mkdir()
            (root / '.git').mkdir()
            source = outside / 'one.sql'
            source.write_text('INSERT INTO t_sample (id) VALUES (1);')
            for dialect in ('mysql', 'postgresql'):
                command = self.cli_receipt(outside, source, dialect)
                result = subprocess.run(command + ['--archive-root', str(outside)], cwd=root, capture_output=True)
                self.assertEqual(1, result.returncode, result.stdout)

    def test_dated_symlink_cannot_be_covered_as_an_ordinary_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.git').mkdir()
            ordinary = root / 'ordinary'
            ordinary.mkdir()
            source = ordinary / 'one.sql'
            source.write_text('INSERT INTO t_sample (id) VALUES (1);')
            date = root / 'upgrade/v0102'
            date.mkdir(parents=True)
            (date / 'file.sql').symlink_to(source)
            (date / 'sub').symlink_to(ordinary, target_is_directory=True)
            (date / 'project').symlink_to(root, target_is_directory=True)
            for dialect in ('mysql', 'postgresql'):
                for entry in (date / 'file.sql', date / 'sub/one.sql', date / 'project/ordinary/one.sql'):
                    for member in (source, entry):
                        with self.subTest(dialect=dialect, entry=entry, member=member):
                            command = self.cli_receipt(root, member, dialect)
                            command[-1] = str(entry)
                            result = subprocess.run(command, cwd=root, capture_output=True)
                            self.assertEqual(1, result.returncode, result.stdout)

    def test_duplicate_physical_inputs_cannot_hide_a_dated_alias(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.git').mkdir()
            source = root / 'one.sql'
            source.write_text('INSERT INTO t_sample (id) VALUES (1);')
            alias = root / 'upgrade/20261203/one.sql'
            alias.parent.mkdir(parents=True)
            alias.symlink_to(source)
            for dialect in ('mysql', 'postgresql'):
                for entries in ((alias, source), (source, alias)):
                    with self.subTest(dialect=dialect, entries=entries):
                        command = self.cli_receipt(root, source, dialect)
                        result = subprocess.run(command[:-1] + list(map(str, entries)), cwd=root, capture_output=True)
                        self.assertEqual(1, result.returncode, result.stdout)

    def test_case_aliases_cannot_hide_a_dated_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.git').mkdir()
            source = root / 'upgrade/v0102/one.sql'
            source.parent.mkdir(parents=True)
            source.write_text('INSERT INTO t_sample (id) VALUES (1);')
            if not (root / 'Upgrade').exists():
                self.skipTest('requires a case-insensitive filesystem')
            for dialect in ('mysql', 'postgresql'):
                for entry in (root / 'Upgrade/v0102/one.sql', root / 'upgrade/V0102/one.sql'):
                    with self.subTest(dialect=dialect, entry=entry):
                        result = subprocess.run(self.cli_receipt(root, entry, dialect), cwd=root, capture_output=True)
                        self.assertEqual(1, result.returncode, result.stdout)

    @staticmethod
    def cli_receipt(root, source, dialect):
        state = {'database': 'copy', 'success': True, 'schema_sha256': 'a'*64, 'data_sha256': 'b'*64}
        batch = {'dialect': dialect, 'files': [{'path': str(source), 'sha256': sha256(source.read_bytes()).hexdigest()}],
                 'runs': [state, state]}
        receipt = root / 'cli.json'
        receipt.write_text(json.dumps({'version': 1, 'batches': [batch]}))
        script = Path(__file__).resolve().parents[1] / 'scripts/sql_guard.py'
        return [sys.executable, str(script), '--dialect', dialect, '--archived-sql',
                '--archive-replay-evidence', str(receipt), str(source)]
