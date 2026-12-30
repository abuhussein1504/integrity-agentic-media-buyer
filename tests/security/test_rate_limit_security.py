"""Rate limiting protects against abuse and cost exhaustion (T-07)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from app.security import rate_limit
from app.security.rate_limit import (
    RateLimiter,
    RateLimitResult,
    load_default_limits,
    message_limiter,
    report_limiter,
    web_limiter,
)


class _FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestRateLimiterSlidingWindow:
    def test_allows_within_limit_and_blocks_when_exceeded(self) -> None:
        clock = _FakeClock(100.0)
        limiter = RateLimiter(max_events=3, window_seconds=60.0, time_fn=clock)

        first = limiter.check("tenant_a:user_1")
        second = limiter.check("tenant_a:user_1")
        third = limiter.check("tenant_a:user_1")
        fourth = limiter.check("tenant_a:user_1")

        assert first == RateLimitResult(allowed=True, remaining=2, retry_after=0.0)
        assert second == RateLimitResult(allowed=True, remaining=1, retry_after=0.0)
        assert third == RateLimitResult(allowed=True, remaining=0, retry_after=0.0)
        assert fourth.allowed is False
        assert fourth.remaining == 0
        assert fourth.retry_after == pytest.approx(60.0)

    def test_allow_helper_returns_bool(self) -> None:
        limiter = RateLimiter(max_events=2, window_seconds=30.0, time_fn=_FakeClock())
        assert limiter.allow("client_a") is True
        assert limiter.allow("client_a") is True
        assert limiter.allow("client_a") is False

    def test_window_recovery_and_retry_after_over_time(self) -> None:
        clock = _FakeClock(10.0)
        limiter = RateLimiter(max_events=2, window_seconds=60.0, time_fn=clock)

        assert limiter.check("user_1").allowed is True
        clock.advance(20.0)
        assert limiter.check("user_1").allowed is True

        blocked = limiter.check("user_1")
        assert blocked.allowed is False
        assert blocked.remaining == 0
        assert blocked.retry_after == pytest.approx(40.0)

        # Blocked attempts must not extend the window.
        clock.advance(20.0)
        still_blocked = limiter.check("user_1")
        assert still_blocked.allowed is False
        assert still_blocked.retry_after == pytest.approx(20.0)

        # Exactly at expiry of the first event, one slot reopens.
        clock.advance(20.0)
        recovered = limiter.check("user_1")
        assert recovered == RateLimitResult(allowed=True, remaining=0, retry_after=0.0)

    def test_isolation_between_different_keys(self) -> None:
        clock = _FakeClock()
        limiter = RateLimiter(max_events=1, window_seconds=60.0, time_fn=clock)

        assert limiter.check("client_a").allowed is True
        assert limiter.check("client_a").allowed is False
        assert limiter.check("client_b").allowed is True
        assert limiter.check("user_1:search").allowed is True
        assert limiter.check("user_2:search").allowed is True

    def test_reset_single_key_and_clear_all(self) -> None:
        limiter = RateLimiter(max_events=1, window_seconds=60.0, time_fn=_FakeClock())
        assert limiter.allow("client_a") is True
        assert limiter.allow("client_b") is True
        assert limiter.allow("client_a") is False
        assert limiter.allow("client_b") is False

        limiter.reset("client_a")
        assert limiter.allow("client_a") is True
        assert limiter.allow("client_b") is False

        limiter.clear()
        assert limiter.allow("client_a") is True
        assert limiter.allow("client_b") is True

    def test_monkeypatching_module_monotonic_still_works(self, monkeypatch: pytest.MonkeyPatch) -> None:
        now = [500.0]
        monkeypatch.setattr(rate_limit.time, "monotonic", lambda: now[0])
        limiter = RateLimiter(max_events=1, window_seconds=30.0)
        assert limiter.allow("a") is True
        assert limiter.allow("a") is False
        now[0] += 30.0
        assert limiter.allow("a") is True


class TestEdgeCasesAndConcurrency:
    @pytest.mark.parametrize("max_events", [0, -1, -100])
    def test_invalid_max_events_rejected(self, max_events: int) -> None:
        with pytest.raises(ValueError, match="max_events"):
            RateLimiter(max_events=max_events)

    @pytest.mark.parametrize("window", [0, 0.0, -5.0])
    def test_invalid_window_seconds_rejected(self, window: float) -> None:
        with pytest.raises(ValueError, match="window_seconds"):
            RateLimiter(max_events=1, window_seconds=window)

    @pytest.mark.parametrize("bad_key", ["", "   ", "\t\n"])
    def test_empty_keys_fail_closed(self, bad_key: str) -> None:
        limiter = RateLimiter(max_events=5, window_seconds=60.0, time_fn=_FakeClock())
        result = limiter.check(bad_key)
        assert result == RateLimitResult(allowed=False, remaining=0, retry_after=0.0)
        assert limiter.allow(bad_key) is False

    def test_key_whitespace_is_normalized(self) -> None:
        limiter = RateLimiter(max_events=1, window_seconds=60.0, time_fn=_FakeClock())
        assert limiter.allow("client_a") is True
        assert limiter.allow("  client_a  ") is False

    def test_thread_safety_enforces_exact_cap(self) -> None:
        limiter = RateLimiter(max_events=20, window_seconds=60.0, time_fn=_FakeClock())
        allowed_count = 0
        count_lock = threading.Lock()
        barrier = threading.Barrier(10)

        def worker() -> None:
            nonlocal allowed_count
            barrier.wait()
            local_allowed = sum(1 for _ in range(10) if limiter.allow("shared"))
            with count_lock:
                allowed_count += local_allowed

        threads = [threading.Thread(target=worker) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert allowed_count == 20


class TestConfigLoadingAndSingletons:
    def test_load_default_limits_reads_yaml_file(self, tmp_path: Path) -> None:
        cfg = tmp_path / "limits.yaml"
        cfg.write_text(
            "messages_per_minute: 25\nweb_calls_per_hour: 90\nreports_per_hour: 15\n",
            encoding="utf-8",
        )
        limits = load_default_limits(cfg)
        assert limits == {
            "messages_per_minute": 25,
            "web_calls_per_hour": 90,
            "reports_per_hour": 15,
        }

    def test_load_default_limits_falls_back_when_file_missing(self, tmp_path: Path) -> None:
        limits = load_default_limits(tmp_path / "missing.yaml")
        assert limits["messages_per_minute"] > 0
        assert limits["web_calls_per_hour"] > 0
        assert limits["reports_per_hour"] > 0

    def test_default_singletons_match_configured_limits(self) -> None:
        expected = load_default_limits()
        assert message_limiter.max_events == expected["messages_per_minute"]
        assert message_limiter.window == 60.0
        assert web_limiter.max_events == expected["web_calls_per_hour"]
        assert web_limiter.window == 3600.0
        assert report_limiter.max_events == expected["reports_per_hour"]
        assert report_limiter.window == 3600.0

    def test_load_default_limits_falls_back_when_get_limits_fails(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import app.limits

        def boom() -> None:
            raise RuntimeError("config error")

        monkeypatch.setattr(app.limits, "get_limits", boom)
        limits = load_default_limits()
        assert limits["messages_per_minute"] > 0
        assert limits["web_calls_per_hour"] > 0
        assert limits["reports_per_hour"] > 0

    def test_load_default_limits_skips_comments_and_blank_lines(self, tmp_path: Path) -> None:
        cfg = tmp_path / "limits.yaml"
        cfg.write_text(
            "# comment line\n\nmalformed_no_colon\nmessages_per_minute: 12\n",
            encoding="utf-8",
        )
        limits = load_default_limits(cfg)
        assert limits["messages_per_minute"] == 12

    def test_load_default_limits_falls_back_on_invalid_int(self, tmp_path: Path) -> None:
        cfg = tmp_path / "limits.yaml"
        cfg.write_text("messages_per_minute: not_a_number\n", encoding="utf-8")
        limits = load_default_limits(cfg)
        assert limits == {
            "messages_per_minute": 10,
            "web_calls_per_hour": 30,
            "reports_per_hour": 10,
        }
