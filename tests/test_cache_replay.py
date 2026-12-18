"""Offline tests; no HA server or grid login."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock
from datetime import datetime
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from sensor_updator import SensorUpdator, HARequestError


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cache = Path(self.temp.name) / "sgcc_cache.json"
        env = patch.dict(os.environ, {"HASS_URL": "http://ha.invalid:8123/", "HASS_TOKEN": "test",
                                     "IGNORE_USER_ID": "", "PUSH_TYPE": "none"})
        env.start()
        self.addCleanup(env.stop)
        self.u = SensorUpdator()
        self.u._get_cache_file = lambda: str(self.cache)
        self.row = dict(balance=0, last_daily_date="2024-12-29", last_daily_usage="0",
                        yearly_charge="15.0", yearly_usage="25.0", month_charge="10.0",
                        month_usage="20.0", timestamp="2024-12-30T07:00:00")
        self.write()
        self.get = patch("sensor_updator.requests.get", return_value=Mock(status_code=404)).start()
        self.post = patch("sensor_updator.requests.post", return_value=Mock(status_code=201)).start()
        self.addCleanup(patch.stopall)

    def write(self, data=None):
        self.cache.write_text(json.dumps({"11115282": self.row} if data is None else data))

    def bodies(self):
        return {c.args[0].rsplit("/", 1)[-1]: c.kwargs["json"] for c in self.post.call_args_list}

    def test_old_cache_replayed_without_rewrite_or_notification(self):
        before = self.cache.read_bytes()
        self.u.balance_notify = Mock()
        self.assertTrue(self.u.republish())
        self.assertEqual(self.cache.read_bytes(), before)
        self.u.balance_notify.assert_not_called()
        b = self.bodies()
        self.assertEqual(len(b), 6)
        self.assertEqual(b["sensor.yearly_electricity_usage_5282"]["attributes"]["last_reset"], "2024")
        self.assertEqual(b["sensor.month_electricity_usage_5282"]["attributes"]["last_reset"], "2024-11")
        self.assertEqual(b["sensor.electricity_charge_balance_5282"]["attributes"]["last_reset"], "2024-12-30, 07:00:00")
        self.assertEqual(b["sensor.last_electricity_usage_5282"]["state"], 0)

    def test_balance_fetch_time_persisted_and_replayed(self):
        values = {k: v for k, v in self.row.items() if k != "timestamp"}
        first = "2024-12-30T07:00:00+08:00"
        second = "2024-12-30T19:00:00+08:00"
        self.u.update_one_userid("11115282", **values, last_fetched_at=first)
        self.u.update_one_userid("11115282", **values, last_fetched_at=second)
        self.u.update_one_userid("22223142", **values, last_fetched_at=first)
        self.u.update_one_userid("11115282", **{**values, "balance": None})
        rows = json.loads(self.cache.read_text())
        self.assertEqual(rows["11115282"]["last_fetched_at"], second)
        self.assertEqual(rows["22223142"]["last_fetched_at"], first)
        self.assertEqual(rows["11115282"]["balance"], 0)
        self.post.reset_mock()
        self.assertTrue(self.u.republish())
        self.assertEqual(self.bodies()["sensor.electricity_charge_balance_5282"]["attributes"]["last_fetched_at"], second)

    def test_malformed_optional_fetch_time_does_not_block_replay(self):
        for value in ("bad", "2024-12-30T07:00:00", "9999-01-01T00:00:00+00:00", {"bad": True}):
            with self.subTest(value=value):
                self.row["last_fetched_at"] = value
                self.write()
                before = self.cache.read_bytes()
                self.post.reset_mock()
                self.assertTrue(self.u.republish())
                self.assertNotIn("last_fetched_at", self.bodies()["sensor.electricity_charge_balance_5282"]["attributes"])
                self.assertEqual(self.cache.read_bytes(), before)

    def test_explicit_source_periods(self):
        self.row["tou_data"] = {"year": 2023, "months": [{"month": "2023-12"}]}
        self.row["bill_tou_data"] = {"month": "2023-12", "peak_usage": 4}
        self.write()
        self.assertTrue(self.u.republish())
        b = self.bodies()
        self.assertEqual(b["sensor.yearly_electricity_usage_5282"]["attributes"]["last_reset"], "2023")
        self.assertEqual(b["sensor.month_electricity_usage_5282"]["attributes"]["last_reset"], "2023-12")
        self.assertEqual(b["sensor.month_peak_usage_5282"]["attributes"]["last_reset"], "2023-12")

    def test_january_legacy_periods(self):
        self.row["timestamp"] = "2025-01-03T07:00:00"
        self.write()
        self.assertTrue(self.u.republish())
        b = self.bodies()
        self.assertEqual(b["sensor.yearly_electricity_usage_5282"]["attributes"]["last_reset"], "2024")
        self.assertEqual(b["sensor.month_electricity_usage_5282"]["attributes"]["last_reset"], "2024-12")

    def test_missing_and_corrupt_cache(self):
        self.cache.unlink()
        self.assertFalse(self.u.republish())
        self.cache.write_text("{")
        self.assertFalse(self.u.republish())
        self.get.assert_not_called()
        self.post.assert_not_called()

    def test_failed_get_not_missing(self):
        for code in (401, 403, 500, 503):
            self.get.return_value = Mock(status_code=code)
            self.assertFalse(self.u.republish())
        self.post.assert_not_called()

    def test_failed_post_not_success(self):
        self.post.return_value = Mock(status_code=503)
        before = self.cache.read_bytes()
        self.assertFalse(self.u.republish())
        self.assertEqual(self.cache.read_bytes(), before)

    def test_transport_error(self):
        self.get.side_effect = requests.ConnectionError()
        self.assertFalse(self.u.republish())
        self.post.assert_not_called()

    def test_ignored_account_and_collision(self):
        self.write({"11115282": self.row, "22225282": self.row})
        self.assertFalse(self.u.republish())
        self.post.assert_not_called()
        with patch.dict(os.environ, {"IGNORE_USER_ID": "22225282"}):
            self.assertTrue(self.u.republish())
        self.assertEqual(len(self.bodies()), 6)

    def test_partial_bad_account(self):
        self.write({"11115282": self.row, "22223142": {**self.row, "balance": "bad"}})
        self.assertFalse(self.u.republish())
        self.assertEqual(len(self.bodies()), 6)

    def test_unchanged_skip(self):
        self.assertTrue(self.u.republish())
        bodies = self.bodies()
        self.post.reset_mock()
        self.get.side_effect = lambda url, **kw: Mock(status_code=200, json=lambda: bodies[url.rsplit("/",1)[-1]])
        self.assertTrue(self.u.republish())
        self.post.assert_not_called()

    def test_live_write_keeps_cache_before_ha_error(self):
        self.get.return_value = Mock(status_code=503)
        values = {k: v for k, v in self.row.items() if k != "timestamp"}
        with self.assertRaises(HARequestError):
            self.u.update_one_userid("11115282", **values, reference_time=datetime(2025, 1, 2, 7))
        self.assertEqual(json.loads(self.cache.read_text())["11115282"]["timestamp"], "2025-01-02T07:00:00")


class ScheduleContractTests(unittest.TestCase):
    def test_restore_has_no_fetch_dependency(self):
        import ast
        main = Path(__file__).resolve().parents[1] / "scripts" / "main.py"
        module = ast.parse(main.read_text())
        restore = next(n for n in module.body if isinstance(n, ast.FunctionDef) and n.name == "restore_cached_states")
        self.assertEqual([a.arg for a in restore.args.args], ["updator"])
        self.assertFalse(any(isinstance(n, ast.Name) and n.id in ("run_task", "fetcher", "DataFetcher") for n in ast.walk(restore)))
        entry = next(n for n in module.body if isinstance(n, ast.FunctionDef) and n.name == "main")
        self.assertFalse(any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "run_task" for n in ast.walk(entry)))
