import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from recovery_controller import RecoveryController
from sensor_updator import SensorUpdator
import test_cache_replay


class EntityIntegrityTests(unittest.TestCase):
    def setUp(self):
        # Reuse the synthetic fixtures, without inheriting/re-running the old test cases.
        self.fixture = test_cache_replay.ReplayTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.u = self.fixture.u
        self.get, self.post = self.fixture.get, self.fixture.post
        self.fixture.write({"11115282": self.fixture.row, "22223142": self.fixture.row})
        self.assertTrue(self.u.republish())
        self.states = self.fixture.bodies()
        self.post.reset_mock()
        self.get.side_effect = lambda url, **kw: self.get_state(url)

    def get_state(self, url):
        value = self.states.get(url.rsplit("/", 1)[-1])
        return Mock(status_code=200, json=lambda: value) if value is not None else Mock(status_code=404)

    def test_one_missing_two_accounts(self):
        del self.states["sensor.yearly_electricity_usage_3142"]
        self.assertTrue(self.u.republish())
        self.assertEqual(list(self.fixture.bodies()), ["sensor.yearly_electricity_usage_3142"])

    def test_unavailable_and_bad_attributes(self):
        self.states["sensor.month_electricity_usage_3142"]["state"] = "unavailable"
        del self.states["sensor.yearly_electricity_charge_5282"]["attributes"]["unit_of_measurement"]
        self.assertTrue(self.u.republish())
        self.assertEqual(set(self.fixture.bodies()), {"sensor.month_electricity_usage_3142", "sensor.yearly_electricity_charge_5282"})

    def test_nonfinite_and_wrong_class(self):
        self.states["sensor.last_electricity_usage_5282"]["state"] = "NaN"
        self.states["sensor.yearly_electricity_usage_3142"]["attributes"]["state_class"] = "measurement"
        self.assertTrue(self.u.republish())
        self.assertEqual(set(self.fixture.bodies()), {"sensor.last_electricity_usage_5282", "sensor.yearly_electricity_usage_3142"})

    def test_noop_and_volatile_balance_timestamp(self):
        self.states["sensor.electricity_charge_balance_5282"]["attributes"]["last_reset"] = "2024-12-30, 06:00:00"
        self.assertTrue(self.u.republish())
        self.post.assert_not_called()

    def test_missing_balance_timestamp(self):
        del self.states["sensor.electricity_charge_balance_5282"]["attributes"]["last_reset"]
        self.assertTrue(self.u.republish())
        self.assertEqual(list(self.fixture.bodies()), ["sensor.electricity_charge_balance_5282"])

    def test_individual_rejection_does_not_stop_other_account(self):
        first = "sensor.electricity_charge_balance_5282"
        second = "sensor.month_electricity_charge_3142"
        del self.states[first]
        del self.states[second]
        self.post.side_effect = lambda url, **kw: Mock(status_code=422 if url.endswith(first) else 201)
        self.assertFalse(self.u.republish())
        self.assertEqual(set(self.fixture.bodies()), {first, second})

    def test_transport_failure_aborts_check(self):
        self.get.side_effect = lambda *a, **kw: Mock(status_code=503)
        self.get.reset_mock()
        self.assertFalse(self.u.republish())
        self.get.assert_called_once()
        self.post.assert_not_called()

    def test_optional_entities_not_invented(self):
        self.assertTrue(self.u.republish())
        self.post.assert_not_called()
        self.assertEqual(len(self.states), 12)

    def test_tou_and_due_repair(self):
        row = {**self.fixture.row, "bill_tou_data": {"month": "2024-11", "peak_usage": 5},
               "enhanced_balance": {"amount_due": 0}}
        self.fixture.write({"11115282": row})
        self.assertTrue(self.u.republish())
        self.assertEqual(set(self.fixture.bodies()), {"sensor.electricity_charge_balance_5282",
                                                     "sensor.month_peak_usage_5282", "sensor.prepay_balance_5282"})

    def test_changed_due_with_same_balance(self):
        self.states["sensor.electricity_charge_balance_5282"]["attributes"]["amount_due"] = 2
        self.states["sensor.prepay_balance_5282"] = {"state": 0, "attributes": {
            "last_reset":"2024-12-30, 07:00:00", "unit_of_measurement":"CNY",
            "icon":"mdi:cash-check", "device_class":"monetary", "state_class":"total",
            "friendly_name":"预付费余额"}}
        self.fixture.write({"11115282": {**self.fixture.row, "enhanced_balance":{"amount_due":0}}})
        self.assertTrue(self.u.republish())
        self.assertEqual(list(self.fixture.bodies()), ["sensor.electricity_charge_balance_5282"])


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.restore = Mock(return_value=True)
        self.c = RecoveryController(self.restore, clock=lambda: self.now)

    def tick(self, now, trigger=False):
        self.now = now
        return self.c.tick(trigger=trigger)

    def test_initial_trigger_and_periodic_check(self):
        self.assertIsNone(self.tick(0))
        self.assertTrue(self.tick(0, True))
        self.assertIsNone(self.tick(59))
        self.assertTrue(self.tick(60))
        self.assertEqual(self.restore.call_count, 2)

    def test_fallback_without_websocket(self):
        self.assertIsNone(self.tick(59))
        self.assertTrue(self.tick(60))

    def test_capped_retries_and_reset(self):
        self.restore.return_value = False
        for instant in (0,5,15,35,75,135):
            self.assertFalse(self.tick(instant, True))
        self.assertIsNone(self.tick(194, True))
        self.restore.return_value = True
        self.assertTrue(self.tick(195))
        self.assertFalse(self.c.failed)
        self.assertEqual(self.c.delay, 5)
        self.assertEqual(self.c.next_due, 255)

    def test_exception_is_retryable(self):
        self.restore.side_effect = RuntimeError("private")
        self.assertFalse(self.tick(0, True))
        self.assertEqual(self.c.next_due, 5)
        self.assertIsNone(self.tick(1, True))

    def test_clock_measured_after_completion(self):
        def restore():
            self.now += 17
            return True
        self.c.restore = restore
        self.assertTrue(self.tick(0, True))
        self.assertEqual(self.c.next_due, 77)


