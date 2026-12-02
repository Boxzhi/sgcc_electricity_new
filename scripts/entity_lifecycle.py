"""REST state lifecycle: independent heartbeat and cooperative offline cleanup."""
import json
import logging
import os
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from const import (
    API_PATH, BALANCE_SENSOR_NAME, DAILY_USAGE_SENSOR_NAME,
    YEARLY_USAGE_SENSOR_NAME, YEARLY_CHARGE_SENSOR_NAME,
    MONTH_USAGE_SENSOR_NAME, MONTH_CHARGE_SENSOR_NAME,
    MONTH_VALLEY_SENSOR_NAME, MONTH_FLAT_SENSOR_NAME,
    MONTH_PEAK_SENSOR_NAME, MONTH_TIP_SENSOR_NAME, PREPAY_BALANCE_SENSOR_NAME,
)

HEARTBEAT = "sensor.luxe_sgcc_runtime"
PREFIXES = (
    BALANCE_SENSOR_NAME, DAILY_USAGE_SENSOR_NAME,
    YEARLY_USAGE_SENSOR_NAME, YEARLY_CHARGE_SENSOR_NAME,
    MONTH_USAGE_SENSOR_NAME, MONTH_CHARGE_SENSOR_NAME,
    MONTH_VALLEY_SENSOR_NAME, MONTH_FLAT_SENSOR_NAME,
    MONTH_PEAK_SENSOR_NAME, MONTH_TIP_SENSOR_NAME, PREPAY_BALANCE_SENSOR_NAME,
)


def managed_ids(cache, ignored):
    if not isinstance(cache, dict):
        raise ValueError("invalid cache")
    accounts = [a for a in cache if a not in ignored]
    if any(not re.fullmatch(r"[0-9]{4,32}", a) for a in accounts):
        raise ValueError("invalid account")
    suffixes = {a[-4:] for a in accounts}
    if len(suffixes) != len(accounts):
        raise ValueError("account suffix collision")
    return {f"{prefix}_{suffix}" for prefix in PREFIXES for suffix in suffixes}


def unavailable_body(state):
    attrs = state.get("attributes")
    attrs = dict(attrs) if isinstance(attrs, dict) else {}
    # Do not leak a last-known numeric amount via a still-readable attribute.
    attrs.pop("amount_due", None)
    return {"state": "unavailable", "attributes": attrs}


class EntityLifecycle:
    def __init__(self, updator, signal, shutdown, recovery, *, interval=10):
        self.updator = updator
        self.signal = signal
        self.shutdown = shutdown
        self.recovery = recovery
        self.interval = interval
        self.session = uuid.uuid4().hex
        self.sequence = 0
        self.known = set()
        self.online = False
        self.thread = None

    def refresh_ids(self):
        try:
            cache = json.loads(Path(self.updator._get_cache_file()).read_bytes())
            ignored = {s.strip() for s in os.getenv("IGNORE_USER_ID", "").split(",")}
            self.known.update(managed_ids(cache, ignored))
            return True
        except (OSError, ValueError, TypeError):
            # Retain the previously validated allowlist for shutdown.
            return False

    def heartbeat(self, state):
        self.sequence += 1
        self.updator.send_url(HEARTBEAT, {
            "state": state,
            "attributes": {
                "friendly_name": "Luxe SGCC Electricity runtime",
                "session": self.session,
                "sequence": self.sequence,
                "managed_entities": sorted(self.known),
            },
        })

    def tick(self):
        if not self.refresh_ids():
            self.online = False
            return False
        try:
            self.heartbeat("online")
        except Exception:
            self.online = False
            return False
        if not self.online:
            self.signal.request()
        self.online = True
        return True

    def invalidate(self):
        self.refresh_ids()
        # A single snapshot avoids a GET per nonexistent optional entity.
        try:
            response = requests.get(
                self.updator.base_url + "/api/states",
                headers={"Authorization": "Bearer " + self.updator.token},
                timeout=(2, 4), allow_redirects=False,
            )
            if response.status_code != 200:
                return False
            rows = response.json()
            if not isinstance(rows, list):
                return False
            targets = {
                row["entity_id"]: row for row in rows
                if isinstance(row, dict) and row.get("entity_id") in self.known
                and (row.get("state") != "unavailable" or
                     "amount_due" in (row.get("attributes") or {}))
            }
        except (requests.RequestException, ValueError, TypeError, KeyError):
            return False

        def mark(item):
            name, state = item
            try:
                self.updator.send_url(name, unavailable_body(state))
                return True
            except Exception:
                return False

        # Bound concurrency; the HA-side guard covers network failures and
        # forced termination. Never create nonexistent optional sensors.
        with ThreadPoolExecutor(max_workers=6) as pool:
            result = list(pool.map(mark, targets.items()))
        logging.info("国网停止实体失效：成功 %d，失败 %d",
                     sum(result), len(result) - sum(result))
        return all(result)

    def run(self):
        try:
            while not self.shutdown.is_set():
                self.tick()
                self.shutdown.wait(self.interval)
        finally:
            # Stop the recovery publisher before sending offline. If a request
            # is still in flight, the independent HA guard is the final arbiter.
            drained = self.recovery.stop(timeout=15)
            try:
                self.heartbeat("offline")
            except Exception:
                logging.warning("国网离线通知未送达；等待 HA 侧心跳超时")
            if drained:
                if not self.invalidate():
                    logging.warning("国网部分实体失效未完成；等待 HA 侧心跳超时")
            else:
                logging.warning("国网恢复线程未退出；等待 HA 侧心跳超时")

    def start(self):
        if self.thread is not None:
            raise RuntimeError("Lifecycle worker already started")
        self.thread = threading.Thread(target=self.run, name="sgcc-lifecycle", daemon=True)
        self.thread.start()

    def stop(self, timeout=45):
        self.shutdown.set()
        if self.thread is None:
            return True
        self.thread.join(timeout)
        return not self.thread.is_alive()
