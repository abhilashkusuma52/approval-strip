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
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.folder = Path(self.dir.name) / ".claude" / "approvals"

    def tearDown(self):
        self.dir.cleanup()

    def start(self, tool="Bash", tool_input=None, attended="1"):
        hook = subprocess.Popen(
            ["/usr/bin/python3", "-I", str(HOOK)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env={"HOME": self.dir.name, "CLAUDE_CODE_SESSION_ATTENDED": attended},
        )
        json.dump(
            {
                "session_id": "s1",
                "cwd": "/x/demo",
                "tool_name": tool,
                "tool_input": tool_input or {"command": "git push"},
            },
            hook.stdin,
        )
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

    def finish(self, hook):
        out = hook.stdout.read()
        hook.stdout.close()
        hook.wait(5)
        self.assertEqual(list(self.folder.glob("*")), [])
        return json.loads(out)["hookSpecificOutput"]["decision"] if out else None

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
        time.sleep(1.5)
        self.assertIsNone(hook.poll())
        hook.terminate()  # As Claude Code does when the prompt was answered.
        self.assertIsNone(self.finish(hook))

    def test_answer_for_another_text_is_ignored(self):
        self.stays_waiting()

    def test_question_is_never_allowed(self):
        self.stays_waiting(tool="AskUserQuestion", tool_input={"q": 1})

    @unittest.skipUnless(os.path.exists(wait.MANAGED), "no managed list here")
    def test_forged_answer_to_a_locked_check_is_ignored(self):
        self.stays_waiting(tool_input={"command": "supabase db push"})

    def test_background_run_is_left_alone(self):
        hook = self.start(attended="0")
        self.assertEqual(hook.stdout.read(), "")
        hook.stdout.close()
        self.assertEqual(hook.wait(5), 0)
        self.assertFalse(self.folder.exists())


if __name__ == "__main__":
    unittest.main()
