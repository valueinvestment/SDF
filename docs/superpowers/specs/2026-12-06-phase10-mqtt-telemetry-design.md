# Phase 10 — MQTT 텔레메트리 설계

- 날짜: 2026-12-06
- 브랜치: `feat/phase10-mqtt`
- 범위: 10a(텔레메트리·단절 감지·로봇 순찰) → 10b(dispatch 명령·로봇 경로 추종). spec은 하나, plan·구현은 10a → 10b 순서.
- 후속: Phase 11(AWS 배포)은 이 문서의 컨테이너 구성(api + mosquitto + simulator)을 그대로 옮긴다.

## 1. 목표와 비목표

**목표**
1. 기계·로봇을 각각 독립 MQTT 장치로 시뮬레이션한다. 장치마다 연결 1개, LWT 1개.
2. 로봇의 위치는 장치(시뮬레이터)가 스스로 움직이며 발행하고, 프론트는 보고받은 위치만 렌더링한다(실무 AMR 플릿 관제와 같은 책임 분리).
3. FastAPI의 MQTT 브리지가 수신해 기존 WebSocket 채널(`sensor_update` 등)로 프론트에 전달한다.
4. 장치 단절(프로세스 crash, 네트워크 단절)을 stale 판정 + LWT로 감지해 화면에 `offline`으로 보인다.
5. 측정 (a) 발행→WS 수신 지연, (b) 장치 단절→화면 offline 표시 시간을 조건과 함께 기록한다.

**비목표**
- 인증·TLS(로컬 한정 익명 접속. 클라우드에서도 브로커는 태스크 내부 전용 → Phase 11 spec에서 다룸).
- 실제 로봇 하드웨어 연동(실기기라면 AWS IoT Core가 정답 — §11 참고).
- 구조화 로그·메트릭·알람(Phase 11b).
- `machine_detail`(2Hz 상세 데이터) 경로의 MQTT화. `DetailSimulator`는 api 내부에 그대로 둔다.

## 2. 현재 구조에서 확인된 사실 (2026-12-06, `main` 기준)

| 사실 | 위치 |
|---|---|
| 10Hz 루프가 `CollectorRegistry` 캐시를 읽어 `PipelineRegistry`를 거친 뒤 `sensor_update`를 브로드캐스트 | `apps/backend-sim/main.py` `simulation_loop` |
| 기계 데이터는 `SimulatorCollector`가 `SensorSimulator.tick()`을 0.1s마다 호출해 캐시에 넣음. 캐시가 `3 × poll_interval` 넘게 갱신 안 되면 `offline` | `plugins/simulator_collector.py`, `plugins/collector_registry.py` |
| 로봇 위치는 `sync_entities`로 받은 좌표에 고정. `move_robot`/`set_robot_status` 호출처 0 | `simulator/sensor_simulator.py` |
| 프론트 로봇 이동은 전부 클라이언트 순찰(`DEFAULT_PATROLS`). 서버 좌표는 waypoint가 없을 때만 쓰이므로 사실상 미사용 | `apps/host-twin/hooks/useThreeScene.ts:322-367` |
| `robot_dispatch`는 패널 표시용 상태만 갱신. 로봇을 움직이지 않음 | `hooks/useWebSocket.ts`, `hooks/useRobotDetail.ts` |
| 고장 주입 타이머가 api 루프 안에 있음 | `main.py` `simulation_loop` |
| 오케스트레이터가 분석용 값을 `simulator.tick()`으로 **새로** 생성 → 화면에 보인 값과 다름 | `agents/orchestrator.py` `_run_chain` |
| Agent B가 `MACHINE_POSITIONS[machine_id]`(정적 기본값)를 조회 → 사용자가 추가한 기계면 `KeyError` | `agents/agent_b.py` |
| 프론트 `MachineStatus`에 `offline` 존재, 색 매핑에 없어서 회색(`0x6b7280`) fallback | `packages/types/src/index.ts`, `lib/threeHelpers.ts` |
| WS URL은 이미 `NEXT_PUBLIC_WS_URL` 환경변수 | `apps/host-twin/app/page.tsx` |
| Docker 파일 없음 | — |

## 3. 접근 방식

**채택: 전송 비의존 장치 시뮬레이션 + 공통 `DeviceStateStore` + 전송 2종(loopback / MQTT).**

- 장치 로직(`MachineDevice`, `RobotDevice`, `Fleet`)은 전송을 모른다. `tick(dt)` → payload dict.
- api 측 `DeviceStateStore`가 장치 상태의 유일한 진실 공급원. 단절 판정(stale·LWT)도 여기 한 곳.
- `LoopbackTransport`(같은 프로세스, 브로커 없음)와 `MqttTransport`(aiomqtt) 둘 다 store의 같은 메서드(`on_telemetry`, `on_status`, `on_event`)를 호출한다. → 두 모드의 동작 차이는 "전송 경로"뿐.
- `TELEMETRY_TRANSPORT=loopback|mqtt`. 기본 `loopback`(pytest, Railway, 브로커 없는 로컬 실행 유지). docker-compose는 `mqtt`.
- 기존 플러그인 계약 유지: `DeviceStoreCollector`가 `Collector` 프로토콜을 구현해 `CollectorRegistry`에 등록 → `PipelineRegistry`·이상 감지·`plugin_error` 경로가 그대로 동작.

**기각한 대안**

| 대안 | 기각 사유 |
|---|---|
| MQTT 전용(in-process 모드 제거) | 코드는 줄지만 pytest·Railway·로컬 개발 전부 브로커 필요. Phase 11 전까지 배포 경로가 깨진다. |
| 브리지가 `sensor_update`를 직접 조립 | `PipelineRegistry`(플러그인 파이프라인)와 상태 전이 기반 이상 감지를 우회 → 에이전트 체인이 MQTT 모드에서만 다르게 동작. |
| 브라우저가 MQTT over WebSocket으로 직접 구독 | 브로커를 인터넷에 노출(인증·ACL·TLS 부담), 에이전트 체인·플러그인 파이프라인 우회, 프론트에 MQTT 클라이언트·토픽 지식 유입. |
| 시뮬레이터가 연결 1개로 모든 장치 대행 | LWT가 프로세스 단위라 "로봇 1대 단절"을 표현할 수 없음. 실무에서 장치=클라이언트 구조와 다름. |
| 장치마다 OS 프로세스 1개 | 단절 재현은 가장 실제적이지만 장치 8개 = 파이썬 프로세스 8개 → Phase 11 Fargate 메모리 비용 증가. 단일 프로세스 내 장치별 연결 + chaos 명령(§6.4)으로 대체. |

## 4. 구성 요소

```
[simulator 프로세스]  python -m simulator.mqtt_runner
   Fleet ─ MachineDevice × N, RobotDevice × M      (10Hz tick)
   장치마다 aiomqtt.Client 1개 (client_id = sdf-{site}-{id}, will = status offline retained)
        │ telemetry(QoS0) / status(QoS1, retained) / event(QoS1)
        ▼                                           ▲ cmd(QoS1, 10b)   ▲ fleet/entities(QoS1, retained)
[mosquitto]  ◄──────────────────────────────────────┴──────────────────┘
        │ 구독: sdf/{site}/+/+/telemetry|status|event
        ▼
[api]  MqttTransport ─► DeviceStateStore ─► DeviceStoreCollector ─► CollectorRegistry ─► PipelineRegistry
                              │                                                               │
                              └─► robots_snapshot / robot_route / src_ts ──► simulation_loop(10Hz) ─► WS
       (loopback 모드: LoopbackTransport가 같은 Fleet을 api 안에서 10Hz로 돌려 store에 직접 기록)
```

### 4.1 파일 구성 (apps/backend-sim)

| 파일 | 책임 |
|---|---|
| `simulator/devices.py` | `MachineDevice`(센서값·자체 고장 타이머), `RobotDevice`(순찰·임무 경로 추종·heading). 순수 로직, 시간은 `tick(dt, now)` 인자로 주입 |
| `simulator/fleet.py` | `Fleet`: 엔티티 목록 reconcile(추가/삭제/홈 위치 변경), `tick_all()`, 장치 조회 |
| `simulator/mqtt_runner.py` | 시뮬레이터 프로세스 진입점. `fleet/entities` 구독 → Fleet reconcile, 장치별 클라이언트 수명 관리, chaos 처리, 10Hz 발행 |
| `telemetry/topics.py` | 토픽 빌드/파싱(`TopicInfo(site, kind, device_id, channel)`), 구독 패턴 |
| `telemetry/codec.py` | payload pydantic 모델 + encode/decode. 잘못된 payload는 `ValueError` |
| `telemetry/store.py` | `DeviceStateStore`: 장치별 마지막 telemetry·수신 시각(monotonic)·status·route, 단절 판정, 스냅샷 생성 |
| `telemetry/backoff.py` | 지수 백오프 순수 함수(1s → 30s, ±20% jitter) |
| `telemetry/transport.py` | `Transport` 프로토콜(`start`, `stop`, `publish_entities`, `send_dispatch`, `health`), `LoopbackTransport` |
| `telemetry/mqtt_transport.py` | `MqttTransport`: aiomqtt 구독·재연결 루프·발행 |
| `telemetry/collector.py` | `DeviceStoreCollector`(Collector 프로토콜 구현) |
| `Dockerfile`, `.dockerignore` | api·simulator 공용 이미지(command만 다름) |

저장소 루트: `docker-compose.yml`, `deploy/mosquitto/mosquitto.conf`.
측정 스크립트: `apps/backend-sim/scripts/measure/e2e_latency.py`, `disconnect_latency.py`.

추가 모듈: `telemetry/reconnect.py`(브리지·장치 링크·시뮬레이터 제어 연결이 공유하는 재연결 루프), `telemetry/factory.py`(환경변수 → Transport 생성), `apps/backend-sim/scripts/measure/stats.py`(백분위 계산, 테스트 대상).

**고장 주입 빈도 유지**: 지금은 api 루프가 "한 번에 기계 1대, 60~120s 간격, 30s 지속"으로 고장을 낸다. 기계마다 독립 타이머를 두면 고장(=에이전트 체인 LLM 호출)이 기계 수만큼 늘어나므로, 같은 규칙의 스케줄러를 `Fleet`(시뮬레이터 프로세스)에 두고 `MachineDevice.start_fault()`를 호출한다. 고장은 여전히 장치 쪽에서 발생하고 api는 telemetry의 status로만 안다.

**`DetailSimulator` 로봇 부분 제거**: `robot_path`는 store의 route에서 만들므로 `sync_robots`·`has_robot`·`get_robot_path`와 해당 테스트를 제거한다.

**제거/교체**: `simulator/sensor_simulator.py`(`SensorSimulator`) → `devices.py`+`fleet.py`. `plugins/simulator_collector.py` → `telemetry/collector.py`. `plugins/installed.py`는 `DeviceStoreCollector`를 등록. 관련 테스트(`test_simulator.py`, `test_simulator_collector.py`, `test_installed.py`)는 새 모듈 기준으로 이관. `MACHINE_POSITIONS`/`ROBOT_POSITIONS`는 `simulator/fleet.py`의 `DEFAULT_ENTITIES`로 이동(`DetailSimulator` 초기값도 이것을 사용). 문서(`docs/ARCHITECTURE.md`, `HOW_TO_RUN.md`)의 해당 언급은 구현 마지막 태스크에서 갱신.

### 4.2 api 내부 변경

- `main.py`: `SensorSimulator`·고장 타이머 제거. `transport`(환경변수로 선택)·`store`·`DeviceStoreCollector` 조립. `simulation_loop`는 robots를 `store.robots_snapshot()`, `srcTs`를 `store.src_ts()`에서 가져온다.
- **fault 해제 처리 일반화**: 루프의 상태 전이 감지에서 `fault → (fault 아님)` 전이 시 `detail_sim.clear_faults(mid)` 호출(기존엔 타이머가 호출). 두 전송 모드 공통.
- **마지막 스냅샷 보관**: `simulation_loop`가 마지막으로 브로드캐스트한 `SensorSnapshot`을 `latest_snapshot` 홀더에 저장. 오케스트레이터는 `simulator.tick()` 대신 이것을 읽는다.
- `WebSocketGateway._handle_sync_entities`: 시뮬레이터 직접 조작 대신 `transport.publish_entities(entities)` 호출(+ `DetailSimulator` 동기화와 entity registry는 기존대로). store의 "알려진 장치 집합"도 이 목록으로 갱신.
- 시작 시 `DEFAULT_ENTITIES`로 `publish_entities` 1회(프론트 접속 전에도 장치가 돌도록). api 재시작 직후엔 기본 레이아웃이 다시 발행되지만, 프론트가 재접속하며 `sync_entities`를 즉시 보내므로 곧 덮인다.
- Agent B: 기계 위치를 엔티티 목록(`gateway` registry의 좌표)에서 조회 → 사용자 추가 기계 `KeyError` 해소. 후보 로봇에서 `offline` 제외(10a). fallback이 무조건 `R1`을 고르던 것을 "idle 로봇 중 최근접, idle이 없으면 기계 앞에서 대기 중인(`arrived`) 로봇 중 최근접, 둘 다 없으면 dispatch 생략"으로 변경(10b). 이동 중(`moving`)·출동 중(`dispatched`)·`offline` 로봇은 절대 고르지 않는다(진행 중 임무를 조용히 덮어쓰거나, clean session이라 큐잉되지 않는 명령을 보내는 것을 막기 위해).
- `/health`에 `telemetry: {transport, broker: "connected"|"reconnecting"|"failed"|"n/a", reconnects, crashes, devices_online, devices_offline, ...}` 추가. `failed`는 브리지 태스크가 MQTT 외 예외로 죽어 supervisor가 재시작을 기다리는 동안의 상태, `crashes`는 그 누적 횟수.

## 5. 토픽·payload·QoS

`{site}` = `SDF_SITE`(기본 `local`). `{kind}` ∈ `machine | robot`. ID는 프론트 엔티티 ID 그대로(`/`, `+`, `#` 포함 ID는 거부·로그).

| 토픽 | 방향 | QoS | retained | 근거 |
|---|---|---|---|---|
| `sdf/{site}/{kind}/{id}/telemetry` | 장치→api | 0 | ✗ | 10Hz, 최신값만 의미. 재전송된 값은 이미 낡음. 유실 1건은 다음 100ms에 복구 |
| `sdf/{site}/{kind}/{id}/status` | 장치(LWT 포함)→api | 1 | ✓ | 드문 상태 전이 + 나중에 구독한 쪽(재시작한 브리지)도 현재 상태를 즉시 알아야 함 |
| `sdf/{site}/{kind}/{id}/event` | 장치→api | 1 | ✗ | `route_changed`·`mission_accepted`·`arrived`. 드물고 유실 불가 |
| `sdf/{site}/robot/{id}/cmd` | api→장치 (10b) | 1 | ✗ | dispatch 유실 불가. retained 금지(재접속 장치가 지난 임무를 재실행하면 안 됨) |
| `sdf/{site}/fleet/entities` | api→시뮬레이터 | 1 | ✓ | 원하는 장치 집합(desired state) 선언. 시뮬레이터 재시작 시 retained로 즉시 복원 |
| `sdf/{site}/sim/chaos` | 측정 스크립트→시뮬레이터 | 1 | ✗ | `SIM_CHAOS_ENABLED=1`일 때만 처리. 측정·장애 훈련 전용 |

브리지 구독: `sdf/{site}/+/+/telemetry`, `sdf/{site}/+/+/status`, `sdf/{site}/+/+/event` (QoS 1로 구독 — 실제 전달 QoS는 발행 QoS와 구독 QoS 중 낮은 값이라 telemetry는 0 유지).

**payload (JSON, 시각은 Unix ms)**

```jsonc
// machine telemetry
{"ts": 1765000000123, "seq": 42, "vibration": 41.2, "temperature": 63.0, "current": 12.4, "status": "normal"}
// robot telemetry
{"ts": 1765000000123, "seq": 42, "x": 10.4, "y": 10.0, "heading": 90.0, "status": "idle"}
// status (online은 연결 직후 장치가 발행, offline은 LWT 또는 정상 종료 시 장치가 발행)
{"state": "online", "ts": 1765000000000, "reason": "connect"}
{"state": "offline", "ts": 1765000000000, "reason": "lwt"}       // LWT payload는 연결 시점에 고정 → ts = 연결 시각
{"state": "offline", "ts": 1765000009000, "reason": "shutdown"}
// event
{"type": "route_changed", "ts": ..., "pathType": "idle_patrol", "waypoints": [[10,10],[14,10],[14,14],[10,14]], "targetEntityId": null, "eta": 0}
{"type": "mission_accepted", "ts": ..., "missionId": "m-..."}   // 10b
{"type": "arrived", "ts": ..., "missionId": "m-..."}            // 10b
// cmd (10b)
{"type": "dispatch", "missionId": "m-...", "targetMachineId": "M3", "path": [[x,y],...], "issuedAt": ...}
// fleet/entities
{"ts": ..., "entities": [{"id": "M1", "kind": "machine", "x": 3.0, "z": 3.0}, ...]}
// sim/chaos
{"deviceId": "R1", "action": "crash" | "revive"}
```

**세션 정책**
- 브리지: 고정 client id `sdf-bridge-{site}`, persistent session(`clean_start=False`) → 브리지가 잠깐 끊겨도 QoS1 event·status가 브로커에 보관됐다가 재연결 시 전달.
- 장치: clean session. offline 중 쌓인 cmd를 재접속 후 실행하지 않도록(낡은 임무 방지). 따라서 api는 offline 로봇에 dispatch하지 않는다(§4.2 Agent B).
- keepalive: 장치 `SDF_DEVICE_KEEPALIVE`(기본 5s), 브리지 `SDF_BRIDGE_KEEPALIVE`(기본 15s).

## 6. 상태 모델과 단절 감지

### 6.1 DeviceStateStore 판정 규칙

장치 하나의 표시 상태:

1. 엔티티 목록에 없는 장치 → 무시(수신 카운트만 `unknown_device_msgs`로 증가).
2. 엔티티 목록엔 있으나 telemetry를 한 번도 못 받음 → 스냅샷에서 생략(기존 루프의 "아직 수집 전" 동작과 동일).
3. 마지막 status가 `offline`이고 그 이후 telemetry 수신 없음 → **offline**.
4. 마지막 telemetry 수신 후 `SDF_STALE_SEC`(기본 1.0s) 경과 → **offline**.
5. 그 외 → 장치가 보고한 status.

- 경과 시간은 **api 수신 시각(monotonic)** 기준. 장치 시계 오차와 무관.
- offline 기계: 마지막 센서값 + `status="offline"`(기존 `CollectorRegistry` offline 표현과 동일).
- offline 로봇: 마지막 위치·heading + `status="offline"` → 프론트에서 그 자리에 멈춘 회색 로봇.
- 복구: 새 telemetry가 오면 규칙 5로 즉시 복귀. `online` status 수신만으로는 복구하지 않음(데이터가 실제로 흘러야 정상).

### 6.2 두 단계 감지의 역할

| 단계 | 기준 | 지연(설정 기본값 기준, 예상치 — 실측은 §9) | 의미 |
|---|---|---|---|
| stale | telemetry 공백 `SDF_STALE_SEC` | ~1s | 화면 반응. 원인 불문(장치·네트워크·브로커) |
| LWT | 브로커가 DISCONNECT 없는 연결 종료를 감지 | 아래 두 경우로 나뉨 | 연결 단절 **확정** + retained로 늦게 붙은 구독자도 앎. 이후 운영 알람(11b)의 근거 |

LWT 발행 시점은 끊기는 방식에 따라 다르다(예상치, 실측은 §9):
- **소켓이 닫히는 단절**(프로세스 crash·kill, 소켓 close): OS가 FIN/RST를 보내므로 브로커가 즉시 감지 → LWT가 stale보다 **먼저** 도착할 수 있다.
- **소켓이 열린 채 멈추는 단절**(프로세스 hang, 네트워크 단절): 브로커는 `keepalive × 1.5` 동안 PINGREQ가 없어야 감지 → keepalive 5s면 ~7.5s. 이 구간을 stale(~1s)이 메운다.

측정 (b)는 두 경우를 모두 재현해 stale·LWT 도착 시각을 각각 기록한다.

### 6.3 장치 수명 (시뮬레이터)

- 생성: `fleet/entities`에 새 ID → 클라이언트 연결(will 설정) → `status online`(retained) → `route_changed`(로봇) → telemetry 시작.
- 홈 위치 변경(에디터에서 엔티티 이동): 기계는 좌표만 갱신. 로봇은 현재 임무를 취소하고 새 홈으로 순간 이동 후 순찰 재시작 + `route_changed`.
- 제거: `status offline(reason=shutdown)` 발행 → 빈 retained payload로 status 토픽 삭제 → DISCONNECT.
- 프로세스 정상 종료(SIGTERM): 모든 장치 `offline(reason=shutdown)` 후 DISCONNECT. 강제 종료(SIGKILL)는 LWT로 처리.

### 6.4 chaos (측정·장애 훈련)

- `crash`: 해당 장치의 TCP 연결을 DISCONNECT 없이 끊는다(`socket.shutdown(SHUT_RDWR)`) → 브로커가 FIN을 받아 **즉시** LWT 발행(keepalive 만료를 기다리지 않음, §6.2). 장치는 `revive`까지 재접속하지 않는다.
- `revive`: 정상 생성 절차로 재접속.
- `SIM_CHAOS_ENABLED`가 꺼져 있으면 무시하고 로그만 남긴다.
- 프로세스 전체 단절은 chaos가 아니라 `docker kill`(SIGKILL)로 재현.

### 6.5 브로커 다운 (api 브리지)

- 연결 실패·끊김 시 `telemetry/backoff.py` 지수 백오프(1, 2, 4, … 최대 30s, ±20% jitter)로 무한 재시도. 연결 성공 시 백오프 초기화. 시도마다 ASCII 로그 1줄 + `reconnects` 카운터 증가.
- 재시도는 단일 태스크 안의 루프(태스크를 새로 만들지 않음) → 태스크 누수 없음. `stop()` 시 취소.
- 다운 동안: telemetry가 끊기므로 §6.1 규칙 4로 모든 장치가 1s 안에 offline(회색). WS 연결 자체는 유지. `/health.telemetry.broker = "reconnecting"`.
- 복구: 재구독 → retained status 재수신 + telemetry 재개 → 정상 복귀. 프론트 변경 없음.
- 시뮬레이터 쪽 장치 클라이언트도 같은 백오프로 재연결.

## 7. 로봇 동작

**10a — 순찰**
- 상태: `idle`(순찰 중, 임무 없음). 순찰 경로는 프론트 `useThreeScene.ts`의 규칙을 백엔드로 이동: 기본 로봇(R1~R3)은 `DEFAULT_PATROLS`의 고정 경로, 그 외는 홈 위치 기준 4점 사각(`+4` 오프셋). 홈 위치가 바뀐 기본 로봇은 사각 규칙으로 전환. 경로 끝에 도달하면 첫 점으로 돌아가 순환.
- 속도 `0.5 units/s`(현재 프론트 `ROBOT_SPEED`와 동일 → 화면 체감 변화 없음). heading은 진행 방향(도).
- 경로가 바뀔 때마다 `route_changed` event 발행 → store가 보관 → `detail_loop`의 `robot_path`는 `DetailSimulator.get_robot_path` 대신 store의 route로 생성(`pathType: "idle_patrol" | "dispatch"`, `currentPos`, `recommendedPath`, `targetEntityId`, `eta`). `RobotPathDetail` 스키마 변경 없음.

**10b — 임무**
- 오케스트레이터가 `robot_dispatch` 브로드캐스트 직후 `transport.send_dispatch(cmd)` (loopback은 Fleet에 직접 전달).
- 장치: `mission_accepted` event → 상태 `dispatched`(1 tick) → `moving`(경로 추종) → 마지막 waypoint 도달 시 `arrived` event + 상태 `arrived` → `ARRIVED_HOLD_SEC`(simulator/devices.py 상수 10s, env 없음) 후 `route_changed(idle_patrol)` + `idle`.
- 임무 중 새 cmd: 기존 임무를 대체(`mission_accepted` 재발행).
- 경로가 비어 있으면(LLM fallback) 현재 위치→대상 기계 좌표 직선 경로를 장치가 생성.

## 8. 프론트엔드 변경

WS 메시지 스키마는 **추가만** 한다. CLAUDE.md 규칙("바꿔야 하면 spec에 사유를 적는다")에 따른 사유:

| 변경 | 종류 | 사유 |
|---|---|---|
| `RobotStatus`에 `"offline"` 추가 | enum 값 추가 | 로봇 단절을 표현할 값이 없음. 기계는 이미 `offline` 보유 → 대칭 |
| `SensorSnapshot.srcTs?: Record<string, number>` | 선택 필드 추가 | 장치별 마지막 telemetry 발행 시각. 측정 (a)의 기준점. 기존 소비자는 무시 |

렌더링 동작 변경:
- `useThreeScene` 애니메이션 루프가 store의 `demoMode`를 읽어 분기(WS는 데모 모드가 아닐 때만 연결되므로 "데모 아님 = 서버가 위치의 주인").
  - 데모 아님: 클라이언트 순찰 waypoint를 쓰지 않고 `robotPosRef`(보고 위치)로만 보간. 연결이 끊긴 동안은 마지막 보고 위치에 머문다. `robot_path`는 경로 선만 갱신(`updatePathLine`)하고, 메시를 움직이던 `updateRobotPath`는 호출처가 사라지므로 제거.
  - 데모: 현재 동작 그대로(클라이언트 순찰).
  - 이동 계산은 순수 함수 `lib/robotMotion.ts`로 분리해 vitest로 검증.
- 로봇 재질: `status === "offline"`이면 회색. 기계: 구현 중 확인한 결과 3D 씬은 기계 status 색을 원래 적용하지 않았다(`getMachineMaterial` 미사용, 재질은 기계 간 공유). 그래서 offline 기계는 메시별로 공유 회색 재질로 교체하고 원래 재질을 userData에 보관했다가 복구(`setMachineOffline`). `STATUS_COLORS.offline` 추가.
- 구현 중 발견한 기존 버그: `useWebSocket`이 `sensor_update`를 큐를 거치지 않고 즉시 적용하면서 `robotPosRef` 갱신이 죽은 코드가 되어 있었다(클라이언트 순찰이 가리고 있었음). `applySensorUpdate`로 추출해 즉시 경로에서 갱신.
- 보간 속도: 보고 위치와의 거리가 2 units 이상이면(재접속·홈 이동) 즉시 스냅, 아니면 `FOLLOW_SPEED` = 로봇 속도(`ROBOT_SPEED`)의 **2배**로 보고 위치를 쫓는다(의도된 값). 실제 로봇 속도와 같으면 수신 지연만큼 생긴 간격이 영원히 줄지 않으므로, 더 빠르게 쫓아 렌더링이 보고 위치에 따라붙게 한다.

## 9. 측정 계획

공통 조건(결과 문서에 실측값으로 기록): OS, Docker Desktop 버전, CPU, 장치 수(기본 기계 5 + 로봇 3), `SDF_STALE_SEC`, `SDF_DEVICE_KEEPALIVE`, mosquitto 버전, 커밋 해시. 모두 `docker compose up` 상태에서 같은 호스트에서 실행. 원시값은 `docs/measurements/raw/phase10-*.csv`, 요약은 `docs/measurements/phase10.md`. **측정하지 못한 항목은 '미측정'으로 남긴다.**

**(a) 발행 → WS 수신 지연** — `scripts/measure/e2e_latency.py`
- WS(`ws://localhost:8000/ws`) 클라이언트로 접속해 `sensor_update`마다 `recv_ms - srcTs[id]` 계산. 직전 스냅샷 대비 `srcTs[id]`가 바뀐 장치만 샘플로 사용(같은 발행값 중복 계수 방지).
- 60초 × 3회, p50/p95/max.
- 한계(문서에 명시): 측정 지점은 브라우저가 아닌 같은 호스트의 WS 클라이언트(렌더링 제외). api 10Hz 루프의 샘플링 대기(0~100ms)가 포함되며 이는 설계상 의도(WS 10Hz 제한). 같은 호스트라 시계 오차 없음.
- 비교 기준: 같은 스크립트를 `TELEMETRY_TRANSPORT=loopback`으로도 실행해 MQTT 경로가 추가한 지연을 분리.

**(b) 단절 → offline 표시** — `scripts/measure/disconnect_latency.py`
- 시나리오 `crash`(장치 1대, 소켓 close): `sim/chaos {R1, crash}` 발행 직전 `t0` → WS에서 `robots.R1.status == "offline"` 첫 수신 `t_ui` → MQTT에서 `R1/status` offline(reason=lwt) 수신 `t_lwt`. 매 회 `revive` 후 정상 복귀 확인. 10회.
- 시나리오 `kill`(프로세스 전체, SIGKILL): `docker kill sdf-simulator` 직전 `t0` → 모든 장치 offline 표시 `t_ui` → 모든 장치 LWT 수신 `t_lwt`. 3회(매회 `docker start` 후 전 장치 복귀 대기).
- 시나리오 `pause`(프로세스 hang, 소켓 유지): `docker pause sdf-simulator` 직전 `t0` → `t_ui`·`t_lwt` 동일 기준. 3회(매회 `docker unpause`).
- `pause`는 keepalive 5s(기본)와 2s 두 조건(`SDF_DEVICE_KEEPALIVE`로 simulator 재기동). `crash`·`kill`은 keepalive와 무관하다는 예상을 5s 조건 결과로 확인.

## 10. 실행 환경

- `docker-compose.yml`(루트): `mosquitto`(eclipse-mosquitto:2), `api`(`TELEMETRY_TRANSPORT=mqtt`, 8000 노출), `simulator`(`python -m simulator.mqtt_runner`, `SIM_CHAOS_ENABLED=1`). api·simulator는 같은 이미지. 프론트는 호스트에서 `pnpm dev`(`NEXT_PUBLIC_WS_URL` 기본값 그대로).
- `deploy/mosquitto/mosquitto.conf`: `listener 1883`, `allow_anonymous true`(주석: 로컬 전용, 클라우드는 태스크 내부 전용 + Phase 11 spec), `persistence true`. 호스트 포트는 `127.0.0.1:1883`에만 바인딩(측정 스크립트용).
- 의존성 추가: `aiomqtt`(api·simulator). 테스트 마커 `mqtt` 등록.
- **Windows 위험**: aiomqtt(paho)는 `add_reader`를 쓰므로 Windows `ProactorEventLoop`에서 동작하지 않는다. 컨테이너(Linux)는 영향 없음. loopback 모드는 aiomqtt를 import하지 않는다(지연 import).
  - 시뮬레이터·측정 스크립트: `asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)`(win32 한정).
  - api: uvicorn은 `--reload`일 때 Windows에서도 Selector 루프를 쓴다(기존 `pnpm dev` 스크립트가 `--reload`). plan 첫 태스크에서 설치된 uvicorn 버전으로 이를 검증하고, 아니면 우회 방법을 문서화한다.
  - MQTT 통합 테스트(`@pytest.mark.mqtt`)는 compose 컨테이너 안에서 실행(`SDF_MQTT_TEST_HOST` 미설정 시 skip).
- **줄바꿈**: 이 저장소는 `core.autocrlf=true`. 컨테이너에 마운트되는 `deploy/**`는 `.gitattributes`로 LF 고정.
- 로그 문자열은 ASCII만 사용(Windows cp949 콘솔 크래시 이력).

## 11. 대안 검토 메모 (면접 대비)

- **aiomqtt 선택**: asyncio 네이티브(`async with`, `async for message`) → FastAPI 이벤트 루프와 같은 루프에서 동작, 스레드 브리징 불필요. paho 직접 사용은 콜백 스레드 → asyncio 큐 연결 코드가 필요. gmqtt는 유지보수 활동이 적음. amqtt는 브로커 겸용이라 과함.
- **mosquitto vs AWS IoT Core**: 시뮬레이터가 같은 태스크 안에 있으므로 브로커를 외부에 열 필요가 없다(NLB·TLS·인증서 비용 0). 실제 로봇이 공장 네트워크에서 붙는 단계라면 장치별 X.509 인증서·정책·Device Shadow를 제공하는 IoT Core가 맞다. 토픽 설계(`sdf/{site}/{kind}/{id}/…`)는 IoT Core 정책 변수(`${iot:ClientId}`)와 호환되도록 장치 ID를 토픽 레벨에 둔다.
- **QoS 2 미사용**: dispatch는 `missionId`로 장치가 중복을 무시할 수 있어(멱등) QoS 1 + 멱등 처리로 충분. QoS 2는 4-way handshake 비용.

## 12. 테스트 계획

**pytest (apps/backend-sim/tests)**
- `test_topics.py`: 빌드/파싱 왕복, 잘못된 레벨 수·kind·채널 거부, 금지 문자 ID 거부.
- `test_codec.py`: 각 payload 인코드/디코드, 필수 필드 누락 거부.
- `test_device_store.py`: 규칙 1~5 각각, offline 후 telemetry 복구, `online`만으로는 복구 안 됨, 장치 제거, offline 로봇 마지막 위치 유지, `src_ts`. 시간은 주입 가능한 clock으로.
- `test_backoff.py`: 증가·상한·jitter 범위·초기화.
- `test_devices.py`: 기계 고장 타이머 전이, 로봇 순찰 순환·heading·`route_changed` 발생, (10b) 임무 수락→이동→도착→hold→순찰 복귀, 빈 경로 직선 생성, 임무 대체.
- `test_fleet.py`: reconcile 추가/삭제/홈 이동.
- `test_loopback_transport.py`: Fleet → store 경로가 MQTT 경로와 같은 store API를 쓰는지.
- `test_mqtt_transport.py`: 가짜 client factory로 메시지 라우팅(채널별 store 메서드 호출), 연결 실패 시 백오프 대기 후 재시도, 성공 시 초기화, `stop()` 시 태스크 종료(누수 없음).
- `test_main_loop.py`(또는 기존 통합 테스트 확장): fault→normal 전이 시 `clear_faults`, `latest_snapshot` 갱신.
- `test_agents.py` 확장: offline 로봇 제외, 사용자 추가 기계 위치 조회, (10b) fallback 최근접 online 로봇.
- `test_mqtt_integration.py` (`@pytest.mark.mqtt`, 브로커 미가용 시 skip): 실제 mosquitto로 retained status, LWT 발행(소켓 강제 close), 브리지 재구독 시 retained 재수신.

**vitest (apps/host-twin)**
- `followReportedPose=true`면 보고 위치로 이동하고 클라이언트 순찰 미사용, `false`면 기존 순찰.
- 로봇 `offline` 재질 회색, `STATUS_COLORS.offline` 존재.
- `robot_path` 수신 시 연결 모드에선 `updateRobotPath` 미호출.

## 13. 수용 기준

10a
- [ ] `docker compose up` + `pnpm dev`로 기계 5·로봇 3이 보이고 로봇이 백엔드 순찰로 움직인다.
- [ ] `TELEMETRY_TRANSPORT=loopback`(기본)에서도 같은 화면 동작.
- [ ] chaos crash → 로봇이 제자리에서 회색으로 멈춘다 → revive → 복귀.
- [ ] mosquitto 중지 → 전 장치 회색, `/health` reconnecting → 재기동 → 자동 복구.
- [ ] 에디터에서 엔티티 추가/삭제/이동이 시뮬레이터 장치에 반영된다.
- [ ] pytest·vitest·typecheck 통과, `docs/measurements/phase10.md`에 (a)(b) 기록(또는 '미측정' 사유).

10b
- [ ] 이상 감지 → 에이전트 체인 → 선택된 로봇이 실제로 경로를 따라 기계까지 이동 → arrived → 순찰 복귀.
- [ ] offline 로봇은 dispatch 후보에서 제외된다.
