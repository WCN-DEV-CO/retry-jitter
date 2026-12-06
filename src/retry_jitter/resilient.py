"""
retry_jitter.resilient
======================
The "keep the call alive" layer. Everything here builds on the plain :func:`retry_jitter.retry`
decorator and adds what a long, unattended job needs when a call hangs, is cancelled, or its
whole process dies halfway through a retry sequence:

* a total **time budget** (give up after N seconds, not only after N attempts)
* a **per-attempt timeout** (a hung call counts as a failure instead of blocking forever)
* **decorrelated jitter** (the AWS-recommended strategy that spreads retries best)
* **retry on a bad result**, not only on an exception
* **Retry-After** honouring (obey a server that says how long to wait)
* a **resumable state file** (a retry sequence that survives its own process being killed)

Pure standard library. Sync and async share one decision engine, so they cannot drift apart.
For a whole run that must survive crashed processes and cancelled tool calls, see the companion
project https://github.com/WCN-DEV-CO/selfheal, which supervises the run itself.
"""
from __future__ import annotations

import asyncio
import functools
import json
import os
import random
import threading
import time
from typing import Any, Callable, Iterable, Optional, Tuple, Type

from .core import RetryError


class BudgetExceeded(RetryError):
    """The total time budget ran out before an attempt succeeded. A RetryError, so one ``except`` catches both."""


class AttemptTimeout(Exception):
    """One attempt ran longer than ``attempt_timeout`` seconds."""


class BadResult(Exception):
    """The call returned, but ``retry_if`` said the value is not acceptable. Carries the value as ``.value``."""

    def __init__(self, value: Any):
        self.value = value
        super().__init__("unacceptable result: %r" % (value,))


# ---- delay strategies -------------------------------------------------------

def decorrelated_jitter(base: float, cap: float, previous: float, rng: Callable[[float, float], float] = random.uniform) -> float:
    """sleep = min(cap, uniform(base, previous * 3)). Each delay depends on the last one, which spreads a crowd best.

    ``previous`` is the last delay actually slept (use ``base`` for the first retry). Always within [base, cap]."""
    if base <= 0 or cap <= 0:
        return 0.0
    high = max(base, previous * 3.0)
    return min(cap, rng(base, high))


def retry_after_seconds(exc: BaseException, now: Callable[[], float] = time.time) -> Optional[float]:
    """Seconds a server asked us to wait, read from ``exc.retry_after`` or ``exc.response.headers['Retry-After']``.

    Accepts a number of seconds or an HTTP date. Returns None when absent, negative, not finite, or unparseable,
    so a hostile or broken header can never make us sleep forever (the caller also caps it at ``max_delay``)."""
    raw = getattr(exc, "retry_after", None)
    if raw is None:
        headers = getattr(getattr(exc, "response", None), "headers", None)
        try:
            raw = headers.get("Retry-After") if headers is not None else None
        except Exception:
            raw = None
    if raw is None or isinstance(raw, bool):
        return None
    try:
        secs = float(raw)
    except (TypeError, ValueError):
        try:
            from email.utils import parsedate_to_datetime
            secs = parsedate_to_datetime(str(raw)).timestamp() - now()
        except Exception:
            return None
    if secs != secs or secs in (float("inf"), float("-inf")) or secs < 0:
        return None
    return secs


# ---- resumable state --------------------------------------------------------

class RetryState:
    """A tiny JSON file recording how far a retry sequence got, so a restarted process carries on instead of starting over.

    Writes are atomic (temp file then replace). A missing, empty or corrupt file means "start fresh", never a crash."""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()

    def load(self) -> dict:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def save(self, **fields: Any) -> bool:
        with self._lock:
            data = self.load()
            data.update(fields)
            tmp = "%s.%d.%d.tmp" % (self.path, os.getpid(), threading.get_ident())
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f)
                os.replace(tmp, self.path)
                return True
            except OSError:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                return False

    def clear(self) -> None:
        try:
            os.remove(self.path)
        except OSError:
            pass


# ---- the shared decision engine --------------------------------------------

class _Plan:
    """Holds the knobs and answers one question for sync and async alike: after this failure, wait how long, or stop?"""

    def __init__(self, exc_tuple, attempts, base, factor, max_delay, jitter, budget, attempt_timeout,
                 retry_if, honour_retry_after, on_retry, state, clock, rng):
        self.exc_tuple, self.attempts, self.base, self.factor, self.max_delay = exc_tuple, attempts, base, factor, max_delay
        self.jitter, self.budget, self.attempt_timeout = jitter, budget, attempt_timeout
        self.retry_if, self.honour, self.on_retry, self.state, self.clock, self.rng = retry_if, honour_retry_after, on_retry, state, clock, rng

    def first_index(self) -> int:
        """Attempts already used by a previous process that died mid-sequence (0 when there is no state file)."""
        if self.state is None:
            return 0
        used = self.state.load().get("attempts_used", 0)
        return used if isinstance(used, int) and 0 <= used < self.attempts else 0

    def delay(self, i: int, exc: BaseException, previous: float) -> float:
        asked = retry_after_seconds(exc) if self.honour else None
        if asked is not None:
            return min(asked, self.max_delay)
        if self.jitter == "decorrelated":
            return decorrelated_jitter(self.base, self.max_delay, previous, self.rng)
        raw = min(self.base * (self.factor ** i), self.max_delay)
        return max(0.0, self.jitter(raw))

    def out_of_time(self, started: float, wait: float) -> bool:
        """True when sleeping ``wait`` more seconds would pass the total budget."""
        return self.budget is not None and (self.clock() - started) + wait > self.budget

    def record(self, used: int, exc: Optional[BaseException]) -> None:
        if self.state is not None:
            self.state.save(attempts_used=used, last_error="%s: %s" % (type(exc).__name__, exc) if exc else "", updated=self.clock())


def _check_result(plan: _Plan, value: Any) -> Any:
    if plan.retry_if is not None and plan.retry_if(value):
        raise BadResult(value)
    return value


def _run_with_timeout(func: Callable, args: tuple, kwargs: dict, seconds: Optional[float]):
    """Run a sync call; if it takes longer than ``seconds`` raise AttemptTimeout. The worker thread is a daemon, so a
    hung call cannot keep the process alive (Python cannot kill a thread, so the abandoned call may finish in the background)."""
    if seconds is None:
        return func(*args, **kwargs)
    box: dict = {}

    def target():
        try:
            box["value"] = func(*args, **kwargs)
        except BaseException as e:      # carried back to the caller thread
            box["error"] = e

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise AttemptTimeout("attempt ran longer than %ss" % seconds)
    if "error" in box:
        raise box["error"]
    return box["value"]


def resilient(
    exceptions: Type[BaseException] | Iterable[Type[BaseException]] = Exception,
    *,
    attempts: int = 5,
    base: float = 0.1,
    factor: float = 2.0,
    max_delay: float = 30.0,
    jitter: Any = "decorrelated",
    budget: Optional[float] = None,
    attempt_timeout: Optional[float] = None,
    retry_if: Optional[Callable[[Any], bool]] = None,
    honour_retry_after: bool = True,
    on_retry: Optional[Callable[[int, BaseException, float], None]] = None,
    state_file: Optional[str] = None,
    _sleep: Callable[[float], None] = time.sleep,
    _asleep: Optional[Callable[[float], Any]] = None,
    _clock: Callable[[], float] = time.monotonic,
    _rng: Callable[[float, float], float] = random.uniform,
):
    """Retry a function with backoff, a total time budget and (optionally) a resumable state file.

    Args:
        exceptions: exception type(s) that trigger a retry. Anything else propagates at once.
        attempts: total tries including the first (>= 1).
        base, factor, max_delay: backoff shape. ``max_delay`` also caps a server's Retry-After.
        jitter: ``"decorrelated"`` (default) or any ``f(delay) -> delay`` such as ``full_jitter`` / ``no_jitter``.
        budget: give up when the NEXT sleep would pass this many total seconds (raises :class:`BudgetExceeded`).
        attempt_timeout: seconds one attempt may run. Sync runs it in a daemon thread; async uses ``asyncio.wait_for``.
        retry_if: ``f(result) -> bool``. When true the result counts as a failure and is retried (:class:`BadResult`).
        honour_retry_after: obey ``exc.retry_after`` / a ``Retry-After`` header, capped at ``max_delay``.
        on_retry: ``f(attempt_index, exception, sleep_seconds)`` called before each sleep.
        state_file: JSON file recording attempts used, so a restarted process resumes the sequence. Deleted on success.

    Raises :class:`RetryError` when attempts run out, :class:`BudgetExceeded` when the budget does.
    """
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    if budget is not None and budget <= 0:
        raise ValueError("budget must be > 0")
    if attempt_timeout is not None and attempt_timeout <= 0:
        raise ValueError("attempt_timeout must be > 0")
    if not (jitter == "decorrelated" or callable(jitter)):
        raise ValueError("jitter must be 'decorrelated' or a function")
    exc_tuple = (exceptions,) if isinstance(exceptions, type) else tuple(exceptions)
    # the plan always catches our own markers too, so a timeout or a bad result is retried like any other failure
    catch = exc_tuple + (AttemptTimeout, BadResult)
    state = RetryState(state_file) if state_file else None
    plan = _Plan(exc_tuple, attempts, base, factor, max_delay, jitter, budget, attempt_timeout,
                 retry_if, honour_retry_after, on_retry, state, _clock, _rng)

    def decorator(func: Callable):
        if asyncio.iscoroutinefunction(func):
            @functools.wraps(func)
            async def awrapper(*args, **kwargs):
                started, last, prev = _clock(), None, base
                for i in range(plan.first_index(), attempts):
                    try:
                        coro = func(*args, **kwargs)
                        value = await (asyncio.wait_for(coro, attempt_timeout) if attempt_timeout else coro)
                        _check_result(plan, value)
                        if state is not None:
                            state.clear()
                        return value
                    except asyncio.TimeoutError as e:
                        if not attempt_timeout and not isinstance(e, exc_tuple):
                            raise                           # the caller's own TimeoutError that they did not ask us to retry
                        last = AttemptTimeout("attempt ran longer than %ss" % attempt_timeout) if attempt_timeout else e
                    except catch as e:                      # type: ignore[misc]
                        last = e
                    plan.record(i + 1, last)
                    if i == attempts - 1:
                        break
                    wait = plan.delay(i, last, prev)
                    if plan.out_of_time(started, wait):
                        raise BudgetExceeded(i + 1, last)
                    if on_retry:
                        on_retry(i, last, wait)
                    prev = wait or base
                    await (_asleep(wait) if _asleep else asyncio.sleep(wait))
                raise RetryError(attempts, last)            # type: ignore[arg-type]
            return awrapper

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            started, last, prev = _clock(), None, base
            for i in range(plan.first_index(), attempts):
                try:
                    value = _run_with_timeout(func, args, kwargs, attempt_timeout)
                    _check_result(plan, value)
                    if state is not None:
                        state.clear()
                    return value
                except catch as e:                          # type: ignore[misc]
                    last = e
                plan.record(i + 1, last)
                if i == attempts - 1:
                    break
                wait = plan.delay(i, last, prev)
                if plan.out_of_time(started, wait):
                    raise BudgetExceeded(i + 1, last)
                if on_retry:
                    on_retry(i, last, wait)
                prev = wait or base
                _sleep(wait)
            raise RetryError(attempts, last)                # type: ignore[arg-type]
        return wrapper

    return decorator
