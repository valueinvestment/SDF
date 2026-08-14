// SDF Digital Twin — 예시 플러그인 (원클릭/드래그 삽입 데모용)
//
// Plugin Inspector의 "가이드" 섹션에 있는 원클릭 버튼이 이 파일을
// `/plugins/temperature-guardian-plugin.js` 경로로 fetch해서 loadPluginFromURL()로
// 로드합니다. 이 파일이 apps/host-twin/public/plugins/ 아래에 있는 이유가 바로 이것입니다 —
// Next.js는 public/ 아래 파일을 그대로 정적 서빙하므로, 로컬(localhost:3000)과 배포된
// Vercel URL 양쪽에서 동일한 상대 경로로 fetch할 수 있습니다. 물론 examples/plugins/의
// machine-counter-plugin.js처럼 파일 탐색기에서 직접 드래그해서 업로드해도 똑같이 동작합니다.
//
// machine-counter-plugin.js와 마찬가지로 어떤 패키지도 import하지 않는 평범한 ES 모듈입니다 —
// 브라우저가 네이티브 동적 import()로 로드하므로 번들러가 해석해주는 bare specifier(예:
// "react")를 쓸 수 없고, activate(ctx)로 받는 PluginContext와 패널 컴포넌트가 받는
// PluginProps만으로 동작해야 합니다. 이 제약 때문에 패널은 JSX 없이 plain text 한 줄만
// 렌더링합니다 — 실시간으로 값이 바뀌는 걸 보여주는 데는 그걸로 충분합니다.

const STATUS_EMOJI = {
  normal: "🟢",
  degraded: "🟡",
  fault: "🔴",
  offline: "⚫",
}

// 숫자가 클수록 더 위험한 상태 — "가장 위험한 머신 1대"를 고를 때 사용
const STATUS_RANK = { normal: 0, degraded: 1, fault: 2, offline: 3 }

export default {
  id: "example-temperature-guardian",
  name: "Example: Temperature Guardian",
  version: "0.1.0",
  activate(ctx) {
    ctx.registerPanel({
      id: "example-temperature-guardian-panel",
      label: "예시: 온도 감시",
      component: (props) => {
        const machines = props.useStoreSlice((state) => state.machines)
        const entries = machines ? Object.entries(machines) : []
        if (entries.length === 0) return "🌡️ 온도 감시: 배치된 머신이 없습니다"

        const counts = { normal: 0, degraded: 0, fault: 0, offline: 0 }
        let worst = null
        for (const [id, m] of entries) {
          const status = m.status ?? "normal"
          counts[status] = (counts[status] ?? 0) + 1
          if (!worst || STATUS_RANK[status] > STATUS_RANK[worst.status]) {
            worst = { id, status, temperature: m.temperature ?? 0 }
          }
        }

        const summary = `${STATUS_EMOJI.normal}${counts.normal} ${STATUS_EMOJI.degraded}${counts.degraded} ${STATUS_EMOJI.fault}${counts.fault} ${STATUS_EMOJI.offline}${counts.offline}`
        const worstLabel =
          worst && worst.status !== "normal"
            ? ` | 최고위험 ${worst.id} ${worst.temperature.toFixed(1)}°C(${worst.status})`
            : ""

        return `🌡️ 온도 감시: ${summary}${worstLabel}`
      },
    })
  },
}
