"""Read-only GitHub issue fetcher.

Finds fresh, claimable issues across a set of orgs and repos with one GitHub
Search API query. It only ever sends GET requests to the search endpoint: it
never comments, claims, assigns or opens pull requests.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from heyagent import paths
from heyagent.proc import NO_WINDOW

API_URL = "https://api.github.com"
SEARCH_PATH = "/search/issues"
CACHE_TTL_SECONDS = 15 * 60
# GitHub rejects search queries longer than 256 characters.
MAX_QUERY_LENGTH = 256
TIMEOUT_SECONDS = 20
BUNDLED_CONFIG = Path(__file__).with_name("config.yaml")
WATCH_MEMORY = 1000  # how many seen issues --watch remembers

DEFAULTS: dict[str, Any] = {
    "orgs": [],
    "repos": [],
    "labels": ["good first issue"],
    "unassigned": True,
    "exclude_linked_pr": True,
    "since_days": 7,
    "limit": 5,
}


class IssueFetchError(RuntimeError):
    """A clear, user-facing reason the fetch failed."""


# --------------------------------------------------------------------------- config


def user_config_path() -> Path:
    return paths.config_dir() / "issues.yaml"


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml
    except ImportError as e:  # pragma: no cover - pyyaml is a dependency
        raise IssueFetchError("PyYAML is missing. Run: pip install pyyaml") from e
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except OSError as e:
        raise IssueFetchError(f"Could not read config {path}: {e}") from e
    except yaml.YAMLError as e:
        raise IssueFetchError(f"Config {path} is not valid YAML: {e}") from e
    if not isinstance(data, dict):
        raise IssueFetchError(f"Config {path} should be a mapping of settings, like `orgs: [...]`.")
    # Allow the settings to live under an `issues:` key too.
    if isinstance(data.get("issues"), dict):
        data = data["issues"]
    return data


def config_source(path: str | Path | None = None) -> Path:
    """Which config file is used: the given path, $HEYAGENT_ISSUES_CONFIG, the user's copy, or the bundled default."""
    if path:
        return Path(path).expanduser()
    env = os.environ.get("HEYAGENT_ISSUES_CONFIG")
    if env:
        return Path(env).expanduser()
    user = user_config_path()
    if user.exists():
        return user
    return BUNDLED_CONFIG


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    src = config_source(path)
    if not src.exists():
        raise IssueFetchError(f"Config file not found: {src}")
    raw = _read_yaml(src)
    cfg = dict(DEFAULTS)
    for key in DEFAULTS:
        if key in raw and raw[key] is not None:
            cfg[key] = raw[key]
    for key in ("orgs", "repos", "labels"):
        val = cfg[key]
        if isinstance(val, str):
            val = [val]
        if not isinstance(val, list) or not all(isinstance(v, str) for v in val):
            raise IssueFetchError(f"`{key}` in {src} should be a list of names.")
        cfg[key] = [v.strip() for v in val if v.strip()]
    for key in ("since_days", "limit"):
        try:
            cfg[key] = int(cfg[key])
        except (TypeError, ValueError) as e:
            raise IssueFetchError(f"`{key}` in {src} should be a whole number.") from e
    return cfg


def init_config(force: bool = False) -> Path:
    dest = user_config_path()
    if dest.exists() and not force:
        raise FileExistsError(str(dest))
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(BUNDLED_CONFIG.read_text(encoding="utf-8"), encoding="utf-8")
    return dest


# --------------------------------------------------------------------------- query


def _quote(value: str) -> str:
    if any(c in value for c in ' ,:"'):
        return '"' + value.replace('"', "") + '"'
    return value


def _filters(labels: Iterable[str], unassigned: bool, exclude_linked_pr: bool, since_days: int | None, now: datetime) -> list[str]:
    parts: list[str] = []
    labels = [label for label in labels if label]
    if labels:
        # `label:"a","b"` matches issues with ANY of the labels.
        parts.append("label:" + ",".join(_quote(label) for label in labels))
    parts += ["is:issue", "is:open"]
    if unassigned:
        parts.append("no:assignee")
    if exclude_linked_pr:
        parts.append("-linked:pr")
    if since_days is not None and since_days > 0:
        since = (now - timedelta(days=since_days)).date().isoformat()
        parts.append(f"created:>={since}")
    return parts


def build_queries(
    orgs: Iterable[str] = (),
    repos: Iterable[str] = (),
    labels: Iterable[str] = ("good first issue",),
    unassigned: bool = True,
    exclude_linked_pr: bool = True,
    since_days: int | None = 7,
    now: datetime | None = None,
) -> list[str]:
    """Build the search query. Normally one; split by org/repo only if GitHub's length limit forces it."""
    now = now or datetime.now(timezone.utc)
    scopes = [f"org:{o}" for o in orgs if o] + [f"repo:{r}" for r in repos if r]
    tail = " ".join(_filters(labels, unassigned, exclude_linked_pr, since_days, now))
    if not scopes:
        return [tail]
    room = MAX_QUERY_LENGTH - len(tail) - 1
    if room <= 0:
        raise IssueFetchError("The label filters alone are longer than GitHub's 256-character search limit.")
    queries: list[str] = []
    chunk: list[str] = []
    for scope in scopes:
        if len(scope) > room:
            raise IssueFetchError(f"`{scope}` is too long to fit in a GitHub search query.")
        if chunk and len(" ".join(chunk + [scope])) > room:
            queries.append(" ".join(chunk) + " " + tail)
            chunk = []
        chunk.append(scope)
    queries.append(" ".join(chunk) + " " + tail)
    return queries


def build_query(*args: Any, **kwargs: Any) -> str:
    """The query as one string. If GitHub's length limit forced a split, the parts are on separate lines."""
    return "\n".join(build_queries(*args, **kwargs))


# --------------------------------------------------------------------------- transport (GET only)


def _rate_limit_message(reset: str | None, retry_after: str | None) -> str:
    wait = None
    if retry_after and retry_after.isdigit():
        wait = int(retry_after)
    elif reset and reset.isdigit():
        wait = max(0, int(reset) - int(time.time()))
    msg = "GitHub's search rate limit was hit"
    if wait is not None:
        mins = max(1, round(wait / 60))
        msg += f"; it resets in about {mins} minute{'s' if mins != 1 else ''}"
    msg += "."
    if not os.environ.get("GITHUB_TOKEN"):
        msg += " Setting GITHUB_TOKEN raises the limit."
    return msg


def _search_http(query: str, per_page: int, token: str | None) -> dict[str, Any]:
    params = urllib.parse.urlencode({"q": query, "sort": "created", "order": "desc", "per_page": per_page})
    req = urllib.request.Request(API_URL + SEARCH_PATH + "?" + params, method="GET")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "heyagent-issues")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8") or "{}")
        except (ValueError, OSError):
            body = {}
        message = body.get("message") or e.reason or ""
        headers = e.headers or {}
        if e.code == 401:
            raise IssueFetchError("GitHub rejected the token in GITHUB_TOKEN (401). Check that it is valid and not expired.") from e
        if e.code in (403, 429) and (
            headers.get("X-RateLimit-Remaining") == "0" or headers.get("Retry-After") or "rate limit" in message.lower()
        ):
            raise IssueFetchError(_rate_limit_message(headers.get("X-RateLimit-Reset"), headers.get("Retry-After"))) from e
        if e.code == 422:
            raise IssueFetchError(
                f"GitHub could not run the search ({message}). Check that every org and repo in your config exists."
            ) from e
        raise IssueFetchError(f"GitHub returned an error ({e.code}): {message}") from e
    except urllib.error.URLError as e:
        raise IssueFetchError(f"Could not reach GitHub: {e.reason}") from e
    except TimeoutError as e:
        raise IssueFetchError("GitHub took too long to answer. Try again in a moment.") from e
    except ValueError as e:
        raise IssueFetchError("GitHub sent back a response that isn't JSON.") from e


def _search_gh(query: str, per_page: int) -> dict[str, Any]:
    cmd = [
        "gh", "api", "--method", "GET", SEARCH_PATH.lstrip("/"),
        "-f", f"q={query}", "-f", "sort=created", "-f", "order=desc", "-f", f"per_page={per_page}",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=TIMEOUT_SECONDS * 2, creationflags=NO_WINDOW)
    except FileNotFoundError as e:
        raise IssueFetchError("GITHUB_TOKEN is not set and the `gh` CLI isn't installed.") from e
    except subprocess.TimeoutExpired as e:
        raise IssueFetchError("`gh` took too long to answer. Try again in a moment.") from e
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        low = err.lower()
        if "rate limit" in low:
            raise IssueFetchError(_rate_limit_message(None, None))
        if "gh auth login" in low or "not logged" in low or "authentication" in low:
            raise IssueFetchError("GITHUB_TOKEN is not set and `gh` is not signed in. Run `gh auth login` or set GITHUB_TOKEN.")
        if "422" in low or "validation failed" in low:
            raise IssueFetchError(f"GitHub could not run the search ({err}). Check that every org and repo in your config exists.")
        raise IssueFetchError(f"`gh` failed: {err or 'unknown error'}")
    try:
        return json.loads(proc.stdout)
    except ValueError as e:
        raise IssueFetchError("`gh` sent back a response that isn't JSON.") from e


def search(query: str, per_page: int) -> dict[str, Any]:
    """Run one search: GITHUB_TOKEN over HTTPS if set, else the `gh` CLI, else anonymously."""
    per_page = max(1, min(100, per_page))
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        return _search_http(query, per_page, token)
    if shutil.which("gh"):
        return _search_gh(query, per_page)
    return _search_http(query, per_page, None)


# --------------------------------------------------------------------------- results


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def format_age(created_at: str, now: datetime | None = None) -> str:
    """'<1h', '5h' or '3d'."""
    now = now or datetime.now(timezone.utc)
    seconds = max(0.0, (now - _parse_time(created_at)).total_seconds())
    hours = int(seconds // 3600)
    if hours < 1:
        return "<1h"
    if hours < 24:
        return f"{hours}h"
    return f"{hours // 24}d"


def _record(item: dict[str, Any]) -> dict[str, Any]:
    repo = item.get("repository_url", "").split("/repos/", 1)[-1]
    return {
        "repo": repo,
        "number": item.get("number"),
        "title": item.get("title", ""),
        "labels": [lbl.get("name", "") if isinstance(lbl, dict) else str(lbl) for lbl in item.get("labels", [])],
        "created_at": item.get("created_at", ""),
        "comment_count": item.get("comments", 0),
        "url": item.get("html_url", ""),
    }


def _public(rec: dict[str, Any], now: datetime) -> dict[str, Any]:
    return {
        "repo": rec["repo"],
        "number": rec["number"],
        "title": rec["title"],
        "labels": rec["labels"],
        "age": format_age(rec["created_at"], now),
        "comment_count": rec["comment_count"],
        "url": rec["url"],
    }


# --------------------------------------------------------------------------- cache


def cache_path() -> Path:
    return paths.data_dir() / "issues-cache.json"


def _cache_load() -> dict[str, Any]:
    try:
        data = json.loads(cache_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _cache_get(key: str) -> list[dict[str, Any]] | None:
    entry = _cache_load().get(key)
    if isinstance(entry, dict) and time.time() - entry.get("ts", 0) < CACHE_TTL_SECONDS:
        return entry.get("records")
    return None


def _cache_put(key: str, records: list[dict[str, Any]]) -> None:
    data = {k: v for k, v in _cache_load().items() if isinstance(v, dict) and time.time() - v.get("ts", 0) < CACHE_TTL_SECONDS}
    data[key] = {"ts": time.time(), "records": records}
    try:
        cache_path().write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass  # caching is best-effort


# --------------------------------------------------------------------------- main entry


def fetch_github_issues(
    orgs: list[str] | None = None,
    repos: list[str] | None = None,
    labels: list[str] | None = None,
    unassigned: bool | None = None,
    exclude_linked_pr: bool | None = None,
    since_days: int | None = None,
    limit: int | None = None,
    *,
    use_cache: bool = True,
    config_path: str | Path | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Fetch fresh, open issues, newest first.

    Any argument left as None comes from config.yaml (whose defaults are
    labels=["good first issue"], unassigned=True, exclude_linked_pr=True,
    since_days=7, limit=5). Passing `orgs` or `repos` replaces the configured
    scope entirely.

    Returns a list of {repo, number, title, labels, age, comment_count, url}.
    Raises IssueFetchError with a clear message on failure.
    """
    cfg = load_config(config_path)
    if orgs is not None or repos is not None:
        orgs, repos = list(orgs or []), list(repos or [])
    else:
        orgs, repos = cfg["orgs"], cfg["repos"]
    labels = cfg["labels"] if labels is None else list(labels)
    unassigned = cfg["unassigned"] if unassigned is None else unassigned
    exclude_linked_pr = cfg["exclude_linked_pr"] if exclude_linked_pr is None else exclude_linked_pr
    since_days = cfg["since_days"] if since_days is None else since_days
    limit = cfg["limit"] if limit is None else limit
    limit = max(1, min(100, int(limit)))
    now = now or datetime.now(timezone.utc)

    queries = build_queries(orgs, repos, labels, bool(unassigned), bool(exclude_linked_pr), since_days, now)
    key = json.dumps({"q": queries, "limit": limit})
    records = _cache_get(key) if use_cache else None
    if records is None:
        records = []
        seen: set[str] = set()
        for q in queries:
            for item in search(q, limit).get("items", []):
                rec = _record(item)
                if rec["url"] not in seen:
                    seen.add(rec["url"])
                    records.append(rec)
        records.sort(key=lambda r: r["created_at"], reverse=True)
        records = records[:limit]
        _cache_put(key, records)
    return [_public(r, now) for r in records]


# --------------------------------------------------------------------------- output helpers


def _cell(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def to_markdown(issues: list[dict[str, Any]]) -> str:
    if not issues:
        return "_No matching issues._"
    lines = ["| Repo | Issue | Title | Labels | Age | Comments |", "|---|---|---|---|---|---|"]
    for i in issues:
        lines.append(
            f"| {_cell(i['repo'])} | [#{i['number']}]({i['url']}) | {_cell(i['title'])} | "
            f"{_cell(', '.join(i['labels']))} | {i['age']} | {i['comment_count']} |"
        )
    return "\n".join(lines)


def watch_state_path() -> Path:
    return paths.data_dir() / "issues-watch.json"


def _issue_key(issue: dict[str, Any]) -> str:
    return f"{issue['repo']}#{issue['number']}"


def diff_new(issues: list[dict[str, Any]], state_path: Path | None = None) -> list[dict[str, Any]]:
    """Return the issues not seen on earlier runs, and remember them for next time."""
    state_path = state_path or watch_state_path()
    try:
        seen = json.loads(state_path.read_text(encoding="utf-8")).get("seen", [])
        if not isinstance(seen, list):
            seen = []
    except (OSError, ValueError, AttributeError):
        seen = []
    known = set(seen)
    new = [i for i in issues if _issue_key(i) not in known]
    seen = seen + [_issue_key(i) for i in new]
    try:
        state_path.write_text(json.dumps({"seen": seen[-WATCH_MEMORY:]}), encoding="utf-8")
    except OSError:
        pass
    return new


def _spoken_age(age: str) -> str:
    if age == "<1h":
        return "less than an hour ago"
    n, unit = int(age[:-1]), age[-1]
    word = "hour" if unit == "h" else "day"
    return f"{n} {word}{'s' if n != 1 else ''} ago"


def speak_summary(issues: list[dict[str, Any]]) -> str:
    """One short spoken sentence, e.g. '3 new issues, newest is mesa-llm #123 from 2 hours ago.'"""
    if not issues:
        return "No new issues right now."
    newest = issues[0]
    name = newest["repo"].split("/")[-1]
    count = len(issues)
    lead = f"{count} new issue{'s' if count != 1 else ''}"
    where = "newest is " if count > 1 else ""
    return f"{lead}, {where}{name} #{newest['number']} from {_spoken_age(newest['age'])}."
