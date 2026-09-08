import { describe, it, expect, beforeEach, afterEach, vi } from "vitest"
import { renderHook, act } from "@testing-library/react"
import { useFpsSnapshot } from "@/hooks/useFpsSnapshot"
import type { FpsSampler, FpsSnapshot } from "@/lib/fpsSampler"

function makeFakeSampler(getSnapshot: () => FpsSnapshot | null): FpsSampler {
  return { sample: () => {}, getSnapshot }
}

describe("useFpsSnapshot — 샘플러를 일정 주기로 폴링해 표시용 스냅샷을 만든다", () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it("sampler가 null이면 null을 반환하고 폴링하지 않는다", () => {
    const setSpy = vi.spyOn(globalThis, "setInterval")
    const { result } = renderHook(() => useFpsSnapshot(null))
    expect(result.current).toBeNull()
    expect(setSpy).not.toHaveBeenCalled()
  })

  it("intervalMs 마다 sampler.getSnapshot()을 읽어 state를 갱신한다", () => {
    let current: FpsSnapshot | null = null
    const sampler = makeFakeSampler(() => current)

    const { result } = renderHook(() => useFpsSnapshot(sampler, 250))
    expect(result.current).toBeNull()

    current = { fps: 59.4, minFps: 55.1 }
    act(() => { vi.advanceTimersByTime(250) })
    expect(result.current).toEqual({ fps: 59.4, minFps: 55.1 })

    current = { fps: 30.2, minFps: 20.0 }
    act(() => { vi.advanceTimersByTime(250) })
    expect(result.current).toEqual({ fps: 30.2, minFps: 20.0 })
  })

  it("언마운트 시 인터벌을 정리한다 (누수 없음)", () => {
    const setSpy = vi.spyOn(globalThis, "setInterval")
    const clearSpy = vi.spyOn(globalThis, "clearInterval")
    const sampler = makeFakeSampler(() => null)

    const { unmount } = renderHook(() => useFpsSnapshot(sampler, 250))
    expect(setSpy.mock.calls.length).toBe(1)

    act(() => { unmount() })
    expect(clearSpy.mock.calls.length).toBe(1)
  })
})
