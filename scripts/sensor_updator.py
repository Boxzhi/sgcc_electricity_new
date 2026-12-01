import json
import logging
import os
import math
import tempfile
import re
from datetime import datetime, timedelta

import requests
from const import *


class HARequestError(RuntimeError):
    """HA unavailable or rejected a state request; never a reason to fetch SGCC."""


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

    def __init__(self):
        HASS_URL = os.getenv("HASS_URL")
        HASS_TOKEN = os.getenv("HASS_TOKEN")
        self.base_url = HASS_URL[:-1] if HASS_URL.endswith("/") else HASS_URL
        self.token = HASS_TOKEN
        self._init_balance_notify()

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


    def update_one_userid(self, user_id: str, balance: float, last_daily_date: str, last_daily_usage: float, yearly_charge: float, yearly_usage: float, month_charge: float, month_usage: float, tou_data: dict = None, enhanced_balance: dict = None, bill_tou_data: dict = None, notify=True, *, replay=False, reference_time=None):
        logging.info(f"[{user_id}] 开始更新 Home Assistant 传感器数据...")
        reference_time = reference_time or datetime.now()
        if not replay:
            self._save_to_cache(user_id, balance, last_daily_date, last_daily_usage, yearly_charge, yearly_usage, month_charge, month_usage, tou_data, enhanced_balance, bill_tou_data, reference_time=reference_time)
        postfix = f"_{user_id[-4:]}"
        if balance is not None:
            if not replay and notify and self.balance_notify is not None:
                self.balance_notify(user_id, balance)
            self.update_balance(postfix, balance, enhanced_balance, reference_time=reference_time)
        if last_daily_usage is not None:
            self.update_last_daily_usage(postfix, last_daily_date, last_daily_usage)
        if yearly_usage is not None:
            self.update_yearly_data(postfix, yearly_usage, usage=True, reference_time=reference_time, source_year=(tou_data or {}).get("year"))
        if yearly_charge is not None:
            self.update_yearly_data(postfix, yearly_charge, reference_time=reference_time, source_year=(tou_data or {}).get("year"))
        if month_usage is not None:
            self.update_month_data(postfix, month_usage, usage=True, reference_time=reference_time, source_month=self._source_month(tou_data))
        if month_charge is not None:
            self.update_month_data(postfix, month_charge, reference_time=reference_time, source_month=self._source_month(tou_data))

        # 分时电量传感器（优先用账单数据，更准确）
        self._update_tou_sensors(postfix, tou_data, bill_tou_data, reference_time=reference_time)

        # 应交金额传感器
        if enhanced_balance and enhanced_balance.get("amount_due") is not None:
            self.update_prepay_balance(postfix, enhanced_balance["amount_due"], reference_time=reference_time)

        logging.info(f"[{user_id}] Home Assistant 传感器数据更新完成!")

    def _get_cache_file(self):
        from const import get_data_dir
        return os.path.join(get_data_dir(), 'sgcc_cache.json')

    def _save_to_cache(self, user_id, balance, last_daily_date, last_daily_usage, yearly_charge, yearly_usage, month_charge, month_usage, tou_data=None, enhanced_balance=None, bill_tou_data=None, *, reference_time=None):
        cache_file = self._get_cache_file()
        abs_cache_file = os.path.abspath(cache_file)
        data = {}
        try:
            if os.path.exists(cache_file):
                with open(cache_file, 'r') as f:
                    data = json.load(f)
        except Exception as e:
            logging.warning(f"加载缓存文件失败: {e}")

        cache_entry = {
            "balance": balance,
            "last_daily_date": last_daily_date,
            "last_daily_usage": last_daily_usage,
            "yearly_charge": yearly_charge,
            "yearly_usage": yearly_usage,
            "month_charge": month_charge,
            "month_usage": month_usage,
            "timestamp": (reference_time or datetime.now()).isoformat()
        }

        if tou_data:
            cache_entry["tou_data"] = tou_data
        if enhanced_balance:
            cache_entry["enhanced_balance"] = enhanced_balance
        if bill_tou_data:
            cache_entry["bill_tou_data"] = bill_tou_data

        data[user_id] = cache_entry

        try:
            fd, temporary = tempfile.mkstemp(prefix=".sgcc-cache-", dir=os.path.dirname(abs_cache_file))
            try:
                with os.fdopen(fd, "w") as f:
                    json.dump(data, f, indent=2, allow_nan=False)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(temporary, abs_cache_file)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            logging.debug("已原子保存国网缓存")
        except Exception as e:
            logging.error(f"保存缓存文件失败 {abs_cache_file}: {e}")

    @staticmethod
    def _source_month(tou_data):
        months = (tou_data or {}).get("months") or []
        values = [str(row.get("month")) for row in months
                  if isinstance(row, dict) and valid_period(row.get("month"))]
        return max(values, default=None)

    def republish(self):
        """Restore only local states; never write cache or invoke the grid collector."""
        try:
            with open(self._get_cache_file(), "r") as f:
                data = json.load(f)
            if not isinstance(data, dict) or not data:
                raise ValueError("empty cache")
        except (OSError, ValueError):
            logging.warning("国网缓存不存在或不可读；跳过恢复")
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
        allowed = required | {"tou_data", "enhanced_balance", "bill_tou_data"}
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
                self.update_one_userid(account, **values, notify=False, replay=True,
                                       reference_time=reference)
            except HARequestError:
                logging.warning("HA 状态恢复未完成；等待后续本地重试")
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
            response = requests.get(url, headers=headers, timeout=10)
            if response.status_code == 404:
                return None
            if response.status_code == 200:
                state = response.json()
                if isinstance(state, dict) and "state" in state:
                    return state
            raise HARequestError(f"HA GET rejected: HTTP {response.status_code}")
        except (requests.RequestException, ValueError) as exc:
            raise HARequestError("HA state request failed") from exc

    def should_update(self, sensor_name, new_state, check_attributes=None):
        current_state_obj = self.get_sensor_state(sensor_name)
        if not current_state_obj:
            return True

        # 检查状态
        try:
            current_state = current_state_obj.get('state')
            if current_state in ['unknown', 'unavailable', None]:
                return True

            curr_val = float(current_state)
            new_val = float(new_state)
            if abs(curr_val - new_val) > 0.001:
                return True
        except (ValueError, TypeError):
            # 如果无法作为浮点数比较，则假定不同
            return True

        # 如需则检查属性
        if check_attributes:
            curr_attrs = current_state_obj.get('attributes', {})
            for k, v in check_attributes.items():
                # 转换为字符串进行比较以避免类型不匹配
                if str(curr_attrs.get(k)) != str(v):
                    return True

        return False

    def update_last_daily_usage(self, postfix: str, last_daily_date: str, sensorState: float):
        sensorName = DAILY_USAGE_SENSOR_NAME + postfix

        if not self.should_update(sensorName, sensorState, {"last_reset": last_daily_date}):
             logging.info(f"跳过 {sensorName} 的更新，状态相同。")
             return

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

        self.send_url(sensorName, request_body)
        logging.info(f"Home Assistant 传感器 {sensorName} 状态已更新: {sensorState} kWh")

    def update_balance(self, postfix: str, sensorState: float, enhanced_balance: dict = None, *, reference_time=None):
        sensorName = BALANCE_SENSOR_NAME + postfix
        expected = {}
        if enhanced_balance and enhanced_balance.get("amount_due") is not None:
            expected["amount_due"] = enhanced_balance["amount_due"]

        if not self.should_update(sensorName, sensorState, expected):
             logging.info(f"跳过 {sensorName} 的更新，状态相同。")
             return

        last_reset = (reference_time or datetime.now()).strftime("%Y-%m-%d, %H:%M:%S")
        attributes = {
            "last_reset": last_reset,
            "unit_of_measurement": "CNY",
            "icon": "mdi:cash",
            "device_class": "monetary",
            "state_class": "total",
        }
        if enhanced_balance:
            if enhanced_balance.get("amount_due") is not None:
                attributes["amount_due"] = enhanced_balance["amount_due"]

        request_body = {
            "state": sensorState,
            "unique_id": sensorName,
            "attributes": attributes,
        }

        self.send_url(sensorName, request_body)
        logging.info(f"Home Assistant 传感器 {sensorName} 状态已更新: {sensorState} CNY")

    def update_month_data(self, postfix: str, sensorState: float, usage=False, *, reference_time=None, source_month=None):
        sensorName = (
            MONTH_USAGE_SENSOR_NAME + postfix
            if usage
            else MONTH_CHARGE_SENSOR_NAME + postfix
        )
        current_date = reference_time or datetime.now()
        first_day_of_current_month = current_date.replace(day=1)
        last_day_of_previous_month = first_day_of_current_month - timedelta(days=1)
        last_reset = str(source_month) if valid_period(source_month) else last_day_of_previous_month.strftime("%Y-%m")

        if not self.should_update(sensorName, sensorState, {"last_reset": last_reset}):
             logging.info(f"跳过 {sensorName} 的更新，状态相同。")
             return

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

        self.send_url(sensorName, request_body)
        logging.info(f"Home Assistant 传感器 {sensorName} 状态已更新: {sensorState} {'kWh' if usage else 'CNY'}")

    def update_yearly_data(self, postfix: str, sensorState: float, usage=False, *, reference_time=None, source_year=None):
        sensorName = (
            YEARLY_USAGE_SENSOR_NAME + postfix
            if usage
            else YEARLY_CHARGE_SENSOR_NAME + postfix
        )
        reference = reference_time or datetime.now()
        last_reset = str(source_year) if valid_period(source_year, yearly=True) else str(reference.year - (reference.month == 1))

        if not self.should_update(sensorName, sensorState, {"last_reset": last_reset}):
             logging.info(f"跳过 {sensorName} 的更新，状态相同。")
             return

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
        self.send_url(sensorName, request_body)
        logging.info(f"Home Assistant 传感器 {sensorName} 状态已更新: {sensorState} {'kWh' if usage else 'CNY'}")

    def _update_tou_sensors(self, postfix: str, tou_data: dict = None, bill_tou_data: dict = None, *, reference_time=None):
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
            if not self.should_update(sensorName, value, {"last_reset": last_reset}):
                logging.info(f"跳过 {sensorName} 的更新，状态相同。")
                continue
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
            self.send_url(sensorName, request_body)
            logging.info(f"Home Assistant 传感器 {sensorName} 状态已更新: {value} kWh ({label})")

    def update_prepay_balance(self, postfix: str, sensorState: float, *, reference_time=None):
        """更新预付费余额传感器"""
        sensorName = PREPAY_BALANCE_SENSOR_NAME + postfix
        if not self.should_update(sensorName, sensorState):
            logging.info(f"跳过 {sensorName} 的更新，状态相同。")
            return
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
        self.send_url(sensorName, request_body)
        logging.info(f"Home Assistant 传感器 {sensorName} 状态已更新: {sensorState} CNY")

    def send_url(self, sensorName, request_body):
        headers = {
            "Content-Type": "application/json",
            "Authorization": "Bearer " + self.token,
        }
        url = self.base_url + API_PATH + sensorName
        try:
            response = requests.post(url, json=request_body, headers=headers, timeout=15)
        except requests.RequestException as exc:
            raise HARequestError("HA state write failed") from exc
        if response.status_code not in (200, 201):
            raise HARequestError(f"HA POST rejected: HTTP {response.status_code}")
