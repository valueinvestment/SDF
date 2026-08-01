// 외부 GLB/GLTF 모델 업로드 기능(AddEntityModal "외부 3D 모델" 카드, ARCHITECTURE.md §9.1)을
// 바로 체험해볼 수 있는 예시 자산을 생성한다. 실제 CAD 파일 대신 pole + 카메라 돔 + 모니터
// 패널 + 상태 LED로 구성된 "모니터링 장비"를 Three.js 프리미티브로 조립해 GLB로 내보낸다 —
// examples/plugins/의 스크립트-생성 예시 자산 컨벤션(Phase 7의 generate-sample-sdfrec.mjs)과
// 동일하게, 커밋된 .glb 자체가 정본이고 이 스크립트는 재생성/수정용이다.
//
// 실행: node apps/host-twin/scripts/generate-monitoring-station-glb.mjs
// (three가 apps/host-twin의 직접 의존성이라 이 위치에서 실행해야 node_modules 해석이 된다)
import * as THREE from "three"
import { GLTFExporter } from "three/examples/jsm/exporters/GLTFExporter.js"
import { writeFile, mkdir } from "node:fs/promises"
import { fileURLToPath } from "node:url"
import path from "node:path"

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const OUT_PATH = path.resolve(__dirname, "../../../examples/models/monitoring-station.glb")

// GLTFExporter's binary path calls the browser-only FileReader API to turn its merged
// Blob into an ArrayBuffer. Node's global Blob already exposes .arrayBuffer() directly,
// so this is a minimal shim covering only the one method/callback GLTFExporter uses.
globalThis.FileReader = class {
  readAsArrayBuffer(blob) {
    blob.arrayBuffer().then((buf) => {
      this.result = buf
      this.onloadend?.()
    })
  }
}

function buildMonitoringStation() {
  const group = new THREE.Group()
  group.name = "MonitoringStation"

  const poleMat = new THREE.MeshStandardMaterial({ color: 0x374151, metalness: 0.6, roughness: 0.4 })
  const pole = new THREE.Mesh(new THREE.CylinderGeometry(0.08, 0.1, 1.6, 12), poleMat)
  pole.name = "pole"
  pole.position.set(0, 0.8, 0)
  group.add(pole)

  const baseMat = new THREE.MeshStandardMaterial({ color: 0x1f2937, metalness: 0.3, roughness: 0.6 })
  const base = new THREE.Mesh(new THREE.CylinderGeometry(0.3, 0.32, 0.1, 16), baseMat)
  base.name = "base"
  base.position.set(0, 0.05, 0)
  group.add(base)

  const panelMat = new THREE.MeshStandardMaterial({
    color: 0x1e3a8a, emissive: 0x1d4ed8, emissiveIntensity: 0.4, metalness: 0.2, roughness: 0.3,
  })
  const panel = new THREE.Mesh(new THREE.BoxGeometry(0.5, 0.35, 0.05), panelMat)
  panel.name = "panel"
  panel.position.set(0, 1.05, 0.12)
  panel.rotation.x = -0.15
  group.add(panel)

  const domeMat = new THREE.MeshStandardMaterial({ color: 0x111827, metalness: 0.7, roughness: 0.2 })
  const dome = new THREE.Mesh(new THREE.SphereGeometry(0.18, 16, 12, 0, Math.PI * 2, 0, Math.PI / 1.6), domeMat)
  dome.name = "camera_dome"
  dome.position.set(0, 1.68, 0)
  group.add(dome)

  const antennaMat = new THREE.MeshStandardMaterial({ color: 0x6b7280, metalness: 0.8, roughness: 0.3 })
  const antenna = new THREE.Mesh(new THREE.CylinderGeometry(0.015, 0.015, 0.3, 6), antennaMat)
  antenna.name = "antenna"
  antenna.position.set(0.12, 1.9, 0)
  group.add(antenna)

  const ledMat = new THREE.MeshStandardMaterial({ color: 0x22c55e, emissive: 0x22c55e, emissiveIntensity: 1.2 })
  const led = new THREE.Mesh(new THREE.SphereGeometry(0.03, 8, 8), ledMat)
  led.name = "status_led"
  led.position.set(0.2, 1.2, 0.14)
  group.add(led)

  return group
}

async function main() {
  const group = buildMonitoringStation()
  const exporter = new GLTFExporter()
  const glb = await exporter.parseAsync(group, { binary: true })
  await mkdir(path.dirname(OUT_PATH), { recursive: true })
  await writeFile(OUT_PATH, Buffer.from(glb))
  console.log(`Wrote ${OUT_PATH} (${Buffer.from(glb).byteLength} bytes)`)
}

main().catch((err) => {
  console.error(err)
  process.exit(1)
})
