"""Force-Field for Hermes Agent: a pre_tool_call hook that starts the Python gate for every tool call.

Hermes blocks a call when this hook raises or takes longer than its hook timeout (30 s by default).
It does not block when the plugin fails to load, is not enabled, or Hermes runs in safe mode.

Hermes runs all sessions in one process, so the project folder is taken from the session's working
directory and the call's own paths, never from the process's working directory alone.
"""
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
from urllib.parse import urlsplit
from urllib.request import url2pathname

HERE = pathlib.Path(__file__).resolve().parent
HOST = "hermes"
STATE_FILES = ("field-ledger.jsonl", "field-session-calls.json", "field-gate.lock", "KILL")
CALL_TIMEOUT_S = 22.0   # above the bridge's limit (map.json "timeout" + 3 s), below Hermes' 30 s
PROBE_TIMEOUT_S = 5.0
# Exit 0: Python 3.9+ with PyYAML. Exit 4: Python 3.9+ without it. Hermes' own Python may be the second.
PROBE = ("import sys\nif sys.version_info[:2] < (3, 9): sys.exit(3)\n"
         "try:\n    import yaml\nexcept ImportError:\n    sys.exit(4)\n")
PATCH_HEADER = re.compile(r"^\s*\*\*\*\s*(?:(?:Add|Update|Delete|Move)\s+File|Move\s+to)\s*:(.*)$", re.M | re.I)
_python = []            # remembered only once one has been found


def _find_bridge():
    for folder in (HERE,) + tuple(HERE.parents):
        script = folder / "core" / "bridge" / "ff_bridge.py"
        if script.is_file():
            return script
    return None


# ---------------------------------------------------------------- no answer: may the call be in a governed project?

def _present(path):
    try:
        os.lstat(str(path))
        return True
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return True


def _governed_at(root):
    if os.environ.get("FIELD_MANIFEST") or _present(root / "field-manifest.yaml"):
        return True
    if any(_present(root / ".claude" / "state" / name) for name in STATE_FILES):
        return True
    registry = os.environ.get("FIELD_GOVERNED_DIR")
    registry = (pathlib.Path(os.path.expanduser(registry)) if registry
                else pathlib.Path.home() / ".claude" / "state" / "field-governed")
    key = hashlib.sha256(str(root.resolve()).casefold().encode()).hexdigest()[:16]
    return _present(registry / (key + ".json"))


def _governed(folders):
    """Each folder and every one above it, up to the home folder. A repository root does not end the search. Asked
    only when the bridge gave no answer: the bridge alone decides otherwise."""
    home = pathlib.Path.home().resolve()
    for folder in folders:
        start = pathlib.Path(folder).resolve()
        for d in (start,) + tuple(start.parents):
            if d != start and d == home:
                break
            if _governed_at(d):
                return True
    return False


# ---------------------------------------------------------------- where is this call working?

def _attempt(function):
    try:
        value = function()
    except Exception:
        return ""
    return str(value) if value else ""


def _session_folders(task_id, session_id):
    """(terminal's recorded folder, session's folder) from Hermes itself; "" where it cannot say."""
    def terminal():
        from tools.terminal_tool import get_session_cwd
        return get_session_cwd(task_id or None) or (get_session_cwd(session_id) if session_id else None)

    def agent():
        from agent.runtime_cwd import resolve_agent_cwd
        return resolve_agent_cwd()

    return _attempt(terminal), _attempt(agent)


def _texts(value):
    """Every single-line text in the arguments, at any depth: each may be a path."""
    if isinstance(value, str):
        value = value.strip().lstrip("@")
        if len(value) <= 32767 and "\n" not in value and "\r" not in value and not (
                os.name == "nt" and re.match(r"(?:file:)?[\\/]{2}(?![\\/]|\?[\\/][A-Za-z]:)", value, re.I)):
            yield value     # not a network share: a look at one contacts that computer
    elif isinstance(value, (list, tuple, dict)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _texts(item)


def _absolute(path, base):
    if path[:5].lower() == "file:":
        path = url2pathname(urlsplit(path).path)
    if os.name == "nt":
        path = re.sub(r"^/(?:cygdrive/|mnt/)?([A-Za-z])(?=/|$)", r"\1:", path)
    path = os.path.expanduser(path)
    return path if os.path.isabs(path) else os.path.join(base, path)


def _existing(path):
    """The nearest folder that exists: a new file in a new folder still belongs to its project."""
    folder = pathlib.Path(path)
    while not folder.is_dir() and folder.parent != folder:
        folder = folder.parent
    return str(folder)


def _folders(args, task_id, session_id):
    """(working folder of this call, every folder that can place it in a project)."""
    terminal, agent = _session_folders(task_id, session_id)
    base = terminal or agent or os.environ.get("TERMINAL_CWD") or os.getcwd()
    workdir = args.get("workdir")
    cwd = _absolute(workdir, base) if isinstance(workdir, str) and workdir else base
    named = []
    if isinstance(args.get("path"), str) and args["path"]:
        named.append(args["path"])
    if isinstance(args.get("patch"), str):
        named += [n.strip() for m in PATCH_HEADER.findall(args["patch"]) for n in m.split("->") if n.strip()]
    others = [agent, os.environ.get("TERMINAL_CWD"), base] + [os.path.dirname(_absolute(p, cwd)) for p in named]
    found = [_existing(cwd)]
    for folder in others:
        if folder and _existing(folder) not in found:
            found.append(_existing(folder))
    return found[0], found


# ---------------------------------------------------------------- Python and the bridge

def _on_path(name):
    """A full path from an absolute PATH entry; never a file found in the current folder."""
    file = name + ".exe" if os.name == "nt" else name
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        entry = entry.strip('"')
        if entry and os.path.isabs(entry):
            candidate = os.path.join(entry, file)
            if os.name == "nt":
                if _present(candidate):
                    return candidate
            elif os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def _run(command, text, timeout):
    return subprocess.run(command, input=text.encode("utf-8"), stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, cwd=str(HERE), timeout=timeout,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _find_python():
    if _python:
        return _python[0]
    fallback = None
    candidates = [(sys.executable, [])] + [(_on_path(n), extra) for n, extra in
                                           (("python3", []), ("py", ["-3"]), ("python", []))
                                           if n != "py" or os.name == "nt"]
    for file, extra in candidates:
        if not file:
            continue
        try:
            code = _run([file] + extra + ["-c", PROBE], "", PROBE_TIMEOUT_S).returncode
        except (OSError, subprocess.SubprocessError):
            continue
        if code == 0:
            _python.append([file] + extra)
            return _python[0]
        if code == 4 and fallback is None:
            fallback = [file] + extra
    if fallback:
        _python.append(fallback)
    return fallback


def _bridge(verb, payload):
    """(exit code, last JSON object on stdout or {}). Raises when the bridge cannot be run."""
    script = _find_bridge()
    if script is None:
        raise RuntimeError("core/bridge/ff_bridge.py is missing from the package")
    python = _find_python()
    if not python:
        raise RuntimeError("Python 3.9 or newer was not found")
    done = _run(python + ["-E", "-B", str(script), verb, "--host", HOST],
                json.dumps(payload, default=str), CALL_TIMEOUT_S)
    try:
        answer = json.loads(done.stdout.decode("utf-8").strip().splitlines()[-1])
    except Exception:
        answer = {}
    return done.returncode, answer if isinstance(answer, dict) else {}


# ---------------------------------------------------------------- hooks

def _block(reason):
    return {"action": "block", "message": "Force-Field: " + reason}


def _pre_tool_call(tool_name="", args=None, task_id="", session_id="", tool_call_id="", **_ignored):
    folders = None
    try:
        args = args if isinstance(args, dict) else {}
        cwd, folders = _folders(args, task_id, session_id)
        name = tool_name
        # One tool, two shapes: a multi-file patch text, or one path with a find-and-replace.
        if name == "patch":
            body = args.get("patch")
            multi = isinstance(body, str) and bool(body.strip())
            single = bool(args.get("path") or args.get("old_string"))
            if single and (not multi or args.get("mode") == "replace"):
                name = "patch_replace"
        code, answer = _bridge("gate", {
            "tool_name": name, "tool_input": args, "session_id": session_id or task_id or None,
            "tool_use_id": tool_call_id or None, "cwd": cwd, "workspace_roots": folders[1:]})
        if code == 0 and answer.get("decision") == "allow":
            return None
        if code == 2 and answer.get("reason"):
            return _block(answer["reason"])
        why = "the bridge gave no verdict (exit %s)" % code
    except subprocess.TimeoutExpired:
        why = "the bridge ran out of time"
    except Exception as exc:
        why = "the loader failed (%s)" % (str(exc) if isinstance(exc, RuntimeError) else exc.__class__.__name__)
    try:
        if folders is not None and not _governed(
                folders + [_existing(os.path.dirname(_absolute(t, folders[0]))) for t in _texts(args)]):
            return None
    except Exception:
        pass  # not known: treated as governed
    return _block("[E0] %s; fail-closed" % why)


def _session_text(info=None):
    """Fails open: it only adds text."""
    try:
        cwd = (info or {}).get("cwd") or _session_folders("", "")[1] or os.getcwd()
        code, answer = _bridge("session", {"cwd": str(cwd)})
        text = answer.get("context") if code == 0 else None
        return text if isinstance(text, str) else ""
    except Exception:
        return ""


def register(ctx):
    ctx.register_hook("pre_tool_call", _pre_tool_call)   # first, so nothing below can leave it out
    try:
        ctx.register_system_prompt_section("force-field", _session_text)
    except Exception:
        pass
