"""Measurement (b): device disconnect -> offline on WS (t_ui) and LWT on MQTT (t_lwt).

Scenarios (spec section 9):
  crash  - chaos topic closes R1's socket without DISCONNECT
  kill   - docker kill sdf-simulator (SIGKILL)
  pause  - docker pause sdf-simulator (process frozen, sockets stay open)

Usage (repo root, stack running, SIM_CHAOS_ENABLED=1 for crash):
  apps/backend-sim/.venv/Scripts/python.exe apps/backend-sim/scripts/measure/disconnect_latency.py \
      --scenario crash --trials 10 --keepalive 5 --out docs/measurements/raw/phase10-disconnect-v2.csv

docker CLI calls run in a worker thread so the WS/MQTT readers keep timestamping while
the CLI is in flight (v1 called subprocess.run on the event loop, which froze both readers
until the CLI returned). asyncio.create_subprocess_exec is not an option: the Windows
Selector loop aiomqtt needs has no subprocess support (NotImplementedError).
"""
import argparse
import asyncio
import csv
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import aiomqtt  # noqa: E402
import websockets  # noqa: E402
from scripts.measure.stats import summarize  # noqa: E402
from telemetry.codec import ChaosCommand, decode_status, encode  # noqa: E402
from telemetry.topics import chaos_topic, parse_device_topic  # noqa: E402

SIM_CONTAINER = "sdf-simulator"


def _docker_blocking(*args: str) -> None:
    subprocess.run(["docker", *args], check=True, capture_output=True)


async def docker(*args: str) -> float:
    """Run a docker CLI command off the event loop; return the wall time it finished."""
    await asyncio.to_thread(_docker_blocking, *args)
    return time.time()


class Watch:
    """Latest WS snapshot statuses + first live (non-retained) LWT per device."""

    def __init__(self):
        self.statuses: dict[str, str] = {}
        self.lwt_at: dict[str, float] = {}
        self.ui_offline_at: dict[str, float] = {}

    def reset(self):
        self.lwt_at.clear()
        self.ui_offline_at.clear()

    async def ws(self, url: str):
        async with websockets.connect(url, max_size=None) as ws:
            async for raw in ws:
                now = time.time()
                msg = json.loads(raw)
                if msg.get("type") != "sensor_update":
                    continue
                p = msg["payload"]
                current = {**{k: v["status"] for k, v in p["machines"].items()},
                           **{k: v["status"] for k, v in p["robots"].items()}}
                for device_id, status in current.items():
                    if status == "offline" and device_id not in self.ui_offline_at:
                        self.ui_offline_at[device_id] = now
                self.statuses = current

    async def mqtt(self, host: str, site: str):
        async with aiomqtt.Client(host, identifier=f"measure-{time.time_ns()}") as c:
            await c.subscribe(f"sdf/{site}/+/+/status", qos=1)
            async for m in c.messages:
                if m.retain:
                    continue   # replayed state from before this trial
                st = decode_status(bytes(m.payload) if m.payload else b"")
                if st and st.reason == "lwt":
                    device_id = parse_device_topic(str(m.topic)).device_id
                    self.lwt_at.setdefault(device_id, time.time())


def elapsed_ms(times: dict[str, float], targets: list[str], t0: float) -> float | None:
    """Time until the LAST target was observed; None if any target never was."""
    if not all(d in times for d in targets):
        return None
    return round((max(times[d] for d in targets) - t0) * 1000, 1)


async def wait_until(pred, timeout: float) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        await asyncio.sleep(0.02)
    return False


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", choices=["crash", "kill", "pause"], required=True)
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--keepalive", type=int, required=True, help="SDF_DEVICE_KEEPALIVE the simulator runs with (recorded only)")
    ap.add_argument("--device", default="R1")
    ap.add_argument("--url", default="ws://localhost:8000/ws")
    ap.add_argument("--mqtt-host", default="localhost")
    ap.add_argument("--site", default="local")
    ap.add_argument("--timeout", type=float, default=30)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    watch = Watch()
    tasks = [asyncio.create_task(watch.ws(args.url)), asyncio.create_task(watch.mqtt(args.mqtt_host, args.site))]
    assert await wait_until(lambda: watch.statuses and all(s != "offline" for s in watch.statuses.values()), 30), \
        "stack not healthy: some devices offline before the first trial"
    devices = sorted(watch.statuses)
    targets = [args.device] if args.scenario == "crash" else devices

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    new_file = not out.exists()
    rows: list[tuple[float | None, float | None]] = []
    async with aiomqtt.Client(args.mqtt_host, identifier=f"measure-ctl-{time.time_ns()}") as ctl:
        with out.open("a", newline="") as f:
            w = csv.writer(f)
            if new_file:
                w.writerow(["scenario", "keepalive_s", "trial", "targets", "t_ui_ms", "t_lwt_ms", "t_cli_ms"])
            for trial in range(1, args.trials + 1):
                await asyncio.sleep(2)
                watch.reset()
                cli = None
                t0 = time.time()   # immediately before the trigger is issued
                if args.scenario == "crash":
                    await ctl.publish(chaos_topic(args.site), encode(ChaosCommand(deviceId=args.device, action="crash")), qos=1)
                else:
                    cli = asyncio.create_task(docker("kill" if args.scenario == "kill" else "pause", SIM_CONTAINER))
                await wait_until(lambda: all(d in watch.ui_offline_at and d in watch.lwt_at for d in targets), args.timeout)
                ui_ms = elapsed_ms(watch.ui_offline_at, targets, t0)    # None = not observed within timeout
                lwt_ms = elapsed_ms(watch.lwt_at, targets, t0)
                cli_ms = round((await cli - t0) * 1000, 1) if cli is not None else None   # CLI round trip
                w.writerow([args.scenario, args.keepalive, trial, len(targets), ui_ms, lwt_ms, cli_ms])
                f.flush()
                rows.append((ui_ms, lwt_ms))
                print(f"trial {trial}: t_ui={ui_ms}ms t_lwt={lwt_ms}ms t_cli={cli_ms}ms", flush=True)
                # recover
                if args.scenario == "crash":
                    await ctl.publish(chaos_topic(args.site), encode(ChaosCommand(deviceId=args.device, action="revive")), qos=1)
                elif args.scenario == "kill":
                    await docker("start", SIM_CONTAINER)
                else:
                    await docker("unpause", SIM_CONTAINER)
                ok = await wait_until(lambda: all(watch.statuses.get(d) not in (None, "offline") for d in devices), 60)
                if not ok:
                    print("recovery timed out; stopping", flush=True)
                    break
    for t in tasks:
        t.cancel()
    ui = [r[0] for r in rows if r[0] is not None]
    lwt = [r[1] for r in rows if r[1] is not None]
    print(f"{args.scenario} keepalive={args.keepalive}s  t_ui: {summarize(ui) if ui else 'not observed'}", flush=True)
    print(f"{args.scenario} keepalive={args.keepalive}s  t_lwt: {summarize(lwt) if lwt else 'not observed'}", flush=True)


if __name__ == "__main__":
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None)
