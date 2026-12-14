"""Redis Streams consumer: at-least-once delivery, crash recovery and a dead-letter stream."""
import logging
import socket
import os
from typing import Callable

from redis import Redis
from redis.exceptions import ResponseError

from . import config

log = logging.getLogger("queue")


class Consumer:
    def __init__(self, r: Redis, stream: str, group: str, handler: Callable[[dict], None],
                 max_deliveries: int = 5, idle_ms: int = 30_000):
        self.r, self.stream, self.group, self.handler = r, stream, group, handler
        self.max_deliveries, self.idle_ms = max_deliveries, idle_ms
        self.name = f"{socket.gethostname()}-{os.getpid()}"
        try:
            r.xgroup_create(stream, group, id="0", mkstream=True)
        except ResponseError as e:
            if "BUSYGROUP" not in str(e):
                raise

    def poll(self, block_ms: int | None = 1000) -> int:
        """Retry stale messages from dead or failed consumers, then read new ones."""
        claimed = self.r.xautoclaim(self.stream, self.group, self.name, self.idle_ms, "0-0", count=50)[1]
        fresh = self.r.xreadgroup(self.group, self.name, {self.stream: ">"}, count=50,
                                  block=None if claimed else block_ms)
        messages = list(claimed) + [m for _, batch in (fresh or []) for m in batch]
        for message_id, fields in messages:
            self._handle(message_id, fields)
        return len(messages)

    def _handle(self, message_id: str, fields: dict) -> None:
        try:
            self.handler(fields)
        except Exception:
            log.exception("message %s failed", message_id)
            pending = self.r.xpending_range(self.stream, self.group, message_id, message_id, 1)
            if not pending or pending[0]["times_delivered"] < self.max_deliveries:
                return  # stays pending and is claimed again after idle_ms
            self.r.xadd(config.DEAD_STREAM, {**fields, "source": self.stream}, maxlen=1000)
        # Delete after acknowledging so XLEN measures the real backlog.
        self.r.xack(self.stream, self.group, message_id)
        self.r.xdel(self.stream, message_id)
