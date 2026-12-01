import json
import logging
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from ha_connection import RecoverySignal
from recovery_controller import RecoveryController
from runtime_support import RecoveryWorker, RedactingFormatter
from sensor_updator import SensorUpdator, CacheWriteError
import test_cache_replay


class RuntimeIsolationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_cache_replay.ReplayTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.u = self.fixture.u
        self.signal = RecoverySignal()
        self.collector = SensorUpdator(on_cached=self.signal.request)
        self.collector._get_cache_file = self.u._get_cache_file
        self.values = {k:v for k,v in self.fixture.row.items() if k != "timestamp"}

    def test_collector_commits_and_signals_without_ha(self):
        self.collector.update_one_userid("11115282", **{**self.values, "balance": 42})
        self.assertTrue(self.signal.take())
        self.fixture.get.assert_not_called()
        self.fixture.post.assert_not_called()
        self.assertEqual(json.loads(self.fixture.cache.read_text())["11115282"]["balance"],42)
        self.assertTrue(self.u.republish())
        self.assertEqual(self.fixture.bodies()["sensor.electricity_charge_balance_5282"]["state"],42)

    def test_concurrent_account_writes_preserve_both(self):
        barrier = threading.Barrier(3)
        errors = []
        def write(account, balance):
            try:
                barrier.wait(2)
                self.collector.update_one_userid(account, **{**self.values,"balance":balance}, notify=False)
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=write,args=(a,b)) for a,b in (("11115282",42),("22223142",99))]
        for t in threads: t.start()
        barrier.wait(2)
        for t in threads: t.join(3)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertFalse(errors)
        rows = json.loads(self.fixture.cache.read_text())
        self.assertEqual((rows["11115282"]["balance"],rows["22223142"]["balance"]),(42,99))

    def test_new_commit_aborts_remaining_old_snapshot(self):
        original = self.u._publish_state
        invoked = []
        # Commit a newer generation after the first old entity completed,
        # simulating collector progress between entity operations.
        def changed(name, body, **kwargs):
            result = original(name, body, **kwargs)
            invoked.append(name)
            if len(invoked) == 1:
                self.collector.update_one_userid("11115282", **{**self.values,"balance":42},notify=False)
            return result
        self.u._publish_state = changed
        self.assertFalse(self.u.republish())
        self.assertEqual(len(invoked),1)
        self.u._publish_state = original
        self.fixture.post.reset_mock()
        self.assertTrue(self.u.republish())
        self.assertEqual(self.fixture.bodies()["sensor.electricity_charge_balance_5282"]["state"],42)

    def test_write_failure_preserves_original_and_no_signal(self):
        original = self.fixture.cache.read_bytes()
        with patch("sensor_updator.os.replace",side_effect=OSError("private")):
            with self.assertRaises(CacheWriteError):
                self.collector.update_one_userid("11115282", **self.values)
        self.assertEqual(self.fixture.cache.read_bytes(),original)
        self.assertFalse(self.signal.take())
        self.fixture.post.assert_not_called()

    def test_corrupt_cache_not_overwritten(self):
        self.fixture.cache.write_text("{")
        with self.assertRaises(CacheWriteError):
            self.collector.update_one_userid("11115282",**self.values)
        self.assertEqual(self.fixture.cache.read_text(),"{")
        self.assertFalse(self.signal.take())

    def test_notification_dedup_and_retry_isolation(self):
        self.collector.balance_notify = Mock(side_effect=RuntimeError("private"))
        for _ in range(2):
            self.assertTrue(self.collector.update_one_userid("11115282",**self.values))
        self.collector.balance_notify.assert_called_once()
        self.collector.begin_collection()
        self.collector.update_one_userid("11115282",**self.values)
        self.assertEqual(self.collector.balance_notify.call_count,2)
        self.u.republish()
        self.assertEqual(self.collector.balance_notify.call_count,2)

    def test_shutdown_prevents_remaining_posts(self):
        stop = threading.Event()
        self.u._should_stop = stop.is_set
        stop.set()
        self.assertFalse(self.u.republish())
        self.fixture.get.assert_not_called()
        self.fixture.post.assert_not_called()

    def test_worker_runs_while_collector_busy(self):
        busy, release, repaired = threading.Event(), threading.Event(), threading.Event()
        def collect():
            busy.set()
            release.wait(4)
        collector_thread = threading.Thread(target=collect)
        collector_thread.start()
        self.addCleanup(collector_thread.join,4)
        self.addCleanup(release.set)
        self.assertTrue(busy.wait(1))
        def restore():
            repaired.set()
            return True
        worker = RecoveryWorker(RecoveryController(restore), self.signal, poll=0.01)
        worker.start()
        self.addCleanup(worker.stop)
        self.signal.request()
        self.assertTrue(repaired.wait(1))
        self.assertTrue(collector_thread.is_alive())
        self.assertTrue(worker.stop())
        release.set()

    def test_redaction_covers_config_and_full_account(self):
        with patch.dict(os.environ,{"PHONE_NUMBER":"12345678901","PASSWORD":"secret-123","HASS_TOKEN":"token-xyz","LLM_API_KEY":"key-xyz","PUSHPLUS_TOKEN":"push1,push2","USER_NAMES":"11115282:ExampleName"}):
            f = RedactingFormatter("%(message)s")
        record = logging.LogRecord("test",logging.INFO,"",1,"12345678901 secret-123 token-xyz key-xyz push2 ExampleName 1234567895282 sensor.balance_5282",(),None)
        result = f.format(record)
        for private in ("12345678901","secret-123","token-xyz","key-xyz","push2","ExampleName","1234567895282"):
            self.assertNotIn(private,result)
        self.assertIn("sensor.balance_5282",result)

    def test_scheduler_wiring_and_cleanup_contract(self):
        import ast
        root = Path(__file__).resolve().parents[1] / "scripts"
        main = ast.parse((root/"main.py").read_text())
        names = {n.id for n in ast.walk(main) if isinstance(n,ast.Name)}
        self.assertIn("RecoveryWorker",names)
        entry = next(n for n in main.body if isinstance(n,ast.FunctionDef) and n.name=="main")
        self.assertFalse(any(isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=="tick" for n in ast.walk(entry)))
        collector = ast.parse((root/"data_fetcher.py").read_text())
        cls = next(n for n in collector.body if isinstance(n,ast.ClassDef) and n.name=="DataFetcher")
        fn = next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=="fetch")
        self.assertTrue(any(isinstance(n,ast.Try) and n.finalbody for n in ast.walk(fn)))
