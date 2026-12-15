from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from hashlib import sha256
from pathlib import Path


GUARD = Path(__file__).resolve().parents[1] / 'scripts' / 'sql_guard.py'


class ColumnRetirementTest(unittest.TestCase):
    def test_exact_approval_and_replay_are_required(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            file = root / 'sql/upgrade/20261215/ddl.sql'
            file.parent.mkdir(parents=True)
            source = '-- migration-id: V21\n-- change-id: retire-sample\n-- migration:start\n/* isolated fixture */ ALTER TABLE sample DROP COLUMN IF EXISTS obsolete RESTRICT;\n-- migration:end\n'
            state = {'database': 'isolated', 'success': True, 'schema_sha256': 'a'*64, 'data_sha256': 'b'*64}
            approval = {
                'version': 1, 'date': '20261215', 'id': 'V21', 'change': 'retire-sample',
                'path': file.relative_to(root).as_posix(), 'sha256': sha256(source.encode()).hexdigest(),
                'table': 'sample', 'column': 'obsolete', 'environment': 'test',
                'never_deployed': True, 'irreversible': True,
                'target': {'instance': 'isolated-instance', 'database': 'isolated', 'schema': 'public'},
                'approval': {'by': 'fixture-operator', 'role': 'owner', 'source': 'fixture-only',
                             'text': 'Synthetic approval for isolated validator test only.',
                             'approved_at': '2026-12-01T00:00:00+00:00', 'expires_at': '2099-01-01T00:00:00+00:00'},
                'preflight_record': 'fixture: identity, initial column, dependencies, drain and transaction checks',
            }
            fixture = root / 'fixture.json'
            fixture.write_text('{}')
            batch = {
                'dialect': 'postgresql', 'files': [{'path': approval['path'], 'sha256': approval['sha256']}],
                'runs': [dict(state), dict(state)],
                'reconstruction': {
                    'date': approval['date'], 'direction': 'upgrade', 'previous_batch': 'initial',
                    'files': [], 'source_sha256': sha256(b'[]').hexdigest(),
                    'fixture': {'path': 'fixture.json', 'sha256': sha256(b'{}').hexdigest()},
                    'start': {**state, 'schema_sha256': 'c'*64},
                },
            }
            command = [sys.executable, str(GUARD), '--dialect', 'postgresql', '--archived-sql', '--format', 'json']

            def run(record=approval, receipt=batch, sql=source, extra=(), replay=True):
                file.write_text(sql)
                (root / 'approval.json').write_text(json.dumps(record))
                (root / 'replay.json').write_text(json.dumps({'version': 1, 'batches': [receipt]}))
                args = command + ['--column-retirement', 'approval.json']
                if replay:
                    args += ['--archive-replay-evidence', 'replay.json']
                return subprocess.run(args + list(extra) + [approval['path']], cwd=root, capture_output=True, text=True)

            valid = run()
            self.assertEqual(0, valid.returncode, valid.stdout + valid.stderr)
            self.assertEqual(1, len(json.loads(valid.stdout)['column_retirements']))
            def run_sql(sql, change=approval['change']):
                digest = sha256(sql.encode()).hexdigest()
                receipt = {**batch, 'files': [{'path': approval['path'], 'sha256': digest}]}
                return run({**approval, 'sha256': digest, 'change': change}, receipt, sql)

            self.assertEqual(0, run_sql(source.replace('\n', '\r\n')).returncode)
            for header in (
                '-- change-id: one,two\n',
                '', '-- change-id: other\n', '-- change-id: Retire-sample\n',
                '-- change-id:\n', '-- change-id: retire-sample\n-- change-id: retire-sample\n',
                '-- change-id: retire-sample\n  -- change-id: other\n',
                '-- change-id: retire-sample\n-- change-id:\n',
                '/* nested /* comment */\n-- change-id: retire-sample\n*/\n',
            ):
                with self.subTest(header=header):
                    sql = source.replace('-- change-id: retire-sample\n', header)
                    change = 'one,two' if 'one,two' in header else approval['change']
                    rejected = run_sql(sql, change)
                    self.assertEqual(1, rejected.returncode, rejected.stdout + rejected.stderr)
                    result = json.loads(rejected.stdout)
                    self.assertEqual([], result['column_retirements'])
                    self.assertIn('change-id', result['column_retirement_errors'][0])
                    self.assertIn('POSTGRESQL-GUPG-003', [item['rule_id'] for item in result['findings']])
            for key, value in (
                ('date', '20261214'), ('date', '20260230'), ('id', 'V22'), ('sha256', 'f'*64),
                ('table', 'other'), ('table', 'x'*64), ('column', 'other'), ('column', 'x'*64), ('environment', 'production'),
                ('environment', 'unknown'), ('never_deployed', False), ('irreversible', False),
                ('change', ''), ('path', '../ddl.sql'), ('preflight_record', ''), ('version', True),
            ):
                with self.subTest(field=key, value=value):
                    self.assertEqual(1, run({**approval, key: value}).returncode)
            historical = {**approval, 'approval': {**approval['approval'], 'approved_at': '2000-01-01T00:00:00Z', 'expires_at': '2000-01-02T00:00:00Z'}}
            self.assertEqual(0, run(historical).returncode)
            for key in approval:
                with self.subTest(missing=key):
                    record = deepcopy(approval)
                    del record[key]
                    self.assertEqual(1, run(record).returncode)
            for update in ({'expires_at': '2000-01-01T00:00:00Z'}, {'expires_at': '2099-01-01'},
                           {'by': ''}, {'text': ''}, {'role': ''}, {'source': ''}):
                with self.subTest(approval=update):
                    self.assertEqual(1, run({**approval, 'approval': {**approval['approval'], **update}}).returncode)
            for key in ('instance', 'database', 'schema'):
                with self.subTest(target=key):
                    self.assertEqual(1, run({**approval, 'target': {**approval['target'], key: ''}}).returncode)
            self.assertEqual(1, run(replay=False).returncode)
            self.assertEqual(1, run(receipt={**batch, 'runs': [state, {**state, 'database': 'other'}]}).returncode)
            self.assertEqual(1, run(receipt={**batch, 'runs': [state, {**state, 'schema_sha256': 'f'*64}]}).returncode)
            self.assertEqual(1, run(receipt={**batch, 'runs': [{**state, 'success': False}, state]}).returncode)
            self.assertEqual(1, run(receipt={**batch, 'files': []}).returncode)
            other = root / 'other.sql'
            other.write_text('SELECT 1;')
            mixed = {**batch, 'files': batch['files'] + [{'path': 'other.sql', 'sha256': sha256(other.read_bytes()).hexdigest()}]}
            self.assertEqual(1, run(receipt=mixed, extra=('other.sql',)).returncode)
            rollback = root / 'sql/rollback/20261215/ddl.sql'
            rollback.parent.mkdir(parents=True)
            rollback.write_text(source)
            rejected = run({**approval, 'path': 'sql/rollback/20261215/ddl.sql'},
                           extra=('sql/rollback/20261215/ddl.sql',))
            self.assertEqual(1, rejected.returncode)
            for statement in (
                'ALTER TABLE ſample DROP COLUMN IF EXISTS obsolete RESTRICT;',
                'ALTER TABLE sample DROP COLUMN IF EXISTS obsolete RESTRICT;;',
                'ALTER TABLE sample DROP COLUMN IF EXISTS obsolete CASCADE;',
                'ALTER TABLE sample DROP COLUMN IF EXISTS obsolete;',
                'ALTER TABLE sample DROP COLUMN obsolete RESTRICT;',
                'ALTER TABLE IF EXISTS sample DROP COLUMN IF EXISTS obsolete RESTRICT;',
                'ALTER TABLE ONLY sample DROP COLUMN IF EXISTS obsolete RESTRICT;',
                'ALTER TABLE sample DROP COLUMN IF EXISTS obsolete RESTRICT, ADD COLUMN extra text;',
                'ALTER TABLE sample DROP COLUMN IF EXISTS obsolete RESTRICT; SELECT 1;',
                'ALTER TABLE sample DROP COLUMN IF EXISTS obsolete RESTRICT; ALTER TABLE sample DROP COLUMN other;',
                'ALTER TABLE other DROP COLUMN IF EXISTS obsolete RESTRICT;',
                'ALTER TABLE sample DROP COLUMN IF EXISTS other RESTRICT;',
                'ALTER TABLE public.sample DROP COLUMN IF EXISTS obsolete RESTRICT;',
                'ALTER TABLE "sample" DROP COLUMN IF EXISTS obsolete RESTRICT;',
            ):
                with self.subTest(statement=statement):
                    sql = '-- migration-id: V21\n-- change-id: retire-sample\n' + statement
                    self.assertEqual(1, run_sql(sql).returncode)
            self.assertEqual(1, run(sql=source.replace('V21', 'V22')).returncode)
            # A normal replay receipt never independently authorizes dropping a column.
            file.write_text(source)
            (root / 'replay.json').write_text(json.dumps({'version': 1, 'batches': [batch]}))
            normal = subprocess.run(command + ['--archive-replay-evidence', 'replay.json', approval['path']],
                                    cwd=root, capture_output=True, text=True)
            self.assertEqual(1, normal.returncode)
            self.assertIn('POSTGRESQL-GUPG-003', normal.stdout)
            mysql = run(extra=('--dialect', 'mysql'))
            self.assertEqual(1, mysql.returncode)
            self.assertIn('MYSQL-GUPG-003', mysql.stdout)


if __name__ == '__main__':
    unittest.main()
