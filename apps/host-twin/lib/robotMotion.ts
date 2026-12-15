export type Vec2 = { x: number; y: number }
export interface PatrolState { waypoints: [number, number][]; index: number }

/** Must match apps/backend-sim/simulator/devices.py ROBOT_SPEED. */
export const ROBOT_SPEED = 0.5
/** Live mode chases the reported pose faster than the robot moves, so rendering never lags permanently. */
export const FOLLOW_SPEED = ROBOT_SPEED * 2
/** A reported jump at least this far (reconnect, relocation) is snapped instead of animated. */
export const SNAP_DISTANCE = 2

export function stepToward(current: Vec2, target: Vec2, maxStep: number): Vec2 {
  const dx = target.x - current.x
  const dy = target.y - current.y
  const dist = Math.hypot(dx, dy)
  if (dist <= maxStep) return { x: target.x, y: target.y }
  return { x: current.x + (dx / dist) * maxStep, y: current.y + (dy / dist) * maxStep }
}

/** Client-side patrol, demo mode only. Advances patrol.index in place on arrival. */
function stepPatrol(current: Vec2, patrol: PatrolState, maxStep: number): Vec2 {
  if (patrol.index >= patrol.waypoints.length) patrol.index = 0
  const [tx, tz] = patrol.waypoints[patrol.index]
  const next = stepToward(current, { x: tx, y: tz }, maxStep)
  if (next.x === tx && next.y === tz) patrol.index++
  return next
}

export function nextRobotPosition(args: {
  current: Vec2
  delta: number
  demoMode: boolean
  patrol?: PatrolState
  reported?: Vec2
}): Vec2 {
  const { current, delta, demoMode, patrol, reported } = args
  if (demoMode) {
    const maxStep = ROBOT_SPEED * delta
    if (patrol && patrol.waypoints.length > 0) return stepPatrol(current, patrol, maxStep)
    return reported ? stepToward(current, reported, maxStep) : current
  }
  // Live: the backend device owns the pose; we only render what it reported.
  if (!reported) return current
  if (Math.hypot(reported.x - current.x, reported.y - current.y) >= SNAP_DISTANCE) {
    return { x: reported.x, y: reported.y }
  }
  return stepToward(current, reported, FOLLOW_SPEED * delta)
}
