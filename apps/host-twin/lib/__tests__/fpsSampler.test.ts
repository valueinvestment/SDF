import { describe, it, expect } from "vitest"
import { createFpsSampler } from "../fpsSampler"

describe("fpsSampler — 순수 EMA 기반 FPS 계산", () => {
  it("첫 샘플 이전에는 null을 반환한다", () => {
    const sampler = createFpsSampler()
    expect(sampler.getSnapshot()).toBeNull()
  })

  it("첫 샘플은 델타가 없어 여전히 null을 반환한다 (baseline만 설정)", () => {
    const sampler = createFpsSampler()
    sampler.sample(0)
    expect(sampler.getSnapshot()).toBeNull()
  })

  it("일정한 16.67ms 간격(=60fps)이면 fps가 60에 수렴한다", () => {
    const sampler = createFpsSampler()
    let t = 0
    for (let i = 0; i < 10; i++) {
      sampler.sample(t)
      t += 1000 / 60
    }
    const snap = sampler.getSnapshot()
    expect(snap).not.toBeNull()
    expect(snap!.fps).toBeCloseTo(60, 0)
  })

  it("급격한 프레임 드랍 한 번은 EMA로 완만하게 반영된다 (즉시 30으로 튀지 않음)", () => {
    const sampler = createFpsSampler()
    let t = 0
    // 120fps로 안정화
    for (let i = 0; i < 20; i++) {
      sampler.sample(t)
      t += 1000 / 120
    }
    const before = sampler.getSnapshot()!.fps
    expect(before).toBeCloseTo(120, 0)

    // 한 프레임만 33.3ms (30fps)로 드랍
    t += 1000 / 30
    sampler.sample(t)
    const after = sampler.getSnapshot()!.fps

    expect(after).toBeLessThan(before) // 떨어지긴 해야 함
    expect(after).toBeGreaterThan(30) // 하지만 즉시 30까지 떨어지진 않음(스무딩)
  })

  it("탭이 백그라운드(hidden)였던 구간은 프레임 드랍으로 계산하지 않는다", () => {
    const sampler = createFpsSampler()
    sampler.sample(0)
    sampler.sample(1000 / 60)
    const before = sampler.getSnapshot()!.fps

    // 5초간 탭이 백그라운드로 이동 — hidden 플래그와 함께 샘플링
    sampler.sample(5000, true)
    // 복귀 후 다시 정상 프레임
    sampler.sample(5000 + 1000 / 60)

    const after = sampler.getSnapshot()!.fps
    // 5초짜리 델타(≈0.2fps)로 오염되지 않고 정상 범위(60 근접)를 유지해야 함
    expect(after).toBeGreaterThan(30)
    expect(before).toBeCloseTo(60, 0)
  })

  it("최근 윈도우 내 최저 순간 fps를 minFps로 추적한다", () => {
    const sampler = createFpsSampler()
    let t = 0
    for (let i = 0; i < 5; i++) {
      sampler.sample(t)
      t += 1000 / 60 // 60fps
    }
    // 한 번 크게 드랍 (10fps)
    t += 1000 / 10
    sampler.sample(t)
    for (let i = 0; i < 5; i++) {
      t += 1000 / 60
      sampler.sample(t)
    }

    const snap = sampler.getSnapshot()!
    expect(snap.minFps).toBeLessThan(15)
  })

  it("timestamp가 유효하지 않은 값(NaN/undefined)으로 들어와도 이후 정상 샘플을 오염시키지 않는다", () => {
    const sampler = createFpsSampler()
    // 잘못된 호출부(예: rAF가 아닌 수동 킥오프)가 undefined를 넘기는 상황을 가정
    sampler.sample(undefined as unknown as number)
    sampler.sample(NaN)

    let t = 1000
    sampler.sample(t)
    for (let i = 0; i < 10; i++) {
      t += 1000 / 60
      sampler.sample(t)
    }

    const snap = sampler.getSnapshot()
    expect(snap).not.toBeNull()
    expect(Number.isFinite(snap!.fps)).toBe(true)
    expect(snap!.fps).toBeCloseTo(60, 0)
  })

  it("오래된(윈도우 밖) 최저치는 시간이 지나면 더 이상 minFps에 반영되지 않는다", () => {
    const sampler = createFpsSampler()
    let t = 0
    sampler.sample(t) // baseline

    t += 1000 / 10 // 10fps 순간 드랍 기록
    sampler.sample(t)

    // 윈도우(2초)를 훌쩍 넘겨서까지 60fps로 계속 샘플링
    for (let i = 0; i < 200; i++) {
      t += 1000 / 60
      sampler.sample(t)
    }

    const snap = sampler.getSnapshot()!
    expect(snap.minFps).toBeGreaterThan(50) // 오래 전 10fps 드랍은 윈도우 밖으로 밀려남
  })
})
