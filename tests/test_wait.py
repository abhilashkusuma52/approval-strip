import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HOOK = Path(__file__).parent.parent / "hooks" / "wait.py"
sys.dont_write_bytecode = True
sys.path.insert(0, str(HOOK.parent))
import wait  # noqa: E402

RULES = [
    "Bash(vercel --prod:*)",
    "Bash(eas build * --auto-submit*)",
    "Bash(supabase db push:*)",
    "Bash(psql*postgres://*)",
    "Bash(aws:*)",
    "mcp__stripe__*",
    "mcp__claude_ai_Stripe",
    "mcp__claude_ai_Supabase__apply_migration",
]


class Locked(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "managed.json")
        Path(self.path).write_text(json.dumps({"permissions": {"ask": RULES}}))

    def tearDown(self):
        self.dir.cleanup()

    def bash(self, command):
        return wait.is_locked("Bash", {"command": command}, "", self.path)

    def test_locked(self):
        for command in (
            "vercel --prod",
            "cd app && vercel  --prod --yes",
            "eas build -p ios --auto-submit",
            'supabase "db" push',
            "echo hi\nsupabase db \\\n push",
            "psql 'postgres://x'",
            "aws s3 ls",
            "/opt/homebrew/bin/aws s3 ls",
        ):
            self.assertTrue(self.bash(command), command)

    def test_ordinary(self):
        for command in ("git push", "npm test", "ls laws", "vercel ls"):
            self.assertFalse(self.bash(command), command)

    def test_connectors(self):
        def mcp(tool, server=""):
            return wait.is_locked(tool, {}, server, self.path)

        self.assertTrue(mcp("mcp__11111111-aaaa__apply_migration"))
        self.assertTrue(mcp("mcp__22222222__stripe_api_write"))
        self.assertTrue(mcp("mcp__22222222__get_balance_summary", "Stripe"))
        self.assertFalse(mcp("mcp__11111111-aaaa__list_tables", "Supabase"))

    def test_unreadable_list_locks_everything(self):
        Path(self.path).write_text("{")
        self.assertTrue(self.bash("ls"))

    def test_no_list_locks_nothing(self):
        os.remove(self.path)
        self.assertFalse(self.bash("aws s3 ls"))


class Waiting(unittest.TestCase):
    """Runs the script as Claude Code does, beside a made-up session."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.home = Path(self.dir.name)
        self.folder = self.home / ".claude" / "approvals"
        self.session = self.home / ".claude" / "sessions" / "77.json"
        self.session.parent.mkdir(parents=True)
        self.transcript = self.home / "s1.jsonl"
        self.hooks = []
        self.status("waiting")

    def tearDown(self):
        for hook in self.hooks:
            if hook.poll() is None:
                hook.kill()
            hook.wait()
            hook.stdout.close()
        self.dir.cleanup()

    def status(self, status, ago=0):
        row = {
            "name": "Fix login",
            "cwd": "/x/webshop",
            "status": status,
            "statusUpdatedAt": (time.time() - ago) * 1000,
        }
        self.session.write_text(json.dumps(row))

    def row(self, path=None, **block):
        path = path or self.transcript
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as f:
            f.write(json.dumps({"message": {"content": [block]}}) + "\n")

    def call(self, id, command="git push", path=None):
        row = {"type": "tool_use", "id": id, "name": "Bash"}
        self.row(path, input={"command": command}, **row)

    def result(self, id, path=None):
        self.row(path, type="tool_result", tool_use_id=id)

    def start(self, tool="Bash", tool_input=None, attended="1", **more):
        hook = subprocess.Popen(
            ["/usr/bin/python3", "-I", str(HOOK)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env={
                "HOME": self.dir.name,
                "CLAUDE_CODE_SESSION_ATTENDED": attended,
                "CLAUDE_PID": "77",
            },
        )
        self.hooks.append(hook)
        call = {
            "session_id": "s1",
            "cwd": "/x/demo",
            "transcript_path": str(self.transcript),
            "permission_mode": "default",
            "tool_name": tool,
            "tool_input": tool_input or {"command": "git push"},
        }
        json.dump({**call, **more}, hook.stdin)
        hook.stdin.close()
        return hook

    def ask(self):
        for _ in range(50):
            found = list(self.folder.glob("*.ask.json"))
            if found:
                return json.loads(found[0].read_text())
            time.sleep(0.1)
        self.fail("no check was offered")

    def reply(self, ask, **answer):
        path = self.folder / (ask["id"] + ".answer.json")
        path.write_text(json.dumps(answer))

    def finish(self, hook, within=5):
        """The decision, once the script ended by itself and cleaned up."""
        hook.wait(within)
        out = hook.stdout.read()
        self.assertEqual(list(self.folder.glob("*")), [])
        return json.loads(out)["hookSpecificOutput"]["decision"] if out else None

    def assert_waits(self, hook):
        time.sleep(1.8)
        self.assertIsNone(hook.poll())

    # Answers

    def test_allow_and_deny(self):
        for behavior in ("allow", "deny"):
            hook = self.start()
            ask = self.ask()
            self.reply(ask, behavior=behavior, text="git push")
            self.assertEqual(self.finish(hook)["behavior"], behavior)

    def stays_waiting(self, **start):
        hook = self.start(**start)
        ask = self.ask()
        self.reply(ask, behavior="allow", text=ask["text"] if start else "other")
        self.assert_waits(hook)
        hook.terminate()  # As Claude Code may when the prompt was answered.
        self.assertIsNone(self.finish(hook))

    def test_answer_for_another_text_is_ignored(self):
        self.stays_waiting()

    def test_question_is_never_allowed(self):
        self.stays_waiting(tool="AskUserQuestion", tool_input={"q": 1})

    @unittest.skipUnless(os.path.exists(wait.MANAGED), "no managed list here")
    def test_forged_answer_to_a_locked_check_is_ignored(self):
        self.stays_waiting(tool_input={"command": "supabase db push"})

    # Offered only while a prompt is up

    def not_offered(self, **start):
        hook = self.start(**start)
        self.assertIsNone(self.finish(hook))
        self.assertFalse(self.folder.exists())

    def test_no_prompt_never_holds_the_call(self):
        self.status("busy")
        self.not_offered(agent_id="a1", permission_mode="auto")

    def test_no_session_record_never_holds_the_call(self):
        self.session.unlink()
        self.not_offered()

    def test_held_call_beside_another_prompt(self):
        self.status("waiting", ago=60)
        self.not_offered(agent_id="a1", permission_mode="auto")

    def test_second_prompt_in_default_mode_is_offered(self):
        self.status("waiting", ago=60)
        self.assert_waits(self.start(agent_id="a1"))
        self.assertEqual(self.ask()["session"], "Fix login (webshop), a helper")

    def test_prompt_that_comes_up_late(self):
        self.status("busy")
        hook = self.start(permission_mode="auto")
        time.sleep(1)
        self.status("waiting")
        self.ask()
        self.assert_waits(hook)

    def test_background_run_is_left_alone(self):
        self.not_offered(attended="0")

    # Withdrawn once there is nothing to answer

    def test_prompt_gone(self):
        for status in ("busy", "idle"):
            self.status("waiting")
            hook = self.start()
            self.ask()
            self.status(status)
            self.assertIsNone(self.finish(hook, 3))

    def test_session_record_gone(self):
        hook = self.start()
        self.ask()
        self.session.unlink()
        self.assertIsNone(self.finish(hook, 3))

    def test_short_gap_between_two_prompts(self):
        hook = self.start()
        self.ask()
        self.status("busy")
        time.sleep(0.3)
        self.status("waiting")
        self.assert_waits(hook)

    def test_result_while_another_prompt_is_up(self):
        helper = self.home / "s1" / "subagents" / "agent-a1.jsonl"
        for path, more in ((None, {}), (helper, {"agent_id": "a1"})):
            self.call("t1", path=path)
            self.result("t1", path)  # The same call, done earlier.
            self.call("t2", path=path)
            hook = self.start(**more)
            self.ask()
            self.call("t3", "git pull", path)
            self.result("t3", path)
            self.assert_waits(hook)
            self.result("t2", path)
            self.assertIsNone(self.finish(hook, 3))

    def test_leftovers_are_swept(self):
        self.folder.mkdir()
        old = self.folder / "old.answer.json"
        old.write_text("{}")
        os.utime(old, (0, 0))
        self.start()
        self.ask()
        self.assertFalse(old.exists())


if __name__ == "__main__":
    unittest.main()
