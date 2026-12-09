import json
import os
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from migration_evidence import read_archive_replay_receipt


class HistoricalEvidenceTest(unittest.TestCase):
    def check_receipt(self, mutate, nested=False, outer_dated=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'upgrade/20261203/repo' if outer_dated else Path(directory)
            root.mkdir(parents=True, exist_ok=True)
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
                os.chdir(root)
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
