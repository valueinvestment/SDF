import asyncio
import random
import time
from contextlib import suppress
from typing import Awaitable, Callable

import aiomqtt

from telemetry.codec import DispatchCmd, FleetEntities, FleetEntity, decode_event, decode_status, decode_telemetry, encode
from telemetry.reconnect import MIN_STABLE, reconnect_forever, supervise_forever
from telemetry.store import DeviceStateStore
from telemetry.topics import (TopicError, bridge_subscriptions, device_topic, entities_topic, parse_device_topic,
                             validate_site)

DISPATCH_TIMEOUT = 3.0  # QoS1 PUBACK wait -- same budget as the simulator's EVENT_TIMEOUT


def _as_bytes(payload) -> bytes:
    if payload is None:
        return b""
    if isinstance(payload, (bytes, bytearray)):
        return bytes(payload)
    return str(payload).encode("utf-8")


class MqttTransport:
    """api-side bridge (spec section 4): subscribes to every device of the site and
    feeds DeviceStateStore; publishes the desired entity set (retained) for the
    simulator. Persistent session so QoS1 status/event survive short bridge drops."""

    def __init__(
        self,
        store: DeviceStateStore,
        *,
        site: str,
        host: str,
        port: int = 1883,
        keepalive: int = 15,
        client_factory: Callable[[], aiomqtt.Client] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rand: Callable[[], float] = random.random,
        clock: Callable[[], float] = time.time,
        min_stable: float = MIN_STABLE,
    ):
        self._store = store
        self._site = validate_site(site)   # fail at startup, not inside the bridge task
        self._identifier = f"sdf-bridge-{site}"
        self._client_factory = client_factory or (lambda: aiomqtt.Client(
            hostname=host, port=port, identifier=self._identifier,
            keepalive=keepalive, clean_session=False,
        ))
        self._sleep = sleep
        self._rand = rand
        self._clock = clock
        self._min_stable = min_stable
        self._client: aiomqtt.Client | None = None
        self._entities: FleetEntities | None = None
        self._task: asyncio.Task | None = None
        self.broker_state = "reconnecting"
        self.reconnects = 0
        self.invalid_msgs = 0
        self.handler_errors = 0
        self.crashes = 0

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return  # idempotent: a second start() must not leak a second bridge task
        self._task = asyncio.create_task(supervise_forever(
            lambda: reconnect_forever(
                self._session, label="mqtt-bridge", errors=(aiomqtt.MqttError, OSError),
                sleep=self._sleep, rand=self._rand, on_retry=self._on_retry,
                min_stable=self._min_stable, client_id=self._identifier,
            ),
            label="mqtt-bridge", sleep=self._sleep, rand=self._rand, on_crash=self._on_crash,
        ))

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    def _on_retry(self) -> None:
        self.reconnects += 1

    def _on_crash(self, _exc: BaseException) -> None:
        # Shown by /health until the restarted loop reconnects; `crashes` stays as a record.
        self.broker_state = "failed"
        self.crashes += 1

    async def _session(self, connected: Callable[[], None]) -> None:
        try:
            async with self._client_factory() as client:
                self._client = client
                for topic in bridge_subscriptions(self._site):
                    await client.subscribe(topic, qos=1)
                self.broker_state = "connected"
                connected()   # reset backoff only once subscriptions succeeded (a broker that
                              # accepts CONNECT but rejects SUBSCRIBE must not be hammered at 1s)
                print("[mqtt-bridge] connected", flush=True)
                if self._entities is not None:
                    await self._publish_entities(client)
                async for message in client.messages:
                    self.handle_message(str(message.topic), _as_bytes(message.payload))
        finally:
            self._client = None
            self.broker_state = "reconnecting"

    def handle_message(self, topic: str, payload: bytes) -> None:
        try:
            info = parse_device_topic(topic)
        except TopicError:
            self.invalid_msgs += 1
            return
        if info.site != self._site:
            return
        try:
            if info.channel == "telemetry":
                apply, decoded = self._store.on_telemetry, decode_telemetry(info.kind, payload)
            elif info.channel == "status":
                apply, decoded = self._store.on_status, decode_status(payload)
            elif info.channel == "event":
                apply, decoded = self._store.on_event, decode_event(payload)
            else:
                return
        except ValueError:
            self.invalid_msgs += 1
            return
        try:
            apply(info.kind, info.device_id, decoded)
        except Exception as e:
            # Per-message boundary: one message the store cannot apply must not kill the
            # bridge task (that would freeze every device). Surfaced via health().handler_errors.
            self.handler_errors += 1
            print(f"[mqtt-bridge] store rejected {ascii(topic)}: {ascii(repr(e))}", flush=True)

    async def publish_entities(self, entities: list[FleetEntity]) -> None:
        self._store.set_known_devices({e.id: e.kind for e in entities})
        self._entities = FleetEntities(ts=int(self._clock() * 1000), entities=list(entities))
        client = self._client
        if client is None:
            return  # published by _session on the next connect
        try:
            await self._publish_entities(client)
        except aiomqtt.MqttError as e:
            # The session loop reconnects and republishes self._entities.
            print(f"[mqtt-bridge] entities publish failed, will retry on reconnect: {ascii(str(e))}", flush=True)

    async def _publish_entities(self, client) -> None:
        await client.publish(entities_topic(self._site), encode(self._entities), qos=1, retain=True)

    async def send_dispatch(self, robot_id: str, cmd: DispatchCmd) -> bool:
        """QoS 1, never retained: a reconnecting robot must not replay an old mission.
        Devices use clean sessions, so a command for an offline robot is not queued --
        Agent B never picks offline robots for that reason."""
        try:
            topic = device_topic(self._site, "robot", robot_id, "cmd")
        except TopicError as e:
            print(f"[mqtt-bridge] dispatch rejected: {ascii(str(e))}", flush=True)
            return False
        client = self._client
        if client is None:
            print(f"[mqtt-bridge] dispatch to {ascii(robot_id)} dropped: broker unavailable", flush=True)
            return False
        try:
            await client.publish(topic, encode(cmd), qos=1, retain=False, timeout=DISPATCH_TIMEOUT)
        except aiomqtt.MqttError as e:   # includes the PUBACK timeout
            print(f"[mqtt-bridge] dispatch to {ascii(robot_id)} failed: {ascii(str(e))}", flush=True)
            return False
        return True

    def health(self) -> dict:
        return {
            "transport": "mqtt",
            "broker": self.broker_state,
            "reconnects": self.reconnects,
            "invalid_msgs": self.invalid_msgs,
            "handler_errors": self.handler_errors,
            "crashes": self.crashes,
            "unknown_device_msgs": self._store.unknown_device_msgs,
            **self._store.counts(),
        }
