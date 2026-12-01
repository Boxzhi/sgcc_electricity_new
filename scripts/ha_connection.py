"""Authenticated HA connection monitor, with coalesced recovery signals."""
import json
import logging
import queue
import threading
from urllib.parse import urlsplit, urlunsplit

import websocket


class ProtocolError(RuntimeError):
    pass


class AuthenticationError(ProtocolError):
    pass


class CoreNotReady(ProtocolError):
    pass


def websocket_url(base):
    parsed = urlsplit(base)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment):
        raise ValueError("Invalid HA base URL")
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return urlunsplit((scheme, parsed.netloc, parsed.path.rstrip("/") + "/api/websocket", "", ""))


class RecoverySignal:
    """One pending notification is sufficient; replay checks the current cache."""
    def __init__(self):
        self._queue = queue.Queue(maxsize=1)

    def request(self):
        try:
            self._queue.put_nowait(True)
        except queue.Full:
            pass

    def take(self):
        try:
            self._queue.get_nowait()
            return True
        except queue.Empty:
            return False


class HAConnectionMonitor:
    def __init__(self, base_url, token, signal, *, connect=None, heartbeat=5,
                 timeout=4, max_backoff=10, auth_backoff=60):
        self.url = websocket_url(base_url)
        if not isinstance(token, str) or not token.strip():
            raise ValueError("HA access token required")
        self._token = token
        self._signal = signal
        self._connect = connect or websocket.create_connection
        self.heartbeat = heartbeat
        self.timeout = timeout
        self.max_backoff = max_backoff
        self.auth_backoff = auth_backoff
        self._stop = threading.Event()
        self._thread = None
        self._ready = False
        self._next_id = 0

    def start(self):
        if self._thread is not None:
            raise RuntimeError("HA monitor already started")
        self._thread = threading.Thread(target=self.run, name="ha-connection", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=self.timeout + 1)

    @staticmethod
    def _receive(ws):
        try:
            value = json.loads(ws.recv())
        except (TypeError, ValueError) as exc:
            raise ProtocolError("Invalid HA WebSocket message") from exc
        if not isinstance(value, dict):
            raise ProtocolError("Unexpected HA WebSocket message")
        return value

    @staticmethod
    def _send(ws, value):
        ws.send(json.dumps(value))

    def _authenticate(self, ws):
        if self._receive(ws).get("type") != "auth_required":
            raise ProtocolError("HA authentication handshake missing")
        self._send(ws, {"type": "auth", "access_token": self._token})
        reply = self._receive(ws)
        if reply.get("type") == "auth_invalid":
            raise AuthenticationError("HA rejected authentication")
        if reply.get("type") != "auth_ok":
            raise ProtocolError("HA authentication handshake failed")

    def _command(self, ws, command, response_type):
        self._next_id += 1
        ident = self._next_id
        self._send(ws, {"id": ident, "type": command})
        reply = self._receive(ws)
        if reply.get("id") != ident or reply.get("type") != response_type:
            raise ProtocolError("HA command response mismatch")
        return reply

    def _check_ready(self, ws):
        reply = self._command(ws, "get_config", "result")
        config = reply.get("result")
        if reply.get("success") is not True or not isinstance(config, dict):
            raise ProtocolError("HA configuration unavailable")
        if config.get("state") != "RUNNING":
            raise CoreNotReady("HA Core not running")

    def _session(self, ws):
        self._next_id = 0
        self._authenticate(ws)
        self._check_ready(ws)
        if self._stop.is_set():
            return
        self._ready = True
        logging.info("HA WebSocket 已连接且 Core 就绪；请求本地缓存恢复")
        self._signal.request()
        while not self._stop.wait(self.heartbeat):
            self._command(ws, "ping", "pong")

    def run(self):
        delay = 1
        last_failure = None
        while not self._stop.is_set():
            ws = None
            wait = delay
            try:
                ws = self._connect(self.url, timeout=self.timeout, redirect_limit=0)
                self._session(ws)
            except Exception as exc:
                # Never log handshake payloads, credentials, URLs or raw exceptions.
                category = type(exc).__name__
                if self._ready or category != last_failure:
                    logging.warning("HA WebSocket 未就绪或已断开（%s）", category)
                last_failure = category
                if self._ready:
                    delay = 1
                wait = self.auth_backoff if isinstance(exc, AuthenticationError) else delay
                delay = min(self.max_backoff, delay * 2)
            finally:
                self._ready = False
                if ws is not None:
                    try:
                        ws.close(timeout=1)
                    except Exception:
                        pass
            if self._stop.wait(wait):
                break
