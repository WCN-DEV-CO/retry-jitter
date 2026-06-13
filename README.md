# retry-jitter

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE) [![Python](https://img.shields.io/badge/python-3.8%2B-blue.svg)](https://www.python.org) [![Zero dependencies](https://img.shields.io/badge/dependencies-0-brightgreen.svg)](#) [![Built by WCN](https://img.shields.io/badge/built%20by-WCN%20Development%20Co-1f6feb.svg)](https://github.com/WCN-DEV-CO)

A tiny, dependency-free **retry decorator** for Python with exponential
backoff and configurable **jitter**. Works on both sync and `async` functions.

```python
from retry_jitter import retry

@retry((ConnectionError, TimeoutError), attempts=5, base=0.2)
def fetch(url):
    ...
```

That's it. No dependencies, pure standard library.

## Why jitter?

When lots of clients retry a failing service on the *same* fixed schedule,
they retry in lockstep and slam the service in synchronized waves — the
classic **thundering herd**. Adding randomness ("jitter") spreads the retries
out over time, which recovers faster and is gentler on the thing you're
calling. (See AWS's well-known *Exponential Backoff And Jitter* writeup for
the reasoning.)

`retry-jitter` gives you exponential backoff plus three jitter strategies out
of the box.

## Install

```bash
pip install retry-jitter
```

Or just copy `src/retry_jitter/core.py` into your project — it's a single file.

## Usage

### Basic

```python
from retry_jitter import retry

@retry(ConnectionError, attempts=4)
def call_api():
    return do_request()
```

`attempts=4` means **1 initial try + up to 3 retries**. If every attempt
fails, a `RetryError` is raised with the original exception attached:

```python
from retry_jitter import retry, RetryError

@retry(ValueError, attempts=3)
def flaky():
    raise ValueError("nope")

try:
    flaky()
except RetryError as e:
    print(e.attempts)        # 3
    print(e.last_exception)  # the last ValueError
```

### Multiple exception types

```python
@retry((ConnectionError, TimeoutError, OSError), attempts=5)
def fetch():
    ...
```

Exceptions you don't list are **not** retried — they propagate immediately.

### Tuning the backoff

```python
@retry(
    Exception,
    attempts=6,
    base=0.1,       # first delay ~0.1s
    factor=2.0,     # doubles each time
    max_delay=10.0, # capped at 10s
)
def f(): ...
```

Raw delay for attempt *i* is `base * factor**i`, capped at `max_delay`, then
passed through the jitter strategy.

### Jitter strategies

```python
from retry_jitter import retry, full_jitter, equal_jitter, no_jitter

@retry(Exception, jitter=full_jitter)   # random in [0, delay]  (default)
@retry(Exception, jitter=equal_jitter)  # delay/2 + random[0, delay/2]
@retry(Exception, jitter=no_jitter)     # exact exponential, no randomness
```

### Logging each retry

```python
import logging

@retry(
    ConnectionError,
    attempts=5,
    on_retry=lambda i, exc, sleep: logging.warning(
        "attempt %d failed (%s); sleeping %.2fs", i + 1, exc, sleep
    ),
)
def fetch(): ...
```

### Async

Decorate an `async def` exactly the same way — it just works and uses
`asyncio.sleep` internally:

```python
@retry(ConnectionError, attempts=5)
async def fetch():
    ...
```

## API

| Name | What it is |
|------|-----------|
| `retry(exceptions, *, attempts, base, factor, max_delay, jitter, on_retry)` | The decorator. |
| `RetryError` | Raised when attempts are exhausted. Has `.attempts` and `.last_exception`. |
| `Backoff(base, factor, max_delay, jitter)` | The delay calculator, usable standalone. |
| `full_jitter` / `equal_jitter` / `no_jitter` | Jitter strategies. |

## Running the tests

```bash
pip install -e ".[test]"
pytest
```

## License

MIT © WCN Development Co

---

Built and maintained by **[WCN Development Co](https://github.com/WCN-DEV-CO)**.
Building something with retries at scale, or want to partner / integrate / work
with us? Open an issue — we'd love to hear from you.
