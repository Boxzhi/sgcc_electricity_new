"""Synthetic active deployment used only by the isolated Docker stop/start smoke."""
from datetime import datetime, timedelta
from pathlib import Path
import json
import sqlite3

root = Path("/fixture")
private = root / "data"
config = root / "config/sgcc"
private.mkdir(parents=True)
config.mkdir(parents=True)
now = datetime.now()
job = (now + timedelta(hours=6)).strftime("%H:%M")
options = dict(PHONE_NUMBER="fake", PASSWORD="fake", IGNORE_USER_ID="",
               DB_TYPE="sqlite", DB_NAME="../config/sgcc/sgcc_usage.db",
               HASS_URL="http://127.0.0.1:18765/", HASS_TOKEN="fake",
               JOB_START_TIME=job, PUSHPLUS_TOKEN="", LLM_API_KEY="fake",
               LLM_BASE_URL="", LLM_MODEL="", RETRY_WAIT_TIME_OFFSET_UNIT=15,
               DATA_RETENTION_DAYS=730, BALANCE=5.0, ENABLE_DATABASE_STORAGE=True,
               RECHARGE_NOTIFY=False, CACHE_REPUBLISH_INTERVAL=60, MIGRATION_MODE="active")
accounts = ["11115282", "22223142"]
cache = {a:dict(balance=20, last_daily_date="2026-11-30", last_daily_usage=2.5,
                yearly_charge=15, yearly_usage=25, month_charge=10,
                month_usage=20, timestamp=now.isoformat(),
                last_fetched_at=now.astimezone().isoformat()) for a in accounts}
for name, data in (("options.json",options),("sgcc_cache.json",cache),
                   ("luxe_migration_verified.json",{"version":1,"database":options["DB_NAME"]})):
    (private/name).write_text(json.dumps(data))
with sqlite3.connect(config/"sgcc_usage.db") as con:
    for account in accounts:
        con.execute(f'CREATE TABLE daily{account} (date DATE PRIMARY KEY NOT NULL, usage REAL NOT NULL)')
        con.execute(f'CREATE TABLE data{account} (name TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL)')
        con.execute(f'INSERT INTO daily{account} VALUES (?,?)',("2026-11-30",2.5))
        con.execute(f'INSERT INTO data{account} VALUES (?,?)',("balance_latest","20||"))
