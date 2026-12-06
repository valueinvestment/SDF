"""Simulator process: one MQTT connection (and one LWT) per simulated device.

Run: python -m simulator.mqtt_runner   (env: MQTT_HOST, MQTT_PORT, SDF_SITE,
SDF_DEVICE_KEEPALIVE, SIM_CHAOS_ENABLED)
"""
import asyncio
import os
import random
import signal
import sys
import time
from contextlib import suppress
from typing import Awaitable, Callable

import aiomqtt

from simulator.fleet import Fleet
from telemetry.codec import ChaosCommand, DeviceStatus, FleetEntities, decode, encode
from telemetry.reconnect import reconnect_forever
from telemetry.topics import TopicError, chaos_topic, device_topic, entities_topic, validate_id

MQTT_ERRORS = (aiomqtt.MqttError, OSError)


def _ms(now: float) -> int:
    return int(now * 1000)


class DeviceLink:
    """One MQTT connection per simulated device, carrying that device's own LWT."""

    def __init__(
        self,
        *,
        site: str,
        kind: str,
        device_id: str,
        on_connected: Callable[["DeviceLink"], Awaitable[None]],
        host: str = "localhost",
        port: int = 1883,
        keepalive: int = 5,
        client_factory: Callable[..., aiomqtt.Client] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rand: Callable[[], float] = random.random,
        clock: Callable[[], float] = time.time,
    ):
        self.site, self.kind, self.device_id = site, kind, device_id
        self._on_connected = on_connected
        self._client_factory = client_factory or (lambda identifier, will: aiomqtt.Client(
            hostname=host, port=port, identifier=identifier, keepalive=keepalive,
            will=will, clean_session=True,
        ))
        self._sleep, self._rand, self._clock = sleep, rand, clock
        self._status_topic = device_topic(site, kind, device_id, "status")
        self._client: aiomqtt.Client | None = None
        self._task: asyncio.Task | None = None
        self._down = True

    @property
    def is_up(self) -> bool:
        return self._client is not None

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._down = False
        self._task = asyncio.create_task(reconnect_forever(
            self._session, label=f"device {self.device_id}", errors=MQTT_ERRORS,
            sleep=self._sleep, rand=self._rand, should_stop=lambda: self._down,
        ))

    async def _session(self, connected: Callable[[], None]) -> None:
        will = aiomqtt.Will(
            self._status_topic,
            encode(DeviceStatus(state="offline", ts=_ms(self._clock()), reason="lwt")),
            qos=1, retain=True,
        )
        try:
            async with self._client_factory(f"sdf-{self.site}-{self.device_id}", will) as client:
                await client.publish(
                    self._status_topic,
                    encode(DeviceStatus(state="online", ts=_ms(self._clock()), reason="connect")),
                    qos=1, retain=True,
                )
                self._client = client
                connected()
                await self._on_connected(self)
                # Iterating messages is what surfaces a dropped connection (aiomqtt raises
                # MqttError here), so the reconnect loop notices. Machines subscribe to nothing;
                # robots gain a cmd subscription in Phase 10b.
                async for _message in client.messages:
                    pass
        finally:
            self._client = None

    async def publish(self, channel: str, model, qos: int) -> bool:
        client = self._client
        if client is None:
            return False
        try:
            await client.publish(device_topic(self.site, self.kind, self.device_id, channel), encode(model), qos=qos)
        except aiomqtt.MqttError:
            return False   # the session loop owns reconnecting; telemetry is QoS0 best effort
        return True

    async def stop(self, clear: bool = False) -> None:
        """Graceful: announce offline(shutdown) ourselves, optionally clear the retained
        status (device removed), then DISCONNECT -- so the broker does not fire the LWT."""
        self._down = True
        client = self._client
        if client is not None:
            try:
                await client.publish(
                    self._status_topic,
                    encode(DeviceStatus(state="offline", ts=_ms(self._clock()), reason="shutdown")),
                    qos=1, retain=True,
                )
                if clear:
                    await client.publish(self._status_topic, b"", qos=1, retain=True)
            except aiomqtt.MqttError as e:
                print(f"[device {ascii(self.device_id)}] shutdown publish failed (LWT covers it): {ascii(str(e))}", flush=True)
        await self._cancel()

    async def crash(self) -> None:
        """Drop the TCP connection without DISCONNECT so the broker publishes the LWT."""
        self._down = True
        client = self._client
        if client is not None:
            # aiomqtt has no public "drop without DISCONNECT"; close paho's socket directly.
            sock = client._client.socket()
            if sock is not None:
                sock.close()
        await self._cancel()

    async def _cancel(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError, *MQTT_ERRORS):
                await task


LinkFactory = Callable[[str, str, Callable[[DeviceLink], Awaitable[None]]], DeviceLink]


class SimulatorRunner:
    def __init__(self, *, site: str, fleet: Fleet, link_factory: LinkFactory,
                 clock: Callable[[], float] = time.time, hz: float = 10.0, chaos_enabled: bool = False):
        self._site = site
        self._fleet = fleet
        self._link_factory = link_factory
        self._clock = clock
        self._period = 1.0 / hz
        self._chaos_enabled = chaos_enabled
        self._links: dict[str, DeviceLink] = {}

    async def on_entities(self, payload: bytes) -> None:
        try:
            msg = decode(FleetEntities, payload)
        except ValueError as e:
            print(f"[simulator] ignoring bad entities payload: {ascii(str(e))[:200]}", flush=True)
            return
        valid = []
        for e in msg.entities:
            try:
                validate_id(e.id)   # a bad id would make DeviceLink's topic build raise and kill this task
            except TopicError:
                print(f"[simulator] skipping entity with unusable id {ascii(e.id)}", flush=True)
                continue
            valid.append(e)
        added, removed = self._fleet.reconcile(valid, self._clock())
        for device_id in removed:
            link = self._links.pop(device_id, None)
            if link is not None:
                await link.stop(clear=True)
        for device_id in added:
            device = self._fleet.devices[device_id]
            link = self._link_factory(device.kind, device_id, self.on_link_connected)
            self._links[device_id] = link
            link.start()
        print(f"[simulator] entities: +{ascii(added)} -{ascii(removed)}", flush=True)

    async def on_chaos(self, payload: bytes) -> None:
        if not self._chaos_enabled:
            print("[simulator] chaos command ignored (SIM_CHAOS_ENABLED is off)", flush=True)
            return
        try:
            cmd = decode(ChaosCommand, payload)
        except ValueError:
            return
        link = self._links.get(cmd.deviceId)
        if link is None:
            return
        print(f"[simulator] chaos {cmd.action} {ascii(cmd.deviceId)}", flush=True)
        if cmd.action == "crash":
            await link.crash()
        else:
            link.start()

    async def on_link_connected(self, link: DeviceLink) -> None:
        if link.kind == "robot":
            route = self._fleet.route_event(link.device_id, self._clock())
            if route is not None:
                await link.publish("event", route, qos=1)

    async def tick_once(self, now: float, dt: float) -> None:
        for _, device_id, telemetry in self._fleet.tick(now, dt):
            link = self._links.get(device_id)
            if link is not None and link.is_up:
                await link.publish("telemetry", telemetry, qos=0)
        for _, device_id, event in self._fleet.drain_events():
            link = self._links.get(device_id)
            if link is not None and link.is_up:
                await link.publish("event", event, qos=1)

    async def run_ticks(self) -> None:
        last = self._clock()
        while True:
            await asyncio.sleep(self._period)
            now = self._clock()
            await self.tick_once(now, now - last)
            last = now

    async def shutdown(self) -> None:
        for link in list(self._links.values()):
            await link.stop(clear=False)

    async def control_session(self, client_factory: Callable[[], aiomqtt.Client], connected: Callable[[], None]) -> None:
        async with client_factory() as client:
            await client.subscribe(entities_topic(self._site), qos=1)
            await client.subscribe(chaos_topic(self._site), qos=1)
            connected()
            print("[simulator] control connected", flush=True)
            async for message in client.messages:
                payload = message.payload if isinstance(message.payload, (bytes, bytearray)) else b""
                if str(message.topic) == entities_topic(self._site):
                    await self.on_entities(bytes(payload))
                else:
                    await self.on_chaos(bytes(payload))


async def main() -> None:
    site = os.environ.get("SDF_SITE", "local")
    host = os.environ.get("MQTT_HOST", "localhost")
    port = int(os.environ.get("MQTT_PORT", "1883"))
    keepalive = int(os.environ.get("SDF_DEVICE_KEEPALIVE", "5"))
    chaos = os.environ.get("SIM_CHAOS_ENABLED") == "1"

    def link_factory(kind, device_id, on_connected):
        return DeviceLink(site=site, kind=kind, device_id=device_id, on_connected=on_connected,
                          host=host, port=port, keepalive=keepalive)

    runner = SimulatorRunner(site=site, fleet=Fleet(seed=int(time.time()), now=time.time()),
                             link_factory=link_factory, chaos_enabled=chaos)

    def control_client():
        return aiomqtt.Client(hostname=host, port=port, identifier=f"sdf-sim-control-{site}", keepalive=15)

    print(f"[simulator] starting site={site} broker={host}:{port} keepalive={keepalive}s chaos={chaos}", flush=True)
    control = asyncio.create_task(reconnect_forever(
        lambda connected: runner.control_session(control_client, connected),
        label="simulator-control", errors=MQTT_ERRORS,
    ))
    ticks = asyncio.create_task(runner.run_ticks())
    stop = asyncio.Event()
    if sys.platform != "win32":
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
    try:
        await stop.wait()
    finally:
        control.cancel()
        ticks.cancel()
        await runner.shutdown()
        print("[simulator] stopped", flush=True)


if __name__ == "__main__":
    # aiomqtt needs add_reader(), which Windows' default Proactor loop lacks.
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None)
