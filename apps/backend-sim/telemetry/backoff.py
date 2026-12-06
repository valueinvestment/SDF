import random
from typing import Callable


def backoff_delay(
    attempt: int,
    base: float = 1.0,
    cap: float = 30.0,
    jitter: float = 0.2,
    rand: Callable[[], float] = random.random,
) -> float:
    """attempt 0 -> ~1s, doubling up to `cap`, then +/- `jitter` so many clients
    reconnecting after a broker restart do not stampede in lockstep."""
    raw = min(cap, base * (2 ** min(attempt, 32)))
    return raw * (1 - jitter + 2 * jitter * rand())
