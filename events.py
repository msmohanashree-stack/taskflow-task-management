"""Tiny in-memory pub/sub used for real-time updates over Server-Sent Events."""
import queue
import threading


class EventBroker:
    def __init__(self):
        self._subs = {}
        self._lock = threading.Lock()

    def subscribe(self, user_id):
        q = queue.Queue(maxsize=100)
        with self._lock:
            self._subs.setdefault(user_id, set()).add(q)
        return q

    def unsubscribe(self, user_id, q):
        with self._lock:
            subs = self._subs.get(user_id)
            if subs:
                subs.discard(q)
                if not subs:
                    del self._subs[user_id]

    def publish(self, user_id, event, data):
        with self._lock:
            targets = list(self._subs.get(user_id, ()))
        for q in targets:
            try:
                q.put_nowait((event, data))
            except queue.Full:
                pass  # slow client; it will resync on next event / reconnect

    def subscriber_count(self, user_id):
        with self._lock:
            return len(self._subs.get(user_id, ()))
