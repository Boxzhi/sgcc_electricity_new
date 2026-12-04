import json
import logging
import os
import math
import tempfile
import re
import threading
from datetime import datetime, timedelta

import requests
from const import *


class HARequestError(RuntimeError):
    """HA unavailable or rejected a state request; never a reason to fetch SGCC."""


class CacheChanged(RuntimeError):
    """A newer cache generation superseded an in-flight recovery."""


class CacheWriteError(RuntimeError):
    pass


# Shared by collector and publisher instances in this process. No external writer is supported.
_CACHE_LOCK = threading.RLock()
_CACHE_GENERATIONS = {}


class EntityRejected(HARequestError):
    """HA rejected an individual state payload (400/422)."""


def valid_period(value, yearly=False):
    pattern = r"[0-9]{4}" if yearly else r"[0-9]{4}-(?:0[1-9]|1[0-2])"
    return value is not None and re.fullmatch(pattern, str(value)) is not None


def cache_number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("invalid cache metric")
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError("non-finite cache metric")
    return parsed


class SensorUpdator:

    def __init__(self, *, on_cached=None, should_stop=None):
        self._on_cached = on_cached
        self._should_stop = should_stop or (lambda: False)
        self._notified = set()
        HASS_URL = os.getenv("HASS_URL")
        HASS_TOKEN = os.getenv("HASS_TOKEN")
        self.base_url = HASS_URL[:-1] if HASS_URL.endswith("/") else HASS_URL
        self.token = HASS_TOKEN
        self._init_balance_notify()

    def begin_collection(self):
        self._notified.clear()

    def _notify_balance(self, user_id, balance):
        if user_id in self._notified or self.balance_notify is None:
            return
        # At most one attempt per account per scheduled collection, including retries.
        self._notified.add(user_id)
        try:
            self.balance_notify(user_id, cache_number(balance))
        except Exception as exc:
            logging.warning("余额通知失败（%s）；不影响本地缓存", type(exc).__name__)

    def _init_balance_notify(self):
        push_type = os.getenv("PUSH_TYPE", "None").lower()
        if push_type == "pushplus":
            from notify import PushplusNotify
            self.balance_notify = PushplusNotify()
        elif push_type == "urlpush":
            from notify import UrlPushNotify
            self.balance_notify = UrlPushNotify()
        else:
            self.balance_notify = None


    def update_one_userid(self, user_id: str, balance: float, last_daily_date: str, last_daily_usage: float, yearly_charge: float, yearly_usage: float, month_charge: float, month_usage: float, tou_data: dict = None, enhanced_balance: dict = None, bill_tou_data: dict = None, notify=True, *, replay=False, reference_time=None, generation=None, last_fetched_at=None):
        if not replay:
            logging.info("开始更新 Home Assistant 国网传感器数据")
        reference_time = reference_time or datetime.now()
        if not replay:
            generation = self._save_to_cache(user_id, balance, last_daily_date, last_daily_usage, yearly_charge, yearly_usage, month_charge, month_usage, tou_data, enhanced_balance, bill_tou_data, reference_time=reference_time, last_fetched_at=last_fetched_at)
            if self._on_cached is not None:
                self._on_cached()
            if notify and balance is not None:
                self._notify_balance(user_id, balance)
            if self._on_cached is not None:
                # The production collector never calls HA REST; the publisher reads the new snapshot.
                return True
        postfix = f"_{user_id[-4:]}"
        counts = {"updated": 0, "unchanged": 0, "failed": 0}

        def publish(name, body, *, volatile_reset=False):
            try:
                # Hold the generation lock for only one entity's GET/POST pair.
                # A fresh cache cannot commit between the version check and an older POST.
                with _CACHE_LOCK:
                    if self._should_stop() or (generation is not None and
                            self._generation() != generation):
                        raise CacheChanged("cache superseded or shutdown requested")
                    outcome = self._publish_state(name, body, volatile_reset=volatile_reset)
                counts[outcome] += 1
            except EntityRejected:
                counts["failed"] += 1
                if not replay:
                    raise
                logging.warning("HA 拒绝单个国网实体 %s；继续检查其余实体", name)

        if balance is not None:
            self.update_balance(postfix, balance, enhanced_balance, reference_time=reference_time, publish=publish, last_fetched_at=last_fetched_at)
        if last_daily_usage is not None:
            self.update_last_daily_usage(postfix, last_daily_date, last_daily_usage, publish=publish)
        if yearly_usage is not None:
            self.update_yearly_data(postfix, yearly_usage, usage=True, reference_time=reference_time, source_year=(tou_data or {}).get("year"), publish=publish)
        if yearly_charge is not None:
            self.update_yearly_data(postfix, yearly_charge, reference_time=reference_time, source_year=(tou_data or {}).get("year"), publish=publish)
        if month_usage is not None:
            self.update_month_data(postfix, month_usage, usage=True, reference_time=reference_time, source_month=self._source_month(tou_data), publish=publish)
        if month_charge is not None:
            self.update_month_data(postfix, month_charge, reference_time=reference_time, source_month=self._source_month(tou_data), publish=publish)

        # 分时电量传感器（优先用账单数据，更准确）
        self._update_tou_sensors(postfix, tou_data, bill_tou_data, reference_time=reference_time, publish=publish)

        # 应交金额传感器
        if enhanced_balance and enhanced_balance.get("amount_due") is not None:
            self.update_prepay_balance(postfix, enhanced_balance["amount_due"], reference_time=reference_time, publish=publish)

        logger = logging.info if counts["updated"] or counts["failed"] or not replay else logging.debug
        logger("国网实体检查：更新 %d，正常 %d，失败 %d",
               counts["updated"], counts["unchanged"], counts["failed"])
        return counts["failed"] == 0 and (counts["updated"] + counts["unchanged"]) > 0

    def _get_cache_file(self):
        from const import get_data_dir
        return os.path.join(get_data_dir(), 'sgcc_cache.json')

    def _cache_key(self):
        return os.path.abspath(self._get_cache_file())

    def _generation(self):
        # Caller holds _CACHE_LOCK.
        return _CACHE_GENERATIONS.get(self._cache_key(), 0)

    def _save_to_cache(self, user_id, balance, last_daily_date, last_daily_usage, yearly_charge, yearly_usage, month_charge, month_usage, tou_data=None, enhanced_balance=None, bill_tou_data=None, *, reference_time=None, last_fetched_at=None):
        cache_file = self._cache_key()
        entry = {
            "balance": balance, "last_daily_date": last_daily_date,
            "last_daily_usage": last_daily_usage, "yearly_charge": yearly_charge,
            "yearly_usage": yearly_usage, "month_charge": month_charge,
            "month_usage": month_usage,
            "timestamp": (reference_time or datetime.now()).isoformat(),
        }
        for key, value in (("tou_data", tou_data), ("enhanced_balance", enhanced_balance),
                           ("bill_tou_data", bill_tou_data)):
            if value:
                entry[key] = value
        try:
            with _CACHE_LOCK:
                try:
                    with open(cache_file, "r") as f:
                        data = json.load(f)
                except FileNotFoundError:
                    data = {}
                if not isinstance(data, dict):
                    raise ValueError("invalid cache shape")
                previous = data.get(user_id, {})
                if balance is None and isinstance(previous, dict):
                    entry['balance'] = previous.get('balance')
                    last_fetched_at = previous.get('last_fetched_at')
                if last_fetched_at is not None and entry['balance'] is not None:
                    entry['last_fetched_at'] = last_fetched_at
                data[user_id] = entry
                fd, temporary = tempfile.mkstemp(prefix=".sgcc-cache-", dir=os.path.dirname(cache_file))
                try:
                    with os.fdopen(fd, "w") as f:
                        json.dump(data, f, indent=2, allow_nan=False)
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(temporary, cache_file)
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
                generation = self._generation() + 1
                _CACHE_GENERATIONS[cache_file] = generation
                return generation
        except (OSError, ValueError, TypeError) as exc:
            # Never discard other accounts or signal a failed write as successful.
            logging.error("国网缓存保存失败（%s）；保留已有文件", type(exc).__name__)
            raise CacheWriteError("cache commit failed") from None

    @staticmethod
    def _source_month(tou_data):
        months = (tou_data or {}).get("months") or []
        values = [str(row.get("month")) for row in months
                  if isinstance(row, dict) and valid_period(row.get("month"))]
        return max(values, default=None)

    def republish(self):
        """Restore only local states; never write cache or invoke the grid collector."""
        try:
            with _CACHE_LOCK:
                with open(self._get_cache_file(), "r") as f:
                    data = json.load(f)
                generation = self._generation()
            if not isinstance(data, dict) or not data:
                raise ValueError("empty cache")
        except (OSError, ValueError):
            logging.debug("国网缓存不存在或不可读；跳过恢复")
            return False

        ignored = {s.strip() for s in os.getenv("IGNORE_USER_ID", "").split(",")}
        active = [(account, row) for account, row in data.items() if account not in ignored]
        if not active or any(not re.fullmatch(r"[0-9]{4,32}", account) for account, _ in active):
            return False
        if len({account[-4:] for account, _ in active}) != len(active):
            logging.error("缓存户号尾号冲突；停止恢复")
            return False

        complete = True
        metrics = ("balance", "last_daily_usage", "yearly_charge", "yearly_usage",
                   "month_charge", "month_usage")
        required = set(metrics) | {"last_daily_date", "timestamp"}
        allowed = required | {"tou_data", "enhanced_balance", "bill_tou_data", "last_fetched_at"}
        for account, row in active:
            try:
                if not isinstance(row, dict) or not required <= row.keys() or row.keys() - allowed:
                    raise ValueError("cache entry shape")
                reference = datetime.fromisoformat(row["timestamp"])
                if reference.tzinfo is not None:
                    reference = reference.astimezone().replace(tzinfo=None)
                if reference > datetime.now() + timedelta(minutes=5):
                    raise ValueError("cache time in future")
                values = {k: v for k, v in row.items() if k != "timestamp"}
                fetched = values.get("last_fetched_at")
                if fetched is not None:
                    try:
                        parsed = datetime.fromisoformat(fetched)
                        if parsed.tzinfo is None or parsed > datetime.now().astimezone() + timedelta(minutes=5):
                            raise ValueError("invalid fetch time")
                    except (TypeError, ValueError, OverflowError):
                        values.pop("last_fetched_at", None)
                for k in metrics:
                    if values[k] is not None:
                        values[k] = cache_number(values[k])
                        if k != "balance" and values[k] < 0:
                            raise ValueError("negative usage or charge")
                if not any(values[k] is not None for k in metrics):
                    raise ValueError("no metrics")
                for k in ("tou_data", "enhanced_balance", "bill_tou_data"):
                    if values.get(k) is not None and not isinstance(values[k], dict):
                        raise ValueError("invalid optional object")
                if not self.update_one_userid(account, **values, notify=False, replay=True,
                                              reference_time=reference, generation=generation):
                    complete = False
            except CacheChanged:
                logging.debug("缓存已更新或正在停止；结束旧快照恢复")
                return False
            except HARequestError:
                logging.debug("HA 状态恢复未完成；等待后续本地重试")
                return False
            except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
                logging.warning("跳过一个无效的国网缓存账户")
                complete = False
        return complete

    def get_sensor_state(self, sensor_name):
        headers = {
            "Content-Type": "application/json",
            "Authorization": "Bearer " + self.token,
        }
        url = self.base_url + API_PATH + sensor_name
        try:
            response = requests.get(url, headers=headers, timeout=(3, 5), allow_redirects=False)
            if response.status_code == 404:
                return None
            if response.status_code == 200:
                state = response.json()
                if isinstance(state, dict) and "state" in state:
                    return state
            raise HARequestError(f"HA GET rejected: HTTP {response.status_code}")
        except (requests.RequestException, ValueError) as exc:
            raise HARequestError("HA state request failed") from exc

    def should_update(self, sensor_name, new_state, check_attributes=None, *, volatile_reset=False):
        current = self.get_sensor_state(sensor_name)
        if not current:
            return True
        try:
            if abs(cache_number(current.get("state")) - cache_number(new_state)) > 0.001:
                return True
        except (ValueError, TypeError, OverflowError):
            return True

        attributes = current.get("attributes")
        if not isinstance(attributes, dict):
            return True
        for key, expected in (check_attributes or {}).items():
            actual = attributes.get(key)
            if key == "last_reset" and volatile_reset:
                # Monetary last_reset is not a billing period. Keep an existing valid timestamp
                # for unchanged readings, but restore it if absent or malformed.
                try:
                    datetime.strptime(str(actual), "%Y-%m-%d, %H:%M:%S")
                except (TypeError, ValueError):
                    return True
                continue
            if key == "amount_due":
                try:
                    if abs(cache_number(actual) - cache_number(expected)) > 0.001:
                        return True
                    continue
                except (ValueError, TypeError, OverflowError):
                    return True
            if key not in attributes or str(actual) != str(expected):
                return True
        return False

    def _publish_state(self, name, body, *, volatile_reset=False):
        if not self.should_update(name, body["state"], body["attributes"],
                                  volatile_reset=volatile_reset):
            return "unchanged"
        self.send_url(name, body)
        return "updated"

    def update_last_daily_usage(self, postfix: str, last_daily_date: str, sensorState: float, *, publish=None):
        sensorName = DAILY_USAGE_SENSOR_NAME + postfix

        request_body = {
            "state": sensorState,
            "unique_id": sensorName,
            "attributes": {
                "last_reset": last_daily_date,
                "unit_of_measurement": "kWh",
                "icon": "mdi:lightning-bolt",
                "device_class": "energy",
                "state_class": "measurement",
            },
        }

        (publish or self._publish_state)(sensorName, request_body)

    def update_balance(self, postfix: str, sensorState: float, enhanced_balance: dict = None, *, reference_time=None, publish=None, last_fetched_at=None):
        sensorName = BALANCE_SENSOR_NAME + postfix

        last_reset = (reference_time or datetime.now()).strftime("%Y-%m-%d, %H:%M:%S")
        attributes = {
            "last_reset": last_reset,
            "unit_of_measurement": "CNY",
            "icon": "mdi:cash",
            "device_class": "monetary",
            "state_class": "total",
        }
        if last_fetched_at is not None:
            attributes['last_fetched_at'] = last_fetched_at
        if enhanced_balance:
            if enhanced_balance.get("amount_due") is not None:
                attributes["amount_due"] = enhanced_balance["amount_due"]

        request_body = {
            "state": sensorState,
            "unique_id": sensorName,
            "attributes": attributes,
        }

        (publish or self._publish_state)(sensorName, request_body, volatile_reset=True)

    def update_month_data(self, postfix: str, sensorState: float, usage=False, *, reference_time=None, source_month=None, publish=None):
        sensorName = (
            MONTH_USAGE_SENSOR_NAME + postfix
            if usage
            else MONTH_CHARGE_SENSOR_NAME + postfix
        )
        current_date = reference_time or datetime.now()
        first_day_of_current_month = current_date.replace(day=1)
        last_day_of_previous_month = first_day_of_current_month - timedelta(days=1)
        last_reset = str(source_month) if valid_period(source_month) else last_day_of_previous_month.strftime("%Y-%m")

        request_body = {
            "state": sensorState,
            "unique_id": sensorName,
            "attributes": {
                "last_reset": last_reset,
                "unit_of_measurement": "kWh" if usage else "CNY",
                "icon": "mdi:lightning-bolt" if usage else "mdi:cash",
                "device_class": "energy" if usage else "monetary",
                "state_class": "measurement",
            },
        }

        (publish or self._publish_state)(sensorName, request_body)

    def update_yearly_data(self, postfix: str, sensorState: float, usage=False, *, reference_time=None, source_year=None, publish=None):
        sensorName = (
            YEARLY_USAGE_SENSOR_NAME + postfix
            if usage
            else YEARLY_CHARGE_SENSOR_NAME + postfix
        )
        reference = reference_time or datetime.now()
        last_reset = str(source_year) if valid_period(source_year, yearly=True) else str(reference.year - (reference.month == 1))

        request_body = {
            "state": sensorState,
            "unique_id": sensorName,
            "attributes": {
                "last_reset": last_reset,
                "unit_of_measurement": "kWh" if usage else "CNY",
                "icon": "mdi:lightning-bolt" if usage else "mdi:cash",
                "device_class": "energy" if usage else "monetary",
                "state_class": "total_increasing",
            },
        }
        (publish or self._publish_state)(sensorName, request_body)

    def _update_tou_sensors(self, postfix: str, tou_data: dict = None, bill_tou_data: dict = None, *, reference_time=None, publish=None):
        """更新月度分时电量传感器（谷/平/峰/尖）。

        优先使用账单数据（bill_tou_data），更准确；
        兜底从每日数据汇总当月值。
        """
        current_date = reference_time or datetime.now()
        first_day = current_date.replace(day=1)
        last_day_prev = first_day - timedelta(days=1)
        last_reset = last_day_prev.strftime("%Y-%m")

        tou_fields = [
            ("valley_usage", MONTH_VALLEY_SENSOR_NAME, "谷"),
            ("flat_usage", MONTH_FLAT_SENSOR_NAME, "平"),
            ("peak_usage", MONTH_PEAK_SENSOR_NAME, "峰"),
            ("tip_usage", MONTH_TIP_SENSOR_NAME, "尖"),
        ]

        # 优先：账单分时数据
        if bill_tou_data:
            if valid_period(bill_tou_data.get("month")):
                last_reset = str(bill_tou_data["month"])
            tou_values = {
                "valley_usage": bill_tou_data.get("valley_usage"),
                "flat_usage": bill_tou_data.get("flat_usage"),
                "peak_usage": bill_tou_data.get("peak_usage"),
                "tip_usage": bill_tou_data.get("tip_usage"),
            }
        elif tou_data:
            # 兜底：从 daily 数据汇总当月分时
            daily_rows = tou_data.get("daily", [])
            if daily_rows:
                current_month_prefix = current_date.strftime("%Y-%m")
                last_reset = current_month_prefix
                tou_values = {
                    "valley_usage": sum(r.get("valley_usage", 0) or 0 for r in daily_rows if str(r.get("date", "")[:7]) == current_month_prefix),
                    "flat_usage": sum(r.get("flat_usage", 0) or 0 for r in daily_rows if str(r.get("date", "")[:7]) == current_month_prefix),
                    "peak_usage": sum(r.get("peak_usage", 0) or 0 for r in daily_rows if str(r.get("date", "")[:7]) == current_month_prefix),
                    "tip_usage": sum(r.get("tip_usage", 0) or 0 for r in daily_rows if str(r.get("date", "")[:7]) == current_month_prefix),
                }
            else:
                return
        else:
            return

        for field_key, sensor_base, label in tou_fields:
            value = tou_values.get(field_key, 0)
            if not value or value <= 0:
                continue
            sensorName = sensor_base + postfix
            request_body = {
                "state": value,
                "unique_id": sensorName,
                "attributes": {
                    "last_reset": last_reset,
                    "unit_of_measurement": "kWh",
                    "icon": "mdi:lightning-bolt",
                    "device_class": "energy",
                    "state_class": "measurement",
                    "friendly_name": f"月度{label}时电量",
                },
            }
            (publish or self._publish_state)(sensorName, request_body)

    def update_prepay_balance(self, postfix: str, sensorState: float, *, reference_time=None, publish=None):
        """更新预付费余额传感器"""
        sensorName = PREPAY_BALANCE_SENSOR_NAME + postfix
        last_reset = (reference_time or datetime.now()).strftime("%Y-%m-%d, %H:%M:%S")
        request_body = {
            "state": sensorState,
            "unique_id": sensorName,
            "attributes": {
                "last_reset": last_reset,
                "unit_of_measurement": "CNY",
                "icon": "mdi:cash-check",
                "device_class": "monetary",
                "state_class": "total",
                "friendly_name": "预付费余额",
            },
        }
        (publish or self._publish_state)(sensorName, request_body, volatile_reset=True)

    def send_url(self, sensorName, request_body):
        headers = {
            "Content-Type": "application/json",
            "Authorization": "Bearer " + self.token,
        }
        url = self.base_url + API_PATH + sensorName
        try:
            response = requests.post(url, json=request_body, headers=headers, timeout=(3, 8), allow_redirects=False)
        except requests.RequestException as exc:
            raise HARequestError("HA state write failed") from exc
        if response.status_code in (400, 422):
            raise EntityRejected(f"HA rejected entity: HTTP {response.status_code}")
        if response.status_code not in (200, 201):
            raise HARequestError(f"HA POST rejected: HTTP {response.status_code}")
