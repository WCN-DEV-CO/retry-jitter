import asyncio
import json
import math
import os
import threading
import time

import pytest

from retry_jitter import (resilient, RetryError, BudgetExceeded, AttemptTimeout, BadResult, RetryState,
                          decorrelated_jitter, retry_after_seconds, no_jitter, full_jitter)


class Clock:
    """A fake monotonic clock. sleep() advances it, so a budget can be tested with zero real waiting."""
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, d):
        self.slept.append(d)
        self.t += d


def flaky(fail_times, exc=ValueError, result="ok"):
    calls = {"n": 0}

    def f(*a, **k):
        calls["n"] += 1
        if calls["n"] <= fail_times:
            raise exc("boom %d" % calls["n"])
        return result
    f.calls = calls
    return f


# ---------------------------------------------------------------- basics

def test_success_first_try_returns_value_and_no_sleep():
    c = Clock()
    f = flaky(0)
    assert resilient(ValueError, _sleep=c.sleep, _clock=c.now)(f)() == "ok"
    assert f.calls["n"] == 1 and c.slept == []


def test_retries_until_success():
    c = Clock()
    f = flaky(2)
    assert resilient(ValueError, attempts=5, _sleep=c.sleep, _clock=c.now)(f)() == "ok"
    assert f.calls["n"] == 3 and len(c.slept) == 2


def test_exhaustion_raises_retryerror_with_count_and_last():
    c = Clock()
    f = flaky(99)
    with pytest.raises(RetryError) as ei:
        resilient(ValueError, attempts=4, _sleep=c.sleep, _clock=c.now)(f)()
    assert not isinstance(ei.value, BudgetExceeded)
    assert ei.value.attempts == 4 and f.calls["n"] == 4 and len(c.slept) == 3
    assert isinstance(ei.value.last_exception, ValueError) and "boom 4" in str(ei.value.last_exception)


def test_unlisted_exception_propagates_immediately():
    c = Clock()
    f = flaky(5, exc=KeyError)
    with pytest.raises(KeyError):
        resilient(ValueError, attempts=5, _sleep=c.sleep, _clock=c.now)(f)()
    assert f.calls["n"] == 1 and c.slept == []


def test_accepts_a_tuple_and_a_list_of_exceptions():
    c = Clock()
    for exc in ((ValueError, KeyError), [ValueError, KeyError]):
        f = flaky(1, exc=KeyError)
        assert resilient(exc, _sleep=c.sleep, _clock=c.now)(f)() == "ok"


def test_arguments_and_return_value_pass_through_and_wraps_metadata():
    @resilient(ValueError, _sleep=lambda d: None)
    def add(a, b=1):
        """doc"""
        return a + b
    assert add(2, b=5) == 7 and add.__name__ == "add" and add.__doc__ == "doc"


@pytest.mark.parametrize("kw", [dict(attempts=0), dict(budget=0), dict(budget=-1), dict(attempt_timeout=0),
                                dict(attempt_timeout=-2), dict(jitter="nope"), dict(jitter=3)])
def test_bad_configuration_is_refused_up_front(kw):
    with pytest.raises(ValueError):
        resilient(ValueError, **kw)


def test_attempts_one_never_sleeps_and_raises_retryerror():
    c = Clock()
    with pytest.raises(RetryError) as ei:
        resilient(ValueError, attempts=1, _sleep=c.sleep, _clock=c.now)(flaky(9))()
    assert ei.value.attempts == 1 and c.slept == []


# ---------------------------------------------------------------- budget

def test_budget_stops_before_the_sleep_that_would_pass_it():
    c = Clock()
    f = flaky(99)
    # fixed 4s delays (no jitter, factor 1), budget 10s: sleeps at t=0->4, 4->8, then the next 4s would reach 12 > 10
    with pytest.raises(BudgetExceeded) as ei:
        resilient(ValueError, attempts=50, base=4, factor=1, max_delay=4, jitter=no_jitter, budget=10,
                  _sleep=c.sleep, _clock=c.now)(f)()
    assert f.calls["n"] == 3 and c.slept == [4, 4] and c.t == 8
    assert ei.value.attempts == 3 and isinstance(ei.value, RetryError)


def test_budget_exactly_equal_is_allowed():
    c = Clock()
    f = flaky(99)
    with pytest.raises(BudgetExceeded):
        resilient(ValueError, attempts=50, base=5, factor=1, max_delay=5, jitter=no_jitter, budget=10,
                  _sleep=c.sleep, _clock=c.now)(f)()
    assert c.slept == [5, 5] and c.t == 10          # the second sleep ends exactly at the budget and is allowed


def test_success_inside_budget_is_returned():
    c = Clock()
    f = flaky(2)
    assert resilient(ValueError, attempts=9, base=1, factor=1, max_delay=1, jitter=no_jitter, budget=100,
                     _sleep=c.sleep, _clock=c.now)(f)() == "ok"


def test_no_budget_means_attempts_alone_decide():
    c = Clock()
    f = flaky(99)
    with pytest.raises(RetryError) as ei:
        resilient(ValueError, attempts=6, base=1000, factor=1, max_delay=1000, jitter=no_jitter,
                  _sleep=c.sleep, _clock=c.now)(f)()
    assert not isinstance(ei.value, BudgetExceeded) and f.calls["n"] == 6


# ---------------------------------------------------------------- jitter strategies

def test_decorrelated_jitter_is_within_bounds_and_uses_previous():
    for prev in (0.1, 1.0, 7.5):
        for _ in range(200):
            d = decorrelated_jitter(0.1, 30.0, prev)
            assert 0.1 <= d <= min(30.0, max(0.1, prev * 3)) + 1e-9
    assert decorrelated_jitter(0.1, 30.0, 1000.0, rng=lambda lo, hi: hi) == 30.0     # capped
    assert decorrelated_jitter(0.5, 30.0, 0.01, rng=lambda lo, hi: lo) == 0.5        # never below base
    assert decorrelated_jitter(0.1, 30.0, 2.0, rng=lambda lo, hi: hi) == pytest.approx(6.0)   # previous * 3


def test_decorrelated_jitter_zero_or_negative_inputs_give_zero():
    assert decorrelated_jitter(0, 10, 1) == 0.0 and decorrelated_jitter(1, 0, 1) == 0.0
    assert decorrelated_jitter(-1, 10, 1) == 0.0


def test_default_jitter_is_decorrelated_and_chains_previous_delays():
    c = Clock()
    seen = []
    rng = lambda lo, hi: (seen.append((lo, hi)) or hi)
    with pytest.raises(RetryError):
        resilient(ValueError, attempts=4, base=1.0, max_delay=1000, _sleep=c.sleep, _clock=c.now, _rng=rng)(flaky(99))()
    assert seen == [(1.0, 3.0), (1.0, 9.0), (1.0, 27.0)] and c.slept == [3.0, 9.0, 27.0]


def test_custom_jitter_function_is_used_on_the_exponential_delay():
    c = Clock()
    with pytest.raises(RetryError):
        resilient(ValueError, attempts=4, base=1, factor=2, max_delay=100, jitter=lambda d: d / 2,
                  _sleep=c.sleep, _clock=c.now)(flaky(99))()
    assert c.slept == [0.5, 1.0, 2.0]


def test_max_delay_caps_exponential_delay():
    c = Clock()
    with pytest.raises(RetryError):
        resilient(ValueError, attempts=6, base=1, factor=10, max_delay=5, jitter=no_jitter,
                  _sleep=c.sleep, _clock=c.now)(flaky(99))()
    assert c.slept == [1, 5, 5, 5, 5]


def test_full_jitter_never_exceeds_the_raw_delay():
    c = Clock()
    with pytest.raises(RetryError):
        resilient(ValueError, attempts=8, base=1, factor=2, max_delay=4, jitter=full_jitter,
                  _sleep=c.sleep, _clock=c.now)(flaky(99))()
    assert all(0 <= d <= 4 for d in c.slept) and len(c.slept) == 7


# ---------------------------------------------------------------- retry-after

class Boom(Exception):
    def __init__(self, retry_after=None, headers=None):
        super().__init__("rate limited")
        if retry_after is not None:
            self.retry_after = retry_after
        if headers is not None:
            self.response = type("R", (), {"headers": headers})()


def test_retry_after_attribute_is_obeyed():
    c = Clock()
    n = {"i": 0}

    def f():
        n["i"] += 1
        if n["i"] == 1:
            raise Boom(retry_after=7)
        return "ok"
    assert resilient(Boom, base=0.1, max_delay=60, _sleep=c.sleep, _clock=c.now)(f)() == "ok"
    assert c.slept == [7.0]


def test_retry_after_header_is_obeyed_and_capped_at_max_delay():
    c = Clock()
    n = {"i": 0}

    def f():
        n["i"] += 1
        if n["i"] == 1:
            raise Boom(headers={"Retry-After": "9999"})
        return "ok"
    resilient(Boom, base=0.1, max_delay=20, _sleep=c.sleep, _clock=c.now)(f)()
    assert c.slept == [20.0]


def test_retry_after_can_be_switched_off():
    c = Clock()
    n = {"i": 0}

    def f():
        n["i"] += 1
        if n["i"] == 1:
            raise Boom(retry_after=500)
        return "ok"
    resilient(Boom, honour_retry_after=False, base=1, factor=1, max_delay=3, jitter=no_jitter,
              _sleep=c.sleep, _clock=c.now)(f)()
    assert c.slept == [1]


@pytest.mark.parametrize("raw", [-5, "abc", float("nan"), float("inf"), True, None, "", [3]])
def test_hostile_or_broken_retry_after_is_ignored(raw):
    e = Boom()
    e.retry_after = raw
    assert retry_after_seconds(e) is None


def test_retry_after_zero_and_numeric_string_and_http_date():
    e = Boom(retry_after=0)
    assert retry_after_seconds(e) == 0.0
    e = Boom(retry_after="12")
    assert retry_after_seconds(e) == 12.0
    from email.utils import parsedate_to_datetime
    stamp = "Wed, 21 Oct 2015 07:28:30 GMT"
    when = parsedate_to_datetime(stamp).timestamp()          # computed, not typed, so it cannot drift
    e = Boom(headers={"Retry-After": stamp})
    assert retry_after_seconds(e, now=lambda: when - 10) == pytest.approx(10.0, abs=1e-6)
    e = Boom(headers={"Retry-After": stamp})
    assert retry_after_seconds(e, now=lambda: when + 3600) is None      # a date in the past is not a wait


def test_retry_after_missing_everywhere_returns_none():
    assert retry_after_seconds(ValueError("x")) is None
    assert retry_after_seconds(Boom(headers={})) is None


# ---------------------------------------------------------------- retry on result

def test_retry_if_retries_a_bad_value_then_returns_the_good_one():
    c = Clock()
    vals = iter([None, None, "good"])
    f = lambda: next(vals)
    assert resilient(ValueError, retry_if=lambda v: v is None, _sleep=c.sleep, _clock=c.now)(f)() == "good"
    assert len(c.slept) == 2


def test_retry_if_exhausted_raises_with_badresult_attached():
    c = Clock()
    with pytest.raises(RetryError) as ei:
        resilient(ValueError, attempts=3, retry_if=lambda v: v < 10, _sleep=c.sleep, _clock=c.now)(lambda: 4)()
    assert isinstance(ei.value.last_exception, BadResult) and ei.value.last_exception.value == 4


def test_retry_if_false_returns_immediately_even_for_falsy_values():
    c = Clock()
    f = flaky(0, result=0)
    assert resilient(ValueError, retry_if=lambda v: v is None, _sleep=c.sleep, _clock=c.now)(f)() == 0
    assert f.calls["n"] == 1


# ---------------------------------------------------------------- attempt timeout (sync)

def test_a_hung_attempt_times_out_and_is_retried():
    c = Clock()
    gate = threading.Event()
    n = {"i": 0}

    def f():
        n["i"] += 1
        if n["i"] == 1:
            gate.wait(5)            # hangs far longer than the timeout
        return "ok"
    t0 = time.monotonic()
    assert resilient(ValueError, attempts=3, attempt_timeout=0.15, _sleep=c.sleep, _clock=c.now)(f)() == "ok"
    gate.set()
    assert time.monotonic() - t0 < 2.0 and n["i"] == 2


def test_attempt_timeout_exhaustion_reports_attempttimeout():
    c = Clock()
    gate = threading.Event()
    with pytest.raises(RetryError) as ei:
        resilient(ValueError, attempts=2, attempt_timeout=0.1, _sleep=c.sleep, _clock=c.now)(lambda: gate.wait(5))()
    gate.set()
    assert isinstance(ei.value.last_exception, AttemptTimeout)


def test_fast_attempt_with_a_timeout_is_unaffected_and_exceptions_still_propagate_as_listed():
    c = Clock()
    f = flaky(1)
    assert resilient(ValueError, attempt_timeout=2, _sleep=c.sleep, _clock=c.now)(f)() == "ok"
    with pytest.raises(KeyError):
        resilient(ValueError, attempt_timeout=2, _sleep=c.sleep, _clock=c.now)(flaky(3, exc=KeyError))()


# ---------------------------------------------------------------- on_retry

def test_on_retry_receives_index_exception_and_the_real_sleep():
    c = Clock()
    log = []
    with pytest.raises(RetryError):
        resilient(ValueError, attempts=3, base=1, factor=2, jitter=no_jitter, max_delay=50,
                  on_retry=lambda i, e, d: log.append((i, str(e), d)), _sleep=c.sleep, _clock=c.now)(flaky(99))()
    assert log == [(0, "boom 1", 1), (1, "boom 2", 2)] and c.slept == [1, 2]


# ---------------------------------------------------------------- resumable state

def test_state_file_records_progress_and_is_deleted_on_success(tmp_path):
    p = str(tmp_path / "s.json")
    c = Clock()
    seen = []

    def f():
        seen.append(RetryState(p).load().get("attempts_used"))
        if len(seen) < 3:
            raise ValueError("x")
        return "ok"
    assert resilient(ValueError, attempts=5, state_file=p, _sleep=c.sleep, _clock=c.now)(f)() == "ok"
    assert seen == [None, 1, 2] and not os.path.exists(p)


def test_a_restarted_process_resumes_instead_of_starting_over(tmp_path):
    p = str(tmp_path / "s.json")
    c = Clock()
    f1 = flaky(99)
    # first "process" dies after using 3 of 5 attempts: simulate by limiting with a BaseException on attempt 4
    n = {"i": 0}

    def dying():
        n["i"] += 1
        if n["i"] == 4:
            raise SystemExit("process killed")
        raise ValueError("x")
    with pytest.raises(SystemExit):
        resilient(ValueError, attempts=5, state_file=p, _sleep=c.sleep, _clock=c.now)(dying)()
    assert RetryState(p).load()["attempts_used"] == 3
    f2 = flaky(99)
    with pytest.raises(RetryError) as ei:
        resilient(ValueError, attempts=5, state_file=p, _sleep=c.sleep, _clock=c.now)(f2)()
    assert f2.calls["n"] == 2 and ei.value.attempts == 5          # only the 2 attempts left were made


def test_corrupt_or_wrong_type_state_means_start_fresh(tmp_path):
    p = tmp_path / "s.json"
    c = Clock()
    for junk in ("", "{not json", "[1,2]", '{"attempts_used": "7"}', '{"attempts_used": -2}', '{"attempts_used": 99}', '{"attempts_used": true}'):
        p.write_text(junk)
        f = flaky(0)
        assert resilient(ValueError, attempts=5, state_file=str(p), _sleep=c.sleep, _clock=c.now)(f)() == "ok"
        assert f.calls["n"] == 1


def test_state_records_the_last_error(tmp_path):
    p = str(tmp_path / "s.json")
    c = Clock()
    with pytest.raises(RetryError):
        resilient(ValueError, attempts=2, state_file=p, _sleep=c.sleep, _clock=c.now)(flaky(99))()
    d = RetryState(p).load()
    assert d["attempts_used"] == 2 and d["last_error"].startswith("ValueError: boom 2") and d["updated"] == c.t


def test_unwritable_state_path_never_breaks_the_call(tmp_path):
    p = str(tmp_path / "no" / "such" / "dir" / "s.json")
    c = Clock()
    assert resilient(ValueError, attempts=3, state_file=p, _sleep=c.sleep, _clock=c.now)(flaky(1))() == "ok"


def test_retrystate_clear_and_atomic_save(tmp_path):
    s = RetryState(str(tmp_path / "x.json"))
    assert s.load() == {} and s.save(a=1) and s.save(b=2) and s.load() == {"a": 1, "b": 2}
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".tmp")]
    s.clear(); s.clear()
    assert s.load() == {}


# ---------------------------------------------------------------- async

def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_async_retries_and_uses_the_injected_sleep():
    c = Clock()
    slept = []

    async def asleep(d):
        slept.append(d)
    n = {"i": 0}

    @resilient(ValueError, attempts=4, base=1, factor=2, jitter=no_jitter, max_delay=50, _asleep=asleep, _clock=c.now)
    async def f():
        n["i"] += 1
        if n["i"] < 3:
            raise ValueError("x")
        return "ok"
    assert run(f()) == "ok" and slept == [1, 2]


def test_async_exhaustion_budget_and_unlisted_exception():
    c = Clock()

    async def asleep(d):
        c.sleep(d)

    @resilient(ValueError, attempts=3, _asleep=asleep, _clock=c.now)
    async def bad():
        raise ValueError("x")
    with pytest.raises(RetryError) as ei:
        run(bad())
    assert ei.value.attempts == 3

    @resilient(ValueError, attempts=50, base=4, factor=1, max_delay=4, jitter=no_jitter, budget=10, _asleep=asleep, _clock=c.now)
    async def bad2():
        raise ValueError("x")
    with pytest.raises(BudgetExceeded):
        run(bad2())

    @resilient(ValueError, _asleep=asleep, _clock=c.now)
    async def other():
        raise KeyError("k")
    with pytest.raises(KeyError):
        run(other())


def test_async_attempt_timeout_retries_a_hung_call():
    c = Clock()

    async def asleep(d):
        c.sleep(d)
    n = {"i": 0}

    @resilient(ValueError, attempts=3, attempt_timeout=0.1, _asleep=asleep, _clock=c.now)
    async def f():
        n["i"] += 1
        if n["i"] == 1:
            await asyncio.sleep(5)
        return "ok"
    assert run(f()) == "ok" and n["i"] == 2


def test_async_callers_own_timeouterror_is_not_retried_unless_listed():
    c = Clock()

    async def asleep(d):
        c.sleep(d)
    n = {"i": 0}

    @resilient(ValueError, attempts=5, _asleep=asleep, _clock=c.now)
    async def f():
        n["i"] += 1
        raise asyncio.TimeoutError()
    with pytest.raises(asyncio.TimeoutError):
        run(f())
    assert n["i"] == 1
    n["i"] = 0

    @resilient(asyncio.TimeoutError, attempts=3, _asleep=asleep, _clock=c.now)
    async def g():
        n["i"] += 1
        raise asyncio.TimeoutError()
    with pytest.raises(RetryError):
        run(g())
    assert n["i"] == 3


def test_async_retry_if_retry_after_and_state(tmp_path):
    c = Clock()
    slept = []

    async def asleep(d):
        slept.append(d)
    vals = iter([None, "good"])

    @resilient(ValueError, retry_if=lambda v: v is None, _asleep=asleep, _clock=c.now)
    async def a():
        return next(vals)
    assert run(a()) == "good"
    n = {"i": 0}

    @resilient(Boom, max_delay=60, _asleep=asleep, _clock=c.now)
    async def b():
        n["i"] += 1
        if n["i"] == 1:
            raise Boom(retry_after=11)
        return "ok"
    slept.clear()
    assert run(b()) == "ok" and slept == [11.0]
    p = str(tmp_path / "s.json")
    m = {"i": 0}

    @resilient(ValueError, attempts=4, state_file=p, _asleep=asleep, _clock=c.now)
    async def d():
        m["i"] += 1
        if m["i"] < 3:
            raise ValueError("x")
        return "ok"
    assert run(d()) == "ok" and not os.path.exists(p)


def test_sync_and_async_make_the_same_decisions():
    """One engine: the same failure script gives the same sleeps in both paths."""
    script = [ValueError, ValueError, None]
    kw = dict(attempts=5, base=1, factor=2, jitter=no_jitter, max_delay=50)
    c1, sl = Clock(), []
    it = iter(script)

    def s():
        e = next(it)
        if e:
            raise e("x")
        return 1
    resilient(ValueError, _sleep=c1.sleep, _clock=c1.now, **kw)(s)()
    it2 = iter(script)

    async def asleep(d):
        sl.append(d)

    async def a():
        e = next(it2)
        if e:
            raise e("x")
        return 1
    run(resilient(ValueError, _asleep=asleep, _clock=Clock().now, **kw)(a)())
    assert c1.slept == sl == [1, 2]


def test_budget_exceeded_is_a_retryerror_subclass_and_package_exports():
    import retry_jitter
    assert issubclass(BudgetExceeded, RetryError) and retry_jitter.__version__ == "0.2.0"
    for name in retry_jitter.__all__:
        assert hasattr(retry_jitter, name)


# ---------------------------------------------------------------- survivors of the first mutation run

def test_decorrelated_jitter_never_goes_below_base_even_when_previous_is_tiny():
    for _ in range(300):
        assert decorrelated_jitter(1.0, 30.0, 0.01) >= 1.0
    seen = []
    decorrelated_jitter(1.0, 30.0, 0.01, rng=lambda lo, hi: (seen.append((lo, hi)) or lo))
    assert seen == [(1.0, 1.0)]                      # the upper bound is lifted to base, not left below it


def test_decorrelated_jitter_with_a_zero_cap_is_zero_even_when_base_is_positive():
    assert decorrelated_jitter(1.0, 0.0, 5.0) == 0.0 and decorrelated_jitter(1.0, -3.0, 5.0) == 0.0


def test_default_jitter_through_the_decorator_respects_max_delay():
    c = Clock()
    with pytest.raises(RetryError):
        resilient(ValueError, attempts=8, base=1.0, max_delay=2.5, _sleep=c.sleep, _clock=c.now,
                  _rng=lambda lo, hi: hi)(flaky(99))()
    assert c.slept and max(c.slept) == 2.5 and all(d <= 2.5 for d in c.slept)


def test_a_custom_jitter_returning_a_negative_never_makes_a_negative_sleep():
    c = Clock()
    with pytest.raises(RetryError):
        resilient(ValueError, attempts=4, base=1, factor=2, jitter=lambda d: -d, max_delay=50,
                  _sleep=c.sleep, _clock=c.now)(flaky(99))()
    assert c.slept == [0.0, 0.0, 0.0]


@pytest.mark.parametrize("junk", ['{"attempts_used": "2"}', '{"attempts_used": -2}', '{"attempts_used": 5}', '{"attempts_used": 99}', '{"attempts_used": 2.0}'])
def test_unusable_resume_values_start_from_the_first_attempt_and_run_every_attempt(tmp_path, junk):
    p = tmp_path / "s.json"
    p.write_text(junk)
    c = Clock()
    f = flaky(99)
    with pytest.raises(RetryError) as ei:
        resilient(ValueError, attempts=5, state_file=str(p), _sleep=c.sleep, _clock=c.now)(f)()
    assert f.calls["n"] == 5 and ei.value.attempts == 5


def test_resume_at_the_last_attempt_makes_exactly_one_more_attempt(tmp_path):
    p = str(tmp_path / "s.json")
    RetryState(p).save(attempts_used=4)
    c = Clock()
    f = flaky(99)
    with pytest.raises(RetryError):
        resilient(ValueError, attempts=5, state_file=p, _sleep=c.sleep, _clock=c.now)(f)()
    assert f.calls["n"] == 1 and c.slept == []


def test_the_budget_clock_starts_when_the_call_starts_not_at_zero():
    c = Clock()
    c.t = 1000.0                                     # a monotonic clock that is already far past zero
    f = flaky(99)
    with pytest.raises(BudgetExceeded):
        resilient(ValueError, attempts=50, base=4, factor=1, max_delay=4, jitter=no_jitter, budget=10,
                  _sleep=c.sleep, _clock=c.now)(f)()
    assert c.slept == [4, 4] and f.calls["n"] == 3

    async def asleep(d):
        c.sleep(d)
    c.t, g, slept0 = 5000.0, flaky(99), len(c.slept)

    async def ag():
        return g()
    ag = resilient(ValueError, attempts=50, base=4, factor=1, max_delay=4, jitter=no_jitter, budget=10,
                   _asleep=asleep, _clock=c.now)(ag)
    with pytest.raises(BudgetExceeded):
        run(ag())
    assert c.slept[slept0:] == [4, 4]


def test_async_resumes_from_the_state_file_too(tmp_path):
    p = str(tmp_path / "s.json")
    RetryState(p).save(attempts_used=3)
    c = Clock()
    g = flaky(99)

    async def asleep(d):
        c.sleep(d)

    @resilient(ValueError, attempts=5, state_file=p, _asleep=asleep, _clock=c.now)
    async def f():
        return g()
    with pytest.raises(RetryError) as ei:
        run(f())
    assert g.calls["n"] == 2 and ei.value.attempts == 5


def test_async_wrapper_keeps_name_and_doc_and_reports_the_last_error():
    c = Clock()

    async def asleep(d):
        c.sleep(d)

    @resilient(ValueError, attempts=2, _asleep=asleep, _clock=c.now)
    async def named():
        """async doc"""
        raise ValueError("the last one")
    assert named.__name__ == "named" and named.__doc__ == "async doc"
    with pytest.raises(RetryError) as ei:
        run(named())
    assert isinstance(ei.value.last_exception, ValueError) and "the last one" in str(ei.value)


def test_a_hung_attempt_does_not_keep_the_interpreter_alive():
    """The worker thread must be a daemon: a hung call times out and the process still exits promptly."""
    import subprocess, sys, textwrap
    code = textwrap.dedent('''
        import threading
        from retry_jitter import resilient, RetryError
        gate = threading.Event()
        try:
            resilient(ValueError, attempts=1, attempt_timeout=0.1)(lambda: gate.wait(60))()
        except RetryError:
            print("timed out")
    ''')
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20,
                       env=dict(os.environ, PYTHONPATH=os.path.join(os.path.dirname(__file__), "..", "src")))
    assert r.returncode == 0 and "timed out" in r.stdout and time.monotonic() - t0 < 10
