"""Test a preview-style active private directory against the actual built stable image."""
from pathlib import Path
from contextlib import closing
import json
import sqlite3
import tempfile
from migration_gate import check_startup, inspect_db

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    private = root / "private"
    private.mkdir()
    db = root / "sgcc_usage.db"
    options = dict(PHONE_NUMBER="fake", PASSWORD="fake", IGNORE_USER_ID="",
                   DB_TYPE="sqlite", DB_NAME="../config/sgcc/sgcc_usage.db",
                   HASS_URL="http://ha.invalid:8123/", HASS_TOKEN="fake",
                   JOB_START_TIME="07:00", PUSHPLUS_TOKEN="", LLM_API_KEY="fake",
                   LLM_BASE_URL="", LLM_MODEL="", RETRY_WAIT_TIME_OFFSET_UNIT=15,
                   DATA_RETENTION_DAYS=730, BALANCE=5.0, ENABLE_DATABASE_STORAGE=True,
                   RECHARGE_NOTIFY=False, CACHE_REPUBLISH_INTERVAL=60, MIGRATION_MODE="active")
    accounts = ["11115282", "22223142"]
    cache = {a: dict(balance=20, last_daily_date="2026-12-01", last_daily_usage=2.5,
                     yearly_charge=15, yearly_usage=25, month_charge="10",
                     month_usage="20", timestamp="2026-12-02T07:15:53")
             for a in accounts}
    # Mixed legacy and v1.0.3 cache: newly collected records carry the timestamp.
    cache[accounts[0]]["last_fetched_at"] = "2026-12-02T07:15:53+08:00"
    for name, data in (("options.json", options), ("sgcc_cache.json", cache),
                       ("luxe_migration_verified.json", {"version":1,"database":options["DB_NAME"]})):
        (private/name).write_text(json.dumps(data))
    with closing(sqlite3.connect(db)) as con:
        for account in accounts:
            con.execute(f'CREATE TABLE daily{account} (date DATE PRIMARY KEY NOT NULL, usage REAL NOT NULL)')
            con.execute(f'CREATE TABLE data{account} (name TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL)')
            con.executemany(f'INSERT INTO daily{account} VALUES (?,?)',
                            [("2026-11-30", 1.0), ("2026-12-01", 2.5)])
            con.execute(f'INSERT INTO data{account} VALUES (?,?)', ("balance_latest", "20||"))
        con.commit()
    assert not (private / "migration").exists()
    before = {p.name:p.read_bytes() for p in private.iterdir()}
    fingerprint = inspect_db(db, accounts, fingerprint=True)
    assert check_startup(private, db) is True
    assert before == {p.name:p.read_bytes() for p in private.iterdir()}
    assert fingerprint == inspect_db(db, accounts, fingerprint=True)
    print("Preview active upgrade without migration bundle: PASS")
