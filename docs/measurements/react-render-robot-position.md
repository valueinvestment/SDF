# 로봇 위치 업데이트가 유발하는 React 렌더 측정

## 질문
이력서 문서의 "10Hz 로봇 위치 업데이트로 인한 React 리렌더(재조정) 0회"가 실제로 맞는가.

## 결론
- **로봇 위치 변경이 추가로 일으키는 React 렌더는 0회다.** 기계 데이터가 같은 상태에서 로봇 좌표만 바꿔도 커밋 수와 컴포넌트별 렌더 수가 메시지 1건당 똑같았다.
- **하지만 `sensor_update` 1건마다 React 커밋이 1회 일어난다.** 같은 메시지로 기계 차트 히스토리가 갱신되기 때문이다. 메시지 1건당 `SensorChartInner` 5회, `BaseECharts` 6회, 플러그인 패널 `SensorChartPanel`·`SessionRecorderPanel` 각 1회가 다시 렌더된다. 따라서 "앱 전체에서 재조정 0회"는 틀린 말이다.
- **0회가 되는 이유는 "위치가 Zustand를 거치지 않아서"가 아니다.** 위치는 `robotPosRef`와 Zustand `robots` 값 양쪽에 쓰인다(`apps/host-twin/hooks/useWebSocket.ts:25`, `store/factoryStore.ts:257`). `robots`를 selector로 고르는 React 컴포넌트가 없어서 렌더로 이어지지 않는다. Three.js 루프(`hooks/useThreeScene.ts:343`)는 `getState()`로 읽으므로 렌더와 무관하다.

## 조건
- 측정일: 2026-12-26. 앱 코드 기준 커밋: `630b774`(main). 측정 브랜치는 스크립트만 추가했고 앱 코드는 바꾸지 않았다.
- 호스트: Windows 11 Pro, AMD Ryzen 5 5500GT. Node v24.14.1, Python 3.14.5(`websockets` 16.0).
- 프론트: `next dev`(개발 빌드), Next 14.2.35, React 18.3.1, Zustand 5. `NEXT_PUBLIC_WS_URL=ws://127.0.0.1:8799/ws`.
- 브라우저: Chrome 158.0.8127.109 헤드리스(`--headless=new --use-angle=swiftshader --enable-unsafe-swiftshader --window-size=1440,900`). 기본 레이아웃 그대로, 아무 엔티티도 선택하지 않음.
- 백엔드: 가짜 WS 서버가 10Hz로 `sensor_update`를 보냄. 기계 5대(M1–M5) 값은 모든 프레임에서 동일, 로봇 3대(R1–R3) status는 항상 `idle`.
  - `fixed`: 로봇 좌표도 고정
  - `moving`: 로봇 x좌표만 `home + 3·sin(t/10)`으로 변화
  - `silent`: 메시지 없음
- 단계마다 모드 전환 → 2초 대기 → 카운터 초기화 → 10초 측정. 페이지 로드 후 25초 워밍업. 단계 순서: fixed, moving, silent, fixed, moving.

## 측정 방법
- `hook.js`가 React DevTools 전역 훅 자리에 들어가 커밋마다 호출된다. `Page.addScriptToEvaluateOnNewDocument`로 React보다 먼저 주입하므로 앱 소스를 고치지 않는다.
- 커밋 수: `onCommitFiberRoot` 호출 횟수.
- 컴포넌트 렌더: 함수·클래스·forwardRef·memo fiber 중 `memoizedProps` 또는 `memoizedState`가 이전 fiber(`alternate`)와 다른 것. 자식 포인터가 그대로인 하위 트리는 건너뜀(DevTools와 같은 방식).
- WS 메시지 수: CDP `Network.webSocketFrameReceived` 횟수.
- 로봇이 실제로 움직였는지: `moving` 단계 시작·끝 스크린샷 비교(AMR 3대 위치가 다름).

## 결과
원시값: [`raw/react-render-robot-position.json`](./raw/react-render-robot-position.json)

| 단계 | 모드 | WS 메시지 | 커밋 | SensorChartInner | BaseECharts | SensorChartPanel | SessionRecorderPanel |
|---|---|---|---|---|---|---|---|
| 0 | fixed | 92 | 92 | 460 | 552 | 92 | 92 |
| 1 | moving | 95 | 95 | 475 | 570 | 95 | 95 |
| 2 | silent | 0 | 0 | 0 | 0 | 0 | 0 |
| 3 | fixed | 91 | 91 | 455 | 546 | 91 | 91 |
| 4 | moving | 93 | 93 | 465 | 558 | 93 | 93 |

모든 단계에서 메시지 1건당 커밋 1, SensorChartInner 5, BaseECharts 6, 패널 각 1로 비율이 같다. 다른 컴포넌트는 렌더되지 않았고 새로 마운트된 컴포넌트도 없다.

같은 측정을 한 번 더 했을 때(같은 날, 앱 소스에 훅을 임시로 넣는 방식)도 비율이 같았다: fixed 94/94, moving 96/96, silent 0/0, fixed 92/92, moving 94/94(메시지/커밋).

## 한계
- 개발 빌드다. 프로덕션 빌드에서는 렌더 횟수는 같고 소요 시간은 다를 것으로 예상하지만 측정하지 않았다.
- 렌더 소요 시간·FPS는 재지 않았다. 이 측정은 횟수만 다룬다.
- 가짜 백엔드라 실제 백엔드의 `robot_detail`, `agent_event` 같은 다른 메시지는 포함되지 않는다.
- 렌더 판정은 DevTools 방식을 직접 구현한 것이라 DevTools Profiler 화면과 숫자가 정확히 같다는 보장은 없다.

## 재현
```bash
# 1) 가짜 WS 서버 (모드 파일 경로를 인자로)
apps/backend-sim/.venv/Scripts/python.exe -I apps/host-twin/scripts/measure/render-count/fake_ws.py <dir>/mode.txt
# 2) 프론트
cd apps/host-twin && NEXT_PUBLIC_WS_URL=ws://127.0.0.1:8799/ws npx next dev -p 3100
# 3) 헤드리스 Chrome
chrome --headless=new --remote-debugging-port=9333 --user-data-dir=<tmp> --use-angle=swiftshader --enable-unsafe-swiftshader --window-size=1440,900 about:blank
# 4) 측정 (results.json과 스크린샷이 <dir>에 생김)
node apps/host-twin/scripts/measure/render-count/drive.mjs <dir> <dir>/mode.txt
```
