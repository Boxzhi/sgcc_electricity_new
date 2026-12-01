import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from ha_connection import (HAConnectionMonitor, RecoverySignal, ProtocolError,
                           AuthenticationError, CoreNotReady, websocket_url)


def config(state="RUNNING", success=True):
    return {"id": 1, "type": "result", "success": success, "result": {"state": state}}


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.signal = RecoverySignal()
        self.monitor = HAConnectionMonitor("http://ha.invalid:8123/", "test-token", self.signal)
        self.monitor._stop = Mock()
        self.monitor._stop.is_set.return_value = False
        self.monitor._stop.wait.side_effect = [True]

    def ws(self, *replies):
        ws = Mock()
        ws.recv.side_effect = [json.dumps(r) if isinstance(r, dict) else r for r in replies]
        return ws

    def test_url(self):
        self.assertEqual(websocket_url("http://ha.local:8123/"), "ws://ha.local:8123/api/websocket")
        self.assertEqual(websocket_url("https://ha.example/proxy/"), "wss://ha.example/proxy/api/websocket")
        self.assertEqual(websocket_url("http://[::1]:8123"), "ws://[::1]:8123/api/websocket")
        for url in ("ftp://ha", "http://user:pass@ha", "https://ha/?token=x"):
            with self.assertRaises(ValueError):
                websocket_url(url)

    def test_coalesced_recovery(self):
        self.signal.request()
        self.signal.request()
        self.assertTrue(self.signal.take())
        self.assertFalse(self.signal.take())

    def test_auth_and_readiness_signal(self):
        ws = self.ws({"type":"auth_required"}, {"type":"auth_ok"}, config())
        self.monitor._session(ws)
        sent = [json.loads(c.args[0]) for c in ws.send.call_args_list]
        self.assertEqual(sent, [{"type":"auth","access_token":"test-token"},
                                {"id":1,"type":"get_config"}])
        self.assertTrue(self.signal.take())
        self.assertFalse(self.signal.take())

    def test_not_running_no_signal(self):
        ws = self.ws({"type":"auth_required"}, {"type":"auth_ok"}, config("STARTING"))
        with self.assertRaises(CoreNotReady):
            self.monitor._session(ws)
        self.assertFalse(self.signal.take())

    def test_rejected_auth_no_signal(self):
        ws = self.ws({"type":"auth_required"}, {"type":"auth_invalid"})
        with self.assertRaises(AuthenticationError):
            self.monitor._session(ws)
        self.assertFalse(self.signal.take())

    def test_config_rejected_no_signal(self):
        ws = self.ws({"type":"auth_required"}, {"type":"auth_ok"}, config(success=False))
        with self.assertRaises(ProtocolError):
            self.monitor._session(ws)
        self.assertFalse(self.signal.take())

    def test_heartbeat(self):
        self.monitor._stop.wait.side_effect = [False, True]
        ws = self.ws({"type":"auth_required"}, {"type":"auth_ok"}, config(), {"id":2,"type":"pong"})
        self.monitor._session(ws)
        self.assertEqual(json.loads(ws.send.call_args.args[0]), {"id":2,"type":"ping"})
        self.assertTrue(self.signal.take())

    def test_bad_pong_disconnects(self):
        self.monitor._stop.wait.side_effect = [False]
        ws = self.ws({"type":"auth_required"}, {"type":"auth_ok"}, config(), {"id":3,"type":"pong"})
        with self.assertRaises(ProtocolError):
            self.monitor._session(ws)

    def test_reconnect_signals_again_and_resets_ids(self):
        self.monitor._stop.wait.side_effect = [True, True]
        for _ in range(2):
            ws = self.ws({"type":"auth_required"}, {"type":"auth_ok"}, config())
            self.monitor._session(ws)
            self.assertTrue(self.signal.take())
            self.assertEqual(json.loads(ws.send.call_args.args[0])["id"], 1)

    def test_backoff_and_close(self):
        first = self.ws({"type":"auth_required"}, {"type":"auth_invalid"})
        second = self.ws({"type":"auth_required"}, {"type":"auth_ok"}, config("STARTING"))
        self.monitor._connect = Mock(side_effect=[first, second])
        self.monitor._stop.is_set.side_effect = [False, False]
        self.monitor._stop.wait.side_effect = [False, True]
        self.monitor.run()
        self.assertEqual([c.args[0] for c in self.monitor._stop.wait.call_args_list], [60, 2])
        first.close.assert_called_once()
        second.close.assert_called_once()
        self.assertFalse(self.signal.take())

    def test_transport_backoff_capped(self):
        self.monitor._connect = Mock(side_effect=OSError("private details"))
        self.monitor._stop.is_set.side_effect = [False]*6
        self.monitor._stop.wait.side_effect = [False]*5+[True]
        self.monitor.run()
        self.assertEqual([c.args[0] for c in self.monitor._stop.wait.call_args_list], [1,2,4,8,10,10])
        self.assertFalse(self.signal.take())
