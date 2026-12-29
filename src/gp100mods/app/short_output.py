"""Linux: headphones that another program opened first keep a long buffer, 20 ms instead of 9. A rule for WirePlumber 0.4 cures it: this writes it
and takes it away again. WirePlumber 0.5 reads another format, so there nothing is offered."""
from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

from gp100mods import listen
from gp100mods.i18n import tr

LONG = 128                       # frames of headroom; with the rule 64, without it as many as a period: 512 while a music player runs
START_S = 8                      # so long the sound system may take to come back
LOOK = ("sh", "-c", "pactl info; pactl list sinks")
HEAD = "-- Written by OpenGP100 Studio: a short delay in these headphones while other music plays. To undo it, delete this file and log in again.\n"
RULE = """table.insert(alsa_monitor.rules, {
  matches = { { { "node.name", "matches", "%s" } } },
  apply_properties = { ["api.alsa.period-size"] = 64 },
})
"""


def rule_file() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "wireplumber/main.lua.d/52-gp100-short-delay.lua"


def with_rule() -> list:
    """The outputs our rule is there for."""
    try:
        return re.findall(r'"matches", "([^"]+)"', rule_file().read_text(encoding="utf-8"))
    except OSError:
        return []


def read_output(text: str) -> tuple | None:
    """(name, headroom in frames) of the default output, from LOOK in English. None = not a sound card, or it does not say."""
    default = re.search(r"^Default Sink: (alsa_output\.[\w.:+-]+)$", text, re.M)
    for sink in re.split(r"^Sink #", text, flags=re.M)[1:] if default else ():
        if re.search(rf"^\s*Name: {re.escape(default[1])}$", sink, re.M):
            headroom = re.search(r'^\s*api\.alsa\.headroom = "(\d+)"$', sink, re.M)
            return (default[1], int(headroom[1])) if headroom else None
    return None


def environment() -> dict:
    """For the system's programs: in English, and without the libraries of the packaged app."""
    env = {**os.environ, "LC_ALL": "C"}
    env.pop("LD_LIBRARY_PATH", None)
    return env


def run(*command) -> str:
    """What it prints; "" when it is not there or fails."""
    try:
        return subprocess.run(command, env=environment(), capture_output=True, text=True, timeout=START_S, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def possible() -> bool:
    return not listen.WINDOWS and bool(re.search(r"libwireplumber 0\.4\.", run("wireplumber", "--version")))


def _restart(name: str) -> bool:
    """All sound stops for a moment. True = the output is there again."""
    try:
        subprocess.run(("systemctl", "--user", "restart", "wireplumber"), env=environment(), capture_output=True, timeout=START_S, check=True)
    except (OSError, subprocess.SubprocessError):
        return False
    end = time.monotonic() + START_S
    while time.monotonic() < end:
        time.sleep(.3)
        if f"\t{name}\t" in run("pactl", "list", "short", "sinks"):
            return True
    return False


def _write(names: list):
    path = rule_file()
    if names:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(HEAD + "".join(RULE % n for n in names), encoding="utf-8")
    else:
        path.unlink(missing_ok=True)


def change(name: str, on: bool):
    """Writes the rule for this output, or takes all of them away. If the output does not come back, everything is as before."""
    before = with_rule()
    _write([*(n for n in before if n != name), name] if on else [])
    if not _restart(name) and on:
        _write(before)
        _restart(name)
        raise RuntimeError(tr("The headphones did not come back with the new setting, so it was taken away again."))
