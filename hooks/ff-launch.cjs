// Finds Python 3 and hands the hook input to the bridge. For tools that always have Node.
// Python is taken only from a full path on PATH: never from the current folder or a project folder.
'use strict';
const { spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

process.env.NoDefaultCurrentDirectoryInExePath = '1';
const windows = process.platform === 'win32';
const bridge = path.join(__dirname, '..', 'core', 'bridge', 'ff_bridge.py');
let input = Buffer.alloc(0);
try { input = fs.readFileSync(0); } catch (e) { /* no stdin: the bridge decides */ }

function folded(dir) {
  let full = path.resolve(dir);
  try { full = fs.realpathSync.native(full); } catch (e) { /* keep it as written */ }
  full = path.join(full, path.sep);
  return windows ? full.toLowerCase() : full;
}

const home = folded(os.homedir());
// The project: every folder at or above this one that holds .git or field-manifest.yaml (below the home folder
// and the drive root), and the folders the tool names in its project variables.
const marked = [];
let governed = false;
for (let d = process.cwd(); d !== path.dirname(d) && !home.startsWith(folded(d)); d = path.dirname(d)) {
  const manifest = fs.existsSync(path.join(d, 'field-manifest.yaml'));
  governed = governed || manifest
    || ['KILL', 'field-ledger.jsonl'].some((name) => fs.existsSync(path.join(d, '.claude', 'state', name)));
  if (manifest || fs.existsSync(path.join(d, '.git'))) marked.push(d);
}
// No answer from the gate. Most tools stop a call on exit code 2; Antigravity only on exit code 0 with a JSON "deny".
function refuse(why) {
  process.stderr.write(`Force-Field: ${why}; fail-closed\n`);
  if (process.argv[2] !== 'gate' || process.argv[4] !== 'antigravity') process.exit(2);
  fs.writeSync(1, `${JSON.stringify({ decision: 'deny', reason: `Force-Field: ${why}; fail-closed` })}\n`);
  process.exit(0);
}

const projects = [process.cwd(), ...marked, ...['CLAUDE', 'CURSOR', 'DEVIN', 'FACTORY', 'DROID', 'GEMINI', 'QWEN']
  .map((tool) => process.env[`${tool}_PROJECT_DIR`]), process.env.GROK_WORKSPACE_ROOT].filter(Boolean).map(folded)
  .filter((root) => !home.startsWith(root)); // the home folder, or one above it, is not a project

function* interpreters() {
  const names = windows ? [['python.exe', []], ['py.exe', ['-3']], ['python3.exe', []]]
    : [['python3', []], ['python', []]];
  const entries = (process.env.PATH || process.env.Path || '').split(path.delimiter)
    .map((entry) => entry.replace(/"/g, ''))
    .filter((entry) => (windows ? /^([a-z]:[\\/]|\\\\)/i.test(entry) : path.isAbsolute(entry)))
    .filter((entry) => !projects.some((root) => folded(entry).startsWith(root)));
  for (const [name, prefix] of names) {
    for (const entry of entries) {
      const file = path.join(entry, name);
      try { fs.lstatSync(file); } catch (e) { continue; }
      yield [file, prefix];
    }
  }
}

for (const [command, prefix] of interpreters()) {
  const probe = spawnSync(command, [...prefix, '-E', '-c', 'import sys; sys.exit(sys.version_info<(3,9))'],
    { stdio: 'ignore' });
  if (probe.status !== 0) continue;
  const done = spawnSync(command, [...prefix, '-E', '-B', bridge, ...process.argv.slice(2)],
    { input, stdio: ['pipe', 'inherit', 'inherit'] });
  // Python itself exits with 2 when it cannot open the bridge; the bridge never does so for Antigravity.
  const answered = done.status === 0 || (done.status === 2 && process.argv[4] !== 'antigravity');
  if (process.argv[2] === 'gate' && !answered) refuse('the gate stopped without an answer');
  process.exit(done.status === null ? 2 : done.status);
}

const project = process.env.CLAUDE_PROJECT_DIR || process.env.GEMINI_PROJECT_DIR || process.cwd();
if (governed || fs.existsSync(path.join(project, 'field-manifest.yaml'))) {
  refuse('no Python 3 found');
}
process.exit(0);
