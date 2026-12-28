#!/usr/bin/env python3
"""Run the Force-Field gate from another coding tool's hook.

    python ff_bridge.py gate --host <slug>      hook JSON on stdin, the tool's own reply on stdout
    python ff_bridge.py session --host <slug>   the FORCE text in the tool's session-start form

Standard library only, no network. The gate (../gate/field-gate.py) is an unchanged copy and runs as a
child process. hosts/<slug>/map.json holds everything that differs between tools. An "allow" is silent
wherever the tool permits silence, so it never answers the tool's own permission prompt.
"""
import functools
import hashlib
import io
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import threading

sys.dont_write_bytecode = True

HERE = pathlib.Path(__file__).resolve().parent
PACKAGE = HERE.parents[1]                       # holds core/ and hosts/
GATE = HERE.parent / "gate" / "field-gate.py"
COMPOSE = HERE.parent / "gate" / "field-compose.py"
MAX_INPUT_BYTES = 64 * 1024 * 1024  # what is read to find the project; the gate itself refuses more than 4 MiB in one
GATE_TIMEOUT_S = 20.0
STATE_ARTEFACTS = ("field-ledger.jsonl", "field-session-calls.json", "field-gate.lock", "KILL")
SHELLS = ("Bash", "PowerShell")
# Names the gate treats specially. A call that could not be mapped never keeps one of them: the gate would
# look only at file_path / command, or would not gate it at all.
GATE_NAMES = {"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash", "PowerShell",
              "Read", "Glob", "Grep", "LS", "NotebookRead", "TodoWrite"}
PATH_ARGS = ["file_path", "path", "filePath", "notebook_path"]
DEFAULT_TOOLS = {
    "Bash": {"as": "Bash", "args": ["command"]},
    "PowerShell": {"as": "PowerShell", "args": ["command"]},
    "Write": {"as": "Write", "args": PATH_ARGS},
    "Edit": {"as": "Edit", "args": PATH_ARGS},
    "MultiEdit": {"as": "MultiEdit", "args": PATH_ARGS},
    "NotebookEdit": {"as": "NotebookEdit", "args": PATH_ARGS},
    "Read": {"as": "Read"}, "Glob": {"as": "Glob"}, "Grep": {"as": "Grep"},
}
FILE_WRITERS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
READS = ("Read", "Glob", "Grep", "LS")  # the gate passes these without a check or a record
CWD_ARGS = ("workdir", "working_directory", "workingDirectory", "working_dir", "dir_path", "directory", "Cwd", "cwd")
COMMAND_ARGS = ("command", "cmd", "script", "commands", "args", "commandLine", "CommandLine")  # in a call that could not be mapped, judged as shell too
# -E: a project cannot redirect this Python through PYTHONPATH, PYTHONHOME or PYTHONSTARTUP. Not -s or -I:
# those also drop the user's own site-packages, which is where PyYAML often is.
PY_FLAGS = ["-E", "-B"]
# As loose as the loosest reader: Hermes takes "***Update File:" and "*** Move File: a -> b".
PATCH_HEADER = re.compile(r"^\s*\*\*\*\s*(?:(?:Add|Update|Delete)\s+File|Move\s+to|(Move)\s+File)\s*:(.*)$", re.I)
DIFF_HEADER = re.compile(r"^(?:---|\+\+\+) (?:[ab]/)?([^\t]+)")


def load_map(slug):
    """hosts/<slug>/map.json; an absent file means the generic form. A broken file raises (deny if governed)."""
    if not re.match(r"^[a-z0-9-]+$", slug or ""):
        return {}
    path = PACKAGE / "hosts" / slug / "map.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("map.json is not an object")
    return data


# ---------------------------------------------------------------- the payload

def first(*values):
    for v in values:
        if v not in (None, ""):
            return v
    return None


def parse(raw):
    """(payload dict or None, why it cannot be judged)."""
    if len(raw) > MAX_INPUT_BYTES:
        return None, "hook input exceeds %d bytes" % MAX_INPUT_BYTES
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except Exception:
        return None, "hook input is not complete JSON"
    if not isinstance(data, dict):
        return None, "hook input is not a JSON object"
    return data, None


def fields(data):
    call = data.get("toolCall") if isinstance(data.get("toolCall"), dict) else {}
    name = first(data.get("tool_name"), data.get("toolName"), call.get("name"))
    ti = next((d[k] for d, k in ((data, "tool_input"), (data, "toolInput"), (data, "toolArgs"), (call, "args"))
               if k in d and d[k] is not None), {})
    if isinstance(ti, str):
        try:
            decoded = json.loads(ti)
        except Exception:
            decoded = None
        ti = decoded if isinstance(decoded, dict) else {"input": ti}
    if not isinstance(ti, dict):
        ti = {"input": ti}
    return name, ti


def raw_cwds(raw):
    """cwd values scraped from input that did not parse, so a truncated call is still placed in its project."""
    text = raw[:MAX_INPUT_BYTES].decode("utf-8", "replace")
    found = []
    for m in re.finditer(r'"(?:cwd|workspaceRoot|workspace_roots"\s*:\s*\[|workspacePaths"\s*:\s*\[)(?:"\s*:)?\s*'
                         r'"((?:\\.|[^"\\])*)"', text):
        try:
            found.append(local_path(json.loads('"%s"' % m.group(1))))
        except Exception:
            pass
    return found


def local_path(value):
    """A file: URL, or on Windows a /d/dir form, as an ordinary path."""
    if value[:5].lower() == "file:":
        try:
            from urllib.parse import urlsplit
            from urllib.request import url2pathname
            parts = urlsplit(value)
            value = url2pathname(("//" + parts.netloc if parts.netloc not in ("", "localhost") else "") + parts.path)
        except Exception:
            return value
    if os.name == "nt":
        m = re.match(r"^/(?:cygdrive/|mnt/)?([A-Za-z])(/.*)?$", value)
        if m:
            value = m.group(1) + ":" + (m.group(2) or "/")
    return value


def payload_cwds(data):
    out = []
    for key in ("cwd", "workspaceRoot", "workspace_root", "workspace_roots", "workspacePaths"):
        v = data.get(key)
        out += v if isinstance(v, list) else [v]
    return [local_path(v) for v in out if isinstance(v, str) and v]


# ---------------------------------------------------------------- is the project governed?

def present(path):
    try:
        os.lstat(str(path))
        return True
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return True


def governed(root):
    """The same question the gate asks: a manifest, FIELD state, or the out-of-project marker."""
    override = os.environ.get("FIELD_MANIFEST")
    if override or present(root / "field-manifest.yaml"):
        return True
    state = root / ".claude" / "state"
    if any(present(state / n) for n in STATE_ARTEFACTS):
        return True
    reg = os.environ.get("FIELD_GOVERNED_DIR")
    reg = pathlib.Path(os.path.expanduser(reg)) if reg else pathlib.Path.home() / ".claude" / "state" / "field-governed"
    key = hashlib.sha256(str(root.resolve()).casefold().encode()).hexdigest()[:16]
    return present(reg / (key + ".json"))


def candidates(env_vars, cwds):
    """Possible project folders: the tool's own project variables, then each working directory and its parents.
    A repository root does not stop the search: a submodule, worktree or clone inside a governed project is part
    of it. Neither the home folder nor the drive root is taken from above (only if the tool was started there)."""
    for var in env_vars:
        v = os.environ.get(var)
        if v and os.path.isdir(v):
            yield pathlib.Path(v).resolve()
    try:
        home = pathlib.Path.home().resolve()
    except (OSError, RuntimeError):
        home = None
    for cwd in cwds:
        if not os.path.isdir(cwd):
            continue
        start = pathlib.Path(cwd).resolve()
        for d in (start,) + tuple(start.parents):
            if d != start and (d == home or d == d.parent):
                break
            yield d


def project(env_vars, cwds):
    """(folder, governed). The first governed candidate wins, so a stale variable or a `cd` cannot hide one.
    With none, the folder is the first one's repository root, or else itself."""
    starts = [c for c in cwds if c and os.path.isdir(c)] or [os.getcwd()]
    seen = []
    for c in candidates(env_vars, starts):
        if governed(c):
            return c, True
        seen.append(c)
    if not seen:
        return pathlib.Path.cwd(), False
    repo = next((d for d in (seen[0],) + tuple(seen[0].parents) if d in seen and present(d / ".git")), seen[0])
    return repo, False


@functools.lru_cache(maxsize=None)
def nearest(folder):
    while not os.path.isdir(folder):
        up = os.path.dirname(folder)
        if up == folder:
            return None
        folder = up
    return folder


def existing_folder(path):
    """The nearest folder that exists, at or above a target that may not exist yet."""
    try:
        return nearest(os.path.dirname(os.path.abspath(os.path.expanduser(path))))
    except (OSError, ValueError):
        return None


def share(path):
    """The computer named by a Windows network path, or "". Looking at such a path contacts that computer."""
    text = path.replace("/", "\\")
    if os.name != "nt" or not text.startswith("\\\\") or re.match(r"^\\\\\?\\[A-Za-z]:", text):
        return ""
    return re.sub(r"^\\\\\?\\UNC", r"\\", text, flags=re.I).strip("\\").split("\\")[0].casefold() or "?"


def undecorated(path):
    return path.strip().lstrip("@")


def folders_of(path, cwd, is_file=True):
    """The folders a path argument may lead to: as written, without the decoration some tools drop, and through a
    link. A text that only may be a path (is_file=False) never makes this contact another computer."""
    out = []
    for form in dict.fromkeys((path, undecorated(path))):
        for place in dict.fromkeys((absolute(form, cwd), os.path.join(cwd or "", form))):  # 2nd: a literal "~"
            if not is_file and share(place) not in ("", share(cwd or "")):
                continue
            out.append(existing_folder(place))
            try:
                place = os.path.expanduser(place)
                if os.path.lexists(place):
                    out.append(existing_folder(os.path.realpath(place)))
            except (OSError, ValueError):
                pass
    return out


def path_strings(value, depth=0):
    """Every text in an argument that may be a path, at any depth, and the files of a patch text."""
    if isinstance(value, str):
        if len(value) <= 32767 and "\n" not in value and "\r" not in value:
            yield value
        else:
            yield from patch_files(value)
    elif isinstance(value, (list, dict)):
        if depth > 200:
            raise ValueError("arguments nested too deep")  # not judged: denied
        for item in value.values() if isinstance(value, dict) else value:
            yield from path_strings(item, depth + 1)


def governing(env_vars, cwds, folders):
    """Every governed project at or above any start point: the tool's project variables, the working
    directories, an explicit cwd argument, and the folders of the files written. A deny in any of them wins."""
    if os.environ.get("FIELD_MANIFEST"):
        return [project(env_vars, cwds)[0]]  # one manifest for everything: more folders add nothing
    starts = [(env_vars, [])] if env_vars else []
    starts += [([], [c]) for c in cwds + folders if c and os.path.isdir(c)]
    if not starts or (not cwds and not env_vars):
        starts.append(([], [os.getcwd()]))
    found = []
    for variables, folder in starts:
        for c in candidates(variables, folder):
            if c not in found and governed(c):
                found.append(c)
    return found


# ---------------------------------------------------------------- mapping to the gate's form

def absolute(path, cwd):
    path = local_path(path)
    if cwd and not os.path.isabs(path) and not path.startswith(("~", "/", "\\", "file:")) \
            and not re.match(r"^[A-Za-z]:", path):
        return os.path.join(cwd, path)
    return path


def arg_values(ti, names):
    out = []
    for n in names:
        v = ti.get(n)
        if isinstance(v, str) and v.strip() and v not in out:
            out.append(v)
    return out


def patch_files(text):
    files = []
    for m in map(PATCH_HEADER.match, text.splitlines()):
        if m:
            files += [f.strip() for f in (m.group(2).split("->") if m.group(1) else [m.group(2)])]
    if not files:
        files = [m.group(1).strip() for m in map(DIFF_HEADER.match, text.splitlines()) if m]
        files = [f for f in files if f != "/dev/null"]
    if not all(files):
        return []
    return list(dict.fromkeys(files))


def normalise(name, ti, cwd, tools):
    """The call or calls to hand to the gate, as (tool_name, tool_input, cwd)."""
    table = dict(DEFAULT_TOOLS)
    table.update(tools or {})
    entry = table.get(name)
    if entry:
        target = entry.get("as")
        args = entry.get("args") or []
        if target in READS:
            return [(target, ti, cwd)]
        if target == "plan":  # a to-do list or a subagent prompt runs nothing: counted and recorded, text not read
            return [(name, {}, cwd)] + [("shell", {"command": line}, cwd) for line in command_lines(ti)]
        values = arg_values(ti, args)
        for w in CWD_ARGS:
            if target in SHELLS + ("shell",) and isinstance(ti.get(w), str) and ti[w]:
                cwd = absolute(ti[w], cwd)
        if target in ("Edit", "Write") and not values:  # some tools send a patch under an edit tool's name
            values = [v for v in ti.values() if isinstance(v, str) and v.lstrip().startswith("*** Begin Patch")]
            target = "patch" if values else target
        if target == "patch":
            files = patch_files("\n".join(values))
            if files and len(values) == 1:
                return [("Edit", {"file_path": absolute(f, cwd)}, cwd) for f in files]
        elif len(values) == 1:  # none, or two that disagree: judge every string instead
            if target in SHELLS + ("shell",):
                return [(target, {"command": values[0]}, cwd)]
            forms = dict.fromkeys((values[0], undecorated(values[0])))  # some tools drop a leading space or "@"
            return [(target, {"file_path": absolute(f, cwd)}, cwd) for f in forms if f]
    if name in GATE_NAMES:
        name = "unmapped:" + name
    out = [(name, ti, cwd)]
    lines = list(command_lines(ti))
    if lines:  # an unknown shape that carries a command: judged as the shell would read it, as well
        for w in CWD_ARGS:
            if isinstance(ti.get(w), str) and ti[w]:
                cwd = absolute(ti[w], cwd)
        out += [("shell", {"command": line}, cwd) for line in lines]
    return out


def command_lines(ti):
    """Command text under a command-like argument: a string, an argv list (quoted and joined), a list of
    command lines, or an object holding any of these."""
    for key in COMMAND_ARGS:
        value = ti.get(key)
        if isinstance(value, str) and value.strip():
            yield value
        elif isinstance(value, list) and value and all(isinstance(v, str) for v in value):
            if key == "commands":
                yield "\n".join(value)
            yield shlex.join(value)
        elif isinstance(value, (list, dict)):
            items = value.values() if isinstance(value, dict) else value
            words = [v for v in items if isinstance(v, str)]
            for item in items:
                if isinstance(item, dict):
                    yield from command_lines(item)
                elif isinstance(item, list) and all(isinstance(v, str) for v in item):
                    yield shlex.join(item)
            if words:
                yield "\n".join(words)
                yield " ".join(words)


def shells(calls):
    """(tool_name, tool_input, cwd, counts). A call for an unnamed shell becomes one call per shell it may be:
    on Windows both Git Bash and PowerShell. Only the first judgment of a tool call uses the E4 budget, except
    that the files of a patch count one each."""
    out = []
    for name, ti, cwd in calls:
        if name != "shell":
            out.append((name, ti, cwd, not out or out[0][0] == name == "Edit"))
            continue
        for real in (("Bash", "PowerShell") if os.name == "nt" else ("Bash",)):
            out.append((real, ti, cwd, not out))
    return out


# ---------------------------------------------------------------- reading the plugin's own files (rule B1)

# A shell command that only reads may name the plugin folder: several tools read skills through the shell.
# This is an allow-list. Anything it does not recognise in full keeps the B1 deny.
TOKEN = re.compile(r"""[ \t]*(?:"([^"]*)"|'([^']*)'|([^ \t"']+))(?=[ \t]|$)""")
NOT_SIMPLE = set(";&|<>`$(){}%^!@#\r\n")
PLAIN_FLAG = r"-[A-Za-z0-9]+|--[a-z][a-z-]*(?:=[0-9]+)?"
SEARCH_FLAG = (r"-[niRrlcowFEHhvSNqs]+|-[ABCm][0-9]*|-e|--(?:line-number|files|heading|no-heading|ignore-case|"
               r"fixed-strings|count|recursive|with-filename)")
FLAGS = {"cat": PLAIN_FLAG, "head": PLAIN_FLAG, "tail": PLAIN_FLAG, "type": PLAIN_FLAG,
         "less": r"-[NSRFXn]+",  # less can also write a log or start a program
         "get-content": r"-[A-Za-z]+", "gc": r"-[A-Za-z]+",
         "ls": PLAIN_FLAG, "dir": PLAIN_FLAG, "get-childitem": r"-[A-Za-z]+",
         "rg": SEARCH_FLAG, "grep": SEARCH_FLAG}
ANY_CASE = ("get-content", "gc", "get-childitem")  # PowerShell names


def words(command):
    """[(text, quoted)] of one simple command that every shell splits the same way, else None."""
    if not command.isascii() or NOT_SIMPLE & set(command) or any(c < " " and c != "\t" for c in command):
        return None
    out, at, command = [], 0, command.strip(" \t")
    while at < len(command):
        m = TOKEN.match(command, at)
        if not m:
            return None
        double, single, bare = m.groups()
        if bare is None:
            text, quoted = double if double is not None else single, True
            if text.endswith("\\"):
                return None
        else:  # unquoted: no wildcard, and a backslash only inside a drive path
            text, quoted = bare, False
            if set("*?[") & set(bare) or ("\\" in bare and not re.match(r"^[A-Za-z]:\\", bare)):
                return None
        out.append((text, quoted))
        at = m.end()
    return out


def only_reads(command, cwd):
    parts = words(command)
    if not parts or parts[0][1]:
        return False
    name, rest = parts[0][0], parts[1:]
    if any(t.startswith("+") for t, _q in rest):  # less runs its own commands from a "+" word
        return False
    if name.lower() in ANY_CASE:
        name = name.lower()
    if name in ("python", "python3", "py"):
        if name == "py":
            if not rest or rest[0][0] != "-3":
                return False
            rest = rest[1:]
        if len(rest) != 1 or (not rest[0][1] and "\\" in rest[0][0]) or rest[0][0].startswith("-"):
            return False
        same = lambda f: os.path.normcase(os.path.realpath(f))  # noqa: E731
        return same(absolute(rest[0][0], cwd)) == same(str(GATE.with_name("verify-ledger.py")))
    if name == "sed":  # print a line range, nothing else; GNU sed reads options anywhere, so no later "-"
        return (len(rest) >= 3 and rest[0][0] == "-n" and re.fullmatch(r"[0-9]+(,[0-9]+)?p", rest[1][0]) is not None
                and not any(t.startswith("-") for t, _q in rest[2:]))
    if name not in FLAGS:
        return False
    # A quoted word that starts with "-" is a flag to the program all the same.
    return all(re.fullmatch(FLAGS[name], t) for t, _q in rest if t.startswith("-"))


def in_package(folder):
    """Is this folder the installed plugin, or inside it, under whatever name it is reached? The folder on disk is
    compared, not only its name: Windows has several names for one folder (a long-path prefix, short names, shares)."""
    try:
        written = os.path.abspath(os.path.expanduser(folder))
        for d in (written, os.path.realpath(written)):  # a link's own parents, and its target's
            while True:
                try:
                    if os.path.samefile(d, str(PACKAGE)):
                        return True
                except OSError:
                    pass
                up = os.path.dirname(d)
                if up == d:
                    break
                d = up
        here = os.path.join(os.path.normcase(os.path.realpath(os.path.expanduser(folder))), "")
        return here.startswith(os.path.join(os.path.normcase(os.path.realpath(str(PACKAGE))), ""))
    except (OSError, ValueError):
        return False


def spellings(folder):
    """How a command may write a folder, with forward slashes."""
    path = str(folder).replace("\\", "/")
    out = [path]
    if re.match(r"^[A-Za-z]:/", path):  # Git Bash, Cygwin, WSL
        out += [p + path[0] + path[2:] for p in ("/", "/cygdrive/", "/mnt/")]
    for home in {os.path.expanduser("~"), os.path.realpath(os.path.expanduser("~"))}:
        home = home.replace("\\", "/").rstrip("/") + "/"
        if len(home) > 1 and path.casefold().startswith(home.casefold()):
            out.append("~" + path[len(home) - 1:])
    return out


VARIABLE = re.compile(r"\$\{(?:env:)?(\w+)\}|\$(?:env:)?(\w+)|%(\w+)%", re.I)


def without_dots(text):
    """Take `a/..` out of every path in a text, in one pass: a long command must not cost time that grows faster."""
    done = []
    for word in re.split(r"(\s+)", text):
        if "/.." in word:
            parts = word.split("/")
            out = parts[:1]
            for part in parts[1:]:
                if part == ".." and len(out) > 1 and out[-1] != "..":
                    out.pop()
                else:
                    out.append(part)
            word = "/".join(out)
        done.append(word)
    return "".join(done)


def names_package(command, cwd):
    """Does the text of a command name the plugin folder, or one of the two folders above it as a whole? The gate's
    Bash reading knows the commands that change files; a program it does not know (node -e, rg --pre) may do so too.
    Case is ignored: at worst a call is denied. A check of the text cannot see every way to reach a folder."""
    env = {k.upper(): v for k, v in os.environ.items()}
    env.setdefault("HOME", os.path.expanduser("~"))
    env.pop("OLDPWD", None)
    env.pop("PWD", None)  # the hook's own folder, which some tools set to the plugin folder
    if cwd:
        env["PWD"] = cwd
    text = VARIABLE.sub(lambda m: env.get((m[1] or m[2] or m[3]).upper(), m[0]), command)
    bare = re.sub("[\"']", "", text)
    texts = set()
    for t in (text, bare, bare.replace("\\", "")):  # as written, without quotes, without escapes
        texts.add(without_dots(re.sub(r"/(?:\.?/)+", "/", t.replace("\\", "/"))).casefold())
    keep = [os.path.join(os.path.realpath(p), "").casefold() for p in (os.path.expanduser("~"), cwd) if p]
    above = [p for p in PACKAGE.parents[:2]
             if p.parent != p and not any(k.startswith(os.path.join(str(p), "").casefold()) for k in keep)]
    ends = [(p, r"(?![\w.-])") for p in spellings(PACKAGE)] + [
        (p, r"/?(?![\w./-])") for folder in above for p in spellings(folder)]
    return any(re.search(re.escape(p.casefold()) + end, t) for p, end in ends for t in texts)


def works_in_package(calls, folders, cwd):
    """Rule B1 for a shell command that names the plugin folder, and for a call that runs inside it, where a
    relative path need not name it. Returns a command for the gate to deny and record, or nothing for a command
    that only reads. `folders` are the call's own folder arguments; `cwd` is the payload's (never the hook
    process's, which may be the plugin folder)."""
    named = any(c[0] in SHELLS and names_package(str(c[1].get("command", "")), cwd) for c in calls)
    if all(c[0] in READS for c in calls) or not (named or any(in_package(f) for f in folders + [cwd])):
        return []
    if all(c[0] in SHELLS and only_reads(str(c[1].get("command", "")), c[2]) for c in calls):
        return []
    return [("Bash", {"command": 'tee "%s/"' % str(PACKAGE).replace("\\", "/")}, cwd, False)]


# ---------------------------------------------------------------- the child that runs the gate

def run_gate_child(gate_path):
    """`ff_bridge.py _run <gate>`: load the gate, add rule B1's paths to its protected list, run each call."""
    import importlib.util
    job = json.loads(sys.stdin.buffer.read())
    spec = importlib.util.spec_from_file_location("field_gate", gate_path)
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    builtin = list(gate.BUILTIN_PROTECTED)
    extra = (job.get("protect") or []) + (job.get("own") or [])
    if extra:
        gate.BUILTIN_PROTECTED = builtin + extra
        original = gate.deny

        def deny(ledger_path, event, rule, reason):
            if rule == "E2" and any(p in reason for p in extra):
                rule = "B1"
                reason = "change to a file that can switch the Force-Field hook off, or to the plugin itself"
            original(ledger_path, event, rule, reason)

        gate.deny = deny
    budget = getattr(gate, "tool_call_budget", None)
    for item in job["calls"]:
        call = item["call"]
        os.environ["CLAUDE_PROJECT_DIR"] = item["root"]
        lifted = job.get("own", [])[:1] if item.get("read") else []  # the first is the plugin folder itself
        gate.BUILTIN_PROTECTED = builtin + [p for p in extra if p not in lifted]
        if budget:  # a second reading of the same tool call is not a second use of the budget
            gate.tool_call_budget = budget if item["counts"] else (lambda enf: 0)
        sys.stdin = io.TextIOWrapper(io.BytesIO(json.dumps(call).encode("utf-8")), encoding="utf-8")
        try:
            gate.main()
        except SystemExit as exc:
            sys.stdout.flush()
            if exc.code != 0:
                print(json.dumps({"root": item["root"]}), flush=True)
                os._exit(2 if exc.code == 2 else 1)
            continue
        os._exit(1)  # the gate always leaves through sys.exit; anything else is not a verdict
    sys.stdout.flush()
    os._exit(0)


def own_folder_patterns(projects):
    """The whole installed plugin, and removing or moving the folder or two above it (never a folder that
    holds the home folder or a governed project)."""
    text = str(PACKAGE).replace("\\", "/")
    out = [re.escape(text) + r"(?:/|$)"]
    keep = [os.path.join(str(p), "").casefold() for p in projects]
    try:
        keep.append(os.path.join(str(pathlib.Path.home().resolve()), "").casefold())
    except (OSError, RuntimeError):
        pass
    for parent in PACKAGE.parents[:2]:
        prefix = os.path.join(str(parent), "").casefold()
        if parent.parent != parent and not any(k.startswith(prefix) for k in keep):
            out.append(re.escape(str(parent).replace("\\", "/")) + r"/?$")
    return out


def protected_patterns(mapping):
    end = r"(?![\w\-]|\.[\w\-])"
    return [r"(?<![\w\-.])" + p + end for p in mapping.get("protect", [])]


def run_gate(calls, roots, mapping, data):
    """(verdict, reason): 'allow', 'deny', or 'failed' when the gate gave no verdict. Every call is judged in
    every governing project; the first deny ends it."""
    job = {"protect": protected_patterns(mapping), "own": own_folder_patterns(roots), "calls": []}
    for root, (name, ti, cwd, counts) in ((r, c) for r in roots for c in calls):
        call = {"tool_name": name, "tool_input": ti, "hook_event_name": "PreToolUse",
                "session_id": str(first(data.get("session_id"), data.get("sessionId"), data.get("conversation_id"),
                                        data.get("conversationId"), "unknown")),
                "cwd": cwd or str(root)}
        if data.get("tool_use_id"):
            call["tool_use_id"] = data["tool_use_id"]
        if mapping.get("ask") and data.get("permission_mode"):
            call["permission_mode"] = data["permission_mode"]
        read = name in SHELLS and only_reads(str(ti.get("command", "")), call["cwd"])
        job["calls"].append({"call": call, "root": str(root), "counts": counts, "read": read})
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(roots[0]))
    try:
        done = subprocess.run([sys.executable] + PY_FLAGS + [str(pathlib.Path(__file__).resolve()), "_run", str(GATE)],
                              input=json.dumps(job).encode("utf-8"), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=env,
                              timeout=float(mapping.get("timeout", GATE_TIMEOUT_S)))
    except subprocess.TimeoutExpired:
        return "failed", "the gate ran out of time"
    except OSError as exc:
        return "failed", "the gate could not start (%s)" % exc.__class__.__name__
    said, judge = [], ""
    for line in done.stdout.decode("utf-8", "replace").splitlines():
        try:
            line = json.loads(line)
            judge = line.get("root", judge)
            out = line["hookSpecificOutput"]
            said.append((out.get("permissionDecision"), out.get("permissionDecisionReason", "")))
        except Exception:
            pass
    reason = next((r for d, r in said if d in ("deny", "ask")), "")
    if done.returncode == 2:
        reason = reason or "denied by the Force-Field gate"
        if judge and not reason.startswith("[B1]") and os.path.normcase(judge) not in [os.path.normcase(os.path.realpath(c)) for c in payload_cwds(data)]:
            # A parent folder's rules can surprise the user. The name is data from the disk: no control or
            # direction characters, not too long, in quotes.
            shown = "".join(c if c.isprintable() and c != '"' else "?" for c in judge)
            shown = shown if len(shown) <= 200 else shown[:200] + "..."
            reason += ' (rules of the project "%s")' % shown
        return "deny", reason
    if done.returncode == 0:
        asked = any(d == "ask" for d, _r in said)
        if asked and not mapping.get("ask"):
            return "deny", reason + " (this tool cannot ask you, so the call is denied)"
        return ("ask", reason) if asked else ("allow", "")
    return "failed", "the gate stopped without a verdict (exit %s)" % done.returncode


# ---------------------------------------------------------------- replies

def reply(form, verdict, reason):
    """(stdout object or None, stderr text, exit code) in the tool's own form."""
    if verdict == "allow":
        obj = {"generic": {"decision": "allow"}, "cursor": {"permission": "allow"},
               "antigravity": {"decision": "allow"}}.get(form)
        return obj, "", 0
    claude = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": verdict,
                                     "permissionDecisionReason": reason}}
    if verdict == "ask":
        return claude, "", 0
    obj = {
        "claude": claude,
        "gemini": {"decision": "deny", "reason": reason},
        "grok": {"decision": "deny", "reason": reason},
        "generic": {"decision": "deny", "reason": reason},
        "antigravity": {"decision": "deny", "reason": reason},
        "devin": {"decision": "block", "reason": reason},
        "cursor": {"permission": "deny", "user_message": reason, "agent_message": reason},
        "copilot": {"permissionDecision": "deny", "permissionDecisionReason": reason},
    }.get(form, claude)
    # Antigravity blocks only on exit 0 plus JSON; any other exit code lets the call run.
    return obj, "Force-Field: " + reason + "\n", 0 if form == "antigravity" else 2


_out = threading.Lock()


def finish(form, verdict, reason):
    _out.acquire()  # never released: the first answer is the only answer
    obj, err, code = reply(form, verdict, reason)
    try:
        if err:
            sys.stderr.write(err)
            sys.stderr.flush()
    except Exception:
        pass
    try:
        if obj is not None:
            sys.stdout.write(json.dumps(obj) + "\n")
            sys.stdout.flush()
    except Exception:
        code = 0 if form == "antigravity" else 2  # an answer that cannot be delivered is not an allow
    os._exit(code)


def gate(slug):
    state = {"form": "claude", "governed": None}
    try:
        mapping = load_map(slug)
    except Exception:
        mapping = None
    state["form"] = (mapping or {}).get("reply") or ("generic" if not mapping else "claude")
    if mapping is None:  # unreadable map: answer in a form every tool reads as a deny (exit 2)
        state["form"] = "antigravity" if slug == "antigravity" else "claude"

    def give_up(why):
        deny = state["governed"] is not False
        finish(state["form"], "deny" if deny else "allow", "[E0] %s; fail-closed" % why if deny else "")

    limit = float((mapping or {}).get("timeout", GATE_TIMEOUT_S)) + 3
    watchdog = threading.Timer(limit, give_up, ("no verdict within %g s" % limit,))
    watchdog.daemon = True
    watchdog.start()
    try:
        raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        data, why = parse(raw)
        cwds = payload_cwds(data) if data is not None else raw_cwds(raw)
        root, is_governed = project((mapping or {}).get("project_env", []), cwds)
        # Input that cannot be read may name a file anywhere. It passes only where the tool said which folder it works
        # in (or runs this hook there), and never when it was too long to read.
        placed = data is not None or (len(raw) <= MAX_INPUT_BYTES and (cwds or not in_package(os.getcwd())))
        state["governed"] = is_governed or (False if placed else None)
        if mapping is None:
            give_up("hosts/%s/map.json is unreadable" % slug)
        if data is None:
            give_up(why)
        name, ti = fields(data)
        if not isinstance(name, str) or not name:
            give_up("hook input has no tool name")
        if data.get("toolInputTruncated"):
            give_up("the tool cut the input short, so it cannot be judged")
        state["governed"] = None  # not known until every folder of this call was looked at: out of time is a deny
        cwd = cwds[0] if cwds else str(root)
        calls = shells(normalise(name, ti, cwd, mapping.get("tools")))
        folders = [local_path(ti[w]) for w in CWD_ARGS if isinstance(ti.get(w), str) and ti[w]]
        folders = [absolute(f, cwd) for f in folders]
        inside = works_in_package(calls, folders, cwds[0] if cwds else "")
        for _name, call_input, call_cwd, _counts in calls:  # the files a file tool is about to change
            if _name in FILE_WRITERS and isinstance(call_input.get("file_path"), str):
                folders += folders_of(call_input["file_path"], call_cwd)
            elif _name not in SHELLS + READS and _name not in FILE_WRITERS:  # not mapped: any argument may be the file
                for text in dict.fromkeys(path_strings(call_input)):
                    folders += folders_of(text, call_cwd, is_file=False)
        folders = list(dict.fromkeys(f for f in folders if f))
        roots = governing(mapping.get("project_env", []), cwds, folders)
        state["governed"] = bool(roots) or is_governed
        root = roots[0] if roots else root
        verdict, reason = run_gate(calls + inside, roots or [root], mapping, data)
        if verdict == "failed":
            give_up(reason)
        finish(state["form"], verdict, reason)
    except Exception as exc:
        give_up("bridge error (%s)" % exc.__class__.__name__)


# ---------------------------------------------------------------- session start

def session(slug):
    """Fails open and silent: it only adds text."""
    mapping = load_map(slug)
    form = mapping.get("session") or ("generic" if not mapping else "claude")
    if form == "none":
        return
    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1) if not sys.stdin.isatty() else b""
    data = parse(raw)[0] or {}
    cwds = payload_cwds(data)
    root = project(mapping.get("project_env", []), cwds)[0]
    done = subprocess.run([sys.executable] + PY_FLAGS + [str(COMPOSE)],
                          input=json.dumps({"cwd": str(root)}).encode("utf-8"), stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=8,
                          env=dict(os.environ, CLAUDE_PROJECT_DIR=str(root), PYTHONIOENCODING="utf-8"))
    text = json.loads(done.stdout.decode("utf-8"))["hookSpecificOutput"]["additionalContext"]
    obj = {
        "claude": {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}},
        "copilot": {"additionalContext": text},
        "cursor": {"additional_context": text},
        "antigravity": {"injectSteps": [{"systemMessage": {"systemMessage": text}}]},
        "generic": {"context": text},
    }[form]
    sys.stdout.write(json.dumps(obj) + "\n")


def home_folder():
    """Muse starts a hook with HOME but without USERPROFILE. Python on Windows then finds no home folder and every call
    would be denied. The gate, a child process, gets the same value."""
    home = os.environ.get("HOME", "")
    if os.name == "nt" and not os.environ.get("USERPROFILE") and re.match(r"^[A-Za-z]:[\\/]", home):
        os.environ["USERPROFILE"] = home


def main(argv):
    home_folder()
    if len(argv) == 3 and argv[1] == "_run":
        run_gate_child(argv[2])
    if len(argv) == 4 and argv[1] in ("gate", "session") and argv[2] == "--host":
        if argv[1] == "gate":
            gate(argv[3])
        try:
            session(argv[3])
        except Exception:
            pass
        return 0
    sys.stderr.write("usage: ff_bridge.py gate|session --host <slug>\n")
    return 2  # a wrongly written hook command blocks rather than passes


if __name__ == "__main__":
    sys.exit(main(sys.argv))
