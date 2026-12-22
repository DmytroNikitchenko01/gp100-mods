"""Tests for the hooks: python3 -m unittest discover -s .agent-kit/hooks -p 'test_*.py'"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import guard  # noqa: E402
import lessons  # noqa: E402


def run(mode, payload, env=None):
    r = subprocess.run([sys.executable, str(HERE / "guard.py"), mode], input=json.dumps(payload), capture_output=True,
                       text=True, env={**os.environ, **(env or {})})
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout) if r.stdout.strip() else None


def bash(command, cwd):
    return {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


class Lessons(unittest.TestCase):
    def test_every_entry_has_looks_like_and_rule(self):
        text = lessons.DOC.read_text()
        for block in text.split("\n### ")[1:]:
            self.assertIn(lessons.LOOKS, block, block[:40])
            self.assertIn(lessons.RULE, block, block[:40])
            self.assertIn("**Evidence:**", block, block[:40])

    def test_real_errors_match_their_entry(self):
        cases = {
            "Traceback ...\nAttributeError: 'str' object has no attribute 'read_bytes'": "§3.7",
            "TimeoutError: Pedal did not reply": "§3.1",
            "qt.qpa.plugin: From 6.5.0, xcb-cursor0 or libxcb-cursor0 is needed to load the Qt xcb platform plugin.": "§4.1",
            "fatal: 'DISABLED-use-a-pull-request' does not appear to be a git repository": "§5.3",
            "unicorn.unicorn.UcError: Invalid instruction (UC_ERR_INSN_INVALID)": "§1.4",
            "Pedal running OpenGP100, checking its version… If this stays, close": "§3.4",
            "The following tests FAILED:\n\t196 - preset_normalize (Failed)": "§4.2",
        }
        for text, section in cases.items():
            self.assertIn(section, [h[1] for h in lessons.matches(text)], text)

    def test_success_output_matches_nothing(self):
        self.assertEqual(lessons.matches("algorithms 130, outputs: all identical\ntotal instructions: 1 -> 1 (+0.0%)"), [])

    def test_commands_and_single_words_are_not_needles(self):
        self.assertFalse(lessons.specific("git status"))
        self.assertFalse(lessons.specific("TimeoutError"))
        self.assertTrue(lessons.specific("DISABLED-use-a-pull-request"))


class Guard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def decision(self, command):
        out = run("--pre", bash(command, self.repo))
        return out and out["hookSpecificOutput"]["permissionDecision"]

    def test_commit_without_local_identity_is_refused(self):
        self.assertEqual(self.decision("git add -A && git commit -m x"), "deny")
        subprocess.run(["git", "-C", str(self.repo), "config", "--local", "user.email", "a@users.noreply.github.com"])
        self.assertIsNone(self.decision("git add -A && git commit -m x"))

    def test_commit_in_another_directory_checks_that_one(self):
        subprocess.run(["git", "-C", str(self.repo), "config", "--local", "user.email", "a@users.noreply.github.com"])
        other = Path(self.tmp.name) / "other"
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        self.assertEqual(self.decision(f"git -C {other} commit -m x"), "deny")

    def test_push_to_upstream_is_refused(self):
        self.assertEqual(self.decision("git push upstream main"), "deny")
        self.assertIsNone(self.decision("git push -u origin my-branch"))

    def test_forced_data_file_is_refused(self):
        self.assertEqual(self.decision("git add -f 'GP-100 Firmware V2.1.bin'"), "deny")
        self.assertIsNone(self.decision("git add src/gp100mods/app/main.py"))

    def test_gh_pr_asks(self):
        self.assertEqual(self.decision("gh pr create --draft"), "ask")
        self.assertIsNone(self.decision("gh pr view 8"))

    def test_kill_asks_while_an_install_runs(self):
        fake = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "hwtest.py"])
        try:
            self.assertEqual(self.decision("kill 12345"), "ask")
        finally:
            fake.kill()
            fake.wait()
        self.assertIsNone(self.decision("kill 12345"))

    def test_failure_hint_once_per_session(self):
        payload = {"hook_event_name": "PostToolUseFailure", "session_id": uuid.uuid4().hex,
                   "tool_input": {"command": "python x.py"}, "error": "TimeoutError: Pedal did not reply"}
        out = run("--post", payload)
        self.assertIn("§3.1", out["hookSpecificOutput"]["additionalContext"])
        self.assertIsNone(run("--post", payload))

    def test_success_gives_no_hint(self):
        payload = {"hook_event_name": "PostToolUse", "session_id": uuid.uuid4().hex,
                   "tool_input": {"command": "python x.py"},
                   "tool_response": {"stdout": "Pedal did not reply", "exit_code": 0}}
        self.assertIsNone(run("--post", payload))

    def test_switched_off(self):
        out = run("--pre", bash("git push upstream main", self.repo), env={"GP100_HOOKS": "0"})
        self.assertIsNone(out)

    def test_segments(self):
        self.assertEqual(guard.segments("A=1 git commit -m x && kill 3 | cat"), ["git commit -m x", "kill 3", "cat"])


if __name__ == "__main__":
    unittest.main()
