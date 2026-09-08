/**
 * rAF 루프 안에서 매 프레임 호출되는 순수 FPS 샘플러.
 *
 * - EMA(지수이동평균)로 fps를 스무딩 — 순간 델타 하나로 숫자가 널뛰지 않게 함.
 * - 최근 WINDOW_MS 구간의 최저 순간 fps(minFps)를 별도로 추적 — 평균에 묻히는
 *   순간 드랍(GC 스파이크 등)을 놓치지 않기 위함.
 * - hidden=true로 들어온 샘플은 델타 계산에서 제외 — 탭이 백그라운드로 가면
 *   rAF가 스로틀되어 델타가 수 초로 튀는데, 이걸 "프레임 드랍"으로 오인하지 않게 함.
 */

export interface FpsSnapshot {
  fps: number
  minFps: number
}

export interface FpsSampler {
  sample(timestampMs: number, hidden?: boolean): void
  getSnapshot(): FpsSnapshot | null
}

const EMA_ALPHA = 0.1
const MIN_WINDOW_MS = 2000

export function createFpsSampler(): FpsSampler {
  let lastTs: number | null = null
  let ema: number | null = null
  const window: { ts: number; fps: number }[] = []

  function sample(timestampMs: number, hidden = false): void {
    if (hidden || !Number.isFinite(timestampMs)) {
      // hidden 구간이거나 잘못된 타임스탬프(NaN/undefined) — baseline만 리셋하고
      // 델타 계산엔 반영하지 않는다. 이후 정상 샘플부터 다시 측정을 시작한다.
      lastTs = null
      return
    }
    if (lastTs === null) {
      lastTs = timestampMs
      return
    }
    const delta = timestampMs - lastTs
    lastTs = timestampMs
    if (delta <= 0) return

    const instantFps = 1000 / delta
    ema = ema === null ? instantFps : ema + EMA_ALPHA * (instantFps - ema)

    window.push({ ts: timestampMs, fps: instantFps })
    const cutoff = timestampMs - MIN_WINDOW_MS
    while (window.length > 0 && window[0].ts < cutoff) window.shift()
  }

  function getSnapshot(): FpsSnapshot | null {
    if (ema === null) return null
    let minFps = Infinity
    for (const entry of window) minFps = Math.min(minFps, entry.fps)
    return { fps: ema, minFps: Number.isFinite(minFps) ? minFps : ema }
  }

  return { sample, getSnapshot }
}
