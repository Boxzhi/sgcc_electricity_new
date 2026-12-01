"""Loopback HTTP + WebSocket integration, no real HA or SGCC credentials."""
import json
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from unittest.mock import patch
from websockets.sync.server import serve

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from ha_connection import HAConnectionMonitor, RecoverySignal
from recovery_controller import RecoveryController
from runtime_support import RecoveryWorker
from sensor_updator import SensorUpdator
import test_luxe_migration


class FakeHA:
    def __init__(self):
        self.lock=threading.Lock()
        self.states={}
        self.posts=[]
        self.sessions=set()
        self.ready=True
        outer=self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass

            def reply(self,status,body):
                raw=json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.headers.get("Authorization")!="Bearer fake":
                    return self.reply(401,{})
                with outer.lock:
                    state=outer.states.get(self.path.rsplit("/",1)[-1])
                self.reply(200 if state is not None else 404,state or {})

            def do_POST(self):
                if self.headers.get("Authorization")!="Bearer fake":
                    return self.reply(401,{})
                body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                name=self.path.rsplit("/",1)[-1]
                with outer.lock:
                    outer.posts.append(name)
                    outer.states[name]=body
                self.reply(201,body)

        self.http=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.ws=serve(self.handle_ws,"127.0.0.1",0)
        self.http_thread=threading.Thread(target=self.http.serve_forever,daemon=True)
        self.ws_thread=threading.Thread(target=self.ws.serve_forever,daemon=True)
        self.http_thread.start()
        self.ws_thread.start()

    def handle_ws(self,conn):
        with self.lock:
            self.sessions.add(conn)
        try:
            conn.send(json.dumps({"type":"auth_required"}))
            auth=json.loads(conn.recv())
            if auth.get("access_token")!="fake":
                conn.send(json.dumps({"type":"auth_invalid"}))
                return
            conn.send(json.dumps({"type":"auth_ok"}))
            for raw in conn:
                msg=json.loads(raw)
                if msg["type"]=="get_config":
                    with self.lock: ready=self.ready
                    reply={"id":msg["id"],"type":"result","success":True,
                           "result":{"state":"RUNNING" if ready else "STARTING"}}
                else:
                    reply={"id":msg["id"],"type":"pong"}
                conn.send(json.dumps(reply))
        except Exception:
            pass
        finally:
            with self.lock:
                self.sessions.discard(conn)

    def restart(self):
        with self.lock:
            self.states.clear()
            sessions=list(self.sessions)
        for conn in sessions:
            conn.close()

    def close(self):
        self.restart()
        self.ws.shutdown()
        self.http.shutdown()
        self.http.server_close()
        self.ws_thread.join(3)
        self.http_thread.join(3)


class LoopbackTests(unittest.TestCase):
    def test_restart_during_collection_and_partial_repair(self):
        fixture=test_luxe_migration.MigrationTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        ha=FakeHA()
        self.addCleanup(ha.close)
        with patch.dict(os.environ,{"HASS_URL":f"http://127.0.0.1:{ha.http.server_port}",
                                    "HASS_TOKEN":"fake","IGNORE_USER_ID":"","PUSH_TYPE":"none"}):
            u=SensorUpdator()
        u._get_cache_file=lambda: str(fixture.cache)
        signal=RecoverySignal()
        recovery=RecoveryController(u.republish,interval=0.3,initial_retry=0.1,max_retry=0.3)
        worker=RecoveryWorker(recovery,signal,poll=0.02)
        port=ha.ws.socket.getsockname()[1]
        monitor=HAConnectionMonitor(f"http://127.0.0.1:{port}","fake",signal,heartbeat=0.15,timeout=2)
        self.addCleanup(worker.stop)
        self.addCleanup(monitor.stop)
        raw=fixture.cache.read_bytes()
        busy=threading.Event()
        release=threading.Event()
        def collect():
            busy.set()
            release.wait(15)
        collector=threading.Thread(target=collect,daemon=True)
        collector.start()
        self.addCleanup(collector.join,2)
        self.addCleanup(release.set)
        self.assertTrue(busy.wait(1))

        def until(predicate,timeout=8):
            end=time.monotonic()+timeout
            while time.monotonic()<end:
                with ha.lock:
                    if predicate(): return
                time.sleep(0.02)
            self.fail("Loopback recovery timed out")

        worker.start()
        monitor.start()
        until(lambda:len(ha.states)==12)
        self.assertTrue(collector.is_alive())
        ha.restart()
        until(lambda:len(ha.states)==12)
        self.assertTrue(collector.is_alive())
        with ha.lock:
            ha.posts.clear()
            del ha.states["sensor.yearly_electricity_usage_3142"]
        until(lambda:len(ha.states)==12)
        with ha.lock:
            self.assertEqual(ha.posts,["sensor.yearly_electricity_usage_3142"])
        self.assertEqual(raw,fixture.cache.read_bytes())
        self.assertTrue(worker.stop())
        monitor.stop()
        release.set()
