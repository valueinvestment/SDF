import asyncio
import random
from typing import Awaitable, Callable

from telemetry.backoff import backoff_delay

Session = Callable[[Callable[[], None]], Awaitable[None]]


async def reconnect_forever(
    session: Session,
    *,
    label: str,
    errors: tuple[type[BaseException], ...],
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    rand: Callable[[], float] = random.random,
    on_retry: Callable[[], None] | None = None,
    should_stop: Callable[[], bool] = lambda: False,
) -> None:
    """Run `session` until `should_stop()`; reconnect with exponential backoff.

    `session(connected)` must call `connected()` once the connection is up, which resets
    the backoff. Only `errors` are treated as connection failures; anything else is a bug
    and propagates. One loop in one task -- retries never spawn new tasks.
    """
    attempt = 0

    def connected() -> None:
        nonlocal attempt
        attempt = 0

    while not should_stop():
        try:
            await session(connected)
            reason = "session ended"
        except errors as e:
            reason = f"{type(e).__name__}: {e}"
        if should_stop():
            return
        delay = backoff_delay(attempt, rand=rand)
        attempt += 1
        print(f"[{label}] disconnected ({ascii(reason)}); retry in {delay:.1f}s", flush=True)
        if on_retry is not None:
            on_retry()
        await sleep(delay)
