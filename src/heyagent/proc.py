"""Running other programs without surprises, mostly on Windows."""

from __future__ import annotations

import os
import signal
import subprocess
import sys

# The daemon has no console of its own, so without this every console program it starts flashes a
# window on Windows.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def kill_tree(proc: subprocess.Popen) -> None:
    """End a program and everything it started.

    Agent CLIs installed with npm are `.cmd` files on Windows. Killing one ends only its cmd.exe: the
    agent itself lived on, kept working and kept its output open, so the turn never ended.
    Start the program with `start_new_session=True` on macOS and Linux for this to reach its children.
    """
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=10,
                           creationflags=NO_WINDOW)
        elif os.getpgid(proc.pid) == proc.pid:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass
