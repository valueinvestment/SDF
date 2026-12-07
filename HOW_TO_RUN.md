# How to Run SDF Digital Twin

## Prerequisites

| Tool | Version | Install |
|------|---------|---------|
| Node.js | 18+ | [nodejs.org](https://nodejs.org) |
| pnpm | 9+ | `npm install -g pnpm` |
| Python | 3.11+ | [python.org](https://python.org) |
| uv | latest | `pip install uv` |

Anthropic API key → [console.anthropic.com](https://console.anthropic.com)

---

## Project Structure

```
sdf-digital-twin/
├── apps/
│   ├── backend-sim/   ← FastAPI + WebSocket server
│   └── host-twin/     ← Next.js frontend
└── packages/          ← Shared types & SDK
```

---

## 1. Backend

```bash
cd apps/backend-sim
uv sync
```

Create `.env`:

```bash
copy .env.example .env    # Windows
cp .env.example .env      # macOS / Linux
```

Edit `.env`:

```
ANTHROPIC_API_KEY=sk-ant-...
```

Run:

```bash
uv run uvicorn main:app --reload
```

→ `http://localhost:8000` · WebSocket: `ws://localhost:8000/ws`

---

## 2. Frontend

New terminal — run from the **repo root**:

```bash
pnpm install
pnpm --filter @sdf/host-twin run dev
```

→ `http://localhost:3000`

> `NEXT_PUBLIC_WS_URL` defaults to `ws://localhost:8000/ws` in development.

---

## 3. MQTT mode (docker compose)

The default transport (`TELEMETRY_TRANSPORT` unset) is **loopback** — the api runs the device simulation in-process and needs no broker. That's what `uv run uvicorn main:app --reload` in step 1 gives you. To run the real device → MQTT → api pipeline instead:

```bash
docker compose up -d --build
```

This builds one image (`apps/backend-sim/Dockerfile`) and starts three containers: `mosquitto` (eclipse-mosquitto:2), `api` (`TELEMETRY_TRANSPORT=mqtt`, bound to `http://127.0.0.1:8000`), and `simulator` (`python -m simulator.mqtt_runner`, `SIM_CHAOS_ENABLED=1`) — api and simulator share the same image, only the container `command` differs.

Frontend still runs on the host, from the repo root, in a separate terminal:

```bash
pnpm --filter @sdf/host-twin dev
```

→ `http://localhost:3000` (`NEXT_PUBLIC_WS_URL` default already points at the api container's exposed port).

Check the pipeline is actually using MQTT:

```bash
curl http://127.0.0.1:8000/health
```

```json
{"telemetry": {"transport": "mqtt", "broker": "connected", "reconnects": 0,
               "invalid_msgs": 0, "handler_errors": 0, "crashes": 0, "unknown_device_msgs": 0,
               "devices_online": 8, "devices_offline": 0}, "...": "..."}
```

`broker` is `"connected" | "reconnecting" | "failed" | "n/a"` (`"n/a"` only in loopback mode). `"failed"` means the bridge task died from a non-MQTT exception (a bug — the traceback is in `docker compose logs api` as `[mqtt-bridge] task crashed ...`); it is restarted automatically after a backoff (1s doubling up to 30s), and `crashes` counts how often that happened. A device link in the simulator that dies the same way is logged as `[device <id>] task crashed ...` and only that link restarts.

**One api (and one simulator) per site.** The bridge connects with the fixed client id `sdf-bridge-<site>` and a persistent session (so QoS 1 status/events survive a short bridge drop), and the simulator uses `sdf-sim-control-<site>` / `sdf-<site>-<device>`. Two processes with the same id — e.g. a local `uvicorn --reload` in MQTT mode while the `api` container runs, or orphaned Windows `--reload` workers — make the broker kick one for the other in a loop. The logs then show `WARNING possible duplicate client id 'sdf-bridge-local': another process is using it`, and the reconnect backoff stops resetting so the loop slows down instead of reconnecting every second. Fix it by stopping the extra process (or giving it a different `SDF_SITE`).

**Chaos** (crash/revive a single device, for manual disconnect testing — needs `SIM_CHAOS_ENABLED=1`, already set above):

```bash
docker exec sdf-mosquitto mosquitto_pub -q 1 -t sdf/local/sim/chaos -m '{"deviceId":"R1","action":"crash"}'
docker exec sdf-mosquitto mosquitto_pub -q 1 -t sdf/local/sim/chaos -m '{"deviceId":"R1","action":"revive"}'
```

**Watch dispatch commands** (Phase 10b) — the agent chain sends a QoS 1 `DispatchCmd` to the chosen robot after each automatic fault (every 60–120s); the robot answers on its `event` topic with `mission_accepted`, `route_changed` (`pathType: "dispatch"`), `arrived`, and ~10s later `route_changed` (`pathType: "idle_patrol"`):

```bash
docker exec sdf-mosquitto mosquitto_sub -v -t 'sdf/local/robot/+/cmd' -t 'sdf/local/robot/+/event'
docker compose logs -f simulator | grep cmd     # [simulator] cmd m-xxxxxxxx -> 'R2' accepted=True
```

Without `ANTHROPIC_API_KEY`, Agent B falls back to the nearest idle robot, else the nearest robot holding at a machine (`arrived`), with an empty path (straight line to the machine); with neither, no dispatch is sent. A moving or dispatched robot is never chosen (that would silently replace its mission), and neither is an offline one — so a crashed robot (chaos `crash` above) is never chosen until it is revived.

**Live MQTT integration tests** (`@pytest.mark.mqtt`; skipped by default unless `SDF_MQTT_TEST_HOST` is set) run inside the compose network, against the running `mosquitto` container:

```bash
docker compose run --rm -e SDF_MQTT_TEST_HOST=mosquitto api uv run --group dev pytest -m mqtt -v
```

The first run needs network access to fetch the `dev` dependency group. Each test uses a throwaway site `it<digits>` and clears the retained topics it creates. Leftovers from older runs can be listed and cleared (site `local` is refused unless `--force`):

```bash
docker exec sdf-mosquitto mosquitto_sub -t 'sdf/+/+/+/status' -v -W 2 --retained-only   # list (exits with "Timed out")
apps/backend-sim/.venv/Scripts/python.exe apps/backend-sim/scripts/clear_retained.py --prefix it --dry-run
apps/backend-sim/.venv/Scripts/python.exe apps/backend-sim/scripts/clear_retained.py --prefix it
```

**Windows note:** aiomqtt (paho) needs asyncio's selector-based event loop; Windows defaults to `ProactorEventLoop`, which doesn't support it. Inside Docker (Linux) this doesn't apply. Running MQTT mode directly on Windows (no Docker) only works through uvicorn's `--reload`, because uvicorn picks a Selector loop on Windows **only** when `--reload` is set — which the `pnpm --filter @sdf/backend-sim dev` script already uses. Without `--reload`, use Docker for MQTT mode on Windows.

**`uv.lock` is gitignored** (`apps/backend-sim/uv.lock`) — the Docker build (`COPY pyproject.toml uv.lock ./`) picks up whatever lock file is on disk locally, not a committed one.

**Measurement scripts** (`apps/backend-sim/scripts/measure/`), run from the repo root against a running `docker compose up` stack:

```bash
apps/backend-sim/.venv/Scripts/python.exe apps/backend-sim/scripts/measure/e2e_latency.py \
    --label mqtt --duration 60 --runs 3 --out docs/measurements/raw/phase10-e2e-mqtt.csv

apps/backend-sim/.venv/Scripts/python.exe apps/backend-sim/scripts/measure/disconnect_latency.py \
    --scenario crash --trials 10 --keepalive 5 --out docs/measurements/raw/phase10-disconnect.csv
```

Recorded results: `docs/measurements/phase10.md`. Design background: `docs/superpowers/specs/2026-12-06-phase10-mqtt-telemetry-design.md`.

---

## Tests

```bash
# Backend
cd apps/backend-sim && uv run pytest

# Frontend (from repo root)
pnpm --filter @sdf/host-twin run test
```

---

## Plugins

There are exactly **4 places** a plugin can be added — 2 on the frontend, 2 on the backend. The Plugin Inspector panel (visible whenever the conditions below are met) shows what's currently registered, plus any registration/activation errors, for all 4 paths at once.

```mermaid
flowchart TB
    subgraph FE["Frontend (apps/host-twin)"]
        direction TB
        F1["① Static: pnpm create-plugin\n→ plugins.ts installedPlugins[]"]
        F2["② Dynamic: drag .js onto\nPlugin Inspector upload zone"]
        F1 --> PR["PluginRegistry.register()"]
        F2 --> PR
        PR --> Panels["Rendered dashboard panels"]
    end

    subgraph BE["Backend (apps/backend-sim)"]
        direction TB
        B1["③ Static: installed.py\nbuild_installed_collectors() /\ninstalled_pipeline_stages"]
        B2["④ Dynamic: drop .py file into\nplugins/uploaded/ (polled every 5s)"]
        B1 --> CR["CollectorRegistry\n(per-machine cache)"]
        B1 --> PS["PipelineRegistry\n(ordered stage list)"]
        B2 --> CR
        B2 --> PS
        CR --> Loop["10Hz broadcast_loop\n(never awaits collector I/O directly)"]
        PS -->|"process(machine_id, state)\nper machine, per tick"| Loop
        Loop -->|WebSocket| Panels
    end
```

Backend note on the diagram: a `Collector` only *feeds* the cache that `broadcast_loop` reads from — it never blocks the 10Hz tick even if collection is slow. A `PipelineStage` runs once per machine per tick, in registration order, transforming the state on its way out (e.g. flipping `status` to `"fault"` past a threshold). Both static (`installed.py`) and dynamic (`uploaded/`) registration funnel into the exact same two registries, so there's no behavioral difference between how a plugin got there.

### ① Frontend static registration

```bash
pnpm create-plugin temperature-alert
```

Generates `apps/host-twin/plugins/temperatureAlertPlugin.tsx` (+ a smoke test in `plugins/__tests__/`) and auto-registers it in `apps/host-twin/lib/plugins.ts`'s `installedPlugins` array. This is how every built-in example plugin got there. Requires a rebuild/redeploy to take effect (it's baked into the client bundle).

**Minimal worked example:** `apps/host-twin/plugins/helloPanelPlugin.tsx` — generated by this exact command (`pnpm create-plugin hello-panel`) and filled in with the smallest useful body: reads the live machine count via the one read whitelist API (`props.useStoreSlice`), no other host access. Good starting point to copy when writing your own.

### ② Frontend dynamic loading (dev-only)

1. Run the frontend where the Plugin Inspector panel is visible (see "Dev Mode" below — true by default in local `pnpm dev`).
2. Open the Plugin Inspector panel and drag a `.js` file onto the upload zone — try `examples/plugins/machine-counter-plugin.js`.
3. The file loads via native browser `import()` with zero rebuild. It must `export default` a plain `{id, name, version, activate}` object and cannot use bare-specifier imports (no bundler involved) — see `CONTRIBUTING.md` for the full contract.

**Fastest way to see it work — one-click, no file picker needed:** the Inspector's own "플러그인 구조 가이드" (plugin structure guide) section, right below its header, has a button that loads a bundled example (`apps/host-twin/public/plugins/temperature-guardian-plugin.js`, a live temperature-status panel reacting to the real sensor stream) via the exact same `loadPluginFromURL` call the drag-and-drop path uses — just with a fetch of a static URL instead of a blob URL from a picked file. That file lives under `public/` specifically so the same relative path (`/plugins/temperature-guardian-plugin.js`) resolves on both `localhost:3000` and a deployed Vercel URL with dev tools enabled (see "Dev Mode로 배포하기" below). Full walkthrough script (talking points, expected screenshots, anticipated questions): `docs/INTERVIEW_PLUGIN_DEMO.md`.

### ③ Backend static registration

Implement the `Collector` (per-machine data collection, own polling cadence) or `PipelineStage` (per-tick state transform) protocol from `apps/backend-sim/plugins/contracts.py`, then add an instance to `apps/backend-sim/plugins/installed.py`'s `build_installed_collectors()` / `installed_pipeline_stages`. Requires a backend restart to take effect.

**Minimal worked example:** `examples/plugins/example_collector.py` — a bare-bones `Collector` (`ExampleRandomWalkCollector`) that generates random-walk sensor values for a standalone machine id. Deliberately **not** wired into `installed.py`, for the same reason noted in the file's own docstring: a `Collector` claiming a machine id already owned by `DeviceStoreCollector` (collector id `devices`, which owns whatever machines are currently placed on the canvas — `M1`–`M5` by default) raises immediately, while claiming a brand-new id registers/polls fine but is invisible on the dashboard (`broadcast_loop` only forwards machines placed on the canvas) — so unlike a `PipelineStage`, a `Collector` can't be demoed by just dropping it in and watching the screen. Use it to check the *shape* of a working implementation, and read `apps/backend-sim/telemetry/collector.py` (the real production one) alongside it.

### ④ Backend dynamic loading

1. With the backend running, drop a `.py` file implementing the `Collector` or `PipelineStage` protocol into `apps/backend-sim/plugins/uploaded/`.
2. A background poller picks it up within 5 seconds and registers it — check the Plugin Inspector panel or server logs for confirmation.
3. Files in this directory are gitignored (`apps/backend-sim/plugins/uploaded/*.py`) — don't commit test uploads there.

**Worked example:** `examples/plugins/example_pipeline_stage.py` — chosen (over a `Collector`) specifically because a `PipelineStage` transforms machines already on the dashboard, so its effect (a machine flipping to `"fault"` once vibration crosses a threshold) is visible within seconds of dropping the file in, no canvas setup required.

### Demo mode (no backend required)

Toggle via the "데모 컨트롤러" panel's start/stop button, or it auto-activates whenever the WebSocket isn't `"connected"` (frontend-only mock data generator, no backend needed).

### Custom 3D model (GLB/GLTF) — not a plugin, but the same "bring your own extension" idea

Separately from the 4 plugin insertion points above, the 3D canvas itself supports dropping in an external model instead of a built-in machine shape (design: `ARCHITECTURE.md` §9.1, loader: `apps/host-twin/lib/threeHelpers.ts`'s `loadGLTFModel`). Click **"+ 추가"** → the **"외부 3D 모델 (GLB/GLTF)"** card → drag a `.glb`/`.gltf` file in (or paste a URL) → **"배치 시작"**. It auto-scales to a 2-unit bounding box and floor-aligns, so it drops in at roughly the same footprint as a built-in machine.

**Worked example:** `examples/models/monitoring-station.glb` — a small monitoring/sensor station (pole + camera dome + status panel + blinking LED), built entirely from primitives so it needs no external CAD source. Generated by `apps/host-twin/scripts/generate-monitoring-station-glb.mjs` (run with `node apps/host-twin/scripts/generate-monitoring-station-glb.mjs` — `three`'s `GLTFExporter` needs to resolve from `apps/host-twin`'s own `node_modules`, so it won't run from the repo root or other packages). The committed `.glb` is the source of truth; re-run the script only if you want to tweak the shape.

---

## Troubleshooting: stale uvicorn worker (Windows)

Symptom: WebSocket connects but no data, or code changes not reflected.

Cause: `--reload` on Windows can leave orphan worker processes holding port 8000.

**Verify** (check `started_at` / `pid` changed after restart):

```bash
curl http://localhost:8000/health
```

**Kill all workers** (PowerShell):

```powershell
$p = (Get-NetTCPConnection -LocalPort 8000 -State Listen -EA SilentlyContinue).OwningProcess
if ($p) { taskkill /PID $p /T /F }
```

**Restart** the server, then confirm `started_at` updated.

> Add `PYTHONUNBUFFERED=1` before `uv run` if print logs aren't appearing immediately.

---

## Production Deployment

### Frontend — Vercel

반드시 **repo root**에서 실행해야 합니다. (pnpm workspace 의존성 해소에 전체 모노레포가 필요)

```bash
# repo root 에서
npx vercel login          # 최초 1회
npx vercel deploy --prod --yes
```

Backend 배포 후 WebSocket URL 환경변수 설정:

```bash
# repo root 에서
npx vercel env add NEXT_PUBLIC_WS_URL production
# wss://<your-railway-app>.up.railway.app/ws
npx vercel deploy --prod --yes
```

> `apps/host-twin` 하위에서 `vercel deploy`를 실행하면 `workspace:*` 의존성을 해소할 수 없어 `npm install` 오류가 발생합니다.

### Dev Mode로 배포하기 (Live URL에서 플러그인 체험)

Plugin Inspector 패널(과 프론트 동적 업로드 UI)은 기본적으로 `NODE_ENV !== "production"`일 때만 보입니다. 문제는 Next.js가 `next build` 실행 시 **Vercel Environment(Production/Preview)와 무관하게 `NODE_ENV`를 항상 `"production"`으로 고정**한다는 점입니다 — 그냥 재배포하거나 Preview로 배포를 바꾸는 것만으로는 절대 우회되지 않습니다.

그래서 별도의 public 환경변수 `NEXT_PUBLIC_ENABLE_DEV_TOOLS`로 이 게이트를 분리했습니다 (`apps/host-twin/store/factoryStore.ts`):

```ts
visible: process.env.NODE_ENV !== "production" || process.env.NEXT_PUBLIC_ENABLE_DEV_TOOLS === "true"
```

배포된 환경에서 켜려면:

```bash
# repo root 에서
npx vercel env add NEXT_PUBLIC_ENABLE_DEV_TOOLS production
# 값 입력: true
npx vercel deploy --prod --yes
```

껐다가 다시 프로덕션처럼 숨기려면 `npx vercel env rm NEXT_PUBLIC_ENABLE_DEV_TOOLS production` 후 재배포하면 됩니다.

**공개 노출에 대한 참고:** 프론트 동적 업로드(②)는 순수 클라이언트 사이드 동작입니다 — 방문자가 `.js` 파일을 올려도 그 방문자 **자신의 브라우저 탭** 안에서만 `import()`로 실행되고, 서버나 다른 사용자에게는 아무 영향이 없습니다(브라우저 개발자 도구로 임의 코드를 실행하는 것과 동일한 신뢰 경계). 백엔드 동적 로딩(④)은 파일시스템 경로(`plugins/uploaded/`)에 직접 파일을 넣어야 하는 방식이라 이 플래그와 무관하게 원격 노출 경로 자체가 없습니다. 자세한 위협 모델은 `CONTRIBUTING.md`의 "화이트리스트에 대한 중요한 참고사항"과 Phase 4 설계 문서를 참고하세요.

### Backend — Railway

```bash
npm install -g @railway/cli
railway login

cd apps/backend-sim
railway init
railway variables set ANTHROPIC_API_KEY=sk-ant-...
railway up
```

Railway dashboard settings:
- **Root Directory:** `apps/backend-sim`
- **Start Command:** `uv run uvicorn main:app --host 0.0.0.0 --port $PORT`

---

## Live URLs

| Service | URL | Dev Mode |
|---------|-----|----------|
| Frontend | https://sdf-digital-twin.vercel.app | `NEXT_PUBLIC_ENABLE_DEV_TOOLS` — see above |
| Backend | TBD after Railway deploy | — |
