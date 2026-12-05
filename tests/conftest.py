import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HEYAGENT_HOME", str(tmp_path / "home"))
    yield tmp_path


FAKE_CLI = r'''#!{python}
import json, sys
args = sys.argv[1:]
prompt = sys.stdin.read()
kind = "{kind}"
resumed = None
for flag in ("--resume", "resume"):
    if flag in args:
        resumed = args[args.index(flag) + 1]
sid = resumed or "sess-123"
reply = "You said: " + prompt.strip().splitlines()[-1] + ". Anything else?"
if kind == "claude":
    print(json.dumps({{"type": "system", "subtype": "init", "session_id": sid}}))
    print(json.dumps({{"type": "assistant", "session_id": sid, "message": {{"content": [{{"type": "text", "text": reply}}]}}}}))
    print(json.dumps({{"type": "result", "subtype": "success", "result": reply, "session_id": sid, "is_error": False}}))
elif kind == "codex":
    if not resumed:
        print(json.dumps({{"type": "thread.started", "thread_id": sid}}))
    print(json.dumps({{"type": "item.completed", "item": {{"id": "1", "type": "reasoning", "text": "hmm"}}}}))
    print(json.dumps({{"type": "item.completed", "item": {{"id": "2", "type": "agent_message", "text": reply}}}}))
    print(json.dumps({{"type": "turn.completed"}}))
elif kind == "gemini":
    print(json.dumps({{"type": "init", "session_id": sid, "model": "x"}}))
    half = len(reply) // 2
    print(json.dumps({{"type": "message", "role": "user", "content": prompt}}))
    print(json.dumps({{"type": "message", "role": "assistant", "content": reply[:half], "delta": True}}))
    print(json.dumps({{"type": "message", "role": "assistant", "content": reply[half:], "delta": True}}))
    print(json.dumps({{"type": "result", "status": "success"}}))
sys.stderr.write("ARGS=" + json.dumps(args) + "\n")
'''


@pytest.fixture
def fake_cli(tmp_path):
    def make(kind: str) -> str:
        script = tmp_path / f"fake_{kind}.py"
        script.write_text(FAKE_CLI.format(python=sys.executable, kind=kind))
        if os.name == "nt":  # pragma: no cover
            wrapper = tmp_path / f"fake_{kind}.cmd"
            wrapper.write_text(f'@"{sys.executable}" "{script}" %*\r\n')
            return str(wrapper)
        script.chmod(0o755)
        return str(script)

    return make
