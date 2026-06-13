"""
retry-jitter
============
A tiny, dependency-free retry decorator for Python with exponential backoff
and configurable jitter. Works on sync and async functions.

Why jitter? When many clients retry a failed service at the same fixed
interval, they retry *in sync* and hammer the service in waves ("thundering
herd"). Adding randomness spreads the retries out. See AWS's classic
"Exponential Backoff And Jitter" article for the math behind this.

No dependencies. Pure standard library.
"""
from __future__ import annotations

import asyncio
import functools
import random
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Iterable, Type, TypeVar

T = TypeVar("T")


class RetryError(Exception):
    """Raised when all retry attempts are exhausted.

    The original exception is available as ``.last_exception``.
    """

    def __init__(self, attempts: int, last_exception: BaseException):
        self.attempts = attempts
        self.last_exception = last_exception
        super().__init__(
            f"failed after {attempts} attempt(s): "
            f"{type(last_exception).__name__}: {last_exception}"
        )


# ---- jitter strategies -----------------------------------------------------
# Each takes the raw exponential delay and returns the delay to actually sleep.

def no_jitter(delay: float) -> float:
    """Use the full computed delay, no randomness."""
    return delay


def full_jitter(delay: float) -> float:
    """Random delay in [0, delay]. Best herd-spreading (AWS recommended)."""
    return random.uniform(0.0, delay)


def equal_jitter(delay: float) -> float:
    """Half fixed + half random: delay/2 + random[0, delay/2]."""
    half = delay / 2.0
    return half + random.uniform(0.0, half)


@dataclass
class Backoff:
    """Computes per-attempt delays: base * factor**(attempt) capped at max_delay,
    then passed through a jitter strategy.
    """
    base: float = 0.1
    factor: float = 2.0
    max_delay: float = 30.0
    jitter: Callable[[float], float] = full_jitter

    def delay_for(self, attempt: int) -> float:
        """Delay before the (attempt+1)-th try. attempt is 0-indexed."""
        raw = self.base * (self.factor ** attempt)
        raw = min(raw, self.max_delay)
        return max(0.0, self.jitter(raw))


def retry(
    exceptions: Type[BaseException] | Iterable[Type[BaseException]] = Exception,
    *,
    attempts: int = 3,
    base: float = 0.1,
    factor: float = 2.0,
    max_delay: float = 30.0,
    jitter: Callable[[float], float] = full_jitter,
    on_retry: Callable[[int, BaseException, float], None] | None = None,
    _sleep: Callable[[float], None] = time.sleep,
):
    """Decorator that retries a function with exponential backoff + jitter.

    Args:
        exceptions: exception type or tuple/iterable of types that trigger a retry.
        attempts: total number of tries (>=1). attempts=3 means 1 try + 2 retries.
        base, factor, max_delay, jitter: see :class:`Backoff`.
        on_retry: optional callback(attempt_index, exception, sleep_seconds)
                  called before each sleep. Great for logging.
        _sleep: injectable sleep, mainly for tests.

    Works on both regular and ``async def`` functions.

    Example::

        @retry((ConnectionError, TimeoutError), attempts=5, base=0.2)
        def fetch():
            ...
    """
    if attempts < 1:
        raise ValueError("attempts must be >= 1")

    if isinstance(exceptions, type):
        exc_tuple: tuple = (exceptions,)
    else:
        exc_tuple = tuple(exceptions)

    bo = Backoff(base=base, factor=factor, max_delay=max_delay, jitter=jitter)

    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        if asyncio.iscoroutinefunction(func):

            @functools.wraps(func)
            async def awrapper(*args, **kwargs):
                last: BaseException | None = None
                for i in range(attempts):
                    try:
                        return await func(*args, **kwargs)
                    except exc_tuple as e:  # type: ignore[misc]
                        last = e
                        if i == attempts - 1:
                            break
                        d = bo.delay_for(i)
                        if on_retry:
                            on_retry(i, e, d)
                        await asyncio.sleep(d)
                raise RetryError(attempts, last)  # type: ignore[arg-type]

            return awrapper  # type: ignore[return-value]

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            last: BaseException | None = None
            for i in range(attempts):
                try:
                    return func(*args, **kwargs)
                except exc_tuple as e:  # type: ignore[misc]
                    last = e
                    if i == attempts - 1:
                        break
                    d = bo.delay_for(i)
                    if on_retry:
                        on_retry(i, e, d)
                    _sleep(d)
            raise RetryError(attempts, last)  # type: ignore[arg-type]

        return wrapper

    return decorator
