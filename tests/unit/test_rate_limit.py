from app.security import rate_limit
from app.security.rate_limit import RateLimiter


def test_allows_until_the_limit_then_blocks():
    limiter = RateLimiter(max_events=3)
    assert [limiter.allow("a") for _ in range(4)] == [True, True, True, False]


def test_each_key_has_its_own_budget():
    limiter = RateLimiter(max_events=1)
    assert limiter.allow("a") is True
    assert limiter.allow("b") is True
    assert limiter.allow("a") is False


def test_old_events_expire(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: now[0])
    limiter = RateLimiter(max_events=1, window_seconds=60)
    assert limiter.allow("a") is True
    assert limiter.allow("a") is False
    now[0] += 61
    assert limiter.allow("a") is True


def test_blocked_attempts_do_not_extend_the_block(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: now[0])
    limiter = RateLimiter(max_events=1, window_seconds=60)
    assert limiter.allow("a") is True
    now[0] = 30
    assert limiter.allow("a") is False  # blocked, not recorded
    now[0] = 61
    assert limiter.allow("a") is True
