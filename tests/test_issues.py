import io
import json
import subprocess
import sys
import types
import urllib.error
from datetime import datetime, timezone

import pytest

from heyagent import tools as tool_registry
from heyagent.issues import cli, fetcher, tool

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
ORGS = ["openvinotoolkit", "mesa", "52North", "intelowlproject", "OWASP"]


def _item(repo, number, created, comments=0, labels=("good first issue",)):
    return {
        "repository_url": f"https://api.github.com/repos/{repo}",
        "number": number,
        "title": f"Issue {number}",
        "labels": [{"name": n, "color": "fff"} for n in labels],
        "created_at": created,
        "comments": comments,
        "html_url": f"https://github.com/{repo}/issues/{number}",
        "assignee": None,
        "body": "should not leak",
        "user": {"login": "someone"},
    }


ITEMS = [
    _item("mesa/mesa-llm", 123, "2026-12-08T10:00:00Z", comments=1),
    _item("OWASP/Nettacker", 7, "2026-12-05T12:00:00Z", labels=("good first issue", "docs")),
]


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def api(monkeypatch):
    """Mock the GitHub API over HTTPS with a token set. Records every request."""
    calls = []
    monkeypatch.setenv("GITHUB_TOKEN", "t0ken")

    def urlopen(req, timeout=None):
        calls.append(req)
        return FakeResponse(json.dumps({"total_count": len(ITEMS), "items": ITEMS}).encode())

    monkeypatch.setattr(fetcher.urllib.request, "urlopen", urlopen)
    return calls


def test_query_matches_spec():
    q = fetcher.build_query(ORGS, [], ["good first issue"], True, True, 7, now=NOW)
    assert q == (
        "org:openvinotoolkit org:mesa org:52North org:intelowlproject org:OWASP "
        'label:"good first issue" is:issue is:open no:assignee -linked:pr created:>=2026-12-01'
    )


def test_query_options_and_any_label():
    q = fetcher.build_query([], ["mesa/mesa-llm"], ["good first issue", "help wanted"], False, False, None, now=NOW)
    assert q == 'repo:mesa/mesa-llm label:"good first issue","help wanted" is:issue is:open'


def test_long_query_is_split_under_github_limit():
    orgs = [f"some-long-organisation-name-{i}" for i in range(20)]
    queries = fetcher.build_queries(orgs, [], ["good first issue"], True, True, 7, now=NOW)
    assert len(queries) > 1
    assert all(len(q) <= fetcher.MAX_QUERY_LENGTH for q in queries)
    assert sum(q.count("org:") for q in queries) == 20


def test_fetch_is_read_only_and_compact(api):
    issues = fetcher.fetch_github_issues(orgs=["mesa", "OWASP"], now=NOW)
    req = api[0]
    assert req.get_method() == "GET"
    assert req.full_url.startswith("https://api.github.com/search/issues?")
    assert "sort=created" in req.full_url and "order=desc" in req.full_url
    assert req.get_header("Authorization") == "Bearer t0ken"
    assert [i["number"] for i in issues] == [123, 7]  # newest first
    assert set(issues[0]) == {"repo", "number", "title", "labels", "age", "comment_count", "url"}
    assert issues[0] == {
        "repo": "mesa/mesa-llm",
        "number": 123,
        "title": "Issue 123",
        "labels": ["good first issue"],
        "age": "2h",
        "comment_count": 1,
        "url": "https://github.com/mesa/mesa-llm/issues/123",
    }
    assert issues[1]["age"] == "3d"


def test_results_are_cached(api):
    fetcher.fetch_github_issues(orgs=["mesa"], now=NOW)
    fetcher.fetch_github_issues(orgs=["mesa"], now=NOW)
    assert len(api) == 1
    fetcher.fetch_github_issues(orgs=["mesa"], now=NOW, use_cache=False)
    assert len(api) == 2


def test_limit_is_applied(api):
    assert len(fetcher.fetch_github_issues(orgs=["mesa"], limit=1, now=NOW)) == 1


def test_config_file_supplies_defaults(api, tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("orgs:\n  - mesa\nrepos:\n  - OWASP/Nettacker\nlabels: [help wanted]\nlimit: 2\nsince_days: 3\n")
    fetcher.fetch_github_issues(config_path=cfg, now=NOW)
    url = api[0].full_url
    assert "org%3Amesa" in url and "repo%3AOWASP%2FNettacker" in url
    assert "help+wanted" in url and "per_page=2" in url and "2026-12-05" in url


def test_bundled_config_loads():
    cfg = fetcher.load_config()
    assert cfg["labels"] == ["good first issue"] and cfg["limit"] == 5 and cfg["since_days"] == 7


def test_gh_fallback_uses_get(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(fetcher.shutil, "which", lambda name: "/usr/bin/gh")
    seen = {}

    def run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"items": ITEMS}), "")

    monkeypatch.setattr(fetcher.subprocess, "run", run)
    issues = fetcher.fetch_github_issues(orgs=["mesa"], now=NOW)
    assert seen["cmd"][:5] == ["gh", "api", "--method", "GET", "search/issues"]
    assert issues[0]["number"] == 123


def test_gh_not_signed_in(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(fetcher.shutil, "which", lambda name: "/usr/bin/gh")
    monkeypatch.setattr(
        fetcher.subprocess, "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 4, "", "To get started with GitHub CLI, please run:  gh auth login"),
    )
    with pytest.raises(fetcher.IssueFetchError, match="gh auth login"):
        fetcher.fetch_github_issues(orgs=["mesa"], use_cache=False)


def _http_error(code, body, headers):
    return urllib.error.HTTPError("u", code, "err", headers, io.BytesIO(json.dumps(body).encode()))


@pytest.mark.parametrize(
    "code,body,headers,match",
    [
        (403, {"message": "API rate limit exceeded"}, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "0"}, "rate limit"),
        (429, {"message": "slow down"}, {"Retry-After": "120"}, "about 2 minutes"),
        (401, {"message": "Bad credentials"}, {}, "rejected the token"),
        (422, {"message": "Validation Failed"}, {}, "every org and repo"),
    ],
)
def test_http_errors_are_clear(monkeypatch, code, body, headers, match):
    monkeypatch.setenv("GITHUB_TOKEN", "t")

    def urlopen(req, timeout=None):
        raise _http_error(code, body, headers)

    monkeypatch.setattr(fetcher.urllib.request, "urlopen", urlopen)
    with pytest.raises(fetcher.IssueFetchError, match=match):
        fetcher.fetch_github_issues(orgs=["mesa"], use_cache=False)


def test_network_error(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t")

    def urlopen(req, timeout=None):
        raise urllib.error.URLError("no route")

    monkeypatch.setattr(fetcher.urllib.request, "urlopen", urlopen)
    with pytest.raises(fetcher.IssueFetchError, match="Could not reach GitHub"):
        fetcher.fetch_github_issues(orgs=["mesa"], use_cache=False)


def test_markdown_digest():
    issues = [{"repo": "a/b", "number": 1, "title": "x | y", "labels": ["l1", "l2"], "age": "2h", "comment_count": 0, "url": "u"}]
    md = fetcher.to_markdown(issues)
    assert md.splitlines()[0].startswith("| Repo | Issue | Title")
    assert "| a/b | [#1](u) | x \\| y | l1, l2 | 2h | 0 |" in md


def test_watch_diff(tmp_path):
    state = tmp_path / "w.json"
    a = {"repo": "a/b", "number": 1}
    b = {"repo": "a/b", "number": 2}
    assert fetcher.diff_new([a], state) == [a]
    assert fetcher.diff_new([b, a], state) == [b]
    assert fetcher.diff_new([b, a], state) == []


def test_spoken_summary():
    issues = [
        {"repo": "mesa/mesa-llm", "number": 123, "age": "2h"},
        {"repo": "x/y", "number": 1, "age": "3d"},
        {"repo": "x/y", "number": 2, "age": "4d"},
    ]
    assert fetcher.speak_summary(issues) == "3 new issues, newest is mesa-llm #123 from 2 hours ago."
    assert fetcher.speak_summary(issues[1:2]) == "1 new issue, y #1 from 3 days ago."
    assert fetcher.speak_summary([{"repo": "a/b", "number": 5, "age": "<1h"}]).endswith("less than an hour ago.")
    assert fetcher.speak_summary([]) == "No new issues right now."


def test_tool_definition_and_run(api):
    d = tool.TOOL_DEFINITION
    assert d["name"] == "github_issues" and d["input_schema"]["type"] == "object"
    assert set(d["input_schema"]["properties"]) == {
        "orgs", "repos", "labels", "unassigned", "exclude_linked_pr", "since_days", "limit",
    }
    assert tool.openai_tool_definition()["function"]["parameters"] is d["input_schema"]
    out = json.loads(tool_registry.call("github_issues", {"orgs": ["mesa"], "bogus": 1}))
    assert out["summary"].startswith("2 new issues, newest is mesa-llm #123")
    assert len(out["issues"]) == 2


def test_tool_reports_errors(monkeypatch):
    def boom(**kw):
        raise fetcher.IssueFetchError("GitHub's search rate limit was hit.")

    monkeypatch.setattr(tool, "fetch_github_issues", boom)
    assert tool.run_tool({}) == {"error": "GitHub's search rate limit was hit."}


def test_cli_digest_and_watch(api, capsys):
    assert cli.main(["--org", "mesa", "--digest"]) == 0
    assert "[#123](https://github.com/mesa/mesa-llm/issues/123)" in capsys.readouterr().out
    assert cli.main(["--org", "mesa", "--watch"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 2
    assert cli.main(["--org", "mesa", "--watch"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "" and "No new issues" in captured.err


def test_cli_error_exit(monkeypatch, capsys):
    monkeypatch.setattr(fetcher, "search", lambda q, n: (_ for _ in ()).throw(fetcher.IssueFetchError("nope")))
    assert cli.main(["--org", "mesa", "--no-cache"]) == 1
    assert "Error: nope" in capsys.readouterr().err


def test_heyagent_issues_subcommand(api, capsys):
    from heyagent.cli import main

    assert main(["issues", "--org", "mesa", "--say"]) == 0
    assert capsys.readouterr().out.strip() == "2 new issues, newest is mesa-llm #123 from " + fetcher._spoken_age(
        fetcher.format_age("2026-12-08T10:00:00Z")
    ) + "."


# --------------------------------------------------------------------------- anthropic agent tool loop


class _Block:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    def model_dump(self):
        return dict(self.__dict__)


class _Stream:
    def __init__(self, final, text):
        self.final, self.text_stream = final, iter(text)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.final


def test_anthropic_agent_calls_tool(monkeypatch, api):
    from heyagent.agents.anthropic_api import AnthropicAgent
    from heyagent.sessions import SessionStore

    requests = []
    turns = [
        _Stream(_Block(stop_reason="tool_use", content=[_Block(type="tool_use", id="tu1", name="github_issues", input={"orgs": ["mesa"]})]), []),
        _Stream(_Block(stop_reason="end_turn", content=[_Block(type="text", text="Two new ones.")]), ["Two new ones."]),
    ]

    class Messages:
        def stream(self, **kw):
            requests.append(json.loads(json.dumps(kw, default=str)))
            return turns.pop(0)

    fake = types.ModuleType("anthropic")
    fake.APIError = type("APIError", (Exception,), {})
    fake.Anthropic = lambda: types.SimpleNamespace(messages=Messages())
    monkeypatch.setitem(sys.modules, "anthropic", fake)

    activity = []
    agent = AnthropicAgent("jarvis", {}, SessionStore())
    assert agent.ask("any new issues?", on_activity=activity.append) == "Two new ones."
    assert requests[0]["tools"][0]["name"] == "github_issues"
    result = requests[1]["messages"][-1]["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "tu1"
    assert json.loads(result["content"])["summary"].startswith("2 new issues")
    assert activity == ["Checking GitHub for new issues"]
