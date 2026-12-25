"""Measurement (a): device publish -> WebSocket receive latency (spec section 9).

Usage (repo root, stack running):
  apps/backend-sim/.venv/Scripts/python.exe apps/backend-sim/scripts/measure/e2e_latency.py \
      --label mqtt --duration 60 --runs 3 --out docs/measurements/raw/phase10-e2e-mqtt.csv
"""
import argparse
import asyncio
import csv
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import websockets  # noqa: E402
from scripts.measure.stats import summarize  # noqa: E402


async def collect(url: str, duration: float) -> list[tuple[str, int, float, float]]:
    samples: list[tuple[str, int, float, float]] = []
    last: dict[str, int] | None = None
    async with websockets.connect(url, max_size=None) as ws:
        end = time.time() + duration
        while time.time() < end:
            raw = await asyncio.wait_for(ws.recv(), timeout=5)
            recv_ms = time.time() * 1000
            msg = json.loads(raw)
            if msg.get("type") != "sensor_update":
                continue
            src_ts = msg["payload"].get("srcTs", {})
            if last is None:
                # The first snapshot carries samples published before we connected
                # (possibly already broadcast earlier) -> baseline only, not a sample.
                last = dict(src_ts)
                continue
            for device_id, src in src_ts.items():
                if last.get(device_id) == src:
                    continue   # same device sample re-broadcast by the 10Hz loop; count once
                last[device_id] = src
                samples.append((device_id, src, recv_ms, recv_ms - src))
    return samples


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="ws://localhost:8000/ws")
    ap.add_argument("--duration", type=float, default=60)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--label", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    all_latencies: list[float] = []
    with out.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["label", "run", "device", "src_ts_ms", "recv_ms", "latency_ms"])
        for run in range(1, args.runs + 1):
            samples = await collect(args.url, args.duration)
            for device_id, src, recv_ms, lat in samples:
                w.writerow([args.label, run, device_id, src, f"{recv_ms:.1f}", f"{lat:.1f}"])
            lats = [s[3] for s in samples]
            all_latencies.extend(lats)
            print(f"run {run}: {summarize(lats)}", flush=True)
    print(f"ALL ({args.label}): {summarize(all_latencies)}", flush=True)


if __name__ == "__main__":
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None)
