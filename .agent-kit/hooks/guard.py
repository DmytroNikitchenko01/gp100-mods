"""Claude Code hook for Bash in gp100-mods.

--pre  (PreToolUse): refuse or ask before a command that repeats a known mistake (recurring-mistakes.md §3.3, §5).
--post (PostToolUse, PostToolUseFailure): when a command failed, point at the recurring-mistakes entry its output matches.

Stdlib only. A broken hook must never block work: any exception ends in exit 0 with no output.
GP100_HOOKS=0 turns it off.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lessons  # noqa: E402

MAX_TEXT = 20000
FLASHING = re.compile(r"hwtest\.py|gp100mods\.?\s*pedal|stock_usb_update|pedal\.install")
DATA_FILE = re.compile(r"\.(?:bin|frmw|parts|pcapng|ogpbackup|sec0)\b|assets/(?:cabinets|rhythm)/")


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")


def decide(decision: str, reason: str) -> None:
    emit({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                 "permissionDecisionReason": reason}})


def segments(command: str) -> list[str]:
    """The simple commands of a command line (split on ; && || | and newlines), without leading env assignments."""
    out = []
    for part in re.split(r"\|\||&&|[;|\n]", command):
        part = re.sub(r"^\s*(?:\w+=\S*\s+)*", "", part).strip()
        if part:
            out.append(part)
    return out


def git_cmd(seg: str) -> tuple[str, list[str]] | None:
    """('commit', args) for `git [-C dir] [-c k=v] commit ...`."""
    words = seg.split()
    if not words or words[0] != "git":
        return None
    i = 1
    while i < len(words) and words[i].startswith("-"):
        i += 2 if words[i] in ("-C", "-c") else 1
    return (words[i], words[i + 1:]) if i < len(words) else None


def git_dir_of(seg: str, cwd: str) -> str:
    m = re.search(r"\bgit\s+-C\s+(\S+)", seg)
    if not m:
        return cwd
    path = os.path.expanduser(m.group(1).strip("'\""))
    return path if os.path.isabs(path) else os.path.join(cwd, path)


def local_email(cwd: str) -> str:
    r = subprocess.run(["git", "-C", cwd, "config", "--local", "user.email"], capture_output=True, text=True)
    return r.stdout.strip()


def installing() -> list[str]:
    """Command lines of running processes that may be flashing the pedal (not this hook)."""
    found = []
    for d in Path("/proc").glob("[0-9]*"):
        try:
            cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
        except OSError:
            continue
        if cmd and FLASHING.search(cmd) and "guard.py" not in cmd and int(d.name) != os.getpid():
            found.append(f"{d.name}: {cmd[:120]}")
    return found


def pre(payload: dict) -> None:
    command = (payload.get("tool_input") or {}).get("command") or ""
    cwd = payload.get("cwd") or os.getcwd()
    for seg in segments(command):
        git = git_cmd(seg)
        if git:
            verb, args = git
            if verb == "push" and any(a == "upstream" or "JonSnow1337" in a for a in args):
                return decide("deny", "push to origin (the fork) only; the author's repository gets a PR "
                                      "(recurring-mistakes.md §5.3).")
            if verb == "commit" and "--dry-run" not in args and not local_email(git_dir_of(seg, cwd)):
                return decide("deny", "this repository has no local user.email, so the commit would carry the machine's "
                                      "global identity. Set the fork account's noreply identity with git config --local "
                                      "first (recurring-mistakes.md §5.1).")
            if verb == "add" and any(a in ("-f", "--force") for a in args) and any(DATA_FILE.search(a) for a in args):
                return decide("deny", "Valeton and user data never go into git, not even forced: *.bin, *.frmw, "
                                      "*.ogpbackup, cabinet and drum WAVs (AGENTS.md, Git, PRs and data).")
        words = seg.split()
        if words and words[0] in ("kill", "pkill", "killall"):
            running = installing()
            if running:
                return decide("ask", "a process that may be installing firmware is running; killing it or its shell can "
                                     "leave the pedal half-flashed (recurring-mistakes.md §3.3):\n  " + "\n  ".join(running))
        if len(words) >= 3 and words[0] == "gh" and words[1] == "pr" and words[2] in ("create", "ready", "edit", "merge",
                                                                                         "comment", "close"):
            return decide("ask", "gh on this machine may be logged into another GitHub account than the fork's owner: "
                                 "check gh api user -q .login first (recurring-mistakes.md §5.2).")


def failed(payload: dict) -> bool:
    if payload.get("hook_event_name") == "PostToolUseFailure":
        return not payload.get("is_interrupt")
    resp = payload.get("tool_response")
    if not isinstance(resp, dict) or resp.get("interrupted"):
        return False
    for key in ("exit_code", "exitCode", "returncode", "returnCode", "code"):
        if isinstance(resp.get(key), int) and not isinstance(resp.get(key), bool):
            return resp[key] != 0
    return bool(resp.get("is_error") or resp.get("isError"))


def strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in strings(v)]
    return []


def post(payload: dict) -> None:
    command = (payload.get("tool_input") or {}).get("command") or ""
    if not command or "recurring-mistakes" in command or "lessons.py" in command or not failed(payload):
        return
    text = "\n".join(strings(payload.get("tool_response")) + strings(payload.get("error")))[-MAX_TEXT:]
    if not text:
        return
    seen_file = Path(tempfile.gettempdir()) / f"gp100-hooks-{os.getuid()}" / f"{payload.get('session_id') or 'none'}.hints"
    try:
        seen = set(seen_file.read_text().split()) if seen_file.is_file() else set()
    except OSError:
        seen = set()
    hits = [h for h in lessons.matches(text, limit=10) if h[1] not in seen][:2]
    if not hits:
        return
    try:
        seen_file.parent.mkdir(parents=True, exist_ok=True)
        with open(seen_file, "a") as f:
            f.write("".join(h[1] + "\n" for h in hits))
    except OSError:
        pass
    event = payload.get("hook_event_name") if payload.get("hook_event_name") in ("PostToolUse", "PostToolUseFailure") \
        else "PostToolUse"
    emit({"hookSpecificOutput": {"hookEventName": event, "additionalContext": "\n".join(
        f"matches .agent-kit/docs/recurring-mistakes.md {section}: {rule}" for _, section, rule in hits)}})


def main() -> None:
    if os.environ.get("GP100_HOOKS") == "0":
        return
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return
    if not isinstance(payload, dict):
        return
    (post if "--post" in sys.argv else pre)(payload)


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 - a hook must never block work
        pass
    sys.exit(0)
