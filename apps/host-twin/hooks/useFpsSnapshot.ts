"use client"
import { useEffect, useState } from "react"
import type { FpsSampler, FpsSnapshot } from "@/lib/fpsSampler"

// rAF 루프(초당 최대 수십~수백 회 sample())와 React 렌더 사이클을 분리한다.
// sampler.sample()은 애니메이션 루프 안에서 매 프레임 불리지만, 화면 표시는
// 이 훅이 별도 인터벌로 4Hz(250ms)만 폴링해 setState — 나머지 프로젝트의
// "10Hz 소켓 업데이트도 불필요한 리렌더 피하기" 원칙과 동일한 스로틀링.
const DEFAULT_INTERVAL_MS = 250

export function useFpsSnapshot(
  sampler: FpsSampler | null,
  intervalMs: number = DEFAULT_INTERVAL_MS,
): FpsSnapshot | null {
  const [snapshot, setSnapshot] = useState<FpsSnapshot | null>(null)

  useEffect(() => {
    if (!sampler) return
    const id = setInterval(() => {
      setSnapshot(sampler.getSnapshot())
    }, intervalMs)
    return () => clearInterval(id)
  }, [sampler, intervalMs])

  return snapshot
}
