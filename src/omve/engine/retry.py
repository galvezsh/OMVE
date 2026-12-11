"""Retry of known temporary failures with a fixed backoff (sleep injectable for tests)."""

from collections.abc import Callable

from omve.errors import Transient

BACKOFF: tuple[int, ...] = (5, 15, 45, 120)


def retry[T](
    fn: Callable[[], T],
    attempts: int,
    *,
    sleep: Callable[[float], None],
    before: Callable[[], None] | None = None,
    on_retry: Callable[[Transient, int, int], None] | None = None,
    backoff: tuple[int, ...] = BACKOFF,
) -> T:
    """Call fn up to `attempts` times; only Transient is retried (after backoff[n-1] seconds)."""
    attempts = max(1, attempts)
    for attempt in range(1, attempts + 1):
        if before is not None:
            before()
        try:
            return fn()
        except Transient as exc:
            if attempt == attempts:
                raise
            delay = backoff[min(attempt, len(backoff)) - 1]
            if on_retry is not None:
                on_retry(exc, attempt, delay)
            sleep(delay)
    raise AssertionError("unreachable")
