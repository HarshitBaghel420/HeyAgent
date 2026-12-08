# `issues`: fresh, unclaimed GitHub issues

`issues` finds new issues you could pick up across the orgs and repos you follow, without opening every repo page. It is a CLI, a Python function, and a tool that HeyAgent's voice assistant can call ("Hey Jarvis, any new issues?").

It is **strictly read-only**. It only sends `GET` requests to GitHub's search endpoint. It never comments, claims (".take"), assigns, or opens pull requests.

## Quick start

```bash
pip install hey-agent          # or: pip install -e .
export GITHUB_TOKEN=ghp_...    # optional; without it, the `gh` CLI is used if it's signed in
issues --init-config           # copy the default config.yaml so you can edit it
issues --digest                # markdown table of the newest matching issues
```

## How it searches

One GitHub search query is built from your config, for example:

```
org:openvinotoolkit org:mesa org:52North org:intelowlproject org:OWASP label:"good first issue" is:issue is:open no:assignee -linked:pr created:>=2026-12-01
```

Results are sorted newest first. If you follow so many orgs that the query passes GitHub's 256-character limit, it is split into a few queries and the results are merged. Run `issues --show-query` to see exactly what is sent.

When several labels are given, an issue matches if it has **any** of them (`label:"good first issue","help wanted"`).

## Configuration (`config.yaml`)

The defaults ship in `src/heyagent/issues/config.yaml`. `issues --init-config` copies it to your HeyAgent config folder as `issues.yaml` (`~/.config/heyagent/` on Linux, `%APPDATA%\HeyAgent\` on Windows, `~/Library/Application Support/HeyAgent/` on macOS). Add an org or repo with one line:

```yaml
orgs:
  - mesa
  - OWASP
repos:
  - intelowlproject/IntelOwl
labels:
  - good first issue
unassigned: true
exclude_linked_pr: true
since_days: 7
limit: 5
```

Which file is used, first match wins: `--config PATH`, `$HEYAGENT_ISSUES_CONFIG`, your `issues.yaml`, the bundled default.

## Auth

1. `GITHUB_TOKEN` set: calls the API directly with it. A token with no scopes is enough for public repos.
2. No token: uses `gh api` (your `gh auth login` session).
3. Neither: calls the API anonymously, which has a much lower rate limit.

Rate limits, bad tokens, unknown orgs, and network problems come back as one clear sentence (for example "GitHub's search rate limit was hit; it resets in about 2 minutes.") and exit code 1.

## CLI

| Command | What it does |
|---|---|
| `issues` | JSON list of matching issues |
| `issues --digest` | Markdown table |
| `issues --say` | One short sentence for voice: "3 new issues, newest is mesa-llm #123 from 2 hours ago." |
| `issues --watch` | Only issues not seen on the last `--watch` run (combine with `--digest` or `--say`). Prints nothing when there is nothing new, so it suits a scheduled alert job |
| `issues --org mesa --repo OWASP/Nettacker` | Search these instead of the configured scope (repeatable) |
| `issues --label "help wanted" --limit 10 --since-days 30` | Override config values |
| `issues --include-assigned --include-linked` | Drop the `no:assignee` / `-linked:pr` filters |
| `issues --no-cache` | Skip the 15-minute cache |
| `issues --show-query` | Print the search query and exit |

`heyagent issues ...` is the same command.

Each issue is returned as:

```json
{"repo": "mesa/mesa-llm", "number": 123, "title": "...", "labels": ["good first issue"], "age": "2h", "comment_count": 0, "url": "https://github.com/mesa/mesa-llm/issues/123"}
```

`age` is `<1h`, hours (`5h`) under a day, then days (`3d`).

Results are cached for 15 minutes in `issues-cache.json`, and `--watch` remembers what it has shown in `issues-watch.json`, both in the HeyAgent config folder.

## Python

```python
from heyagent.issues import fetch_github_issues, speak_summary, to_markdown

issues = fetch_github_issues(orgs=["mesa"], labels=["good first issue"], since_days=7, limit=5)
print(speak_summary(issues))
```

Any argument left out comes from `config.yaml`. Passing `orgs` or `repos` replaces the configured scope.

## As an agent tool

```python
from heyagent.issues import TOOL_DEFINITION, openai_tool_definition, run_tool
```

`TOOL_DEFINITION` has `name`, `description` and `input_schema` (Anthropic shape); `openai_tool_definition()` gives the same thing in the OpenAI function shape. `run_tool(arguments)` returns `{"issues": [...], "summary": "..."}`, or `{"error": "..."}` instead of raising.

HeyAgent's `anthropic` agent type registers it automatically, so the voice assistant can answer "any new good first issues?". To turn tools off for an agent:

```toml
[agents.jarvis]
type = "anthropic"
tools = []
```

The CLI agents (Claude Code, Codex, Gemini, OpenCode, Cline) can run `issues --say` or `issues --digest` through their own shell tool.
