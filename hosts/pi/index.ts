// Force-Field for Pi. The extension starts the Python gate for every tool call, the model's nested
// calls included. Not covered: the user's own "!" commands, and a run started with -ne.
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent"
import { denial, sessionText } from "../opencode/bridge-run.mjs"

const HOST = "pi"

export default function forceField(pi: ExtensionAPI) {
  const texts = new Map<string, string>()

  pi.on("tool_call", async (event, ctx) => {
    let session: string | undefined
    try {
      session = ctx.sessionManager.getSessionId()
    } catch {
      // only used to label the ledger record
    }
    const reason = await denial(HOST, {
      tool_name: event.toolName,
      tool_input: event.input,
      session_id: session,
      cwd: ctx.cwd,
    })
    if (reason) return { block: true, reason }
  })

  pi.on("before_agent_start", async (event, ctx) => {
    let text = texts.get(ctx.cwd)
    if (!text) texts.set(ctx.cwd, (text = await sessionText(HOST, ctx.cwd)))
    if (text) return { systemPrompt: event.systemPrompt + "\n\n" + text }
  })
}
