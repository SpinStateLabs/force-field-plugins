# Tool by tool

`SpinStateLabs/force-field-plugins` is this repository. "The gate" is the check on each tool call in a project that has a `field-manifest.yaml`.
What a tool does when a hook fails comes from that tool's documentation or source, unless the test column says otherwise.

| Tool | Install | Remove | What the gate does there, and when it does not |
|---|---|---|---|
| Antigravity CLI | `agy plugin install https://github.com/SpinStateLabs/force-field-plugins`, then finish the hook review in `agy` | `agy plugin uninstall force-field` | **Advice, not a block:** if the check runs out of time, **the call runs**. A clean "deny" and a crash block. |
| Codex CLI | `codex plugin marketplace add SpinStateLabs/force-field-plugins`, `codex plugin add force-field@spinstatelabs`, then review and trust the hooks with `/hooks` | `codex plugin remove force-field@spinstatelabs` | **Until you trust the hooks nothing is checked and nothing says so.** After that a failing hook blocks. An update needs a new review. On Windows the hook is written for PowerShell, which Codex uses. |
| Codex app | as Codex CLI, or the app's plugin screen | the app's plugin screen | Not verified in the app. Cloud tasks do not run plugin hooks. |
| Cursor | copy `plugins/cursor` of this repository to `~/.cursor/plugins/local/force-field`, then "Developer: Reload Window" | delete that folder, reload | A failing hook is set to block. In the terminal agent (`cursor-agent`) it is not known whether the hook runs. |
| Devin CLI | `devin plugins install SpinStateLabs/force-field-plugins#plugins/devin-cli` | `devin plugins remove force-field` | Only a clean "deny" blocks. If the hook crashes or runs out of time, **the call runs**. On Windows Git Bash is needed. |
| Factory Droid | `droid plugin marketplace add SpinStateLabs/force-field-plugins`, `droid plugin install force-field@spinstatelabs` | `droid plugin uninstall force-field@spinstatelabs` | A failing hook is set to block. |
| Gemini CLI | `gemini extensions install https://github.com/SpinStateLabs/force-field-plugins` | `gemini extensions uninstall force-field` | **Advice, not a block:** if the check runs out of time, **the call runs**. A clean "deny" and a crash block. If `node` is missing, **the call runs**. |
| GitHub Copilot CLI | `copilot plugin marketplace add SpinStateLabs/force-field-plugins`, `copilot plugin install force-field@spinstatelabs` | `copilot plugin uninstall force-field` | **Advice, not a block:** if the check runs out of time, **the call runs**. A clean "deny" and a crash block. Without Python, calls in a project with a manifest are blocked. Once you trust a project's folder, its own settings can switch all hooks off (`disableAllHooks`), and this gate with them. |
| Grok Build CLI | `grok plugin install SpinStateLabs/force-field-plugins#plugins/grok-build`; Grok stops and says how to confirm that you trust it | `grok plugin uninstall force-field` | Blocks on a deny and on a failure, in the version tested. Grok's documentation says otherwise, so test it after an update. No protocol text at session start: use the skills. On Windows Git Bash is needed. |
| Kimi Code | inside Kimi: `/plugins install https://github.com/SpinStateLabs/force-field-plugins`, then `/reload` | `/plugins remove force-field` | **Advice, not a block:** if the check runs out of time, **the call runs**. A clean "deny" and a crash block. |
| Muse | `muse plugins marketplace add spinstatelabs SpinStateLabs/force-field-plugins`, `muse plugins install force-field-muse@spinstatelabs`, `muse plugins approve force-field-muse`, then a new session | `muse plugins remove force-field-muse` | **Not checked until you approve it**, and again after each update. Only a clean "deny" blocks; on a failure, or on Windows without `python3`, **the call runs**. |
| OpenCode | 2.x: `opencode plugin add github:SpinStateLabs/force-field-plugins` | `opencode plugin remove` with the same name | Blocks on a deny and on a failure of the gate. If the plugin does not load, **calls run**. |
| Pi | `pi install https://github.com/SpinStateLabs/force-field-plugins` | `pi remove https://github.com/SpinStateLabs/force-field-plugins` | Blocks on a deny and on a failure. Commands you type yourself with `!` are not checked. If the package is not installed or is disabled, **calls run**. |
| Qwen Code | `qwen extensions install SpinStateLabs/force-field-plugins` | `qwen extensions uninstall force-field` | A failing hook blocks. A project's own `.qwen/settings.json` can switch all hooks off. |
| Hermes Agent | **not offered.** Hermes' security scan refuses the gate, and going round a scan is not something we advise | | The plan is a listing in Hermes' reviewed catalog. Until then no gate in Hermes. |
| Claude Code | not this package: see `docs/claude-code.md` |  | The original Force-Field plugin. |

## Tested on the real tool

Runs on 26 and 27 December 2026, on one Windows 10 computer, with a stand-in model on the same computer, from a local copy of the package.
Each tool except Muse was asked for one harmless and one forbidden command. Then the check was made to crash, and to hang.

| Tool | Version | Forbidden command | Check crashes | Check hangs |
|---|---|---|---|---|
| Codex CLI | 0.180.0 | stopped | blocked | blocked |
| Grok Build CLI | 1.0.116 | stopped | blocked | blocked |
| OpenCode | 2.6.7 | stopped | blocked | blocked |
| Pi | 1.12.0 | stopped | blocked | blocked |
| Qwen Code | 0.32.0 | stopped | blocked | blocked |
| Antigravity CLI | 1.6.4 | stopped | blocked | **the call ran** |
| Gemini CLI | 0.74.1 | stopped | blocked | **the call ran** |
| GitHub Copilot CLI | 1.0.129 | stopped | blocked | **the call ran** |
| Kimi Code (installed state set up by hand) | 2.11.0 | stopped | blocked | **the call ran** |
| Muse | 1.5.5 | stopped, in Muse's own hook test only | not tested | not tested |

The harmless command ran in every tool of the table except Muse, where only the hook was tested. Not tested on the real tool: Codex app, Cursor and Devin CLI (they need an account),
Factory Droid (it did not answer in the test setup). GitHub Copilot CLI 1.0.129 was also run on Linux on 28 December 2026: forbidden command stopped, crash blocked. There a trusted project with
`disableAllHooks` in its `.github/copilot/settings.json` switched the gate off and the forbidden command ran; in an untrusted folder it was stopped.
No other tool was run on Linux, and none on macOS; the package's own tests run on Windows and Linux.

The check gives up and denies by itself after 23 seconds. "Hangs" means that this did not work either.

## In every tool

- You, or anything running as you, can switch the plugin off. In a governed project the bridge stops the *agent* from
  editing the hook settings it knows about; it cannot stop a person or another program.
- **The agent can start such a program.** Shell commands are judged by their text. Only a single plain read command, without a pipe or `&&`, may name
  the plugin folder, but a script the agent starts, or a command that reaches the folder in a roundabout way (`cd` first, a
  relative path, a shell variable, a wildcard, a link, encoded text), can still change or delete the plugin.
- Reads are mostly not checked. Text typed into a shell that is already running is mostly not seen.
- Each check starts Python and takes about 0.6 s; several seconds were seen on a busy computer. On a very busy computer the gate can reach its own
  time limit and **deny a harmless call**. Try again.
- Any program in a full folder on your PATH named `python` is trusted. In Cursor, Kimi and Antigravity do not put a project folder
  (a virtual environment, for example) on your PATH; the other tools' hooks skip it, unless it is reached through a link.
- A project that lies below a very large folder (20,000 entries were tried) makes every check slow, about 10 s there.
- Install into a path without `%`, `&`, `^`, `=`, `$`, `'` or a backtick. They can break the hook command, and on a tool that
  then runs the call there is **no gate**.
- A manifest or kill switch in a parent folder, up to your home folder, applies to everything below it. When a rule of a parent
  folder denies a call, the denial names that folder.
- A shell command that names files of another project is judged by the rules of the project it runs in, not by the other's.
- A tool the gate does not know, called from outside with a Windows network path (`\\computer\share\...`), is not matched to a
  project on that share. File tools it knows are.
- When a call names a Windows network path as its file, its folder or in its command, the check looks at that path, as the tool
  itself would, so Windows contacts that computer. If it does not answer, the call can take 23 s and be denied.
- A call of more than 64 MB is denied everywhere, and a check takes longer the more texts a call holds.
- The text of to-do lists and subagent prompts is not judged. A subagent's own calls are judged only if the tool runs hooks
  for them.
- Subagents, IDE extensions and cloud runs of these tools were not tested.
