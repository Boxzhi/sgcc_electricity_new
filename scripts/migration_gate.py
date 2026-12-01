"""Fail-closed migration startup contract for the candidate add-on."""
from contextlib import closing
import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path
from tools.luxe_migration import (MigrationError, validate_options, validate_cache,
                                  load_json, import_cache, write_private)


def inspect_db(path, accounts, *, fingerprint=False):
    if not path.is_file():
        raise MigrationError("Database missing")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as con:
        con.execute("BEGIN")
        if con.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise MigrationError("Database integrity failed")
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for account in accounts:
            for prefix, expected in (("daily", [("date", "DATE", 1, 1), ("usage", "REAL", 1, 0)]),
                                     ("data", [("name", "TEXT", 1, 1), ("value", "TEXT", 1, 0)])):
                name = prefix + account
                if name not in tables:
                    raise MigrationError("Account table missing")
                actual = [(r[1], r[2].upper(), r[3], r[5]) for r in con.execute(f'PRAGMA table_info("{name}")')]
                if actual != expected:
                    raise MigrationError("Account schema mismatch")
        if fingerprint:
            # The SQLite backup API produces an identical logical snapshot. Include
            # all schema and table content, not just a row-count comparison.
            h = hashlib.sha256()
            for line in con.iterdump():
                h.update(line.encode("utf-8"))
                h.update(b"\n")
            return h.hexdigest()


def check_startup(private_dir: Path, database: Path, *, input_bundle=None):
    """Return True only for an explicitly activated, previously verified migration.

    No grid calls, DB writes or HA calls. Caller must stop the old writer first.
    Verify mode can install the checked legacy cache into the candidate's private dir.
    """
    options_path = private_dir / "options.json"
    options = validate_options(load_json(options_path.read_bytes()))
    mode = options.get("MIGRATION_MODE", "verify")
    marker = private_dir / "luxe_migration_verified.json"
    cache = private_dir / "sgcc_cache.json"
    if marker.is_symlink() or cache.is_symlink():
        raise MigrationError("Unsafe migration files")
    if mode == "active":
        if not marker.is_file():
            raise MigrationError("Migration verification required")
        saved = load_json(marker.read_bytes())
        if saved != {"version": 1, "database": options["DB_NAME"]}:
            raise MigrationError("Migration verification does not match database")
        active = validate_cache(load_json(cache.read_bytes()), options)
        inspect_db(database, active)
        return True

    bundle = private_dir / "migration"
    if not bundle.exists() and input_bundle is not None:
        bundle = input_bundle
    # import_cache verifies the manifest, compares every old option, and will never
    # overwrite a different candidate cache. Verify the database before installing.
    original = validate_options(load_json((bundle / "options.json").read_bytes()))
    if any(k not in options or options[k] != v for k, v in original.items() if k != "MIGRATION_MODE"):
        raise MigrationError("Legacy options mismatch")
    active = validate_cache(load_json((bundle / "sgcc_cache.json").read_bytes()), original)
    if inspect_db(database, active, fingerprint=True) != inspect_db(bundle / "sgcc_usage.db", active, fingerprint=True):
        raise MigrationError("Production database differs from migration snapshot")
    import_cache(bundle, options_path, private_dir)
    expected = {"version": 1, "database": options["DB_NAME"]}
    if marker.exists():
        if load_json(marker.read_bytes()) != expected:
            raise MigrationError("Existing migration marker mismatch")
    else:
        write_private(marker, (json.dumps(expected) + "\n").encode())
    return False
