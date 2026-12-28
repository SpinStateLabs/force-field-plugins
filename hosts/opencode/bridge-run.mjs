// Starts the Force-Field Python bridge for one tool call. Shared by the OpenCode and Pi loaders.
// No decisions are made here: the bridge is asked about every call, and it alone finds the governed projects.
// Only when it gives no answer does this file look for itself, so that "no answer" means "deny" there.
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

// ---------------------------------------------------------------- no answer: may the call be in a governed project?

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

/** This folder and every one above it, up to the home folder. A repository root does not end the search: a
    repository inside a governed project is part of it. */
function governedFrom(folder) {
  const home = real(homedir())
  let start = path.resolve(folder)
  while (!existsSync(start) && path.dirname(start) !== start) start = path.dirname(start)
  start = real(start)
  for (let dir = start; ; dir = path.dirname(dir)) {
    if (dir !== start && dir === home) return false
    if (governedAt(dir)) return true
    if (path.dirname(dir) === dir) return false
  }
}

const PATCH_FILE = /^\s*(?:\*\*\*\s*(?:(?:Add|Update|Delete|Move)\s+File|Move\s+to)\s*:|(?:---|\+\+\+) (?:[ab]\/)?)(.*)$/gim

function* texts(value) {
  if (typeof value === "string") yield value
  else if (value && typeof value === "object") for (const item of Object.values(value)) yield* texts(item)
}

/** The working folder, and every path the call names at any depth: a file, a folder, a patch header. */
function governed(call) {
  const cwd = call.cwd || process.cwd()
  const places = [cwd]
  for (const value of texts(call.tool_input)) {
    if (value.length <= 32767 && !/[\r\n]/.test(value)) places.push(value)
    for (const m of value.matchAll(PATCH_FILE)) places.push(...m[1].split("->").map((name) => name.trim()))
  }
  return places.concat(places.map((place) => place.trim().replace(/^@+/, ""))).some((place) => {
    if (place !== cwd && process.platform === "win32" && /^(?:file:)?[\\/]{2}(?![\\/]|\?[\\/][A-Za-z]:)/i.test(place)) {
      return false // another computer's share: a look would contact it, and this may be only a text
    }
    if (/^~(?=$|[\\/])/.test(place)) place = path.join(homedir(), place.slice(1))
    else if (/^file:/i.test(place)) {
      try {
        place = fileURLToPath(place)
      } catch {
        return false // not a file of this computer
      }
    } else if (process.platform === "win32") {
      place = place.replace(/^\/(?:cygdrive\/|mnt\/)?([A-Za-z])(?=\/|$)/, "$1:")
    }
    return governedFrom(path.resolve(cwd, place))
  })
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
  let why
  try {
    const result = await bridge("gate", host, call)
    const answer = lastJson(result.stdout)
    if (result.code === 0 && answer?.decision === "allow") return undefined
    if (result.code === 2 && answer?.reason) return "Force-Field: " + answer.reason
    why = result.code === null ? result.why : "the bridge gave no verdict (exit " + result.code + ")"
  } catch (error) {
    why = "the loader failed (" + (error?.name || "Error") + ")"
  }
  try {
    if (!governed(call)) return undefined
  } catch {
    // not known: treated as governed
  }
  return "Force-Field: [E0] " + why + "; fail-closed"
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
