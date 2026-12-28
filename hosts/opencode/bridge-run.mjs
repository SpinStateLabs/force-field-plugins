// Starts the Force-Field Python bridge for one tool call. Shared by the OpenCode and Pi loaders.
// No decisions about policy are made here: the gate decides. This file only makes sure that in a
// governed project "no answer" means "deny", and that in any other project nothing happens.
import { spawn } from "node:child_process"
import { createHash } from "node:crypto"
import { accessSync, constants, existsSync, lstatSync, realpathSync, statSync } from "node:fs"
import { homedir } from "node:os"
import path from "node:path"
import { fileURLToPath } from "node:url"

const HERE = path.dirname(fileURLToPath(import.meta.url))
const STATE_FILES = ["field-ledger.jsonl", "field-session-calls.json", "field-gate.lock", "KILL"]
const CALL_TIMEOUT_MS = 30000 // above the bridge's own limit (map.json "timeout" + 3 s)
const PROBE_TIMEOUT_MS = 10000
// Exit 0: Python 3.9+ with PyYAML. Exit 4: Python 3.9+ without it (the gate then says what is missing).
const PROBE = [
  "import sys",
  "if sys.version_info[:2] < (3, 9): sys.exit(3)",
  "try:",
  "    import yaml",
  "except ImportError:",
  "    sys.exit(4)",
].join("\n")

function findBridge() {
  let dir = HERE
  for (;;) {
    const file = path.join(dir, "core", "bridge", "ff_bridge.py")
    if (existsSync(file)) return file
    const parent = path.dirname(dir)
    if (parent === dir) return undefined
    dir = parent
  }
}

// ---------------------------------------------------------------- is the project governed?

function present(file) {
  try {
    lstatSync(file)
    return true
  } catch (error) {
    return !(error.code === "ENOENT" || error.code === "ENOTDIR")
  }
}

function real(dir) {
  try {
    return realpathSync.native(dir)
  } catch {
    return path.resolve(dir)
  }
}

function governedAt(root) {
  if (process.env.FIELD_MANIFEST) return true
  if (present(path.join(root, "field-manifest.yaml"))) return true
  if (STATE_FILES.some((name) => present(path.join(root, ".claude", "state", name)))) return true
  let registry = process.env.FIELD_GOVERNED_DIR || path.join(homedir(), ".claude", "state", "field-governed")
  if (registry === "~" || /^~[\\/]/.test(registry)) registry = path.join(homedir(), registry.slice(2))
  const key = createHash("sha256").update(real(root).toLowerCase()).digest("hex").slice(0, 16)
  return present(path.join(registry, key + ".json"))
}

/** The same folders the bridge looks at: cwd and its parents up to the repository root. */
export function governed(cwd) {
  const home = real(homedir())
  const start = real(cwd || process.cwd())
  let dir = start
  for (;;) {
    if (dir !== start && dir === home) return false
    if (governedAt(dir)) return true
    if (present(path.join(dir, ".git"))) return false
    const parent = path.dirname(dir)
    if (parent === dir) return false
    dir = parent
  }
}

// ---------------------------------------------------------------- Python

// Full paths from absolute PATH entries only. A bare name would, on Windows, also run a
// "python3.exe" that somebody put into the project folder.
function onPath(name) {
  const file = process.platform === "win32" ? name + ".exe" : name
  for (const entry of (process.env.PATH || process.env.Path || "").split(path.delimiter)) {
    const dir = entry.replace(/^"|"$/g, "")
    if (!dir || !path.isAbsolute(dir)) continue
    const candidate = path.join(dir, file)
    try {
      if (process.platform !== "win32") accessSync(candidate, constants.X_OK)
      // lstat also accepts the Windows Store alias files, which stat refuses; the probe sorts them out.
      if (process.platform === "win32" ? present(candidate) : statSync(candidate).isFile()) return candidate
    } catch {
      // not here
    }
  }
  return undefined
}

function run(command, args, input, timeoutMs) {
  return new Promise((resolve) => {
    let child
    const out = []
    let done = false
    let timer
    const finish = (code, why) => {
      if (done) return
      done = true
      clearTimeout(timer)
      resolve({ code, why, stdout: Buffer.concat(out).toString("utf8") })
    }
    try {
      child = spawn(command, args, { cwd: HERE, windowsHide: true, stdio: ["pipe", "pipe", "ignore"] })
    } catch (error) {
      return finish(null, "could not start Python (" + (error.code || error.name) + ")")
    }
    timer = setTimeout(() => {
      child.kill("SIGKILL")
      child.stdout.destroy()
      finish(null, "the bridge ran out of time")
    }, timeoutMs)
    child.on("error", (error) => finish(null, "could not start Python (" + (error.code || error.name) + ")"))
    child.on("close", (code) => finish(code, "the bridge was stopped"))
    child.stdout.on("data", (chunk) => out.push(chunk))
    child.stdin.on("error", () => {}) // the child may exit before it has read everything
    child.stdin.end(input)
  })
}

let chosen // remembered only once a Python has been found

async function python() {
  if (chosen) return chosen
  let fallback
  for (const [name, extra] of [["python3", []], ["py", ["-3"]], ["python", []]]) {
    if (name === "py" && process.platform !== "win32") continue
    const file = onPath(name)
    if (!file) continue
    const { code } = await run(file, [...extra, "-c", PROBE], "", PROBE_TIMEOUT_MS)
    if (code === 0) return (chosen = [file, extra])
    if (code === 4) fallback ||= [file, extra]
  }
  return (chosen = fallback)
}

async function bridge(verb, host, payload) {
  const script = findBridge()
  if (!script) return { code: null, why: "core/bridge/ff_bridge.py is missing from the package", stdout: "" }
  const found = await python()
  if (!found) return { code: null, why: "Python 3.9 or newer was not found (tried python3, py -3, python)", stdout: "" }
  const [file, extra] = found
  return run(file, [...extra, "-E", "-B", script, verb, "--host", host], JSON.stringify(payload), CALL_TIMEOUT_MS)
}

function lastJson(text) {
  try {
    return JSON.parse(text.trim().split("\n").pop())
  } catch {
    return undefined
  }
}

/** Resolves to the reason when the call must be blocked, else to undefined. Never rejects. */
export async function denial(host, call) {
  let isGoverned = true
  try {
    isGoverned = governed(call.cwd)
    if (!isGoverned) return undefined
    const result = await bridge("gate", host, call)
    const answer = lastJson(result.stdout)
    if (result.code === 0 && answer?.decision === "allow") return undefined
    if (result.code === 2 && answer?.reason) return "Force-Field: " + answer.reason
    const why = result.code === null ? result.why : "the bridge gave no verdict (exit " + result.code + ")"
    return "Force-Field: [E0] " + why + "; fail-closed"
  } catch (error) {
    return isGoverned ? "Force-Field: [E0] the loader failed (" + (error?.name || "Error") + "); fail-closed" : undefined
  }
}

/** The text to add to the system prompt, or "". Fails open: it only adds text. */
export async function sessionText(host, cwd) {
  try {
    const result = await bridge("session", host, { cwd })
    const text = result.code === 0 ? lastJson(result.stdout)?.context : undefined
    return typeof text === "string" ? text : ""
  } catch {
    return ""
  }
}
