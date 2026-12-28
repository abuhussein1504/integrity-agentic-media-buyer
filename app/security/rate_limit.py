"""In-memory, thread-safe sliding-window rate limiters for T-07 abuse/cost control."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

LIMITS_PATH = Path(__file__).resolve().parents[2] / "config" / "limits.yaml"

_FALLBACK_LIMITS: dict[str, int] = {
    "messages_per_minute": 10,
    "web_calls_per_hour": 30,
    "reports_per_hour": 10,
}


@dataclass(frozen=True)
class RateLimitResult:
    """Structured outcome returned by :meth:`RateLimiter.check`."""

    allowed: bool
    remaining: int
    retry_after: float


def load_default_limits(path: Path | None = None) -> dict[str, int]:
    """Load default rate-limit values without crashing if optional deps/config are absent."""
    limits = dict(_FALLBACK_LIMITS)

    if path is None:
        try:
            from app.limits import get_limits

            cfg = get_limits()
            return {
                "messages_per_minute": int(cfg.messages_per_minute),
                "web_calls_per_hour": int(cfg.web_calls_per_hour),
                "reports_per_hour": int(cfg.reports_per_hour),
            }
        except Exception:
            pass

    target = path or LIMITS_PATH
    if not target.is_file():
        return limits

    try:
        for raw_line in target.read_text(encoding="utf-8").splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            key, raw_value = line.split(":", 1)
            key = key.strip()
            if key in limits:
                parsed = int(raw_value.strip().replace("_", ""))
                if parsed > 0:
                    limits[key] = parsed
    except Exception:
        return dict(_FALLBACK_LIMITS)

    return limits


class RateLimiter:
    """Thread-safe in-memory sliding-window rate limiter scoped per key."""

    def __init__(
        self,
        max_events: int,
        window_seconds: float = 60.0,
        *,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        if max_events <= 0:
            raise ValueError("max_events must be greater than 0")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be greater than 0")

        self.max_events = max_events
        self.window = float(window_seconds)
        self._time_fn = time_fn
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _now(self) -> float:
        # Look up time.monotonic dynamically when no custom clock is injected so
        # monkeypatching rate_limit.time.monotonic continues to work.
        return self._time_fn() if self._time_fn is not None else time.monotonic()

    def check(self, key: str) -> RateLimitResult:
        """Consume one slot for *key* if allowed and return a structured result.

        Empty/whitespace-only keys fail closed with ``allowed=False``.
        Blocked attempts are not recorded, so they never extend the block window.
        """
        if not isinstance(key, str) or not key.strip():
            return RateLimitResult(allowed=False, remaining=0, retry_after=0.0)

        normalized_key = key.strip()
        with self._lock:
            now = self._now()
            events = self._events[normalized_key]
            while events and now - events[0] >= self.window:
                events.popleft()

            if len(events) >= self.max_events:
                retry_after = max(0.0, self.window - (now - events[0]))
                return RateLimitResult(allowed=False, remaining=0, retry_after=retry_after)

            events.append(now)
            remaining = self.max_events - len(events)
            return RateLimitResult(allowed=True, remaining=remaining, retry_after=0.0)

    def allow(self, key: str) -> bool:
        """Return True if the event for *key* is permitted, False otherwise."""
        return self.check(key).allowed

    def reset(self, key: str | None = None) -> None:
        """Clear recorded events for *key*, or for all keys when *key* is None."""
        with self._lock:
            if key is None:
                self._events.clear()
            else:
                self._events.pop(key.strip(), None)

    def clear(self) -> None:
        """Clear recorded events for all keys."""
        self.reset()


_defaults = load_default_limits()

message_limiter = RateLimiter(_defaults["messages_per_minute"])
web_limiter = RateLimiter(_defaults["web_calls_per_hour"], window_seconds=3600.0)
report_limiter = RateLimiter(_defaults["reports_per_hour"], window_seconds=3600.0)
