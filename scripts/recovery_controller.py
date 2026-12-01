"""Bounded periodic local recovery; no network collection dependency."""
import time
import logging


class RecoveryController:
    def __init__(self, restore, *, interval=60, initial_retry=5, max_retry=60,
                 clock=time.monotonic):
        if min(interval, initial_retry, max_retry) <= 0 or initial_retry > max_retry:
            raise ValueError("Invalid recovery intervals")
        self.restore = restore
        self.interval = interval
        self.initial_retry = initial_retry
        self.max_retry = max_retry
        self.clock = clock
        self.delay = initial_retry
        self.failed = False
        self.next_due = clock() + interval

    def tick(self, *, trigger=False):
        now = self.clock()
        # An authenticated reconnect triggers immediate replay when healthy.
        # During failure, repeated signals must not bypass the current retry delay.
        if now < self.next_due and (not trigger or self.failed):
            return None
        try:
            success = self.restore() is True
        except Exception:
            logging.warning("国网实体巡检异常")
            success = False
        now = self.clock()
        if success:
            if self.failed:
                logging.info("国网实体补发恢复正常")
            self.failed = False
            self.delay = self.initial_retry
            self.next_due = now + self.interval
        else:
            if not self.failed:
                logging.warning("国网实体巡检未完成；进入本地退避重试")
            self.failed = True
            self.next_due = now + self.delay
            self.delay = min(self.max_retry, self.delay * 2)
        return success
