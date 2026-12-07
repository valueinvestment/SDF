"""Simulator process: one MQTT connection (and one LWT) per simulated device.

Run: python -m simulator.mqtt_runner   (env: MQTT_HOST, MQTT_PORT, SDF_SITE,
SDF_DEVICE_KEEPALIVE, SIM_CHAOS_ENABLED)
"""
import asyncio
import os
import random
import signal
import socket
import sys
import time
from collections import deque
from contextlib import suppress
from typing import Awaitable, Callable

import aiomqtt

from simulator.fleet import Fleet
from telemetry.codec import ChaosCommand, DeviceStatus, DispatchCmd, FleetEntities, decode, encode
from telemetry.reconnect import MIN_STABLE, reconnect_forever, supervise_forever
from telemetry.topics import TopicError, chaos_topic, device_topic, entities_topic, validate_id, validate_site

MQTT_ERRORS = (aiomqtt.MqttError, OSError)

# aiomqtt waits up to 10s by default even for QoS0 on a half-open socket.
TELEMETRY_TIMEOUT = 1.0   # QoS0
EVENT_TIMEOUT = 3.0       # QoS1 PUBACK
STATUS_TIMEOUT = 1.5      # retained online/offline (QoS1)
STOP_GRACE = 1.0          # per phase of a bounded task stop
EVENT_QUEUE_MAX = 64


def _ms(now: float) -> int:
    return int(now * 1000)


class DeviceLink:
    """One MQTT connection per simulated device, carrying that device's own LWT.

    publish() never blocks: it only enqueues. A per-session sender task drains the
    outbound buffer, so a stuck socket on one device cannot stall the 10Hz tick for the
    others. QoS0 telemetry keeps only the latest sample per channel; QoS1 events go to a
    bounded FIFO that drops (and logs) its oldest entry when full."""

    def __init__(
        self,
        *,
        site: str,
        kind: str,
        device_id: str,
        on_connected: Callable[["DeviceLink"], Awaitable[None]],
        on_command: Callable[["DeviceLink", bytes], Awaitable[None]] | None = None,
        host: str = "localhost",
        port: int = 1883,
        keepalive: int = 5,
        client_factory: Callable[..., aiomqtt.Client] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rand: Callable[[], float] = random.random,
        clock: Callable[[], float] = time.time,
        grace: float = STOP_GRACE,
        min_stable: float = MIN_STABLE,
    ):
        self.site, self.kind, self.device_id = site, kind, device_id
        self._on_connected = on_connected
        # Robots only: called with each payload received on the device's own cmd topic.
        self._on_command = on_command
        self._client_factory = client_factory or (lambda identifier, will: aiomqtt.Client(
            hostname=host, port=port, identifier=identifier, keepalive=keepalive,
            will=will, clean_session=True,
        ))
        self._sleep, self._rand, self._clock = sleep, rand, clock
        self._grace = grace
        self._min_stable = min_stable
        self._identifier = f"sdf-{site}-{device_id}"
        self._status_topic = device_topic(site, kind, device_id, "status")
        self._cmd_topic = device_topic(site, kind, device_id, "cmd")
        self._client: aiomqtt.Client | None = None
        self._task: asyncio.Task | None = None
        self._down = True
        # clear-flag of a stop() that found no live session: the next session (or a
        # one-shot connect) announces offline before anything else.
        self._pending_stop: bool | None = None
        self._latest: dict[str, object] = {}          # QoS0: channel -> newest model
        self._events: deque[tuple[str, object]] = deque()
        self._event_queue_max = EVENT_QUEUE_MAX
        self._wake = asyncio.Event()
        self.dropped_events = 0
        self.failed_publishes = 0

    @property
    def is_up(self) -> bool:
        return self._client is not None

    @property
    def queued_telemetry(self) -> int:
        return len(self._latest)

    def _log(self, msg: str) -> None:
        print(f"[device {ascii(self.device_id)}] {msg}", flush=True)

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._down = False
        self._pending_stop = None
        # Supervised: a non-MQTT exception (a bug) is logged and only this device's link
        # restarts after a backoff. Exiting the process instead would drop all 8 devices
        # (8 LWTs) for one device's bug, and a persistent bug would crash-loop the fleet.
        label = f"device {self.device_id}"
        self._task = asyncio.create_task(supervise_forever(
            lambda: reconnect_forever(
                self._session, label=label, errors=MQTT_ERRORS, sleep=self._sleep, rand=self._rand,
                should_stop=lambda: self._down, min_stable=self._min_stable, client_id=self._identifier,
            ),
            label=label, sleep=self._sleep, rand=self._rand, should_stop=lambda: self._down,
        ))

    async def _session(self, connected: Callable[[], None]) -> None:
        will = aiomqtt.Will(
            self._status_topic,
            encode(DeviceStatus(state="offline", ts=_ms(self._clock()), reason="lwt")),
            qos=1, retain=True,
        )
        try:
            async with self._client_factory(self._identifier, will) as client:
                # Expose the client before announcing online: a stop() from here on sees it
                # and queues offline *after* online on the same connection (no stale online).
                self._client = client
                if self._pending_stop is not None:
                    await self._announce_offline(client, clear=self._pending_stop)
                    self._pending_stop = None
                    return
                await client.publish(
                    self._status_topic,
                    encode(DeviceStatus(state="online", ts=_ms(self._clock()), reason="connect")),
                    qos=1, retain=True, timeout=STATUS_TIMEOUT,
                )
                if self._on_command is not None:
                    # clean_session=True: commands sent while this device was offline are
                    # not queued for it (the api only dispatches to online robots).
                    await client.subscribe(self._cmd_topic, qos=1, timeout=EVENT_TIMEOUT)
                connected()
                await self._on_connected(self)
                # The reader is what surfaces a dropped connection (aiomqtt raises MqttError
                # from the message iterator). Machines subscribe to nothing; robots read
                # their cmd topic.
                reader = asyncio.create_task(self._read(client))
                sender = asyncio.create_task(self._send_loop(client))
                try:
                    done, _ = await asyncio.wait({reader, sender}, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                finally:
                    reader.cancel()
                    sender.cancel()
                    # The first outcome was already raised above; this only reaps the other.
                    await asyncio.gather(reader, sender, return_exceptions=True)
        finally:
            self._client = None
            self._latest.clear()   # stale by the next connect; events are kept (QoS1)

    async def _read(self, client) -> None:
        async for message in client.messages:
            if self._on_command is None:
                continue
            payload = message.payload if isinstance(message.payload, (bytes, bytearray)) else b""
            try:
                await self._on_command(self, bytes(payload))
            except Exception as e:
                # A handler bug must not end the session (it would look like a dropped
                # connection and reconnect-loop forever on a redelivered command). Log it
                # loudly; the command is lost, like any other rejected one.
                self._log(f"command handler failed: {ascii(repr(e))}")

    async def _send_loop(self, client) -> None:
        # Never returns on its own: the session ends only via the reader (connection lost)
        # or cancellation. Returning on stop would make the session DISCONNECT while
        # stop() is still awaiting the offline status PUBACK.
        while True:
            await self._wake.wait()
            self._wake.clear()
            while self._events and not self._down:
                channel, model = self._events.popleft()
                await self._send(client, channel, model, qos=1, timeout=EVENT_TIMEOUT)
            latest, self._latest = self._latest, {}
            for channel, model in latest.items():
                if self._down:
                    break
                await self._send(client, channel, model, qos=0, timeout=TELEMETRY_TIMEOUT)

    async def _send(self, client, channel: str, model, *, qos: int, timeout: float) -> None:
        topic = device_topic(self.site, self.kind, self.device_id, channel)
        try:
            await client.publish(topic, encode(model), qos=qos, timeout=timeout)
        except aiomqtt.MqttError as e:
            # The session's reader owns reconnecting; QoS0 telemetry is best effort.
            self.failed_publishes += 1
            if qos > 0:
                self._log(f"{channel} publish failed, event lost: {ascii(str(e))}")

    def publish(self, channel: str, model, qos: int) -> bool:
        """Enqueue for the sender task; never blocks. False if the link is not up."""
        if self._client is None or self._down:
            return False
        if qos == 0:
            self._latest[channel] = model
        else:
            if len(self._events) >= self._event_queue_max:
                dropped_channel, dropped = self._events.popleft()
                self.dropped_events += 1
                self._log(f"outbound event queue full ({self._event_queue_max}); dropped oldest "
                          f"{dropped_channel} {ascii(getattr(dropped, 'type', type(dropped).__name__))}")
            self._events.append((channel, model))
        self._wake.set()
        return True

    def _discard_outbound(self) -> None:
        self._latest.clear()
        if self._events:
            self._log(f"discarding {len(self._events)} unsent event(s) on stop")
            self._events.clear()

    async def _announce_offline(self, client, *, clear: bool) -> None:
        try:
            await client.publish(
                self._status_topic,
                encode(DeviceStatus(state="offline", ts=_ms(self._clock()), reason="shutdown")),
                qos=1, retain=True, timeout=STATUS_TIMEOUT,
            )
            if clear:
                await client.publish(self._status_topic, b"", qos=1, retain=True, timeout=STATUS_TIMEOUT)
        except aiomqtt.MqttError as e:
            self._log(f"shutdown publish failed (LWT covers it): {ascii(str(e))}")
        else:
            self._log("published offline(shutdown)" + (" and cleared retained status" if clear else ""))

    async def stop(self, clear: bool = False) -> None:
        """Graceful: announce offline(shutdown) ourselves, optionally clear the retained
        status (device removed), then DISCONNECT -- so the broker does not fire the LWT."""
        self._down = True
        self._discard_outbound()
        client = self._client
        if client is not None:
            await self._announce_offline(client, clear=clear)
            await self._finish(cancel=True)
            return
        # No live session, but a connect may be in flight: let it finish and announce
        # offline first thing (see _session) instead of aborting it half-way.
        self._pending_stop = clear
        await self._finish(cancel=False)
        if self._pending_stop is not None:
            pending, self._pending_stop = self._pending_stop, None
            if pending:
                await self._clear_retained_once()

    async def _clear_retained_once(self) -> None:
        """Best effort: no session came up, but a retained status from an earlier run may
        remain. Same client id, so a half-open leftover session is taken over."""
        try:
            async with asyncio.timeout(self._grace + 2 * STATUS_TIMEOUT):
                async with self._client_factory(self._identifier, None) as client:
                    await self._announce_offline(client, clear=True)
        except (TimeoutError, *MQTT_ERRORS) as e:
            self._log(f"could not clear retained status: {ascii(repr(e))}")

    async def crash(self) -> None:
        """Drop the TCP connection without DISCONNECT so the broker publishes the LWT."""
        self._down = True
        self._discard_outbound()
        client = self._client
        if client is None:
            await self._finish(cancel=True)
            return
        # aiomqtt has no public "drop without DISCONNECT". shutdown() rather than close():
        # the fd stays valid under asyncio's reader and paho. The broker gets FIN (-> LWT);
        # paho reads EOF and tears the connection down itself, ending the session.
        sock = client._client.socket()
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError as e:
                self._log(f"crash: socket already gone: {ascii(str(e))}")
        await self._finish(cancel=False)

    async def _finish(self, *, cancel: bool) -> None:
        """End the session task within a bounded time, cancelling it if needed."""
        task, self._task = self._task, None
        if task is None:
            return
        if cancel:
            task.cancel()
        await asyncio.wait({task}, timeout=self._grace)
        if not task.done():
            task.cancel()   # e.g. aiomqtt's DISCONNECT wait on a half-open socket
            await asyncio.wait({task}, timeout=self._grace)
        if not task.done():
            self._log(f"session task did not stop within {2 * self._grace:.1f}s; abandoning it")
            return
        with suppress(asyncio.CancelledError, *MQTT_ERRORS):
            task.result()   # anything else is a bug and propagates


LinkFactory = Callable[
    [str, str, Callable[[DeviceLink], Awaitable[None]], Callable[[DeviceLink, bytes], Awaitable[None]] | None],
    DeviceLink,
]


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
        gone = [link for link in (self._links.pop(d, None) for d in removed) if link is not None]
        await asyncio.gather(*(link.stop(clear=True) for link in gone))
        for device_id in added:
            device = self._fleet.devices[device_id]
            on_command = self.on_command if device.kind == "robot" else None
            link = self._link_factory(device.kind, device_id, self.on_link_connected, on_command)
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
            await link.crash()   # bounded: returns within DeviceLink's grace
        else:
            link.start()

    async def on_command(self, link: DeviceLink, payload: bytes) -> None:
        try:
            cmd = decode(DispatchCmd, payload)
        except ValueError as e:
            print(f"[simulator] ignoring bad command for {ascii(link.device_id)}: {ascii(str(e))[:200]}", flush=True)
            return
        accepted = self._fleet.dispatch(link.device_id, cmd, self._clock())
        print(f"[simulator] cmd {ascii(cmd.missionId)} -> {ascii(link.device_id)} accepted={accepted}", flush=True)

    async def on_link_connected(self, link: DeviceLink) -> None:
        if link.kind == "robot":
            route = self._fleet.route_event(link.device_id, self._clock())
            if route is not None:
                link.publish("event", route, qos=1)

    async def tick_once(self, now: float, dt: float) -> None:
        # Enqueue only: each link's own sender task does the network I/O, so one stuck
        # connection cannot delay the others.
        for _, device_id, telemetry in self._fleet.tick(now, dt):
            link = self._links.get(device_id)
            if link is not None and link.is_up:
                link.publish("telemetry", telemetry, qos=0)
        for _, device_id, event in self._fleet.drain_events():
            link = self._links.get(device_id)
            if link is not None and link.is_up:
                link.publish("event", event, qos=1)

    async def run_ticks(self) -> None:
        last = self._clock()
        while True:
            await asyncio.sleep(self._period)
            now = self._clock()
            await self.tick_once(now, now - last)
            last = now

    async def shutdown(self) -> None:
        # Concurrently: every link's stop is bounded, so the whole fleet finishes well
        # inside Docker's 10s SIGTERM grace.
        await asyncio.gather(*(link.stop(clear=False) for link in list(self._links.values())))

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


async def supervise(control: asyncio.Task, ticks: asyncio.Task, stop: asyncio.Event,
                    runner: SimulatorRunner) -> int:
    """Wait for a stop request or for a worker task to die; shut down; return exit code.

    control/ticks never finish on their own, so either finishing means the process would
    otherwise be a zombie (connected, but no longer simulating or obeying commands)."""
    stop_wait = asyncio.create_task(stop.wait())
    done, _ = await asyncio.wait({control, ticks, stop_wait}, return_when=asyncio.FIRST_COMPLETED)
    t0 = time.monotonic()
    failed = False
    for name, task in (("control", control), ("ticks", ticks)):
        if task in done:
            failed = True
            exc = None if task.cancelled() else task.exception()
            detail = ascii(repr(exc)) if exc is not None else "ended unexpectedly"
            print(f"[simulator] {name} task died: {detail}", flush=True)
    stop_wait.cancel()
    ticks.cancel()
    control.cancel()
    # Control must be gone before links stop, or it could start/stop links mid-shutdown.
    await asyncio.wait({control, ticks}, timeout=STOP_GRACE)
    await runner.shutdown()
    code = 1 if failed else 0
    print(f"[simulator] stopped in {time.monotonic() - t0:.2f}s (exit {code})", flush=True)
    return code


async def main() -> int:
    site = validate_site(os.environ.get("SDF_SITE", "local"))   # fail fast, before any connection
    host = os.environ.get("MQTT_HOST", "localhost")
    port = int(os.environ.get("MQTT_PORT", "1883"))
    keepalive = int(os.environ.get("SDF_DEVICE_KEEPALIVE", "5"))
    chaos = os.environ.get("SIM_CHAOS_ENABLED") == "1"

    def link_factory(kind, device_id, on_connected, on_command):
        return DeviceLink(site=site, kind=kind, device_id=device_id, on_connected=on_connected,
                          on_command=on_command, host=host, port=port, keepalive=keepalive)

    runner = SimulatorRunner(site=site, fleet=Fleet(seed=int(time.time()), now=time.time()),
                             link_factory=link_factory, chaos_enabled=chaos)

    def control_client():
        return aiomqtt.Client(hostname=host, port=port, identifier=control_id, keepalive=15)

    control_id = f"sdf-sim-control-{site}"

    print(f"[simulator] starting site={site} broker={host}:{port} keepalive={keepalive}s chaos={chaos}", flush=True)
    control = asyncio.create_task(reconnect_forever(
        lambda connected: runner.control_session(control_client, connected),
        label="simulator-control", errors=MQTT_ERRORS, client_id=control_id,
    ))
    ticks = asyncio.create_task(runner.run_ticks())
    stop = asyncio.Event()
    if sys.platform != "win32":
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
    return await supervise(control, ticks, stop, runner)


if __name__ == "__main__":
    # aiomqtt needs add_reader(), which Windows' default Proactor loop lacks.
    sys.exit(asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None))
