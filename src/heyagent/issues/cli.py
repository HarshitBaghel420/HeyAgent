"""`issues` command: fresh, claimable GitHub issues from the orgs and repos you follow. Read-only."""

from __future__ import annotations

import argparse
import json
import sys

from heyagent.issues import fetcher


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="issues",
        description="Find fresh, unclaimed GitHub issues (read-only). Defaults come from config.yaml.",
    )
    out = p.add_mutually_exclusive_group()
    out.add_argument("--digest", action="store_true", help="print a markdown table")
    out.add_argument("--say", action="store_true", help="print one short sentence for voice")
    p.add_argument("--watch", action="store_true", help="print only issues not seen on the last run")
    p.add_argument("--org", action="append", metavar="ORG", help="org to search (repeatable; replaces config scope)")
    p.add_argument("--repo", action="append", metavar="OWNER/NAME", help="repo to search (repeatable; replaces config scope)")
    p.add_argument("--label", action="append", metavar="LABEL", help="label to match (repeatable; any of them)")
    p.add_argument("--limit", type=int, help="how many issues (default from config, 5)")
    p.add_argument("--since-days", type=int, help="only issues created in the last N days (default 7)")
    p.add_argument("--include-assigned", action="store_true", help="also show issues with an assignee")
    p.add_argument("--include-linked", action="store_true", help="also show issues that have a linked PR")
    p.add_argument("--no-cache", action="store_true", help="skip the 15-minute cache")
    p.add_argument("--config", help="path to a config.yaml")
    p.add_argument("--show-query", action="store_true", help="print the search query and exit")
    p.add_argument("--init-config", action="store_true", help="copy the default config.yaml to your config folder")
    return p


def main(argv: list[str] | None = None) -> int:
    from heyagent.cli import _tolerant_output

    _tolerant_output()
    args = build_parser().parse_args(argv)

    if args.init_config:
        try:
            print(f"Wrote {fetcher.init_config()}")
        except FileExistsError as e:
            print(f"Config already exists: {e}")
        return 0

    scoped = args.org is not None or args.repo is not None
    kwargs = dict(
        orgs=args.org if scoped else None,
        repos=args.repo if scoped else None,
        labels=args.label,
        unassigned=False if args.include_assigned else None,
        exclude_linked_pr=False if args.include_linked else None,
        since_days=args.since_days,
        limit=args.limit,
    )
    try:
        if args.show_query:
            cfg = fetcher.load_config(args.config)
            print(
                fetcher.build_query(
                    kwargs["orgs"] if scoped else cfg["orgs"],
                    (kwargs["repos"] or []) if scoped else cfg["repos"],
                    args.label or cfg["labels"],
                    cfg["unassigned"] and not args.include_assigned,
                    cfg["exclude_linked_pr"] and not args.include_linked,
                    args.since_days if args.since_days is not None else cfg["since_days"],
                )
            )
            return 0
        issues = fetcher.fetch_github_issues(**kwargs, use_cache=not args.no_cache, config_path=args.config)
    except fetcher.IssueFetchError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    if args.watch:
        issues = fetcher.diff_new(issues)
        if not issues and not args.say:
            print("No new issues since the last run.", file=sys.stderr)
            return 0

    if args.say:
        print(fetcher.speak_summary(issues))
    elif args.digest:
        print(fetcher.to_markdown(issues))
    else:
        print(json.dumps(issues, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
