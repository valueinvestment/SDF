import { describe, it, expect, vi } from "vitest"
import { applySensorUpdate } from "@/hooks/useWebSocket"

describe("applySensorUpdate", () => {
  it("records reported robot poses for the scene and applies the snapshot", () => {
    const robotPos: Record<string, { x: number; y: number }> = {}
    const applySnapshot = vi.fn()
    const payload = {
      ts: 1,
      machines: {},
      robots: { R1: { x: 3, y: 4, heading: 0, status: "idle" as const } },
    }
    applySensorUpdate(payload, robotPos, applySnapshot)
    expect(robotPos.R1).toEqual({ x: 3, y: 4 })
    expect(applySnapshot).toHaveBeenCalledWith(payload)
  })

  it("ignores payloads without machines", () => {
    const robotPos: Record<string, { x: number; y: number }> = {}
    const applySnapshot = vi.fn()
    applySensorUpdate({ robots: { R1: { x: 1, y: 1 } } }, robotPos, applySnapshot)
    expect(applySnapshot).not.toHaveBeenCalled()
    expect(robotPos).toEqual({})
  })
})
