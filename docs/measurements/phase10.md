# Phase 10 측정 결과

## 조건
- 커밋: 589f714 / 측정일: 2026-12-06
- 호스트: Microsoft Windows 11 Pro, AMD Ryzen 5 5500GT with Radeon Graphics, Docker 29.3.0 (build 5927d80), Compose v5.1.0, Mosquitto 2.1.4
- 구성: docker compose (mosquitto + api + simulator), 장치 8 (기계 5, 로봇 3), 같은 호스트에서 측정. 측정 직전 `docker compose up -d --build`로 위 커밋 기준 이미지 재빌드.
- 설정: SDF_STALE_SEC=1.0, SDF_DEVICE_KEEPALIVE=5 (pause 2s 조건만 2 — `docker exec sdf-simulator env`와 시뮬레이터 시작 로그 `keepalive=2s`로 적용 확인), SDF_BRIDGE_KEEPALIVE=15, api 루프 10Hz
- 측정 스크립트: `apps/backend-sim/scripts/measure/e2e_latency.py`, `disconnect_latency.py` (호스트의 `apps/backend-sim/.venv` Python, Windows Selector 루프)

## (a) 발행 → WS 수신 지연
| 경로 | 샘플 수 | p50 (ms) | p95 (ms) | max (ms) |
|---|---|---|---|---|
| MQTT (simulator → mosquitto → bridge → WS) | 14272 | 76.5 | 101.1 | 104.9 |
| loopback (같은 프로세스) | 13128 | 1.3 | 1.8 | 3.2 |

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

**예상과 다른 점 — 10Hz 샘플링 대기는 MQTT 경로에만 나타났다.** 계획 단계에서는 api 10Hz 루프의 샘플링 대기(0~100ms)가 두 경로 모두에 포함된다고 봤으나, loopback의 max가 3.2ms로 100ms 대기가 관측되지 않았다. 해석(가설, 별도 검증 안 함): loopback은 장치 tick 태스크와 broadcast 루프가 같은 이벤트 루프에서 같은 주기(`sleep(0.1)`)로 돌아 위상이 맞물려, 장치 값이 매번 broadcast 직전에 갱신된다. MQTT 경로는 시뮬레이터 프로세스의 발행 시점과 api 루프의 위상이 독립이라 0~100ms 대기가 그대로 남고, 회차마다 p50이 69.7~85.3ms로 달라지는 것도 위상 차이로 설명된다. 따라서 **두 표의 p50 차이(약 75ms)는 브로커 경유 비용이 아니라 대부분 샘플링 위상 차이**이며, 이 측정으로는 MQTT 홉 자체의 지연을 분리하지 못한다. MQTT 경로의 min은 2.3ms였다(스크립트 출력 `ALL (mqtt)`).

추가 한계: MQTT 경로의 `srcTs`는 시뮬레이터 컨테이너(Docker Desktop VM)의 시계, 수신 시각은 Windows 호스트 시계로 찍힌다. 두 시계 사이 오차는 측정하지 않았다(음수 지연은 관측되지 않음). loopback은 한 프로세스·한 시계.

## (b) 단절 → offline 표시
| 시나리오 | keepalive | 시행 | t_ui p50 / max (ms) | t_lwt p50 / max (ms) |
|---|---|---|---|---|
| crash (R1 소켓 close) | 5s | 10 | 86.6 / 104.1 | 2.4 / 2.8 |
| kill (SIGKILL, 전 장치) | 5s | 3 | 218.7 / 260.8 | 220.0 / 262.1 |
| pause (hang, 전 장치) | 5s | 3 | 1107.1 / 1192.7 | 7523.8 / 7570.9 |
| pause (hang, 전 장치) | 2s | 3 | 1107.1 / 1204.9 | 3515.1 / 3610.5 |

- `t0`: chaos 발행 직전(crash) 또는 `docker kill`/`docker pause` CLI 호출 직전. kill·pause 값에는 docker CLI → 데몬 → 컨테이너까지의 처리 시간이 포함된다(따로 측정하지 않음).
- 전 장치 시나리오의 값은 8대 중 **마지막** 장치가 관측된 시각.
- `t_ui`: WS 스냅샷에서 `status == "offline"` 첫 수신. `t_lwt`: 측정 클라이언트가 브로커에서 받은 `reason=lwt` status(비-retained) 수신.
- 모든 시각은 호스트 시계 하나로 기록(컨테이너 시계 미사용).

해석:
- **소켓이 닫히는 단절(crash, kill)** — LWT가 stale(1s)보다 먼저 왔다. crash의 t_lwt는 2.1~2.8ms, kill은 212.8~262.1ms(docker CLI 처리 포함). 화면 반영(t_ui)도 1s stale을 기다리지 않았다: crash t_ui는 6.1~104.1ms로, LWT 직후 api가 offline으로 판정(§6.1 규칙 3)하고 다음 10Hz broadcast에 실린 것으로 보인다(0~100ms 대기 범위와 일치). kill은 t_ui가 t_lwt보다 1.3~1.8ms 작았는데, api 브리지는 compose 네트워크 안에서, 측정 클라이언트는 호스트 포트 포워딩을 거쳐 LWT를 받기 때문으로 추정(검증 안 함). keepalive와 무관하다는 예상은 keepalive 5s 조건에서 LWT가 수 ms~수백 ms에 도착한 것으로 확인(keepalive 2s에서는 crash·kill을 측정하지 않음).
- **소켓이 열린 채 멈추는 단절(pause)** — 예상대로 stale이 먼저 화면을 바꿨다. t_ui는 keepalive와 상관없이 1073.7~1204.9ms(SDF_STALE_SEC=1.0 + 루프 대기). LWT는 keepalive 5s에서 7352.0~7570.9ms, 2s에서 3050.5~3610.5ms로 keepalive × 1.5(7.5s / 3s) 부근에서 도착했다. 즉 hang 상황에서 stale은 LWT보다 keepalive 5s 기준 약 6.4s, 2s 기준 약 2.4s 먼저 화면에 반영됐다(p50 차이).
- 원시값: `raw/phase10-disconnect.csv`.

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
