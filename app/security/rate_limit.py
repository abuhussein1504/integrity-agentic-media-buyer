import time
from collections import defaultdict, deque

from app.limits import get_limits


class RateLimiter:
    def __init__(self, max_events: int, window_seconds: float = 60.0) -> None:
        self.max_events = max_events
        self.window = window_seconds
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        events = self._events[key]
        while events and now - events[0] > self.window:
            events.popleft()
        if len(events) >= self.max_events:
            return False
        events.append(now)
        return True


message_limiter = RateLimiter(get_limits().messages_per_minute)
web_limiter = RateLimiter(get_limits().web_calls_per_hour, window_seconds=3600.0)
report_limiter = RateLimiter(get_limits().reports_per_hour, window_seconds=3600.0)
