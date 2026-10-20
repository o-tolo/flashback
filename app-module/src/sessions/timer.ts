export class VisibleTimer {
  private started: number | undefined
  constructor(private accumulated = 0, private clock = () => performance.now()) {}
  resume() { if (this.started === undefined) this.started = this.clock() }
  pause() { if (this.started !== undefined) { this.accumulated += Math.max(0, this.clock() - this.started); this.started = undefined } return this.value() }
  value() { return Math.min(86400000, this.accumulated + (this.started === undefined ? 0 : Math.max(0, this.clock() - this.started))) }
}
