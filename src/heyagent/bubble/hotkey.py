"""Keys that work from any app (system-wide hotkeys).

Windows uses RegisterHotKey through ctypes, so it needs nothing extra. macOS and Linux (X11) use
`pynput` when it is installed; macOS asks once for Accessibility / Input Monitoring permission.
"""

from __future__ import annotations

import sys
import threading
from typing import Callable

MODIFIERS = ("ctrl", "alt", "shift", "win")
_ALIASES = {"control": "ctrl", "option": "alt", "opt": "alt", "cmd": "win", "super": "win", "meta": "win",
            "command": "win", "spacebar": "space", "esc": "escape"}


def parse(combo: str) -> tuple[frozenset[str], str]:
    """'Ctrl + Alt + H' -> ({'ctrl', 'alt'}, 'h'). Raises ValueError for a combo without a key."""
    parts = [p.strip().lower() for p in combo.replace(" ", "").split("+") if p.strip()]
    parts = [_ALIASES.get(p, p) for p in parts]
    mods = frozenset(p for p in parts if p in MODIFIERS)
    keys = [p for p in parts if p not in MODIFIERS]
    if len(keys) != 1:
        raise ValueError(f"'{combo}' needs exactly one non-modifier key, like ctrl+alt+h")
    if not mods:
        raise ValueError(f"'{combo}' needs at least one of ctrl, alt, shift or win")
    return mods, keys[0]


def pretty(combo: str) -> str:
    try:
        mods, key = parse(combo)
    except ValueError:
        return combo
    order = [m for m in MODIFIERS if m in mods]
    names = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Cmd" if sys.platform == "darwin" else "Win"}
    return " + ".join([names[m] for m in order] + [key.upper() if len(key) == 1 else key.capitalize()])


# --------------------------------------------------------------------------- Windows
_VK_NAMED = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "escape": 0x1B, "up": 0x26, "down": 0x28,
             "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22}


def windows_vk(key: str) -> int:
    if len(key) == 1 and key.isalnum():
        return ord(key.upper())
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        return 0x6F + int(key[1:])
    if key in _VK_NAMED:
        return _VK_NAMED[key]
    raise ValueError(f"unknown key '{key}'")


def windows_mods(mods: frozenset[str]) -> int:
    bits = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "win": 0x8}
    value = 0x4000  # MOD_NOREPEAT: holding the keys down fires once
    for m in mods:
        value |= bits[m]
    return value


_PYNPUT_NAMES = {"escape": "esc", "pageup": "page_up", "pagedown": "page_down"}
_PYNPUT_MODS = {"ctrl": "ctrl", "alt": "alt", "shift": "shift", "cmd": "win"}


class ComboMatcher:
    """Calls back when a key goes down with exactly the given modifiers held.

    pynput's own hotkeys fire as soon as the keys of a combo are down, whatever else is held. So
    Ctrl+Alt+Shift+H (previous) also counted as Ctrl+Alt+H (next), and the two cancelled out.
    """

    def __init__(self, combos: dict[tuple[frozenset[str], str], Callable[[], None]]) -> None:
        self.combos = {(mods, _PYNPUT_NAMES.get(key, key)): cb for (mods, key), cb in combos.items()}
        self.mods: set[str] = set()
        self.down: set[str] = set()

    def press(self, name: str) -> None:
        if name in _PYNPUT_MODS:
            if not self.mods:
                self.down.clear()  # a new combo starts; don't trip over a key whose release got lost
            self.mods.add(_PYNPUT_MODS[name])
            return
        if name in self.down:
            return  # held down: fire once
        self.down.add(name)
        callback = self.combos.get((frozenset(self.mods), name))
        if callback:
            callback()

    def release(self, name: str) -> None:
        if name in _PYNPUT_MODS:
            self.mods.discard(_PYNPUT_MODS[name])
        self.down.discard(name)


class GlobalHotkeys:
    """Register combos -> callbacks. Callbacks run on a background thread."""

    def __init__(self, bindings: dict[str, Callable[[], None]], log: Callable[[str], None] = print) -> None:
        self.bindings = bindings
        self.log = log
        self.active: list[str] = []
        self._stop: Callable[[], None] | None = None

    def start(self) -> bool:
        parsed = {}
        for combo, cb in self.bindings.items():
            if not combo:
                continue
            try:
                parsed[combo] = (parse(combo), cb)
            except ValueError as e:
                self.log(f"Skipping hotkey: {e}")
        if not parsed:
            return False
        if sys.platform == "win32":
            return self._start_windows(parsed)
        return self._start_pynput(parsed)

    def stop(self) -> None:
        if self._stop:
            self._stop()
            self._stop = None

    def _start_windows(self, parsed) -> bool:  # noqa: ANN001
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        ready = threading.Event()
        state: dict[str, int] = {}

        def loop() -> None:
            state["tid"] = kernel32.GetCurrentThreadId()
            ids = {}
            for i, (combo, ((mods, key), cb)) in enumerate(parsed.items(), start=1):
                try:
                    ok = user32.RegisterHotKey(None, i, windows_mods(mods), windows_vk(key))
                except ValueError as e:
                    self.log(f"Skipping hotkey {combo}: {e}")
                    continue
                if ok:
                    ids[i] = cb
                    self.active.append(combo)
                else:
                    self.log(f"{pretty(combo)} is already used by another app; change it under [bubble] in config.toml")
            ready.set()
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312 and msg.wParam in ids:  # WM_HOTKEY
                    try:
                        ids[msg.wParam]()
                    except Exception as e:  # keep the hotkey thread alive
                        self.log(f"Hotkey error: {e}")
            for i in ids:
                user32.UnregisterHotKey(None, i)

        threading.Thread(target=loop, daemon=True, name="hotkeys").start()
        ready.wait(2)
        self._stop = lambda: user32.PostThreadMessageW(state.get("tid", 0), 0x0012, 0, 0)  # WM_QUIT
        return bool(self.active)

    def _start_pynput(self, parsed) -> bool:  # noqa: ANN001
        try:
            from pynput import keyboard
        except ImportError as e:
            import importlib.util

            if importlib.util.find_spec("pynput") is not None:  # installed, but can't reach the keyboard
                self.log(f"System-wide keys aren't available here ({e}). Scroll on the bubble to switch agents.")
                return False
            self.log("System-wide keys need pynput on this OS: pip install \"hey-agent[bubble]\". "
                     "Until then, scroll on the bubble to switch agents.")
            return False
        except Exception as e:  # e.g. no X display, or Wayland without X access
            self.log(f"System-wide keys aren't available here ({e}). Scroll on the bubble to switch agents.")
            return False
        match = ComboMatcher({key: cb for key, cb in parsed.values()})

        def name(key) -> str:  # noqa: ANN001
            if isinstance(key, keyboard.Key):
                return key.name.removesuffix("_l").removesuffix("_r").removesuffix("_gr")  # left or right: the same
            return (getattr(key, "char", None) or "").lower()

        try:
            listener = keyboard.Listener(on_press=lambda k: match.press(name(k)),
                                         on_release=lambda k: match.release(name(k)))
            listener.daemon = True
            listener.start()
        except Exception as e:
            self.log(f"Couldn't listen for system-wide keys: {e}")
            return False
        self.active = list(parsed)
        self._stop = listener.stop
        return True
