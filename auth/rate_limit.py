"""In-process fixed-window rate limit. One auth process per deployment."""
import threading


class RateLimiter:
    def __init__(self, limit, window_seconds, mono):
        self.limit = limit
        self.window = window_seconds
        self.mono = mono
        self._events = {}
        self._lock = threading.Lock()

    def allow(self, key):
        now = self.mono()
        with self._lock:
            kept = [t for t in self._events.get(key, ()) if now - t < self.window]
            if len(kept) >= self.limit:
                self._events[key] = kept
                return False
            kept.append(now)
            self._events[key] = kept
            return True
