import asyncio
import random
import pytest
from retry_jitter import retry, RetryError, Backoff, no_jitter, full_jitter, equal_jitter


def test_succeeds_first_try():
    calls = {"n": 0}
    @retry(ValueError, attempts=3, _sleep=lambda d: None)
    def f():
        calls["n"] += 1
        return "ok"
    assert f() == "ok"
    assert calls["n"] == 1


def test_retries_then_succeeds():
    calls = {"n": 0}
    @retry(ValueError, attempts=5, _sleep=lambda d: None)
    def f():
        calls["n"] += 1
        if calls["n"] < 3:
            raise ValueError("boom")
        return "ok"
    assert f() == "ok"
    assert calls["n"] == 3


def test_exhausts_and_raises_retryerror():
    calls = {"n": 0}
    @retry(ValueError, attempts=3, _sleep=lambda d: None)
    def f():
        calls["n"] += 1
        raise ValueError("always")
    with pytest.raises(RetryError) as ei:
        f()
    assert ei.value.attempts == 3
    assert calls["n"] == 3
    assert isinstance(ei.value.last_exception, ValueError)


def test_only_catches_specified_exceptions():
    @retry(ValueError, attempts=3, _sleep=lambda d: None)
    def f():
        raise KeyError("nope")
    with pytest.raises(KeyError):
        f()


def test_multiple_exception_types():
    calls = {"n": 0}
    @retry((ValueError, KeyError), attempts=4, _sleep=lambda d: None)
    def f():
        calls["n"] += 1
        if calls["n"] == 1:
            raise ValueError()
        if calls["n"] == 2:
            raise KeyError()
        return "done"
    assert f() == "done"
    assert calls["n"] == 3


def test_on_retry_callback():
    seen = []
    @retry(ValueError, attempts=3, _sleep=lambda d: None,
           on_retry=lambda i, e, d: seen.append((i, type(e).__name__)))
    def f():
        raise ValueError()
    with pytest.raises(RetryError):
        f()
    assert seen == [(0, "ValueError"), (1, "ValueError")]


def test_attempts_validation():
    with pytest.raises(ValueError):
        @retry(Exception, attempts=0)
        def f():
            pass


def test_backoff_exponential_growth():
    bo = Backoff(base=1.0, factor=2.0, max_delay=100.0, jitter=no_jitter)
    assert bo.delay_for(0) == 1.0
    assert bo.delay_for(1) == 2.0
    assert bo.delay_for(2) == 4.0
    assert bo.delay_for(3) == 8.0


def test_backoff_cap():
    bo = Backoff(base=1.0, factor=2.0, max_delay=5.0, jitter=no_jitter)
    assert bo.delay_for(10) == 5.0


def test_full_jitter_within_bounds():
    random.seed(42)
    bo = Backoff(base=1.0, factor=2.0, max_delay=100.0, jitter=full_jitter)
    for i in range(8):
        raw = min(1.0 * 2**i, 100.0)
        d = bo.delay_for(i)
        assert 0.0 <= d <= raw


def test_equal_jitter_within_bounds():
    random.seed(1)
    bo = Backoff(base=4.0, factor=2.0, max_delay=100.0, jitter=equal_jitter)
    for i in range(5):
        raw = min(4.0 * 2**i, 100.0)
        d = bo.delay_for(i)
        assert raw / 2.0 <= d <= raw


def test_async_retries_then_succeeds():
    calls = {"n": 0}
    @retry(ValueError, attempts=5, base=0.0, jitter=no_jitter)
    async def f():
        calls["n"] += 1
        if calls["n"] < 3:
            raise ValueError()
        return "ok"
    assert asyncio.run(f()) == "ok"
    assert calls["n"] == 3


def test_async_exhausts():
    @retry(ValueError, attempts=2, base=0.0, jitter=no_jitter)
    async def f():
        raise ValueError("x")
    with pytest.raises(RetryError):
        asyncio.run(f())


def test_preserves_function_metadata():
    @retry(Exception)
    def my_func():
        """docstring here"""
        return 1
    assert my_func.__name__ == "my_func"
    assert my_func.__doc__ == "docstring here"
