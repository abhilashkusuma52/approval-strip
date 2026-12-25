"""Offers one permission check to the other sessions and waits for an answer.

Claude Code runs this beside the normal prompt; whichever answers first wins.
It offers a check only while that prompt is on screen, and ends with it.

It writes ~/.claude/approvals/<id>.ask.json and waits for <id>.answer.json.
Checks on the managed "ask" list, questions and huge commands are shown
to the other sessions but are never answered here, whatever a file says.
Printing nothing leaves the decision to the normal prompt.
"""
import json
import os
import re
import signal
import sys
import time
import uuid

MANAGED = "/Library/Application Support/ClaudeCode/managed-settings.json"
QUESTIONS = ("AskUserQuestion", "ExitPlanMode")
GRACE = 3  # Seconds for the prompt to come up.
MAX = 30_000  # The strip draws one check in full, and a drawing has a limit.
HIDDEN = re.compile(
    "[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u200b-\u200f"
    "\u2028-\u202e\u2060-\u2069\ufeff]"
)


def visible(text):
    """Spells out hidden characters, so the text on screen is what runs."""
    return HIDDEN.sub(lambda m: "\\u%04x" % ord(m.group()), text)


def describe(tool, tool_input):
    if tool == "Bash" and isinstance(tool_input.get("command"), str):
        rest = {
            k: v
            for k, v in tool_input.items()
            if k not in ("command", "description", "timeout")
        }
        extra = "\n(%s)" % json.dumps(rest) if rest else ""
        return visible(tool_input["command"] + extra)
    return visible(json.dumps(tool_input, indent=2, ensure_ascii=False))


def rule_locks(rule, tool, tool_input, server):
    """Whether one managed rule covers the call; wider than Claude's own match."""
    match = re.match(r"^([^(]+)(?:\((.*)\))?$", rule, re.S)
    if not match:
        return True
    name, content = match.groups()

    if name.startswith("mcp__"):
        if not tool.startswith("mcp__"):
            return False
        # The app names connectors by id, so compare the action alone, or for a
        # rule on a whole server, the server's own name.
        parts = name.split("__")
        action = parts[2] if len(parts) > 2 else "*"
        if action != "*":
            wanted = re.escape(action).replace(r"\*", ".*")
            return re.fullmatch(wanted, tool.split("__")[-1]) is not None
        brand = re.sub(r"^claude_ai_", "", parts[1]).lower()
        return brand in (tool + " " + server).lower()

    if name != tool:
        return False
    if name != "Bash" or not content:
        return True

    def squash(text):
        return re.sub(r"\s+", " ", re.sub(r"[\"'\\]", "", text))

    pattern = re.sub(r":\*$", "", content)
    wanted = re.escape(squash(pattern)).replace(r"\*", ".*")
    # Anywhere in the line, so a command after `cd x &&` is found too.
    return (
        re.search(
            r"(?<![\w-])" + wanted, squash(str(tool_input.get("command", "")))
        )
        is not None
    )


def is_locked(tool, tool_input, server="", managed=MANAGED):
    try:
        with open(managed) as f:
            rules = json.load(f).get("permissions", {}).get("ask", [])
        return any(rule_locks(rule, tool, tool_input, server) for rule in rules)
    except FileNotFoundError:
        return False
    except Exception:
        return True  # A list that cannot be read locks everything.


class Session:
    """What Claude Code records of the session that asks: its name and state.

    `status` is `waiting` exactly while a prompt is on that session's screen.
    """

    def __init__(self, env):
        self.path = os.path.expanduser(
            "~/.claude/sessions/%s.json" % env.get("CLAUDE_PID", "none")
        )

    def read(self):
        try:
            with open(self.path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def waiting_since(self):
        """Seconds since the epoch, or None while no prompt is up."""
        now = self.read()
        if now.get("status") != "waiting":
            return None
        return now.get("statusUpdatedAt", 0) / 1000

    def label(self, e):
        now = self.read()
        cwd = now.get("cwd") or e.get("cwd", "")
        folder = os.path.basename(cwd.rstrip("/")) or "a session"
        name = now.get("name")
        helper = ", a helper" if e.get("agent_id") else ""
        return visible(
            ("%s (%s)" % (name, folder) if name else folder) + helper
        )


def same_input(a, b):
    """Whether two inputs are one call; a path may be written in full in one."""
    if isinstance(a, dict) and isinstance(b, dict):
        return all(same_input(a[k], b[k]) for k in a.keys() & b.keys())
    if isinstance(a, str) and isinstance(b, str):
        return a == b or a.endswith("/" + b) or b.endswith("/" + a)
    return a == b


class Transcript:
    """Follows the conversation, to see when the call has its result."""

    TAIL = 4_000_000

    def __init__(self, e):
        self.path = e.get("transcript_path", "")
        if e.get("agent_id"):
            self.path = os.path.join(
                re.sub(r"\.jsonl$", "", self.path),
                "subagents",
                "agent-%s.jsonl" % e["agent_id"],
            )
        self.tool = e["tool_name"]
        self.tool_input = e.get("tool_input") or {}
        self.calls, self.results = set(), set()
        try:
            self.at = max(0, os.path.getsize(self.path) - self.TAIL)
        except OSError:
            self.at = 0
        self.follow()
        self.calls -= self.results  # The same call, made and done earlier.

    def follow(self):
        try:
            with open(self.path, "rb") as f:
                f.seek(self.at)
                new = f.read()
        except OSError:
            return
        whole = new.rfind(b"\n") + 1  # A row still being written waits.
        self.at += whole
        for line in new[:whole].splitlines():
            if b'"tool_use' not in line and b'"tool_result' not in line:
                continue
            try:
                content = json.loads(line)["message"]["content"]
            except (ValueError, KeyError, TypeError):
                continue
            for block in content if isinstance(content, list) else ():
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_result":
                    self.results.add(block.get("tool_use_id"))
                elif (
                    block.get("type") == "tool_use"
                    and block.get("name") == self.tool
                    and same_input(block.get("input"), self.tool_input)
                ):
                    self.calls.add(block.get("id"))

    def is_done(self):
        self.follow()
        return bool(self.calls) and self.calls <= self.results


def prompt_is_up(session, started, mode):
    """Waits a moment for the session to show its prompt.

    Claude Code can hold a call until this script ends, with no prompt on any
    screen: seen with a helper in auto mode. So a check is offered only once its
    prompt is up, and the script ends otherwise. Outside the default mode, a
    check that starts while another prompt is up could be such a held call, and
    is not offered either.
    """
    while time.time() - started < GRACE:
        since = session.waiting_since()
        if since is not None and (mode == "default" or since >= started - 1):
            return True
        time.sleep(0.2)
    return False


def sweep(folder):
    """Removes what a killed script or a late press left behind."""
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        try:
            if time.time() - os.path.getmtime(path) > 3600:
                os.remove(path)
        except OSError:
            pass


def has_person(env):
    """A background run has nobody to wait for."""
    return (
        env.get("CLAUDE_CODE_SESSION_ATTENDED") == "1"
        or env.get("CLAUDE_CODE_ENTRYPOINT") == "claude-desktop"
    )


def write(path, value):
    temporary = path + ".tmp"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(value, f)
    os.replace(temporary, path)


def decision(answer, ask):
    """What an answer file is worth: None unless it fits this very check."""
    if ask["isLocked"] or ask["isQuestion"] or not isinstance(answer, dict):
        return None
    if answer.get("text") != ask["text"]:
        return None
    if answer.get("behavior") == "deny":
        return {
            "behavior": "deny",
            "message": "The user denied this from another session.",
        }
    if answer.get("behavior") == "allow" and not ask["isCut"]:
        return {"behavior": "allow"}
    return None


def main():
    started = time.time()
    e = json.load(sys.stdin)
    session = Session(os.environ)
    transcript = Transcript(e)
    if not has_person(os.environ) or not prompt_is_up(
        session, started, e.get("permission_mode")
    ):
        return
    tool = e["tool_name"]
    tool_input = e.get("tool_input") or {}
    server = str((e.get("mcp_server") or {}).get("name", ""))
    text = describe(tool, tool_input)
    about = tool_input.get("description")
    ask = {
        "id": str(uuid.uuid4()),
        "sessionId": e["session_id"],
        "session": session.label(e),
        # The app's own id for this session; empty outside the desktop app.
        "appSession": os.environ.get("CLAUDE_CODE_HOST_SESSION_ID", ""),
        "tool": visible(tool),
        "about": visible(about)[:200] if isinstance(about, str) else "",
        "text": text[:MAX],
        "isCut": len(text) > MAX,
        "isQuestion": tool in QUESTIONS,
        "isLocked": is_locked(tool, tool_input, server),
    }

    folder = os.path.expanduser("~/.claude/approvals")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    sweep(folder)
    ask_path = os.path.join(folder, ask["id"] + ".ask.json")
    answer_path = os.path.join(folder, ask["id"] + ".answer.json")
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, lambda *_: sys.exit(0))

    parent = os.getppid()
    try:
        write(ask_path, ask)
        found = wait(ask, ask_path, answer_path, session, transcript, parent)
        if found:
            output = {"hookEventName": "PermissionRequest", "decision": found}
            print(json.dumps({"hookSpecificOutput": output}))
    finally:
        for path in (ask_path, answer_path):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass


def wait(ask, ask_path, answer_path, session, transcript, parent):
    """The answer of another session, or None once there is nothing to answer.

    Claude Code does not always stop this script when the prompt is answered
    (a helper's is left running), so it looks for itself: the session is gone,
    shows no prompt any more, or has the call's result.
    """
    turn = quiet = 0
    while os.getppid() == parent:
        time.sleep(0.5)
        turn += 1
        try:
            with open(answer_path) as f:
                found = decision(json.load(f), ask)
            if found:
                return found
        except (FileNotFoundError, ValueError):
            pass
        # Twice in a row, as one prompt can follow another.
        quiet = quiet + 1 if session.waiting_since() is None else 0
        if quiet == 2 or transcript.is_done():
            return None
        if turn % 10 == 0:
            os.utime(ask_path)  # Still waiting.
    return None


if __name__ == "__main__":
    main()
