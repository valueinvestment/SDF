"""Fake backend for the robot-position render measurement.

Usage: python fake_ws.py <mode-file> [port]

Serves ws://127.0.0.1:<port>/ws (default 8799) and reads the mode from <mode-file>
before every 10Hz tick:
  fixed  - sensor_update with machines AND robots identical every frame
  moving - sensor_update with machines identical, robots moving (x = home + 3*sin)
  silent - no messages
Robot status stays "idle" in every mode so only the coordinates differ.
"""
import asyncio
import json
import math
import pathlib
import sys
import time

import websockets

MODE = pathlib.Path(sys.argv[1])
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8799
HOMES = {"R1": (14.0, 13.5), "R2": (9.0, 8.5), "R3": (19.0, 8.5)}
MACHINES = {
    f"M{i}": {"vibration": 30.0, "temperature": 60.0, "current": 15.0, "status": "normal"}
    for i in range(1, 6)
}


async def handler(ws):
    async def drain():  # the frontend sends sync_entities etc.; ignore them
        async for _ in ws:
            pass

    asyncio.create_task(drain())
    t = 0
    while True:
        mode = MODE.read_text().strip() if MODE.exists() else "fixed"
        if mode != "silent":
            robots = {}
            for rid, (x, y) in HOMES.items():
                dx = 3 * math.sin(t / 10) if mode == "moving" else 0.0
                robots[rid] = {"x": round(x + dx, 3), "y": y, "heading": 90.0, "status": "idle"}
            payload = {"ts": int(time.time() * 1000), "machines": MACHINES, "robots": robots}
            await ws.send(json.dumps({"type": "sensor_update", "payload": payload}))
            t += 1
        await asyncio.sleep(0.1)


async def main():
    async with websockets.serve(handler, "127.0.0.1", PORT):
        print(f"fake ws on {PORT}", flush=True)
        await asyncio.Future()


asyncio.run(main())
