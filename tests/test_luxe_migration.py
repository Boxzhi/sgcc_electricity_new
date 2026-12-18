import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from tools.luxe_migration import prepare, import_cache, MigrationError


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.opt, self.cache, self.db, self.out = [self.root / x for x in ('options', 'cache', 'db', 'bundle')]
        self.options = dict(PHONE_NUMBER='fake', PASSWORD='fake', IGNORE_USER_ID='9999', DB_TYPE='sqlite',
                            DB_NAME='../config/sgcc/sgcc_usage.db', HASS_URL='http://ha.local:8123/',
                            HASS_TOKEN='fake', JOB_START_TIME='07:00', PUSHPLUS_TOKEN='', LLM_API_KEY='fake',
                            LLM_BASE_URL='', LLM_MODEL='', RETRY_WAIT_TIME_OFFSET_UNIT=15, DATA_RETENTION_DAYS=730,
                            BALANCE=5.0, ENABLE_DATABASE_STORAGE=True, RECHARGE_NOTIFY=False)
        row = dict(balance=-2.0, last_daily_usage=0, yearly_charge=20, yearly_usage=30,
                   month_charge=10, month_usage=15, last_daily_date='2026-11-29', timestamp='2026-11-30T07:00:00')
        self.entries = {'11115282': row.copy(), '22223142': {**row, 'tou_data': {'daily': []}}}
        self.write_inputs()
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        self.conn.execute('PRAGMA journal_mode=WAL')
        self.conn.execute('PRAGMA wal_autocheckpoint=0')
        for a in self.entries:
            self.conn.execute(f'CREATE TABLE daily{a} (date DATE PRIMARY KEY NOT NULL, usage REAL NOT NULL)')
            self.conn.execute(f'CREATE TABLE data{a} (name TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL)')
            self.conn.execute(f"INSERT INTO daily{a} VALUES ('2026-11-29', 0)")
            self.conn.execute(f"INSERT INTO data{a} VALUES ('month_2026-11', '15|10|')")
        self.conn.commit()

    def write_inputs(self):
        self.opt.write_text(json.dumps(self.options))
        self.cache.write_text(json.dumps(self.entries))

    def run_prepare(self):
        return prepare(self.opt, self.cache, self.db, self.out)

    def test_wal_snapshot_and_exact_inputs(self):
        self.assertTrue(Path(str(self.db) + '-wal').exists())
        self.assertEqual(self.run_prepare(), dict(active_accounts=2, account_table_count=4, total_rows=4, integrity='ok'))
        for src, name in ((self.opt, 'options.json'), (self.cache, 'sgcc_cache.json')):
            self.assertEqual(src.read_bytes(), (self.out / name).read_bytes())
        with sqlite3.connect(self.out / 'sgcc_usage.db') as dst:
            self.assertEqual(dst.execute('PRAGMA journal_mode').fetchone()[0], 'delete')
            self.assertEqual(dst.execute('SELECT * FROM daily11115282').fetchall(), [('2026-11-29', 0.0)])
        self.assertEqual(self.conn.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
        self.assertFalse((self.out / 'sgcc_usage.db-wal').exists())
        self.assertFalse((self.out / 'sgcc_usage.db-shm').exists())
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o700)
        for p in self.out.iterdir():
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)
        self.assertFalse(json.loads((self.out / 'manifest.json').read_text())['cache_timestamp_verified'])

    def test_existing_destination(self):
        self.out.mkdir()
        (self.out / 'keep').touch()
        with self.assertRaises(FileExistsError): self.run_prepare()
        self.assertTrue((self.out / 'keep').exists())

    def test_missing_table_cleans_bundle(self):
        self.conn.execute('DROP TABLE daily11115282')
        self.conn.commit()
        with self.assertRaises(MigrationError): self.run_prepare()
        self.assertFalse(self.out.exists())

    def test_bad_path(self):
        self.options['DB_NAME'] = 'other.db'; self.write_inputs()
        with self.assertRaises(MigrationError): self.run_prepare()
        self.assertFalse(self.out.exists())

    def test_unknown_option(self):
        self.options['FUTURE_SETTING'] = True; self.write_inputs()
        with self.assertRaises(MigrationError): self.run_prepare()

    def test_empty_cache(self):
        self.entries = {}; self.write_inputs()
        with self.assertRaises(MigrationError): self.run_prepare()

    def test_numeric_string_cache_compatibility(self):
        self.entries['11115282']['yearly_usage'] = "30.0"
        self.entries['11115282']['month_charge'] = "10"
        self.write_inputs()
        self.assertEqual(self.run_prepare()['active_accounts'], 2)
        self.assertEqual((self.out / 'sgcc_cache.json').read_bytes(), self.cache.read_bytes())

    def test_optional_fetch_time_compatible_with_old_and_new_cache(self):
        self.entries["11115282"]["last_fetched_at"] = "2026-11-30T07:00:00+08:00"
        self.write_inputs()
        self.assertEqual(self.run_prepare()["active_accounts"], 2)
        self.assertEqual((self.out / "sgcc_cache.json").read_bytes(), self.cache.read_bytes())

    def test_unknown_cache_field_still_blocks(self):
        self.entries["11115282"]["unknown_field"] = "bad"
        self.write_inputs()
        with self.assertRaisesRegex(MigrationError, "Unsupported cache entry shape"):
            self.run_prepare()

    def test_invalid_cache(self):
        self.entries['11115282']['balance'] = 'invalid'; self.write_inputs()
        with self.assertRaises(MigrationError): self.run_prepare()

    def test_suffix_collision(self):
        self.entries['33335282'] = self.entries['11115282']; self.write_inputs()
        with self.assertRaises(MigrationError): self.run_prepare()

    def test_ignored_account(self):
        self.entries['9999'] = self.entries['11115282']; self.write_inputs()
        self.assertEqual(self.run_prepare()['active_accounts'], 2)

    def test_corrupt_database(self):
        broken = self.root / 'broken'; broken.write_bytes(b'not sqlite')
        with self.assertRaises(sqlite3.DatabaseError): prepare(self.opt, self.cache, broken, self.out)
        self.assertFalse(self.out.exists())

    def test_duplicate_json_key(self):
        self.cache.write_text('{"a": 1, "a": 2}')
        with self.assertRaises(MigrationError): self.run_prepare()

    def candidate(self):
        self.run_prepare()
        target = self.root / 'candidate'; target.mkdir()
        opts = target / 'options.json'; opts.write_bytes(self.opt.read_bytes())
        return target, opts

    def test_import_and_idempotency(self):
        target, opts = self.candidate()
        self.assertEqual(import_cache(self.out, opts, target)['cache'], 'imported')
        self.assertEqual((target / 'sgcc_cache.json').read_bytes(), self.cache.read_bytes())
        self.assertEqual((target / 'sgcc_cache.json').stat().st_mode & 0o777, 0o600)
        self.assertEqual(import_cache(self.out, opts, target)['cache'], 'already_imported')
        self.assertFalse((target / 'sgcc_usage.db').exists())

    def test_import_mismatch(self):
        target, opts = self.candidate()
        opts.write_text(json.dumps({**self.options, 'DATA_RETENTION_DAYS': 7}))
        with self.assertRaises(MigrationError): import_cache(self.out, opts, target)
        self.assertFalse((target / 'sgcc_cache.json').exists())

    def test_import_tamper(self):
        target, opts = self.candidate()
        (self.out / 'sgcc_cache.json').write_text('{}')
        with self.assertRaises(MigrationError): import_cache(self.out, opts, target)
        self.assertFalse((target / 'sgcc_cache.json').exists())

    def test_import_no_overwrite(self):
        target, opts = self.candidate()
        cache = target / 'sgcc_cache.json'; cache.write_text('keep')
        with self.assertRaises(MigrationError): import_cache(self.out, opts, target)
        self.assertEqual(cache.read_text(), 'keep')


if __name__ == '__main__':
    unittest.main()
