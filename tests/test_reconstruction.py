import json
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from migration_evidence import validate_reconstruction


class ReconstructionTest(unittest.TestCase):
    def check(self, mutate=lambda batch: None):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            previous = root / 'sql/upgrade/20261209/aigc_service_ddl.sql'
            previous.parent.mkdir(parents=True)
            previous.write_text('-- migration-id: V13\nCREATE TABLE sample(id text);')
            fixture = root / 'fixture.json'
            fixture.write_text('{}')
            files = [{'path': previous.relative_to(root).as_posix(), 'sha256': sha256(previous.read_bytes()).hexdigest()}]
            state = {'database': 'isolated', 'success': True, 'schema_sha256': 'a'*64, 'data_sha256': 'b'*64}
            batch = {'runs': [dict(state), dict(state)], 'reconstruction': {
                'date': '20261211', 'direction': 'upgrade', 'previous_batch': 'V13', 'files': files,
                'source_sha256': sha256(json.dumps(files, separators=(',', ':')).encode()).hexdigest(),
                'fixture': {'path': 'fixture.json', 'sha256': sha256(fixture.read_bytes()).hexdigest()},
                'start': dict(state)}}
            mutate(batch)
            validate_reconstruction(batch, '20261211', 'upgrade', root)

    def test_repository_prefix_without_backups(self):
        self.check()

    def test_reject_incomplete_prefix(self):
        with self.assertRaises(ValueError):
            self.check(lambda batch: batch['reconstruction'].update(files=[]))

    def test_reject_wrong_previous_batch(self):
        with self.assertRaises(ValueError):
            self.check(lambda batch: batch['reconstruction'].update(previous_batch='initial'))

    def test_reject_changed_fixture(self):
        with self.assertRaises(ValueError):
            self.check(lambda batch: batch['reconstruction']['fixture'].update(sha256='c'*64))

    def test_reject_different_database(self):
        with self.assertRaises(ValueError):
            self.check(lambda batch: batch['reconstruction']['start'].update(database='another'))

    def test_reject_different_direction(self):
        with self.assertRaises(ValueError):
            self.check(lambda batch: batch['reconstruction'].update(direction='rollback'))
