// Force-Field for OpenCode. 2.x calls setup(); 1.x calls server(). No dependencies.
// Limits: OpenCode skips a plugin that fails to load and runs tools without it, and a "-force-field"
// entry under "plugins" in its config switches this off. Both are the user's to check.
import { denial, sessionText } from "./bridge-run.mjs"

const HOST = "opencode"

async function check(tool, input, sessionID, cwd) {
  const reason = await denial(HOST, { tool_name: tool, tool_input: input ?? {}, session_id: sessionID, cwd })
  if (reason) throw new Error(reason)
}

function once(cwd) {
  let text
  return async () => (text ||= await sessionText(HOST, cwd))
}

export default {
  id: "force-field",

  // OpenCode 2.x
  async setup(ctx) {
    const cwd = () => ctx.location?.directory || process.cwd()
    await ctx.tool.hook("execute.before", (event) => check(event.tool, event.input, event.sessionID, cwd()))
    try {
      const text = once(cwd())
      await ctx.session.hook("context", async (event) => {
        const added = await text()
        if (added) event.system.push({ type: "text", text: added })
      })
    } catch {
      // the gate is registered; only the added text is missing
    }
  },

  // OpenCode 1.x
  async server(input) {
    const cwd = input?.directory || process.cwd()
    const text = once(cwd)
    return {
      "tool.execute.before": (call, output) => check(call.tool, output.args, call.sessionID, cwd),
      "experimental.chat.system.transform": async (_call, output) => {
        const added = await text()
        if (added) output.system.push(added)
      },
    }
  },
}
