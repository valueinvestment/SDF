import { describe, it, expect } from "vitest"
import { getRobotMaterial, ROBOT_COLORS, STATUS_COLORS } from "@/lib/threeHelpers"

describe("robot / machine status colors", () => {
  it("renders offline robots gray and others green", () => {
    expect(getRobotMaterial("offline").color.getHex()).toBe(ROBOT_COLORS.offline)
    expect(getRobotMaterial("idle").color.getHex()).toBe(ROBOT_COLORS.online)
    expect(getRobotMaterial(undefined).color.getHex()).toBe(ROBOT_COLORS.online)
  })

  it("names offline explicitly for machines", () => {
    expect(STATUS_COLORS.offline).toBe(0x6b7280)
  })
})
