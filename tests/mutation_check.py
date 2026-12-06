"""Mutation check for retry_jitter/resilient.py.

Run: python tests/mutation_check.py   (needs pytest). It breaks the code on purpose in 73 ways and requires the test
suite to FAIL each time. Every anchor must match exactly once or it refuses to run. The file is restored in a finally."""
import os, subprocess, sys, shutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
F = os.path.join(ROOT, "src/retry_jitter/resilient.py")
good = open(F).read(); keep = F + ".good"; shutil.copy(F, keep)
M = [
# decorrelated jitter
("dj: no cap", "return min(cap, rng(base, high))", "return rng(base, high)"),
("dj: no floor", "high = max(base, previous * 3.0)", "high = previous * 3.0"),
("dj: ignores previous", "high = max(base, previous * 3.0)", "high = max(base, base * 3.0)"),
("dj: factor 2", "high = max(base, previous * 3.0)", "high = max(base, previous * 2.0)"),
("dj: zero guard lost", "if base <= 0 or cap <= 0:\n        return 0.0", "if False:\n        return 0.0"),
("dj: guard base only", "if base <= 0 or cap <= 0:", "if base <= 0:"),
# retry-after parsing
("ra: negative allowed", "or secs < 0:\n        return None", "or secs < -1e18:\n        return None"),
("ra: nan allowed", "if secs != secs or secs in", "if secs in"),
("ra: inf allowed", "secs in (float(\"inf\"), float(\"-inf\")) or secs < 0", "secs < 0"),
("ra: bool allowed", "if raw is None or isinstance(raw, bool):", "if raw is None:"),
("ra: header ignored", "raw = headers.get(\"Retry-After\") if headers is not None else None", "raw = None"),
("ra: attr ignored", "raw = getattr(exc, \"retry_after\", None)", "raw = None"),
("ra: date not parsed", "secs = parsedate_to_datetime(str(raw)).timestamp() - now()", "return None"),
("ra: date sign", "secs = parsedate_to_datetime(str(raw)).timestamp() - now()", "secs = now() - parsedate_to_datetime(str(raw)).timestamp()"),
# state
("st: load not dict", "return data if isinstance(data, dict) else {}", "return data"),
("st: not atomic", "os.replace(tmp, self.path)", "pass"),
("st: save no merge", "data = self.load()\n            data.update(fields)", "data = dict(fields)"),
("st: no clear on success", "                        if state is not None:\n                            state.clear()\n                        return value\n                    except asyncio", "                        return value\n                    except asyncio"),
("st: sync no clear", "                    if state is not None:\n                        state.clear()\n                    return value\n                except catch", "                    return value\n                except catch"),
("st: resume ignored", "        if self.state is None:\n            return 0\n        used", "        return 0\n        used"),
("st: resume off by one", "return used if isinstance(used, int) and 0 <= used < self.attempts else 0", "return used + 1 if isinstance(used, int) and 0 <= used < self.attempts else 0"),
("st: resume accepts str", "return used if isinstance(used, int) and 0 <= used < self.attempts else 0", "return int(used) if str(used).lstrip('-').isdigit() and 0 <= int(used) < self.attempts else 0"),
("st: resume accepts negative", "isinstance(used, int) and 0 <= used < self.attempts", "isinstance(used, int) and used < self.attempts"),
("st: resume accepts >= attempts", "isinstance(used, int) and 0 <= used < self.attempts", "isinstance(used, int) and 0 <= used"),
("st: record lost", "    def record(self, used: int, exc: Optional[BaseException]) -> None:\n        if self.state is not None:", "    def record(self, used: int, exc: Optional[BaseException]) -> None:\n        if False:"),
("st: record wrong count", "self.state.save(attempts_used=used,", "self.state.save(attempts_used=used - 1,"),
("st: error text lost", "last_error=\"%s: %s\" % (type(exc).__name__, exc) if exc else \"\"", "last_error=\"\""),
# budget
("bg: >= instead of >", "(self.clock() - started) + wait > self.budget", "(self.clock() - started) + wait >= self.budget"),
("bg: ignores wait", "(self.clock() - started) + wait > self.budget", "(self.clock() - started) > self.budget"),
("bg: never", "return self.budget is not None and (self.clock()", "return False and (self.clock()"),
("bg: sync raises RetryError", "                if plan.out_of_time(started, wait):\n                    raise BudgetExceeded(i + 1, last)\n                if on_retry:\n                    on_retry(i, last, wait)\n                prev = wait or base\n                _sleep(wait)", "                if plan.out_of_time(started, wait):\n                    raise RetryError(i + 1, last)\n                if on_retry:\n                    on_retry(i, last, wait)\n                prev = wait or base\n                _sleep(wait)"),
("bg: wrong attempt count", "raise BudgetExceeded(i + 1, last)\n                if on_retry:\n                    on_retry(i, last, wait)\n                prev = wait or base\n                _sleep(wait)", "raise BudgetExceeded(i, last)\n                if on_retry:\n                    on_retry(i, last, wait)\n                prev = wait or base\n                _sleep(wait)"),
("bg: async no budget", "                    if plan.out_of_time(started, wait):\n                        raise BudgetExceeded(i + 1, last)\n                    if on_retry:\n                        on_retry(i, last, wait)\n                    prev = wait or base\n                    await", "                    if on_retry:\n                        on_retry(i, last, wait)\n                    prev = wait or base\n                    await"),
("bg: budget clock starts late", "started, last, prev = _clock(), None, base\n            for i in range(plan.first_index(), attempts):\n                try:\n                    value", "started, last, prev = 0.0, None, base\n            for i in range(plan.first_index(), attempts):\n                try:\n                    value"),
# delay selection
("dl: retry-after ignored", "if asked is not None:\n            return min(asked, self.max_delay)", "if False:\n            return min(asked, self.max_delay)"),
("dl: retry-after uncapped", "return min(asked, self.max_delay)", "return asked"),
("dl: honour flag ignored", "asked = retry_after_seconds(exc) if self.honour else None", "asked = retry_after_seconds(exc)"),
("dl: exp base wrong", "raw = min(self.base * (self.factor ** i), self.max_delay)", "raw = min(self.base * (self.factor ** (i + 1)), self.max_delay)"),
("dl: no max cap", "raw = min(self.base * (self.factor ** i), self.max_delay)", "raw = self.base * (self.factor ** i)"),
("dl: decorrelated cap lost", "return decorrelated_jitter(self.base, self.max_delay, previous, self.rng)", "return decorrelated_jitter(self.base, 1e18, previous, self.rng)"),
("dl: custom jitter skipped", "return max(0.0, self.jitter(raw))", "return raw"),
("dl: negative not clamped", "return max(0.0, self.jitter(raw))", "return self.jitter(raw)"),
("dl: prev not chained", "prev = wait or base\n                _sleep(wait)", "prev = base\n                _sleep(wait)"),
("dl: rng not passed", "return decorrelated_jitter(self.base, self.max_delay, previous, self.rng)", "return decorrelated_jitter(self.base, self.max_delay, previous)"),
# results
("rs: retry_if ignored", "if plan.retry_if is not None and plan.retry_if(value):", "if False:"),
("rs: retry_if inverted", "if plan.retry_if is not None and plan.retry_if(value):", "if plan.retry_if is not None and not plan.retry_if(value):"),
("rs: truthy check", "if plan.retry_if is not None and plan.retry_if(value):", "if plan.retry_if is not None and value and plan.retry_if(value):"),
("rs: badresult value lost", "self.value = value\n        super().__init__", "self.value = None\n        super().__init__"),
("rs: sync result unchecked", "                    value = _run_with_timeout(func, args, kwargs, attempt_timeout)\n                    _check_result(plan, value)", "                    value = _run_with_timeout(func, args, kwargs, attempt_timeout)"),
("rs: async result unchecked", "                        _check_result(plan, value)\n                        if state is not None:\n                            state.clear()\n                        return value\n                    except asyncio", "                        if state is not None:\n                            state.clear()\n                        return value\n                    except asyncio"),
# timeout
("to: sync no timeout", "    if seconds is None:\n        return func(*args, **kwargs)\n    box", "    if True:\n        return func(*args, **kwargs)\n    box"),
("to: sync not daemon", "t = threading.Thread(target=target, daemon=True)", "t = threading.Thread(target=target, daemon=False)"),
("to: error swallowed", "    if \"error\" in box:\n        raise box[\"error\"]\n    return box[\"value\"]", "    return box.get(\"value\")"),
("to: join ignored", "    t.join(seconds)\n    if t.is_alive():", "    t.join(seconds)\n    if False:"),
("to: async no wait_for", "value = await (asyncio.wait_for(coro, attempt_timeout) if attempt_timeout else coro)", "value = await coro"),
("to: async own timeout retried", "                        if not attempt_timeout and not isinstance(e, exc_tuple):\n                            raise ", "                        if False:\n                            raise "),
("to: timeout not retried", "    catch = exc_tuple + (AttemptTimeout, BadResult)", "    catch = exc_tuple + (BadResult,)"),
("to: badresult not retried", "    catch = exc_tuple + (AttemptTimeout, BadResult)", "    catch = exc_tuple + (AttemptTimeout,)"),
# decorator core
("co: last attempt sleeps", "                if i == attempts - 1:\n                    break\n                wait = plan.delay(i, last, prev)\n                if plan.out_of_time", "                if i == attempts:\n                    break\n                wait = plan.delay(i, last, prev)\n                if plan.out_of_time"),
("co: one attempt too many", "for i in range(plan.first_index(), attempts):\n                try:\n                    value = _run", "for i in range(plan.first_index(), attempts + 1):\n                try:\n                    value = _run"),
("co: on_retry skipped", "                if on_retry:\n                    on_retry(i, last, wait)\n                prev = wait or base\n                _sleep(wait)", "                prev = wait or base\n                _sleep(wait)"),
("co: sync never sleeps", "                prev = wait or base\n                _sleep(wait)", "                prev = wait or base"),
("co: async ignores _asleep", "await (_asleep(wait) if _asleep else asyncio.sleep(wait))", "await asyncio.sleep(wait)"),
("co: unlisted retried", "    catch = exc_tuple + (AttemptTimeout, BadResult)", "    catch = (Exception,)"),
("co: attempts<1 allowed", "    if attempts < 1:\n        raise ValueError(\"attempts must be >= 1\")\n    if budget", "    if budget"),
("co: budget<=0 allowed", "    if budget is not None and budget <= 0:", "    if budget is not None and budget < 0:"),
("co: timeout<=0 allowed", "    if attempt_timeout is not None and attempt_timeout <= 0:", "    if attempt_timeout is not None and attempt_timeout < 0:"),
("co: jitter unchecked", "    if not (jitter == \"decorrelated\" or callable(jitter)):\n        raise ValueError(\"jitter must be 'decorrelated' or a function\")\n", ""),
("co: tuple not accepted", "exc_tuple = (exceptions,) if isinstance(exceptions, type) else tuple(exceptions)", "exc_tuple = (exceptions,)"),
("co: wraps lost sync", "        @functools.wraps(func)\n        def wrapper(", "        def wrapper("),
("co: wraps lost async", "            @functools.wraps(func)\n            async def awrapper(", "            async def awrapper("),
("co: last error lost", "raise RetryError(attempts, last)            # type: ignore[arg-type]\n            return awrapper", "raise RetryError(attempts, None)            # type: ignore[arg-type]\n            return awrapper"),
("co: async resume ignored", "started, last, prev = _clock(), None, base\n                for i in range(plan.first_index(), attempts):\n                    try:\n                        coro", "started, last, prev = _clock(), None, base\n                for i in range(0, attempts):\n                    try:\n                        coro"),
]
sel = sys.argv[1:]
if sel: M = [m for m in M if any(s in m[0] for s in sel)]
bad = []
for n, a, b in M:
    c = good.count(a)
    if c != 1: bad.append("%s: anchor matches %d times" % (n, c))
    elif a == b: bad.append("%s: changes nothing" % n)
if bad: print("REFUSING:"); [print("  " + x) for x in bad]; os.remove(keep); sys.exit(4)
names = [m[0] for m in M]
if len(set(names)) != len(names): print("REFUSING: duplicate names"); os.remove(keep); sys.exit(5)
print("all %d anchors match exactly once" % len(M)); sys.stdout.flush()
caught, surv, crash = 0, [], []
try:
    for n, a, b in M:
        open(F, "w").write(good.replace(a, b, 1))
        if "def f" not in "":
            pass
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "--no-header", "-p", "no:cacheprovider", "tests"], cwd=ROOT, capture_output=True, text=True, timeout=120, env=dict(os.environ, PYTHONPATH="src", PYTHONDONTWRITEBYTECODE="1"))
        tail = (r.stdout + r.stderr).strip().splitlines()[-1] if (r.stdout + r.stderr).strip() else ""
        if r.returncode == 0: surv.append(n); print("SURVIVED", n)
        elif "error" in tail.lower() and "failed" not in tail.lower() and "passed" not in tail.lower(): crash.append(n); print("INVALID ", n, "|", tail[:80])
        else: caught += 1; print("caught  ", n)
        sys.stdout.flush()
finally:
    shutil.copy(keep, F); os.remove(keep)
print("caught %d of %d" % (caught, len(M))); print("survivors:", surv); print("invalid (tested nothing):", crash)
print("restored identical:", open(F).read() == good)
