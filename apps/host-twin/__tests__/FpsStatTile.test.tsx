import { describe, it, expect } from "vitest"
import { render, screen } from "@testing-library/react"
import { FpsStatTile } from "@/components/FpsStatTile"

describe("FpsStatTile", () => {
  it("fps가 null이면 측정 중 플레이스홀더를 보여준다", () => {
    render(<FpsStatTile fps={null} />)
    expect(screen.getByText(/측정 중/)).toBeInTheDocument()
  })

  it("fps 값을 반올림해서 표시한다", () => {
    render(<FpsStatTile fps={59.6} />)
    expect(screen.getByText("60")).toBeInTheDocument()
  })

  it("목표(기본 60fps) 근접치 이상이면 '충족'으로 표시하고 emerald 색상을 쓴다", () => {
    render(<FpsStatTile fps={60} />)
    expect(screen.getByText(/60fps 충족/)).toBeInTheDocument()
    expect(screen.getByText("60")).toHaveClass("text-emerald-400")
  })

  it("약간의 지터(57~59)는 여전히 '충족'으로 처리한다", () => {
    render(<FpsStatTile fps={57} />)
    expect(screen.getByText(/60fps 충족/)).toBeInTheDocument()
  })

  it("목표에 근접 미달(45~56)이면 '근접 미달'로 표시하고 amber 색상을 쓴다", () => {
    render(<FpsStatTile fps={50} />)
    expect(screen.getByText(/60fps 근접 미달/)).toBeInTheDocument()
    expect(screen.getByText("50")).toHaveClass("text-amber-400")
  })

  it("크게 미달(45 미만)이면 '미달'로 표시하고 red 색상을 쓴다", () => {
    render(<FpsStatTile fps={20} />)
    expect(screen.getByText(/60fps 미달/)).toBeInTheDocument()
    expect(screen.queryByText(/근접/)).not.toBeInTheDocument()
    expect(screen.getByText("20")).toHaveClass("text-red-400")
  })

  it("targetFps를 커스텀하면 그 값 기준으로 충족 여부를 판단한다", () => {
    render(<FpsStatTile fps={31} targetFps={30} />)
    expect(screen.getByText(/30fps 충족/)).toBeInTheDocument()
  })

  it("minFps가 주어지면 최저치를 함께 표시한다", () => {
    render(<FpsStatTile fps={60} minFps={42.3} />)
    expect(screen.getByText(/min 42/)).toBeInTheDocument()
  })

  it("minFps가 없으면 최저치 텍스트를 렌더링하지 않는다", () => {
    render(<FpsStatTile fps={60} />)
    expect(screen.queryByText(/min/)).not.toBeInTheDocument()
  })
})
