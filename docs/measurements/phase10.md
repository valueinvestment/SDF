# Phase 10 측정 결과

## 조건
- 커밋: (a) 589f714 / 측정일 2026-12-06. (b) 69c4e82 / 측정일 2026-12-07 (v2, 아래 참고).
- 호스트: Microsoft Windows 11 Pro, AMD Ryzen 5 5500GT with Radeon Graphics, Docker 29.3.0 (build 5927d80), Compose v5.1.0, Mosquitto 2.1.4. Docker Desktop 버전: (a) 측정 당시 기록 없음, (b) v2 측정 시 4.66.0 (222299) (`docker version --format '{{.Server.Platform.Name}}'`).
- 구성: docker compose (mosquitto + api + simulator), 장치 8 (기계 5, 로봇 3), 같은 호스트에서 측정. 각 측정 직전 `docker compose up -d --build`로 해당 커밋 기준 이미지 재빌드.
- 설정: SDF_STALE_SEC=1.0, SDF_DEVICE_KEEPALIVE=5 (v2에서도 `docker exec sdf-simulator env`로 5 확인; v1의 pause 2s 조건만 2 — `docker exec sdf-simulator env`와 시뮬레이터 시작 로그 `keepalive=2s`로 적용 확인), SDF_BRIDGE_KEEPALIVE=15, api 루프 10Hz
- 측정 스크립트: `apps/backend-sim/scripts/measure/e2e_latency.py`, `disconnect_latency.py` (호스트의 `apps/backend-sim/.venv` Python, Windows Selector 루프)

## (a) 발행 → WS 수신 지연
| 경로 | 샘플 수 | p50 (ms) | p95 (ms) | max (ms) |
|---|---|---|---|---|
| MQTT (simulator → mosquitto → bridge → WS) | 14272 | 76.5 | 101.1 | 104.9 |
| loopback (같은 프로세스) | 13128 | 1.3 | 1.8 | 3.2 |

loopback 기준선 구성: `docker compose stop api simulator`로 api·simulator 컨테이너를 멈춘 뒤, 호스트에서 `TELEMETRY_TRANSPORT=loopback`으로 uvicorn(`apps/backend-sim/.venv`, 포트 8000)을 띄워 측정했다(Phase 10a 계획 문서 Task 16 Step 3, 완료 체크된 절차). 즉 loopback은 Docker를 거치지 않는 호스트 프로세스, MQTT 경로는 컨테이너 api — 실행 환경 자체가 다르다는 점도 두 값의 차이에 섞여 있다.

60초 × 3회. 회차별 값(스크립트 출력):

| 경로 | 회차 | 샘플 수 | p50 (ms) | p95 (ms) | max (ms) |
|---|---|---|---|---|---|
| MQTT | 1 | 4760 | 74.2 | 101.1 | 103.1 |
| MQTT | 2 | 4752 | 85.3 | 101.0 | 104.9 |
| MQTT | 3 | 4760 | 69.7 | 101.3 | 103.0 |
| loopback | 1 | 4368 | 1.3 | 1.8 | 2.1 |
| loopback | 2 | 4368 | 1.3 | 1.8 | 2.0 |
| loopback | 3 | 4392 | 1.2 | 1.7 | 3.2 |

측정 지점과 한계: WS 클라이언트(Python, 같은 호스트)에서 측정 — 브라우저 렌더링은 포함하지 않음. 각 WS 연결의 첫 `sensor_update`는 접속 전에 발행된 값을 담고 있으므로 기준선으로만 쓰고 샘플에서 제외. 원시값: `raw/phase10-e2e-*.csv`.

**예상과 다른 점 — 10Hz 샘플링 대기는 MQTT 경로에만 나타났다.** 계획 단계에서는 api 10Hz 루프의 샘플링 대기(0~100ms)가 두 경로 모두에 포함된다고 봤으나, loopback의 max가 3.2ms로 100ms 대기가 관측되지 않았다. 이것이 관측 사실의 전부다.

**가설(검증하지 않음, 결론 아님):** loopback은 장치 tick 태스크와 broadcast 루프가 같은 이벤트 루프에서 같은 주기(`sleep(0.1)`)로 돌아 위상이 맞물려, 장치 값이 매번 broadcast 직전에 갱신되는 것일 수 있다. MQTT 경로는 시뮬레이터 프로세스의 발행 시점과 api 루프의 위상이 독립이라 0~100ms 대기가 남고, 회차별 p50(69.7~85.3ms) 차이도 위상 차이일 수 있다. 이 가설이 맞다면 두 표의 p50 차이는 브로커 경유 비용보다 샘플링 위상 차이가 크다는 뜻이지만, 위상을 고정하거나 측정하는 실험은 하지 않았으므로 **이 측정만으로는 MQTT 홉 자체의 지연을 분리할 수 없다**는 것까지만 말할 수 있다. MQTT 경로의 min은 2.3ms였다(스크립트 출력 `ALL (mqtt)`).

추가 한계: MQTT 경로의 `srcTs`는 시뮬레이터 컨테이너(Docker Desktop VM)의 시계, 수신 시각은 Windows 호스트 시계로 찍힌다. 두 시계 사이 오차는 측정하지 않았다(음수 지연은 관측되지 않음). loopback은 한 프로세스·한 시계.

## (b) 단절 → offline 표시 (v2)
커밋 69c4e82, 2026-12-07, `docker compose up -d --build` 직후 측정. 원시값: `raw/phase10-disconnect-v2.csv`.

| 시나리오 | keepalive | 시행 | t_ui p50 / max (ms) | t_lwt p50 / max (ms) | t_cli p50 / max (ms) |
|---|---|---|---|---|---|
| crash (R1 소켓 close) | 5s | 10 | 87.5 / 103.8 | 2.3 / 4.1 | — |
| kill (SIGKILL, 전 장치) | 5s | 3 | 211.9 / 252.6 | 56.0 / 65.9 | 222.6 / 288.5 |
| pause (hang, 전 장치) | 5s | 3 | 1115.0 / 1184.2 | 7506.5 / 7531.5 | 59.3 / 66.8 |

- `t0`: chaos 발행 직전(crash) 또는 `docker kill`/`docker pause` 실행 직전. docker CLI는 워커 스레드에서 돌아 측정 중에도 WS/MQTT 수신 태스크가 계속 시각을 찍는다.
- `t_cli`: docker CLI 프로세스가 끝난 시각 − t0 (CLI → 데몬 → 컨테이너 왕복). 오프라인 판정 지연과 별개로 기록만 한다.
- 전 장치 시나리오의 값은 8대 중 **마지막** 장치가 관측된 시각.
- `t_ui`: WS 스냅샷에서 `status == "offline"` 첫 수신. `t_lwt`: 측정 클라이언트가 브로커에서 받은 `reason=lwt` status(비-retained) 수신.
- 모든 시각은 호스트 시계 하나로 기록(컨테이너 시계 미사용).

해석:
- **소켓이 닫히는 단절(crash, kill)** — LWT가 stale(1s)보다 먼저 왔다. crash의 t_lwt는 2.2~4.1ms, kill은 54.9~65.9ms. kill의 LWT는 docker CLI가 끝나기(t_cli 206.4~288.5ms) 전에 도착했다. 화면 반영(t_ui)도 1s stale을 기다리지 않았다: crash t_ui는 29.1~103.8ms로, LWT 직후 api가 offline으로 판정(§6.1 규칙 3)하고 다음 10Hz broadcast에 실린 것과 맞는 범위(0~100ms 대기)다. kill의 t_ui(207.7~252.6ms)는 같은 시행의 t_lwt보다 늦었고 crash보다도 컸는데, 원인은 확인하지 않았다.
- **소켓이 열린 채 멈추는 단절(pause)** — 예상대로 stale이 먼저 화면을 바꿨다. t_ui는 1099.7~1184.2ms(SDF_STALE_SEC=1.0 + 루프 대기). LWT는 7442.4~7531.5ms로 keepalive × 1.5(7.5s) 부근에서 도착했다. hang 상황에서는 stale 판정(t_ui p50 1115.0ms)이 LWT(t_lwt p50 7506.5ms)보다 훨씬 먼저 화면에 반영됐다.
- keepalive 2s 조건은 v2에서 다시 측정하지 않았다(아래 v1 값 참고).

### 이전 측정(v1)과의 차이
v1(커밋 589f714, `raw/phase10-disconnect.csv`, 보존)의 `disconnect_latency.py`는 `docker kill`/`docker pause`를 이벤트 루프 안에서 동기 `subprocess.run`으로 실행했다. CLI가 끝날 때까지 WS·MQTT 수신 태스크가 멈춰, 그 사이 도착한 메시지가 모두 CLI 종료 시각으로 찍혔다. 그래서 v1의 kill 값(t_ui 218.7 / 260.8, t_lwt 220.0 / 262.1, p50 / max ms)은 대부분 CLI 처리 시간이었고, v1 문서에 적었던 "t_ui가 t_lwt보다 작은 것은 호스트 포트 포워딩 때문"이라는 설명은 근거가 없어 삭제했다(실제로는 두 수신이 같은 CLI 종료 시점에 몰려 찍힌 결과로 보인다). v2(스크립트 커밋 69c4e82)에서는 CLI를 워커 스레드로 옮겨, kill의 LWT가 CLI 종료 전(p50 56.0ms)에 도착함을 확인했다. pause는 CLI가 짧아(t_cli p50 59.3ms) v1·v2 차이가 작다. crash는 CLI를 쓰지 않지만 10b에서 DeviceLink가 바뀌어 다시 측정했다. v1에만 있는 pause keepalive 2s 값(3회): t_ui 1107.1 / 1204.9, t_lwt 3515.1 / 3610.5 (p50 / max ms) — 같은 blocking CLI 영향(v2 pause의 t_cli p50이 59.3ms인 규모)을 포함한다.

관측 메모(`restart: unless-stopped`와 `docker kill`): kill 시나리오 전에 `docker kill sdf-simulator`를 한 번 수동 실행하고 `docker ps -a`를 약 20초간 확인한 결과 `Exited (137)` 상태로 남았고 `RestartCount=0` — Docker가 자동 재시작하지 않았다. 따라서 kill 시나리오의 복구는 스크립트의 `docker start`로만 이뤄졌고, 측정값에 자동 재시작의 영향은 없다.

## 브로커 장애 드릴 (Task 13 Step 6)
아래는 **측정이 아니라 수동 관찰**이다. Task 13(커밋 5625422)에서 `docker compose stop mosquitto` → `docker compose start mosquitto`를 하며 `/health`를 curl로 약 1초 간격 폴링했다. 경과 시간은 `sleep 1` + curl 시간을 더한 대략값이며 측정 스크립트로 잰 값이 아니다.

| 시점 (대략) | broker | reconnects | devices_online | devices_offline |
|---|---|---|---|---|
| stop 전 | connected | 0 | 8 | 0 |
| stop 후 ~3s | reconnecting | 1 | 0 | 8 |
| start 후 ~1s | reconnecting | 1 | 0 | 8 |
| start 후 ~2s | reconnecting | 2 | 0 | 8 |
| start 후 ~3s | connected | 2 | 4 | 4 |
| start 후 ~4s~10s | connected | 2 | 8 | 0 |

- 브로커 다운 동안 `/health.telemetry.broker`가 `reconnecting`, 모든 장치 offline으로 보고됐고, 브로커 복구 후 별도 조치 없이 8대 모두 online으로 돌아왔다(§6.5 동작과 일치).
- 같은 드릴에서 chaos crash 때 mosquitto 로그: `Client sdf-it...-R1 ... disconnected: connection closed by client.` — DISCONNECT 없이 소켓이 닫혀 LWT가 발행되는 경로.
- 다운 → offline, 복구 → online 소요 시간은 **미측정**(측정 스크립트 없음, 위 값은 수동 폴링 대략값).
