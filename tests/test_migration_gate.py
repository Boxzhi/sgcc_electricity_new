import json
from pathlib import Path
import sys
import unittest
import sqlite3
from unittest.mock import patch
import shutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from migration_gate import check_startup, inspect_db
from tools.luxe_migration import MigrationError
from db import create_db
import test_luxe_migration


class GateTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_luxe_migration.MigrationTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.f = self.fixture
        self.private = self.f.root / "new"
        self.private.mkdir()
        self.options = self.private / "options.json"
        self.marker = self.private / "luxe_migration_verified.json"
        self.mode("verify")

    def mode(self, value):
        self.options.write_text(json.dumps({**self.f.options, "MIGRATION_MODE": value}))

    def bundle(self):
        self.f.out = self.private / "migration"
        self.f.run_prepare()

    def test_verified_migration_and_activation(self):
        self.bundle()
        before = inspect_db(self.f.db, set(self.f.entries), fingerprint=True)
        self.assertFalse(check_startup(self.private, self.f.db))
        self.assertTrue(self.marker.is_file())
        self.assertEqual((self.private/"sgcc_cache.json").read_bytes(), self.f.cache.read_bytes())
        self.assertEqual(before, inspect_db(self.f.db, set(self.f.entries), fingerprint=True))
        self.assertFalse(check_startup(self.private, self.f.db))
        self.mode("active")
        self.assertTrue(check_startup(self.private, self.f.db))
        self.f.conn.execute("INSERT INTO daily11115282 VALUES ('2026-11-30', 2)")
        self.f.conn.commit()
        self.assertTrue(check_startup(self.private, self.f.db))

    def test_preview_active_upgrade_without_migration_bundle(self):
        self.bundle()
        check_startup(self.private, self.f.db)
        self.mode("active")
        self.f.conn.execute("INSERT INTO daily11115282 VALUES ('2026-12-01', 2.5)")
        self.f.conn.commit()
        current = self.private / "sgcc_cache.json"
        cache = json.loads(current.read_text())
        cache["11115282"]["last_daily_date"] = "2026-12-01"
        cache["11115282"]["last_daily_usage"] = 2.5
        cache["11115282"]["timestamp"] = "2026-12-02T07:15:53"
        current.write_text(json.dumps(cache))
        shutil.rmtree(self.f.out)
        snapshot = {p.name: p.read_bytes() for p in self.private.iterdir()}
        before = inspect_db(self.f.db, set(self.f.entries), fingerprint=True)
        self.assertTrue(check_startup(self.private, self.f.db))
        self.assertEqual(snapshot, {p.name: p.read_bytes() for p in self.private.iterdir()})
        self.assertEqual(before, inspect_db(self.f.db, set(self.f.entries), fingerprint=True))

    def test_live_cache_write_survives_active_restart(self):
        from sensor_updator import SensorUpdator
        from datetime import datetime, timezone
        self.bundle()
        check_startup(self.private, self.f.db)
        self.mode("active")
        shutil.rmtree(self.f.out)
        before = inspect_db(self.f.db, set(self.f.entries), fingerprint=True)
        fetched = datetime.now(timezone.utc).isoformat()
        with patch.dict("os.environ", {"HASS_URL": "http://ha.invalid:8123/", "HASS_TOKEN": "fake", "PUSH_TYPE": "none"}):
            updator = SensorUpdator(on_cached=lambda: None)
            cache_path = self.private / "sgcc_cache.json"
            updator._get_cache_file = lambda: str(cache_path)
            for account, row in self.f.entries.items():
                values = {k: v for k, v in row.items() if k != "timestamp"}
                updator.update_one_userid(account, **values, last_fetched_at=fetched, notify=False)
            cache = json.loads(cache_path.read_text())
            self.assertTrue(all(row["last_fetched_at"] == fetched for row in cache.values()))
            snapshot = {p.name: p.read_bytes() for p in self.private.iterdir()}
            self.assertTrue(check_startup(self.private, self.f.db))
            self.assertEqual(snapshot, {p.name: p.read_bytes() for p in self.private.iterdir()})
            self.assertEqual(before, inspect_db(self.f.db, set(self.f.entries), fingerprint=True))

    def test_active_without_marker_fails(self):
        self.mode("active")
        with self.assertRaises(MigrationError):
            check_startup(self.private, self.f.db)

    def test_missing_bundle_fails(self):
        with self.assertRaises(OSError):
            check_startup(self.private, self.f.db)
        self.assertFalse(self.marker.exists())

    def test_database_change_same_count_detected(self):
        self.bundle()
        self.f.conn.execute("UPDATE daily11115282 SET usage=3")
        self.f.conn.commit()
        with self.assertRaises(MigrationError):
            check_startup(self.private, self.f.db)
        self.assertFalse(self.marker.exists())
        self.assertFalse((self.private/"sgcc_cache.json").exists())

    def test_options_mismatch_blocks(self):
        self.bundle()
        self.options.write_text(json.dumps({**self.f.options,"DATA_RETENTION_DAYS":7,"MIGRATION_MODE":"verify"}))
        with self.assertRaises(MigrationError):
            check_startup(self.private, self.f.db)
        self.assertFalse(self.marker.exists())

    def test_checksum_tamper_blocks(self):
        self.bundle()
        (self.f.out/"manifest.json").write_text("{}")
        with self.assertRaises(MigrationError):
            check_startup(self.private, self.f.db)
        self.assertFalse(self.marker.exists())

    def test_existing_different_cache_not_overwritten(self):
        self.bundle()
        target=self.private/"sgcc_cache.json"
        target.write_text("{}")
        with self.assertRaises(MigrationError):
            check_startup(self.private,self.f.db)
        self.assertEqual(target.read_text(),"{}")
        self.assertFalse(self.marker.exists())

    def test_active_missing_db_fails(self):
        self.bundle()
        check_startup(self.private,self.f.db)
        self.mode("active")
        with self.assertRaises(MigrationError):
            check_startup(self.private,self.f.root/"missing")

    def test_actual_upstream_db_compatible(self):
        db_file=self.f.root/"upstream.db"
        with patch.dict("os.environ",{"DB_NAME":str(db_file)}):
            # CI runs outside Docker; create tables with the actual upstream implementation.
            db=create_db("sqlite")
            for account in self.f.entries:
                self.assertTrue(db.connect_user_db(account))
                try:
                    db.upsert_user(account,"fake","Example")
                    db.insert_daily_data({"date":"2026-11-29","total_usage":2.5})
                    db.insert_monthly_data({"month":"2026-11","total_usage":10,"total_charge":6})
                    db.insert_yearly_data({"year":"2026","total_usage":20,"total_charge":12})
                finally:
                    db.close_connect()
        self.f.db=db_file
        self.bundle()
        self.assertFalse(check_startup(self.private,db_file))

    def test_schema_wrong_primary_key_fails(self):
        self.f.conn.execute("DROP TABLE daily11115282")
        self.f.conn.execute("CREATE TABLE daily11115282 (date DATE NOT NULL, usage REAL NOT NULL)")
        self.f.conn.commit()
        self.bundle()
        with self.assertRaises(MigrationError):
            check_startup(self.private,self.f.db)
