"""Prepare a private, offline SGCC migration bundle; never change production inputs."""
import argparse
from contextlib import closing
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
from urllib.parse import urlsplit


class MigrationError(ValueError):
    pass


STRINGS = ('PHONE_NUMBER', 'PASSWORD', 'IGNORE_USER_ID', 'DB_TYPE', 'DB_NAME',
           'HASS_URL', 'HASS_TOKEN', 'JOB_START_TIME', 'PUSHPLUS_TOKEN', 'LLM_API_KEY')
OPTIONAL_STRINGS = ('LLM_BASE_URL', 'LLM_MODEL')
NUMBERS = ('RETRY_WAIT_TIME_OFFSET_UNIT', 'DATA_RETENTION_DAYS', 'BALANCE')
BOOLS = ('ENABLE_DATABASE_STORAGE', 'RECHARGE_NOTIFY')
METRICS = ('balance', 'last_daily_usage', 'yearly_charge', 'yearly_usage',
           'month_charge', 'month_usage')
CACHE_FIELDS = set(METRICS) | {'last_daily_date', 'timestamp'}
EXTRA_FIELDS = {'tou_data', 'enhanced_balance', 'bill_tou_data'}
# Optional scalar metadata is intentionally not a required metric or object.
# Invalid fetch timestamps are omitted by runtime replay, not allowed to block startup.
OPTIONAL_METADATA_FIELDS = {'last_fetched_at'}
CACHE_ALLOWED_FIELDS = CACHE_FIELDS | EXTRA_FIELDS | OPTIONAL_METADATA_FIELDS


def unique_object(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise MigrationError('Duplicate JSON key')
        result[k] = v
    return result


def load_json(raw):
    try:
        value = json.loads(raw, object_pairs_hook=unique_object,
                           parse_constant=lambda _: (_ for _ in ()).throw(MigrationError('Non-finite JSON number')))
    except (ValueError, UnicodeError):
        raise MigrationError('Invalid JSON input') from None
    if not isinstance(value, dict):
        raise MigrationError('JSON object required')
    return value


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def validate_options(options):
    allowed = set(STRINGS + OPTIONAL_STRINGS + NUMBERS + BOOLS + ('CACHE_REPUBLISH_INTERVAL', 'MIGRATION_MODE'))
    if set(options) - allowed:
        raise MigrationError('Unsupported option key; extend candidate schema before migration')
    for k in STRINGS:
        if not isinstance(options.get(k), str):
            raise MigrationError(f'Invalid or missing option: {k}')
    for k in OPTIONAL_STRINGS:
        if k in options and options[k] is not None and not isinstance(options[k], str):
            raise MigrationError(f'Invalid option: {k}')
    for k in BOOLS:
        if type(options.get(k)) is not bool:
            raise MigrationError(f'Invalid or missing option: {k}')
    for k in NUMBERS:
        if not number(options.get(k)):
            raise MigrationError(f'Invalid or missing option: {k}')
    if not options['ENABLE_DATABASE_STORAGE'] or options['DB_TYPE'].lower() != 'sqlite':
        raise MigrationError('This migration requires enabled SQLite storage')
    for k in ('PHONE_NUMBER', 'PASSWORD', 'HASS_TOKEN'):
        if not options[k].strip():
            raise MigrationError(f'Empty required option: {k}')
    u = urlsplit(options['HASS_URL'])
    if u.scheme not in ('http', 'https') or not u.hostname or u.username or u.password or u.query or u.fragment:
        raise MigrationError('Invalid HA URL')
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', options['JOB_START_TIME']):
        raise MigrationError('Invalid job start time')
    if type(options['DATA_RETENTION_DAYS']) is not int or options['DATA_RETENTION_DAYS'] <= 0:
        raise MigrationError('Invalid retention')
    if type(options['RETRY_WAIT_TIME_OFFSET_UNIT']) is not int or not 2 <= options['RETRY_WAIT_TIME_OFFSET_UNIT'] <= 30:
        raise MigrationError('Invalid retry interval')
    if options.get('MIGRATION_MODE', 'verify') not in ('verify', 'active'):
        raise MigrationError('Invalid migration mode')
    interval = options.get('CACHE_REPUBLISH_INTERVAL', 60)
    if type(interval) is not int or interval <= 0:
        raise MigrationError('Invalid cache interval')
    if os.path.normpath('/data/' + options['DB_NAME']) != '/config/sgcc/sgcc_usage.db':
        raise MigrationError('Database path differs from supported production mapping')
    return options


def validate_cache(cache, options):
    if not cache:
        raise MigrationError('Empty cache')
    ignored = {s.strip() for s in options['IGNORE_USER_ID'].split(',')}
    active = set()
    for account, row in cache.items():
        if not re.fullmatch(r'[0-9]{4,32}', account) or not isinstance(row, dict):
            raise MigrationError('Invalid cache account')
        if not CACHE_FIELDS <= row.keys() or row.keys() - CACHE_ALLOWED_FIELDS:
            raise MigrationError('Unsupported cache entry shape')
        try:
            datetime.fromisoformat(row['timestamp'])
            if row['last_daily_date'] is not None:
                datetime.strptime(row['last_daily_date'], '%Y-%m-%d')
        except (TypeError, ValueError):
            raise MigrationError('Invalid cache date') from None
        for k in METRICS:
            if row[k] is not None:
                try:
                    if isinstance(row[k], bool) or not isinstance(row[k], (int, float, str)):
                        raise ValueError
                    metric = float(row[k])
                    if not math.isfinite(metric) or (k != 'balance' and metric < 0):
                        raise ValueError
                except (TypeError, ValueError, OverflowError):
                    raise MigrationError('Invalid cached metric') from None
        for k in EXTRA_FIELDS:
            if k in row and row[k] is not None and not isinstance(row[k], dict):
                raise MigrationError('Invalid optional cache object')
        if account not in ignored:
            if not any(row[k] is not None for k in METRICS):
                raise MigrationError('Active account has no core metrics')
            active.add(account)
    if not active or len({s[-4:] for s in active}) != len(active):
        raise MigrationError('No active account or entity suffix collision')
    return active


def write_private(path, raw):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
        f.write(raw)


def snapshot_database(source, target, accounts):
    if not source.is_file():
        raise MigrationError('Source database missing')
    write_private(target, b'')
    with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)) as src:
        with closing(sqlite3.connect(target, timeout=5)) as dst:
            src.backup(dst)
            # Only the backup copy is changed. A standalone DELETE-mode snapshot
            # can be inspected on a read-only bind mount without WAL/SHM sidecars.
            if dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() != "delete":
                raise MigrationError("Unable to finalize standalone database snapshot")
            if dst.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise MigrationError('SQLite integrity check failed')
            tables = {r[0] for r in dst.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            expected = {prefix + a for a in accounts for prefix in ('daily', 'data')}
            if not expected <= tables:
                raise MigrationError('Missing account tables')
            counts = {}
            for name in sorted(tables):
                if not re.fullmatch(r'(daily|data)[0-9]{4,32}', name):
                    continue
                columns = [r[1] for r in dst.execute(f'PRAGMA table_info("{name}")')]
                required = ['date', 'usage'] if name.startswith('daily') else ['name', 'value']
                if columns != required:
                    raise MigrationError('Incompatible account table schema')
                counts[name] = dst.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
    return {'account_table_count': len(counts), 'total_rows': sum(counts.values()), 'integrity': 'ok'}


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def prepare(options_file, cache_file, database, output):
    options_raw, cache_raw = options_file.read_bytes(), cache_file.read_bytes()
    options = validate_options(load_json(options_raw))
    active = validate_cache(load_json(cache_raw), options)
    # Never reuse an existing directory or overwrite an earlier backup.
    output.mkdir(mode=0o700)
    try:
        write_private(output / 'options.json', options_raw)
        write_private(output / 'sgcc_cache.json', cache_raw)
        summary = snapshot_database(database, output / 'sgcc_usage.db', active)
        summary['active_accounts'] = len(active)
        summary['cache_timestamp_verified'] = False
        summary['sha256'] = {p.name: digest(p)
                             for p in (output / 'options.json', output / 'sgcc_cache.json', output / 'sgcc_usage.db')}
        write_private(output / 'manifest.json', (json.dumps(summary, indent=2) + '\n').encode())
        return {'active_accounts': len(active), **{k: summary[k] for k in ('account_table_count', 'total_rows', 'integrity')}}
    except BaseException:
        shutil.rmtree(output)
        raise


def import_cache(bundle, candidate_options, target_dir):
    """Offline import into the stopped candidate's private data directory only."""
    if not target_dir.is_dir() or target_dir.resolve() == bundle.resolve():
        raise MigrationError('Invalid candidate data directory')
    manifest = load_json((bundle / 'manifest.json').read_bytes())
    hashes = manifest.get('sha256')
    names = ('options.json', 'sgcc_cache.json', 'sgcc_usage.db')
    if not isinstance(hashes, dict) or set(hashes) != set(names):
        raise MigrationError('Invalid bundle manifest')
    for name in names:
        if digest(bundle / name) != hashes[name]:
            raise MigrationError('Bundle checksum mismatch')
    options = validate_options(load_json((bundle / 'options.json').read_bytes()))
    candidate = validate_options(load_json(candidate_options.read_bytes()))
    if any(k not in candidate or candidate[k] != v for k, v in options.items() if k != 'MIGRATION_MODE'):
        raise MigrationError('Candidate options do not match legacy configuration')
    raw = (bundle / 'sgcc_cache.json').read_bytes()
    active = validate_cache(load_json(raw), options)
    target = target_dir / 'sgcc_cache.json'
    if target.is_symlink():
        raise MigrationError('Unsafe target cache')
    if target.exists():
        if target.is_file() and target.read_bytes() == raw:
            return {'active_accounts': len(active), 'cache': 'already_imported'}
        raise MigrationError('Candidate cache already exists and differs')
    # Link a fully written temporary file atomically, without replacing an existing cache.
    fd, path = tempfile.mkstemp(prefix='.sgcc-cache-', dir=target_dir)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.link(path, target)
    finally:
        os.unlink(path)
    return {'active_accounts': len(active), 'cache': 'imported'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    prep = commands.add_parser('prepare')
    for name in ('options', 'cache', 'database', 'output'):
        prep.add_argument('--' + name, required=True, type=Path)
    imp = commands.add_parser('import-cache')
    for name in ('bundle', 'candidate-options', 'target-dir'):
        imp.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.command == 'prepare':
            result = prepare(args.options, args.cache, args.database, args.output)
        else:
            result = import_cache(args.bundle, args.candidate_options, args.target_dir)
    except (MigrationError, OSError, sqlite3.Error, ValueError, OverflowError):
        # No exception detail: OS/JSON errors may include private paths or data.
        parser.exit(1, 'Migration operation failed; verify inputs, schema, paths and output permissions locally.\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
