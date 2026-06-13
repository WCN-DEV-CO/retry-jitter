"""retry-jitter — retry decorator with exponential backoff and jitter. Zero deps."""
from .core import retry, RetryError, Backoff, full_jitter, equal_jitter, no_jitter

__version__ = "0.1.0"
__all__ = ["retry", "RetryError", "Backoff", "full_jitter", "equal_jitter", "no_jitter"]
