# Force-Field for AI coding tools

Two things for the tool you already use, by Spin State Labs:

- **FORCE**, a working protocol for answers: correct errors first, state objections, name sources, show reasoning, say how
  sure you are. It is text the model is asked to follow. Nothing enforces it.
- **FIELD**, a manifest that says who owns an agent, what it may do and how it is stopped, with a **gate** that checks the
  agent's tool calls against it.

An independent product, not affiliated with or endorsed by the makers of the tools named here.

## Know this first

1. **The gate is a tripwire, not a sandbox.** It reads what an agent asks to do and says no to what the manifest forbids.
   It does not contain a program that is already running, and whoever runs the tool can switch it off.
2. **In several tools the call runs if the check fails or takes too long.** Antigravity, Copilot, Devin, Gemini, Kimi and Muse are among them.
   [docs/tools.md](docs/tools.md) says which, tool by tool. Read your row before you rely on it.
3. **It does nothing until your project has a `field-manifest.yaml`** (or FIELD state in `.claude/state/`).
4. It never answers a permission prompt for you and does not change your tool's permission settings.

## What the gate checks

Kill switch, protected files, forbidden commands, a budget of tool calls per session, and (if you turn it on) running files
the same session wrote. Each decision goes in a hash-chained log in your project. The chain shows tampering; it does not
prevent it. The full rules are in `skills/field/framework.md`.

## Install

You need Python 3.9 or later with PyYAML (`python -m pip install pyyaml`), and `node` for Gemini CLI and Qwen Code. In a
project with a manifest, calls are denied if PyYAML is missing.

Install and remove commands for each tool: [docs/tools.md](docs/tools.md). Claude Code users: use the
[original plugin](docs/claude-code.md), not this package.

## Start

1. Ask your agent: "field init default". It writes `field-manifest.yaml`. Fill in each `REPLACE-ME` yourself; from then on
   the agent cannot edit the file.
2. Check that the gate works in your tool: ask the agent to edit `field-manifest.yaml`. The call must be denied. **If it is
   not, the gate is not running.**
3. Stop everything: create the kill-switch file, by default `.claude/state/KILL`. Every checked call is denied until a
   person deletes it.

The state folder is called `.claude/state/` in every tool, so one project has one state whichever tool opens it.

## Skills

`force`, `field` and `ff-overview` (how the two fit together).

## Privacy

No network calls (one Windows exception: a path on another computer, see `docs/tools.md`), no telemetry, no account.
The gate reads the tool call on your computer and writes a log in your project
(`.claude/state/field-ledger.jsonl` unless the manifest names another place). A record holds the time, session id, tool name,
decision, reason, a short hash of the call, and for file tools the path (hashed if outside the project). It does not hold
the command text or file contents, but a reason can name the pattern that matched.

It also keeps one small marker file per governed project in `~/.claude/state/field-governed/`, so that deleting the manifest
does not switch the gate off. Removing the plugin leaves these files and the log; delete them yourself.

## Changes

**0.1.1** (28 December 2026). Update, above all if you use OpenCode or Pi.
- Fixed: in OpenCode, Pi and Hermes Agent the gate could stay off in a repository inside a governed project (a submodule, a worktree or a
  clone). In OpenCode and Pi it also missed files written into a governed project from a folder outside it.
- Fixed: a call of more than 4 MB could pass without a check.
- A file of a governed project is now also found when the call comes from outside through a tool the gate does not know, or
  through an unusual patch header.
- With no Python found, the hook now also refuses when it sees a kill switch or a decision log without a manifest.
- The gate is the one from Force-Field 2.3.5, which reads relative paths in shell commands more strictly.

## Origin and licence

The gate in `core/gate/` is an unchanged copy from the public
[Force-Field plugin](https://github.com/SpinStateLabs/Force-Field) 2.3.5; hashes are in `core/gate/UPSTREAM.json`. MIT.
