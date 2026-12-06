"""retry-jitter: retry with exponential backoff and jitter, plus the keep-the-call-alive layer. Zero deps."""
from .core import retry, RetryError, Backoff, full_jitter, equal_jitter, no_jitter
from .resilient import (resilient, BudgetExceeded, AttemptTimeout, BadResult, RetryState,
                        decorrelated_jitter, retry_after_seconds)

__version__ = "0.2.0"
__all__ = ["retry", "RetryError", "Backoff", "full_jitter", "equal_jitter", "no_jitter",
           "resilient", "BudgetExceeded", "AttemptTimeout", "BadResult", "RetryState",
           "decorrelated_jitter", "retry_after_seconds"]
