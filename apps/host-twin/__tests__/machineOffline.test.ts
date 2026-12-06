import { describe, it, expect } from "vitest"
import * as THREE from "three"
import { setMachineOffline, STATUS_COLORS } from "@/lib/threeHelpers"

function group() {
  const g = new THREE.Group()
  const shared = new THREE.MeshStandardMaterial({ color: 0x3b82f6 })
  g.add(new THREE.Mesh(new THREE.BoxGeometry(), shared))
  g.add(new THREE.Mesh(new THREE.BoxGeometry(), shared))
  return { g, shared }
}

function colors(g: THREE.Group) {
  const out: number[] = []
  g.traverse((o) => {
    if (o instanceof THREE.Mesh) out.push((o.material as THREE.MeshStandardMaterial).color.getHex())
  })
  return out
}

describe("setMachineOffline", () => {
  it("grays every mesh without mutating the shared original material, then restores it", () => {
    const { g, shared } = group()
    setMachineOffline(g, true)
    expect(colors(g)).toEqual([STATUS_COLORS.offline, STATUS_COLORS.offline])
    expect(shared.color.getHex()).toBe(0x3b82f6)
    setMachineOffline(g, true) // idempotent: must not remember the gray material as "original"
    setMachineOffline(g, false)
    expect(colors(g)).toEqual([0x3b82f6, 0x3b82f6])
  })

  it("restoring an online machine is a no-op", () => {
    const { g } = group()
    setMachineOffline(g, false)
    expect(colors(g)).toEqual([0x3b82f6, 0x3b82f6])
  })
})
