# Mutation check

The tests for `retry_jitter/resilient.py` are themselves tested. `tests/mutation_check.py` breaks the code on purpose in
73 ways (a boundary off by one, a cap removed, a branch inverted, a guard deleted, a state check loosened) and requires
the test suite to **fail** every time. A test suite that stays green on broken code proves nothing.

```bash
python tests/mutation_check.py          # needs pytest; takes about a minute
```

Result on this release: **72 of 73 caught.**

The one that survives, `co: one attempt too many`, changes the sync loop bound from `attempts` to `attempts + 1`. It cannot
change behaviour: the guard `if i == attempts - 1: break` ends the loop at the last real attempt, so the extra index is
never reached. This was checked exhaustively over 276 cases (every attempts count from 1 to 8, every valid resume point,
every success position) with no difference. It is recorded here rather than hidden.

The first run of this check caught 61 of 73. The 12 that survived exposed real gaps in the tests (a jitter floor, a zero
cap, an unusable resume value accepted, an async path that ignored the state file, a missing daemon thread flag) and each
got a test.

Not covered by this check: `core.py` (the original `retry`, covered by its own 14 tests, not mutation-checked) and
`RetryState` under concurrent processes (it is atomic per write, not a cross-process lock).
