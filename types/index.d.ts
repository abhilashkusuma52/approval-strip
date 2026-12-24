/** One waiting permission check, as hooks/wait.py writes it. */
export type Ask = {
  id: string
  sessionId: string
  session: string
  /** The desktop app's id for that session; empty in a terminal. */
  appSession?: string
  tool: string
  about: string
  text: string
  /** The text was cut, so it cannot be judged from another session. */
  isCut: boolean
  /** A question or a plan: only its own session can answer it. */
  isQuestion: boolean
  /** On the managed "ask" list: only its own session may answer it. */
  isLocked: boolean
}

declare module 'claude-code' {
  interface PluginState {
    approvals: {
      asks: Shaped<Ask[]>
      /** The one check drawn in full. */
      opened: Shaped<string>
      /** Checks hidden in this session only. */
      hidden: Shaped<string[]>
    }
  }
}
