# 플러그인 삽입 라이브 데모 — 면접용 시나리오

> 기준: `main` 브랜치, 플러그인 인스펙터에 "가이드" 섹션이 추가된 시점(커밋 `dc0b016` 이후).
> 이 문서는 실제로 로컬(`pnpm dev`)과 배포된 Vercel URL 양쪽에서 클릭/드래그해서 검증한
> 내용만 적었다 — 코드를 읽고 추측한 부분은 없다.

---

## 0. 30초 피치

"이 프로젝트는 플러그인을 **두 가지 독립된 경로**로 대시보드에 삽입할 수 있습니다 —
하나는 빌드에 포함되는 **정적 등록**, 다른 하나는 서버 재시작이나 재배포 없이 **지금 이
화면에서 바로 실행**되는 **동적 삽입**입니다. 둘 다 최종적으로는 같은
`PluginRegistry.register()` → `activate(ctx)` 경로를 타기 때문에, 플러그인이 어떻게
들어왔는지와 무관하게 동일하게 동작합니다." — 이 대비를 실제로 눈앞에서 보여주는 게 이
데모의 핵심이다.

---

## 1. 데모 순서

### Step A — 정적 등록 (라이브로 명령어 실행)

터미널 화면 공유 상태에서:

```bash
pnpm create-plugin temperature-alert
```

- `apps/host-twin/plugins/temperatureAlertPlugin.tsx` (+테스트 파일) 생성
- `apps/host-twin/lib/plugins.ts`의 `installedPlugins` 배열에 자동 등록
- **`pnpm dev`가 켜져 있으면 Next.js Fast Refresh가 별도 재시작 없이 즉시 반영** — 브라우저
  새로고침만 하면(또는 그것조차 없이) "플러그인: TemperatureAlert" 패널이 그리드에 나타난다.
  (2026-08-15, 로컬에서 실제로 실행해 확인 — 커맨드 실행 → dev 서버 로그에 `✓ Compiled`
  출력 → 브라우저에 패널 등장까지 전부 확인함.)
- 말할 포인트: "이건 **dev 서버 한정** 혜택입니다. 배포본(`next build`)은 이 파일이
  번들에 굳어 있으므로 재빌드·재배포가 있어야 반영됩니다."

데모가 끝나면 생성된 파일을 지우고 `lib/plugins.ts`를 되돌려서(`git checkout --`) 다음
데모 때도 "라이브로 생성되는 느낌"을 유지하는 걸 권장 — 이미 존재하는 파일을 다시 보여주면
"방금 만들었다"는 임팩트가 사라진다.

### Step B — 동적 삽입 (원클릭, 배포본에서도 동일)

1. 대시보드 하단 **플러그인 인스펙터** 패널을 연다.
2. "플러그인 구조 가이드" 섹션에서 두 경로 설명을 짧게 짚는다.
3. **"예제 플러그인 원클릭 삽입"** 버튼을 클릭한다.
4. 즉시:
   - 인스펙터의 활성 플러그인 목록에 `Example: Temperature Guardian
     example-temperature-guardian@0.1.0`이 추가됨
   - 그리드 맨 아래에 새 패널이 나타나고, **10Hz로 흘러오는 실제 센서 데이터를 그대로
     반영**하며 실시간으로 텍스트가 바뀐다 — 예:
     `🌡️ 온도 감시: 🟢5 🟡0 🔴0 ⚫0` → 몇 초 뒤 `🌡️ 온도 감시: 🟢4 🟡0 🔴1 ⚫0 | 최고위험 M3 122.6°C(fault)`
     (2026-08-15, 실제 브라우저에서 캡처 — 시뮬레이터가 M3에 fault를 주입하자 패널 문구가
     자동으로 바뀌는 것까지 확인함.)
5. 말할 포인트: "버튼을 누르는 순간 `/plugins/temperature-guardian-plugin.js`를
   `fetch`해서 브라우저 네이티브 `import()`로 로드합니다 — `.js` 파일을 직접 드래그해서
   업로드하는 것과 완전히 같은 코드 경로(`loadPluginFromURL`)를 탑니다. 버튼은 그 경로를
   한 번 더 쉽게 트리거하는 지름길일 뿐, 별도의 백도어가 아닙니다."

이 두 스텝을 나란히 보여주면 "빌드 타임 vs 런타임" 대비가 자연스럽게 드러난다 — Step A는
터미널 실행 → Fast Refresh 대기가 필요하고, Step B는 클릭 한 번으로 끝난다.

### Step B' — 수동 드래그로도 같은 경로 시연 (선택)

시간이 남으면 인스펙터의 "플러그인 업로드" 영역에 아래 파일 중 하나를 직접 드래그해서
같은 결과가 나오는 걸 추가로 보여줄 수 있다 — 원클릭 버튼과 동일한 `loadPluginFromURL`을
타는 것을 다른 방식(파일 탐색기 드래그)으로 다시 증명하는 셈:

- `apps/host-twin/public/plugins/temperature-guardian-plugin.js` (원클릭 버튼과 동일 파일)
- `examples/plugins/machine-counter-plugin.js` (가장 단순한 원본 예제)

---

## 2. 배포된 버전(Vercel)에서 시연하기

Plugin Inspector(및 가이드 섹션)는 기본적으로 `NODE_ENV !== "production"`일 때만 보인다.
`next build`는 Vercel Environment와 무관하게 `NODE_ENV`를 항상 `"production"`으로 고정하므로,
배포본에서 보이게 하려면 별도 플래그가 필요하다 (`HOW_TO_RUN.md`에 이미 문서화됨):

```bash
npx vercel env add NEXT_PUBLIC_ENABLE_DEV_TOOLS production
# 값 입력: true
npx vercel deploy --prod --yes
```

이 플래그가 켜진 상태라면 배포 URL에서도 Step B(원클릭 버튼)는 로컬과 완전히 동일하게
동작한다 — 원클릭 버튼이 쓰는 `/plugins/temperature-guardian-plugin.js`는 Next.js
`public/`이 그대로 정적 서빙하는 파일이라 로컬/배포 URL 어디서든 같은 상대 경로로 fetch된다.
**Step A(정적 등록)는 배포본에서는 시연 불가** — 터미널 명령이 로컬 소스 파일을 고치는
거라, 실제로 반영하려면 재빌드·재배포가 필요하다. 배포본 데모에서는 "이 부분은 로컬
dev 서버에서만 라이브로 보여드릴 수 있고, 여기서는 그 결과물이 이미 반영된 예시 패널들
(HelloPanel 등)로 대체 설명하겠습니다"라고 말하면 된다.

**공개 노출 관련:** 프론트 동적 삽입(원클릭·드래그 모두)은 순수 클라이언트 사이드 동작이라
방문자 자신의 브라우저 탭에서만 실행되고 서버나 다른 방문자에게는 영향이 없다 —
자세한 위협 모델은 `CONTRIBUTING.md`와 Phase 4 설계 문서 참고.

---

## 3. 예상 질문 & 답변

**Q. "동적 삽입이 보안적으로 안전한가요?"**
A. "아니요, 정직하게 말씀드리면 **보안 경계가 아닙니다.** 업로드된 모듈은 호스트와 같은
JS 렐름에서 `import()`되기 때문에 `window`/`document`/프로토타입 체인에 이론적으로 접근할
수 있습니다. `PluginContext` 화이트리스트는 '실수로 host 상태를 직접 건드리지 않게 하는
설계 컨벤션'이지 신뢰 경계가 아니라는 걸 설계 문서에 명시했습니다 — iframe sandbox는
`component: (props) => unknown`이 host React 트리에 직접 JSX를 반환해야 하는 기존 계약과
구조적으로 양립할 수 없어서 채택하지 않았습니다. 그래서 이 기능은 dev 전용, 세션 한정으로
스코프를 좁혔습니다."

**Q. "원클릭 버튼이 하는 일이 드래그 업로드랑 정말 같은 코드인가요, 아니면 UI만 비슷하게
만든 건가요?"**
A. "완전히 같은 함수 호출입니다 — 버튼 핸들러도, 파일 드래그 핸들러도 최종적으로
`loadPluginFromURL(registry, url, pluginContext)`를 호출합니다. 차이는 `url`을 만드는
방법뿐입니다: 드래그는 업로드된 파일을 blob URL로 감싸고, 버튼은 이미 `public/`에 있는
정적 파일 경로를 그대로 씁니다."

**Q. "패널이 왜 그리드 맨 아래에 나타나나요? 위치를 지정할 수 있나요?"**
A. "`ctx.registerPanel()` 내부에서 `registerPanelPosition()`을 자동 호출하는데,
`defaultPosition`을 안 주면 `factoryStore.registerPluginPanel`이 기존 패널들의
`y + h` 최댓값 다음 행에 자동 배치합니다(`factoryStore.ts` `registerPluginPanel` 액션).
플러그인이 원하면 `registerPanel({ ..., defaultPosition: {x,y,w,h} })`로 명시적 위치도
줄 수 있습니다."

**Q. "새로고침하면 방금 넣은 예제 플러그인이 사라지나요?"**
A. "네, 의도된 동작입니다. 동적 삽입은 **세션 한정**이라 영속화하지 않습니다 — 새로고침하면
`PluginRegistry`가 다시 초기화되고 정적으로 등록된 플러그인만 남습니다. 데모를 반복하고
싶으면 그냥 새로고침 후 버튼을 다시 누르면 됩니다."

---

## 4. 되돌리기 / 리셋

- **Step B(동적 삽입)**: 브라우저 새로고침 한 번이면 끝 — 세션 상태라 영속화되지 않는다.
- **Step A(정적 등록)**를 실제로 실행했다면, 데모 종료 후:
  ```bash
  rm apps/host-twin/plugins/temperatureAlertPlugin.tsx apps/host-twin/plugins/__tests__/temperatureAlertPlugin.test.tsx
  git checkout -- apps/host-twin/lib/plugins.ts
  ```
  (이 문서를 쓰면서 실제로 실행 → 검증 → 정리까지 이 순서 그대로 했다.)

---

## 부록. 파일 위치 빠른 참조

| 항목 | 위치 |
|---|---|
| 가이드 섹션 + 원클릭 버튼 구현 | `apps/host-twin/components/PluginInspectorPanel.tsx` |
| 원클릭 버튼이 로드하는 파일 (정적 서빙용) | `apps/host-twin/public/plugins/temperature-guardian-plugin.js` |
| 가장 단순한 동적 삽입 예제 | `examples/plugins/machine-counter-plugin.js` |
| 정적 등록 스캐폴딩 CLI | `scripts/create-plugin.mjs` |
| 정적 등록 최소 예제 | `apps/host-twin/plugins/helloPanelPlugin.tsx` |
| 동적 로더 구현 | `packages/plugin-runtime/src/loader.ts` (`loadPluginFromURL`) |
| 패널 자동 배치 로직 | `apps/host-twin/store/factoryStore.ts` (`registerPluginPanel` 액션) |
| 4가지 삽입 경로 전체 다이어그램 + 위협 모델 | `HOW_TO_RUN.md`의 "Plugins" 섹션 |
