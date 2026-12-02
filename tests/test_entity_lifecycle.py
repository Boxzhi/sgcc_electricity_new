import json
import os
from pathlib import Path
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "custom_components" / "luxe_sgcc_guard"))
from entity_lifecycle import EntityLifecycle, managed_ids, PREFIXES, HEARTBEAT
import policy
import test_cache_replay


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        f = test_cache_replay.ReplayTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.f = f
        self.shutdown = threading.Event()
        self.signal = Mock()
        self.recovery = Mock()
        self.life = EntityLifecycle(f.u, self.signal, self.shutdown, self.recovery)

    def test_heartbeat_recovery_only_on_connection_transition(self):
        before = self.f.cache.read_bytes()
        self.assertTrue(self.life.tick())
        first = self.f.bodies()[HEARTBEAT]
        self.assertTrue(self.life.tick())
        self.assertEqual(first, self.f.bodies()[HEARTBEAT])
        self.signal.request.assert_called_once()
        self.assertEqual(self.f.bodies()[HEARTBEAT]["state"], "online")
        self.assertEqual(len(self.life.known), 11)
        self.assertEqual(before, self.f.cache.read_bytes())

    def test_heartbeat_failure_then_success_requests_replay(self):
        self.assertTrue(self.life.tick())
        self.f.post.return_value = Mock(status_code=503)
        self.assertFalse(self.life.tick())
        self.f.post.return_value = Mock(status_code=201)
        self.assertTrue(self.life.tick())
        self.assertEqual(self.signal.request.call_count, 2)

    def test_stop_only_existing_managed_states_preserves_cache(self):
        self.f.write({"11115282": self.f.row, "22223142": self.f.row})
        self.assertTrue(self.life.tick())
        self.f.post.reset_mock()
        before = self.f.cache.read_bytes()
        rows = [
            {"entity_id":"sensor.electricity_charge_balance_5282","state":"0",
             "attributes":{"amount_due":3,"unit_of_measurement":"CNY"}},
            {"entity_id":"sensor.month_peak_usage_3142","state":"4","attributes":{}},
            {"entity_id":"sensor.last_electricity_usage_3142","state":"unavailable","attributes":{}},
            {"entity_id":"sensor.electricity_charge_balance_9999","state":"8","attributes":{}},
            {"entity_id":"sensor.other_5282","state":"8","attributes":{}},
        ]
        self.f.get.return_value = Mock(status_code=200,json=lambda:rows)
        self.assertTrue(self.life.invalidate())
        bodies = self.f.bodies()
        self.assertEqual(set(bodies), {"sensor.electricity_charge_balance_5282","sensor.month_peak_usage_3142"})
        self.assertTrue(all(b["state"]=="unavailable" for b in bodies.values()))
        self.assertNotIn("amount_due",bodies["sensor.electricity_charge_balance_5282"]["attributes"])
        self.assertEqual(before,self.f.cache.read_bytes())

    def test_shutdown_drains_recovery_before_offline(self):
        order = []
        self.recovery.stop.side_effect = lambda **kw: order.append("drain") or True
        self.life.heartbeat = lambda state: order.append(state)
        self.life.invalidate = lambda: order.append("invalidate") or True
        self.shutdown.set()
        self.life.run()
        self.assertEqual(order,["drain","offline","invalidate"])

    def test_shutdown_when_recovery_blocked_uses_guard(self):
        self.recovery.stop.return_value = False
        self.life.invalidate = Mock()
        self.shutdown.set()
        self.life.run()
        self.life.invalidate.assert_not_called()
        self.assertEqual(self.f.bodies()[HEARTBEAT]["state"],"offline")

    def test_shutdown_http_failure_not_success(self):
        self.life.refresh_ids()
        self.f.get.return_value = Mock(status_code=503)
        self.assertFalse(self.life.invalidate())

    def test_collision_rejected_and_ignored_accounts_excluded(self):
        with self.assertRaises(ValueError):
            managed_ids({"11115282":{},"22225282":{}},set())
        self.assertEqual(len(managed_ids({"11115282":{},"22225282":{}},{"22225282"})),11)

    def test_stop_then_replay_restores_same_ids(self):
        self.assertTrue(self.f.u.republish())
        original = self.f.bodies()
        self.f.post.reset_mock()
        self.life.refresh_ids()
        self.f.get.return_value = Mock(status_code=200,json=lambda:[
            {"entity_id":k,**v} for k,v in original.items()])
        self.assertTrue(self.life.invalidate())
        offline = self.f.bodies()
        self.f.post.reset_mock()
        self.f.get.side_effect = lambda url,**kw: Mock(status_code=200,json=lambda:offline[url.rsplit("/",1)[-1]])
        self.assertTrue(self.f.u.republish())
        self.assertEqual(original,self.f.bodies())


class GuardPolicyTests(unittest.TestCase):
    def test_prefix_contract_matches_addon(self):
        self.assertEqual(set(PREFIXES),set(policy.PREFIXES))
        self.assertEqual(policy.configured_ids(["5282","3142"]),
                         managed_ids({"11115282":{},"22223142":{}},set()))
        with self.assertRaises(ValueError):
            policy.configured_ids(["*"])

    def test_missing_offline_and_expired_heartbeat(self):
        now = datetime.now(timezone.utc)
        def hb(state, age):
            return SimpleNamespace(state=state,last_reported=now-timedelta(seconds=age),
                                   last_updated=now-timedelta(days=1))
        self.assertFalse(policy.online(None,now))
        self.assertFalse(policy.online(hb("offline",0),now))
        self.assertTrue(policy.online(hb("online",34),now))
        self.assertFalse(policy.online(hb("online",35),now))
        self.assertFalse(policy.online(hb("online",-1),now))

    def test_heartbeat_allowlist_excludes_unmanaged_accounts(self):
        now = datetime.now(timezone.utc)
        configured = policy.configured_ids(["5282","3142"])
        allowed = policy.configured_ids(["5282"])
        hb = SimpleNamespace(state="online", last_reported=now,
                             attributes={"managed_entities":list(allowed) + ["sensor.other_5282"]})
        self.assertEqual(policy.active_ids(hb,now,configured),allowed)
        hb.attributes = {"managed_entities":"invalid"}
        self.assertEqual(policy.active_ids(hb,now,configured),set())
        self.assertEqual(policy.active_ids(None,now,configured),set())

    def test_current_accounts_not_old_allowlist_advertised(self):
        fixture = test_cache_replay.ReplayTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        life = EntityLifecycle(fixture.u,Mock(),threading.Event(),Mock())
        fixture.write({"11115282":fixture.row,"22223142":fixture.row})
        self.assertTrue(life.tick())
        with patch.dict(os.environ,{"IGNORE_USER_ID":"22223142"}):
            self.assertTrue(life.tick())
        self.assertEqual(set(fixture.bodies()[HEARTBEAT]["attributes"]["managed_entities"]),
                         policy.configured_ids(["5282"]))
        self.assertEqual(life.known,policy.configured_ids(["5282","3142"]))

    def test_guard_keeps_metadata_and_removes_numeric_due(self):
        state = SimpleNamespace(state="12",attributes={"amount_due":7,"unit_of_measurement":"CNY","last_reset":"2026-10"})
        self.assertTrue(policy.needs_invalidation(state))
        self.assertEqual(policy.unavailable_attributes(state),{"unit_of_measurement":"CNY","last_reset":"2026-10"})
        self.assertFalse(policy.needs_invalidation(None))
        self.assertFalse(policy.needs_invalidation(SimpleNamespace(state="unavailable",attributes={})))
