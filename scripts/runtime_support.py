"""Isolated recovery worker and conservative log redaction."""
import logging
import os
import re
import threading


class RecoveryWorker:
    def __init__(self, controller, signal, *, shutdown=None, poll=0.5):
        self.controller = controller
        self.signal = signal
        self.shutdown = shutdown if shutdown is not None else threading.Event()
        self.poll = poll
        self.thread = None

    def start(self):
        if self.thread is not None:
            raise RuntimeError("Recovery worker already started")
        self.thread = threading.Thread(target=self.run, name="sgcc-recovery", daemon=True)
        self.thread.start()

    def run(self):
        while not self.shutdown.is_set():
            self.controller.tick(trigger=self.signal.take())
            self.shutdown.wait(self.poll)

    def stop(self, timeout=20):
        self.shutdown.set()
        if self.thread is None:
            return True
        if self.thread is threading.current_thread():
            return False
        self.thread.join(timeout)
        return not self.thread.is_alive()


class RedactingFormatter(logging.Formatter):
    """Filter known configured secrets and full numeric account IDs from emitted text."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        values = [os.getenv(k, "") for k in (
            "PHONE_NUMBER", "PASSWORD", "HASS_TOKEN", "LLM_API_KEY", "PUSH_URL")]
        values.extend(os.getenv("PUSHPLUS_TOKEN", "").split(","))
        values.extend(pair.split(":", 1)[1] for pair in os.getenv("USER_NAMES", "").split(",")
                      if ":" in pair)
        self.secrets = sorted({v.strip() for v in values if v.strip()}, key=len, reverse=True)
        self.account_pattern = re.compile(r"(?<!\d)(\d{9})\d{4}(?!\d)")
        self.jwt_pattern = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")

    def format(self, record):
        message = super().format(record)
        for value in self.secrets:
            message = message.replace(value, "[REDACTED]")
        message = self.jwt_pattern.sub("[REDACTED]", message)
        message = self.account_pattern.sub("[ACCOUNT]", message)
        return message
