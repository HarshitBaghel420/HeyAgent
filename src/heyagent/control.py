"""Local control channel so the TUI (or scripts) can attach to the background daemon.

JSON lines over TCP on 127.0.0.1, guarded by a random token stored in the user's config folder.
"""

from __future__ import annotations

import json
import os
import queue
import secrets
import socket
import socketserver
import threading
from typing import Any, Callable, Iterator

from heyagent import paths
from heyagent.events import EventBus


HISTORY = 80  # past events a client gets when it connects
MAX_BACKLOG = 2000  # unread events before a client that stopped reading is dropped
LEVEL_BACKLOG = 20  # loudness readings are only worth sending to a client that keeps up


class _Handler(socketserver.StreamRequestHandler):
    server: "ControlServer"

    def handle(self) -> None:
        srv = self.server

        def send(obj: dict[str, Any]) -> None:
            self.wfile.write((json.dumps(obj, default=str) + "\n").encode())
            self.wfile.flush()

        try:
            first = json.loads(self.rfile.readline().decode() or "{}")
        except ValueError:
            return
        if not isinstance(first, dict) or first.get("token") != srv.token:
            send({"type": "error", "message": "bad token"})
            return
        from heyagent import __version__

        # Events are written by a thread of their own. They are emitted from the voice loop, so
        # writing here directly meant one window that stopped reading (a terminal frozen by selecting
        # text, a suspended TUI) filled its socket and then blocked the microphone for everybody.
        outbox: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=MAX_BACKLOG)
        order = threading.Lock()

        def hang_up() -> None:
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        def forward(ev: dict[str, Any]) -> None:
            if ev.get("type") == "level" and outbox.qsize() > LEVEL_BACKLOG:
                return
            with order:
                try:
                    outbox.put_nowait(ev)
                except queue.Full:
                    hang_up()

        def write() -> None:
            while True:
                ev = outbox.get()
                if ev is None:
                    return
                try:
                    send(ev)
                except (OSError, ValueError):
                    hang_up()
                    return

        outbox.put({"type": "hello", "pid": os.getpid(), "version": __version__, **srv.snapshot()})
        with order:  # live events wait until the history is queued ahead of them
            unsubscribe, past = srv.bus.subscribe_with_history(forward, HISTORY)
            for ev in past:
                outbox.put_nowait({**ev, "replay": True})
        threading.Thread(target=write, daemon=True, name="control-write").start()
        try:
            for line in self.rfile:
                try:
                    cmd = json.loads(line.decode())
                except ValueError:
                    continue
                if isinstance(cmd, dict):
                    srv.on_command(cmd)
        except OSError:
            pass
        finally:
            unsubscribe()
            try:
                outbox.put_nowait(None)
            except queue.Full:
                pass  # the writer is stuck on a dead socket and ends when it closes


class ControlServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    # On Windows this option means something else: a second daemon could bind the very same port and
    # clients would reach either one at random.
    allow_reuse_address = os.name != "nt"

    def handle_error(self, request, client_address) -> None:  # noqa: ANN001
        # Clients (like `heyagent status`) hang up abruptly; that's not an error worth logging.
        pass

    def __init__(self, bus: EventBus, on_command: Callable[[dict[str, Any]], None],
                 snapshot: Callable[[], dict[str, Any]], port: int = 0) -> None:
        self.bus = bus
        self.on_command = on_command
        self.snapshot = snapshot
        self.token = secrets.token_hex(16)
        try:
            super().__init__(("127.0.0.1", port), _Handler)
        except OSError:
            super().__init__(("127.0.0.1", 0), _Handler)  # port busy: pick any free one
        self.port = self.server_address[1]

    def start(self) -> None:
        threading.Thread(target=self.serve_forever, daemon=True, name="control").start()
        f = paths.control_path()
        f.touch(mode=0o600, exist_ok=True)
        if os.name != "nt":
            f.chmod(0o600)  # whoever has the token can type to your agents; keep it from other users
        f.write_text(json.dumps({"port": self.port, "token": self.token, "pid": os.getpid()}), encoding="utf-8")

    def close(self) -> None:
        try:
            info = json.loads(paths.control_path().read_text(encoding="utf-8"))
            if info.get("pid") == os.getpid():
                paths.control_path().unlink(missing_ok=True)
        except (OSError, ValueError, AttributeError):
            pass
        self.shutdown()
        self.server_close()


HELLO_TIMEOUT = 5.0  # a busy daemon can take a moment to answer


class ControlClient:
    def __init__(self, timeout: float = 2.0) -> None:
        info = json.loads(paths.control_path().read_text(encoding="utf-8"))
        try:
            port, token = int(info["port"]), info["token"]
        except (KeyError, TypeError) as e:
            raise ConnectionError("control.json is damaged") from e
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        try:
            # Keep a time limit until the daemon has answered. After a crash the port in control.json
            # can belong to some other program, which would never say hello and hang us here.
            self.sock.settimeout(max(timeout, HELLO_TIMEOUT))
            self.file = self.sock.makefile("rwb")
            self.send({"token": token})
            self.hello = json.loads(self.file.readline().decode() or "{}")
            if not isinstance(self.hello, dict) or self.hello.get("type") != "hello":
                message = self.hello.get("message") if isinstance(self.hello, dict) else None
                raise ConnectionError(message or "daemon refused the connection")
            self.sock.settimeout(None)
        except BaseException:
            self.close()
            raise

    def send(self, obj: dict[str, Any]) -> None:
        self.file.write((json.dumps(obj) + "\n").encode())
        self.file.flush()

    def events(self) -> Iterator[dict[str, Any]]:
        for line in self.file:
            try:
                ev = json.loads(line.decode())
            except ValueError:
                continue
            if isinstance(ev, dict):
                yield ev

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def daemon_running() -> bool:
    try:
        c = ControlClient(timeout=1.0)
    except (OSError, ValueError):
        return False
    c.close()
    return True
