import asyncio
import random
import time
import traceback
from collections import deque
from typing import Awaitable, Callable

from telemetry.backoff import backoff_delay

Session = Callable[[Callable[[], None]], Awaitable[None]]

MIN_STABLE = 5.0     # a session shorter than this does not reset the backoff
FLAP_COUNT = 3       # this many short sessions ...
FLAP_WINDOW = 30.0   # ... within this many seconds = probable client-id takeover loop


async def reconnect_forever(
    session: Session,
    *,
    label: str,
    errors: tuple[type[BaseException], ...],
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    rand: Callable[[], float] = random.random,
    on_retry: Callable[[], None] | None = None,
    should_stop: Callable[[], bool] = lambda: False,
    clock: Callable[[], float] = time.monotonic,
    min_stable: float = MIN_STABLE,
    client_id: str | None = None,
) -> None:
    """Run `session` until `should_stop()`; reconnect with exponential backoff.

    `session(connected)` must call `connected()` once the connection is up. The backoff is
    reset only when that session then lasted at least `min_stable` seconds: a session the
    broker ends right after CONNECT (typically another process taking over the same client
    id, which makes the two kick each other forever) keeps backing off instead of
    reconnecting every ~1s. FLAP_COUNT such short sessions within FLAP_WINDOW log one
    warning per episode; a stable session ends the episode.

    Only `errors` are treated as connection failures; anything else is a bug and
    propagates (see supervise_forever). One loop in one task -- retries never spawn tasks.
    """
    attempt = 0
    connected_at: float | None = None
    short_ends: deque[float] = deque()
    warned = False

    def connected() -> None:
        nonlocal connected_at
        connected_at = clock()

    while not should_stop():
        connected_at = None
        try:
            await session(connected)
            reason = "session ended"
        except errors as e:
            reason = f"{type(e).__name__}: {e}"
        if should_stop():
            return
        if connected_at is not None:
            now = clock()
            if now - connected_at >= min_stable:
                attempt = 0
                short_ends.clear()
                warned = False
            else:
                short_ends.append(now)
                while short_ends and now - short_ends[0] > FLAP_WINDOW:
                    short_ends.popleft()
                if len(short_ends) >= FLAP_COUNT and not warned:
                    warned = True
                    print(f"[{label}] WARNING possible duplicate client id {ascii(client_id or label)}: "
                          f"another process is using it ({len(short_ends)} sessions ended <{min_stable:.0f}s "
                          f"after connect within {FLAP_WINDOW:.0f}s); backing off", flush=True)
        delay = backoff_delay(attempt, rand=rand)
        attempt += 1
        print(f"[{label}] disconnected ({ascii(reason)}); retry in {delay:.1f}s", flush=True)
        if on_retry is not None:
            on_retry()
        await sleep(delay)


async def supervise_forever(
    run: Callable[[], Awaitable[None]],
    *,
    label: str,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    rand: Callable[[], float] = random.random,
    on_crash: Callable[[BaseException], None] | None = None,
    should_stop: Callable[[], bool] = lambda: False,
) -> None:
    """Restart `run` (a long-lived loop such as reconnect_forever) after an unexpected
    exception, with the same capped exponential backoff, until it returns normally.

    reconnect_forever lets non-connection errors propagate on purpose (they are bugs), but
    a bug must not silently and permanently end the only task carrying telemetry. Each
    crash is logged with its traceback (ASCII-escaped: the Windows console is cp949) and
    reported through `on_crash` so health can expose it. Restarts are not capped: the
    backoff caps at 30s, so a persistent bug costs one log line per 30s, while giving up
    would reproduce the silent-death failure. Cancellation passes straight through.
    """
    crashes = 0
    while True:
        try:
            await run()
            return
        except Exception as e:
            tb = traceback.format_exc().encode("ascii", "backslashreplace").decode("ascii")
            if should_stop():
                print(f"[{label}] task failed while stopping: {ascii(repr(e))}\n{tb}", flush=True)
                return
            delay = backoff_delay(crashes, rand=rand)
            crashes += 1
            print(f"[{label}] task crashed: {ascii(repr(e))}; restart #{crashes} in {delay:.1f}s\n{tb}", flush=True)
            if on_crash is not None:
                on_crash(e)
        await sleep(delay)
        if should_stop():
            return
