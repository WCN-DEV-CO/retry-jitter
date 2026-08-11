"""
Retry with exponential backoff + jitter.
Prevents thundering herd by adding random jitter to backoff.
"""
import time, random, functools
from typing import Callable, Type, Tuple, Optional, Any
from dataclasses import dataclass


@dataclass
class RetryConfig:
    max_attempts: int = 5
    base_delay: float = 1.0
    max_delay: float = 60.0
    backoff_factor: float = 2.0
    jitter_factor: float = 0.1
    exceptions: Tuple[Type[Exception], ...] = (Exception,)

    def get_delay(self, attempt: int) -> float:
        delay = min(self.base_delay * (self.backoff_factor ** attempt), self.max_delay)
        jitter = delay * self.jitter_factor * random.random()
        return delay + jitter


def retry(config: Optional[RetryConfig] = None, **kwargs) -> Callable:
    cfg = config or RetryConfig(**kwargs)

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs) -> Any:
            last_exc = None
            for attempt in range(cfg.max_attempts):
                try:
                    return func(*args, **kwargs)
                except cfg.exceptions as e:
                    last_exc = e
                    if attempt < cfg.max_attempts - 1:
                        delay = cfg.get_delay(attempt)
                        time.sleep(delay)
            raise last_exc
        return wrapper
    return decorator


def retry_async(config: Optional[RetryConfig] = None, **kwargs) -> Callable:
    import asyncio
    cfg = config or RetryConfig(**kwargs)

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        async def wrapper(*args, **kwargs) -> Any:
            last_exc = None
            for attempt in range(cfg.max_attempts):
                try:
                    return await func(*args, **kwargs)
                except cfg.exceptions as e:
                    last_exc = e
                    if attempt < cfg.max_attempts - 1:
                        await asyncio.sleep(cfg.get_delay(attempt))
            raise last_exc
        return wrapper
    return decorator


if __name__ == "__main__":
    attempts = []
    @retry(RetryConfig(max_attempts=4, base_delay=0.1))
    def flaky_api():
        attempts.append(len(attempts) + 1)
        if len(attempts) < 3:
            raise ConnectionError("API down")
        return "success"
    print(f"Result: {flaky_api()} (after {len(attempts)} attempts)")
