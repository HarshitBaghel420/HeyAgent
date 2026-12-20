"""Floating agent bubble: a small always-on-top cloud in the active agent's color."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any

from heyagent import paths

INSTALL_HINT = 'The bubble needs Qt. Install it with:  pip install "hey-agent[bubble]"'


def available() -> bool:
    try:
        import PySide6.QtSvg  # noqa: F401
    except Exception:
        return False
    return True


def run(cfg: dict[str, Any]) -> int:
    if not available():
        raise RuntimeError(INSTALL_HINT)
    from heyagent.bubble.window import run_bubble

    return run_bubble(cfg)


def start_detached(cfg_path: str | None = None) -> int:
    """Open the bubble without tying up this terminal."""
    if not available():
        raise RuntimeError(INSTALL_HINT)
    args = [sys.executable, "-m", "heyagent"]
    if cfg_path:
        args += ["--config", cfg_path]
    args += ["bubble", "--no-start"]
    kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": open(paths.log_path(), "a"),
                              "stderr": subprocess.STDOUT, "close_fds": True}
    if sys.platform == "win32":
        pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if os.path.exists(pythonw):
            args[0] = pythonw
        kwargs["creationflags"] = (getattr(subprocess, "DETACHED_PROCESS", 0x8)
                                   | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
                                   | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(args, **kwargs).pid
