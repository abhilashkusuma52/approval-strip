"""Offers one permission check to the other sessions and waits for an answer.

Claude Code runs this beside the normal prompt; whichever answers first wins,
and Claude Code stops this script when the normal prompt was answered.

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


def session_name(e):
    folder = os.path.basename(e.get("cwd", "").rstrip("/")) or "a session"
    title = ""
    try:
        with open(e["transcript_path"], errors="replace") as f:
            for line in f:
                if '"custom-title"' in line or '"ai-title"' in line:
                    row = json.loads(line)
                    title = row.get("customTitle") or row.get("aiTitle") or title
    except Exception:
        pass
    return visible("%s (%s)" % (title, folder) if title else folder)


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
    e = json.load(sys.stdin)
    if not has_person(os.environ):
        return
    tool = e["tool_name"]
    tool_input = e.get("tool_input") or {}
    server = str((e.get("mcp_server") or {}).get("name", ""))
    text = describe(tool, tool_input)
    about = tool_input.get("description")
    ask = {
        "id": str(uuid.uuid4()),
        "sessionId": e["session_id"],
        "session": session_name(e),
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
    ask_path = os.path.join(folder, ask["id"] + ".ask.json")
    answer_path = os.path.join(folder, ask["id"] + ".answer.json")
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, lambda *_: sys.exit(0))

    parent = os.getppid()
    try:
        write(ask_path, ask)
        turn = 0
        while os.getppid() == parent:
            time.sleep(0.5)
            turn += 1
            if turn % 10 == 0:
                os.utime(ask_path)  # Still waiting.
            try:
                with open(answer_path) as f:
                    found = decision(json.load(f), ask)
            except (FileNotFoundError, ValueError):
                continue
            if found:
                print(
                    json.dumps(
                        {
                            "hookSpecificOutput": {
                                "hookEventName": "PermissionRequest",
                                "decision": found,
                            }
                        }
                    )
                )
                return
    finally:
        for path in (ask_path, answer_path):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    main()
