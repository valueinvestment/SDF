"use client"

interface Props {
  fps: number | null
  minFps?: number | null
  /** 충족 여부를 판단할 목표 fps. 기본값 60 — 디스플레이 실제 주사율과 무관하게
   *  "60fps 유지"라는 고정 기준으로 보고 싶다는 요구사항에 맞춘 값. */
  targetFps?: number
}

// vsync 지터를 감안한 허용폭 — 정확히 60.000이 아니어도 "충족"으로 본다.
const JITTER_TOLERANCE = 3
// 목표에는 못 미치지만 근접한 구간과, 크게 미달인 구간을 구분하는 폭.
const NEAR_MISS_MARGIN = 15

type TargetStatus = "met" | "near-miss" | "fail"

function statusOf(fps: number, targetFps: number): TargetStatus {
  if (fps >= targetFps - JITTER_TOLERANCE) return "met"
  if (fps >= targetFps - NEAR_MISS_MARGIN) return "near-miss"
  return "fail"
}

const STATUS_STYLE: Record<TargetStatus, { color: string; label: (t: number) => string }> = {
  "met":       { color: "text-emerald-400", label: (t) => `✓ ${t}fps 충족` },
  "near-miss": { color: "text-amber-400",   label: (t) => `⚠ ${t}fps 근접 미달` },
  "fail":      { color: "text-red-400",     label: (t) => `✕ ${t}fps 미달` },
}

export function FpsStatTile({ fps, minFps, targetFps = 60 }: Props) {
  if (fps === null) {
    return (
      <div className="bg-gray-900/90 border border-gray-700/60 rounded-lg px-2 py-1">
        <span className="text-[10px] text-gray-500 font-mono">FPS 측정 중…</span>
      </div>
    )
  }

  const status = statusOf(fps, targetFps)
  const { color, label } = STATUS_STYLE[status]

  return (
    <div className="bg-gray-900/90 border border-gray-700/60 rounded-lg px-2 py-1">
      <div className="flex items-baseline gap-1.5">
        <span className={`text-xs font-mono font-semibold ${color}`}>{Math.round(fps)}</span>
        <span className="text-[10px] text-gray-500 font-mono">FPS</span>
        {minFps != null && (
          <span className="text-[10px] text-gray-600 font-mono">min {Math.round(minFps)}</span>
        )}
      </div>
      <p className={`text-[10px] font-mono leading-tight ${color}`}>{label(targetFps)}</p>
    </div>
  )
}
