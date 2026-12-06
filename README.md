# retry-jitter

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE) [![Python](https://img.shields.io/badge/python-3.8%2B-blue.svg)](https://www.python.org) [![Zero dependencies](https://img.shields.io/badge/dependencies-0-brightgreen.svg)](#) [![Built by WCN](https://img.shields.io/badge/built%20by-WCN%20Development%20Co-1f6feb.svg)](https://github.com/WCN-DEV-CO)

A tiny, dependency-free **retry decorator** for Python with exponential
backoff and configurable **jitter**, plus a [`resilient`](#keeping-a-call-alive-resilient) layer for
time budgets, per-attempt timeouts, `Retry-After` and resumable state. Works on both sync and `async` functions.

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

## Keeping a call alive: `resilient`

`retry` handles a call that fails. `resilient` handles the harder cases a long, unattended job runs into: a call that **hangs**, a server that says **wait 30 seconds**, a sequence that must **give up after a deadline**, and a process that **dies halfway through retrying**.

```python
from retry_jitter import resilient

@resilient(
    (ConnectionError, TimeoutError),
    attempts=8,
    budget=120,              # stop when the next sleep would pass 120 seconds in total
    attempt_timeout=15,      # a call that runs longer than 15 s counts as a failure
    state_file="fetch.json", # survive the process being killed mid-sequence
)
def fetch(url):
    ...
```

| Option | What it does |
|---|---|
| `budget=` | Total seconds. Raises `BudgetExceeded` (a `RetryError`) before a sleep that would pass it, so you never sleep into a deadline. |
| `attempt_timeout=` | Seconds one attempt may run. A hung call is abandoned (sync runs it in a daemon thread, async uses `asyncio.wait_for`) and retried. Python cannot kill a thread, so an abandoned sync call may finish in the background. |
| `jitter="decorrelated"` | The default. Each delay is drawn from `[base, previous * 3]`, capped at `max_delay`. Spreads a crowd of clients best. Pass `full_jitter`, `equal_jitter`, `no_jitter` or your own `f(delay)` instead. |
| `retry_if=` | `f(result) -> bool`. A returned value you do not accept (`None`, an empty page, a "pending" status) is retried like an exception and ends as `BadResult` on `RetryError.last_exception`. |
| `honour_retry_after=True` | Obey `exc.retry_after` or a `Retry-After` header (seconds or an HTTP date), capped at `max_delay`. A negative, non-numeric, `NaN` or infinite value is ignored, so a broken header cannot make you sleep forever. |
| `state_file=` | A JSON file recording attempts used. A restarted process **resumes** instead of starting over, and the file is deleted on success. A missing or corrupt file just means "start fresh". A restarted process gets a fresh `budget`. |

Sync and async share one decision engine, so they cannot drift apart. An exception you did not list still propagates at once, and your own `asyncio.TimeoutError` is not retried unless you list it.

## Which tool, for which failure?

| The failure | Use |
|---|---|
| One call fails and a retry would work | `retry` or `resilient` (this repo) |
| One call hangs, or must finish before a deadline | `resilient(attempt_timeout=, budget=)` (this repo) |
| A server rate-limits you | `resilient(honour_retry_after=True)` (this repo) |
| **The whole run dies**: the process is killed, an agent's tool call is cancelled, a step keeps failing, and nobody is there to type "keep going" | [**selfheal**](https://github.com/WCN-DEV-CO/selfheal), a worker, an observer and a healer that watch each other and resume the run |

They stack. `resilient` keeps a single call alive for seconds to minutes. `selfheal` keeps the whole job alive for hours. If your AI agent loses its place when a tool call is cancelled, you want `selfheal`.

## API

| Name | What it is |
|------|-----------|
| `retry(exceptions, *, attempts, base, factor, max_delay, jitter, on_retry)` | The decorator. |
| `RetryError` | Raised when attempts are exhausted. Has `.attempts` and `.last_exception`. |
| `Backoff(base, factor, max_delay, jitter)` | The delay calculator, usable standalone. |
| `full_jitter` / `equal_jitter` / `no_jitter` | Jitter strategies. |
| `resilient(exceptions, *, attempts, base, factor, max_delay, jitter, budget, attempt_timeout, retry_if, honour_retry_after, on_retry, state_file)` | The keep-the-call-alive decorator. |
| `BudgetExceeded` | Raised when the time budget runs out. A subclass of `RetryError`. |
| `AttemptTimeout` / `BadResult` | What `RetryError.last_exception` holds after a hung call or an unacceptable result. |
| `decorrelated_jitter(base, cap, previous)` | The decorrelated delay as a plain function. |
| `retry_after_seconds(exc)` | Reads a server's wait request from an exception, or `None`. |
| `RetryState(path)` | The atomic JSON state file, usable on its own. |

## Running the tests

```bash
pip install -e ".[test]"
pytest
```

The suite has 85 tests (14 for `retry`, 71 for `resilient`) and uses an injected clock and sleep, so nothing really waits. The `resilient` module is also mutation-checked: 73 deliberate breakages, 72 caught and 1 proven unable to change behaviour (see `MUTATION.md`).

## License

MIT © WCN Development Co

---

Built and maintained by **[WCN Development Co](https://github.com/WCN-DEV-CO)**.
Building something with retries at scale, or want to partner / integrate / work
with us? Open an issue — we'd love to hear from you.
