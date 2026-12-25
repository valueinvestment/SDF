"""Clear retained MQTT messages of every site whose name starts with a prefix.

Live integration tests use throwaway sites named it<digits>; older runs could leave
retained statuses behind. Clearing a retained message = publishing an empty retained
payload to that exact topic, so this lists the retained topics under sdf/# first.

Usage (repo root, broker on localhost:1883):
  apps/backend-sim/.venv/Scripts/python.exe apps/backend-sim/scripts/clear_retained.py --prefix it
  ... --prefix it --dry-run     # list only
Site "local" (the running stack) is refused unless --force.
"""
import argparse
import asyncio
import sys
import time

PROTECTED_SITE = "local"


def select_topics(topics: list[str], prefix: str, *, force: bool) -> list[str]:
    if PROTECTED_SITE.startswith(prefix) and not force:
        raise SystemExit(f"prefix {prefix!r} would match site {PROTECTED_SITE!r} (the running stack); "
                         "pass --force to clear it anyway")
    selected = []
    for topic in topics:
        parts = topic.split("/")
        if len(parts) >= 3 and parts[0] == "sdf" and parts[1].startswith(prefix):
            selected.append(topic)
    return selected


async def collect_retained(host: str, port: int, wait: float) -> list[str]:
    import aiomqtt
    topics: list[str] = []
    async with aiomqtt.Client(host, port=port, identifier=f"clear-retained-{time.time_ns()}") as c:
        await c.subscribe("sdf/#", qos=1)

        async def read():
            async for m in c.messages:
                if m.retain and m.payload:
                    topics.append(str(m.topic))

        try:
            await asyncio.wait_for(read(), timeout=wait)   # retained replay arrives right after SUBACK
        except TimeoutError:
            pass
    return topics


async def clear(host: str, port: int, topics: list[str]) -> None:
    import aiomqtt
    async with aiomqtt.Client(host, port=port, identifier=f"clear-retained-{time.time_ns()}") as c:
        for topic in topics:
            await c.publish(topic, b"", qos=1, retain=True)


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", default="it", help="site name prefix (default: it)")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--wait", type=float, default=2.0, help="seconds to collect retained messages")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help=f"allow a prefix matching site {PROTECTED_SITE!r}")
    args = ap.parse_args()

    selected = select_topics(await collect_retained(args.host, args.port, args.wait), args.prefix, force=args.force)
    for topic in selected:
        print(ascii(topic), flush=True)
    if not args.dry_run and selected:
        await clear(args.host, args.port, selected)
    print(f"{'would clear' if args.dry_run else 'cleared'} {len(selected)} retained topic(s)", flush=True)
    return 0


if __name__ == "__main__":
    # aiomqtt needs add_reader(), which Windows' default Proactor loop lacks.
    sys.exit(asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None))
