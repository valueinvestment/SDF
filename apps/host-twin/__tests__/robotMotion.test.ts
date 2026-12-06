import { describe, it, expect } from "vitest"
import { nextRobotPosition, stepToward, FOLLOW_SPEED, ROBOT_SPEED, SNAP_DISTANCE } from "@/lib/robotMotion"

describe("stepToward", () => {
  it("moves at most maxStep and lands exactly on the target", () => {
    expect(stepToward({ x: 0, y: 0 }, { x: 3, y: 4 }, 1)).toEqual({ x: 0.6, y: 0.8 })
    expect(stepToward({ x: 0, y: 0 }, { x: 0.5, y: 0 }, 1)).toEqual({ x: 0.5, y: 0 })
  })
})

describe("nextRobotPosition — live (server owns the pose)", () => {
  it("follows the reported pose and ignores the client patrol", () => {
    const patrol = { waypoints: [[9, 9]] as [number, number][], index: 0 }
    const next = nextRobotPosition({ current: { x: 0, y: 0 }, delta: 1, demoMode: false, patrol, reported: { x: 1, y: 0 } })
    expect(next).toEqual({ x: 1, y: 0 })
    expect(patrol.index).toBe(0)
  })

  it("chases faster than the robot so it never falls permanently behind", () => {
    expect(FOLLOW_SPEED).toBeGreaterThan(ROBOT_SPEED)
    const next = nextRobotPosition({ current: { x: 0, y: 0 }, delta: 1, demoMode: false, reported: { x: 1.5, y: 0 } })
    expect(next.x).toBeCloseTo(FOLLOW_SPEED)
  })

  it("snaps when the reported pose jumps far (reconnect, relocation)", () => {
    const next = nextRobotPosition({ current: { x: 0, y: 0 }, delta: 0.016, demoMode: false, reported: { x: SNAP_DISTANCE, y: 0 } })
    expect(next).toEqual({ x: SNAP_DISTANCE, y: 0 })
  })

  it("holds still without a reported pose", () => {
    expect(nextRobotPosition({ current: { x: 2, y: 3 }, delta: 1, demoMode: false })).toEqual({ x: 2, y: 3 })
  })
})

describe("nextRobotPosition — demo (client patrol)", () => {
  it("walks the patrol and advances the index on arrival", () => {
    const patrol = { waypoints: [[0.5, 0], [0.5, 5]] as [number, number][], index: 0 }
    const next = nextRobotPosition({ current: { x: 0, y: 0 }, delta: 1, demoMode: true, patrol, reported: { x: 9, y: 9 } })
    expect(next).toEqual({ x: 0.5, y: 0 })
    expect(patrol.index).toBe(1)
  })

  it("wraps the patrol index", () => {
    const patrol = { waypoints: [[0, 0]] as [number, number][], index: 1 }
    nextRobotPosition({ current: { x: 0, y: 0 }, delta: 1, demoMode: true, patrol })
    expect(patrol.index).toBe(1)
  })
})
