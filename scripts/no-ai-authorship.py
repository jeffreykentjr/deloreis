#!/usr/bin/env python3
"""Fail if any commit in range carries an AI-authorship marker in its author, committer or message.

    python3 scripts/no-ai-authorship.py EVENT BASE_SHA HEAD_SHA BEFORE_SHA SHA

pull_request scans BASE_SHA..HEAD_SHA. Any other event scans BEFORE_SHA..SHA,
or SHA~20..SHA (all of SHA's history when it is shorter) when BEFORE_SHA is
empty or the zero SHA (a new branch). Exit 0 clean, 1 on a marker, 2 when the
range cannot be read.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys

ZERO = "0" * 40
PATTERN = re.compile(
    r"(claude|anthropic|kiro|openai|codex|chatgpt|gpt-[0-9]|copilot|gemini|cursor|windsurf|devin|aider"
    r"|[^a-z]ai[^a-z]|[^a-z]llm[^a-z])",
    re.IGNORECASE,
)


def git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True)


def revisions(event: str, base: str, head: str, before: str, sha: str) -> list[str]:
    if event == "pull_request":
        selector = f"{base}..{head}"
    elif not before or before == ZERO:
        has_twenty = git("rev-parse", "--verify", "--quiet", f"{sha}~20").returncode == 0
        selector = f"{sha}~20..{sha}" if has_twenty else sha
    else:
        selector = f"{before}..{sha}"
    listed = git("rev-list", selector)
    if listed.returncode:
        raise RuntimeError(f"no-ai-authorship: cannot list commits in {selector}: {listed.stderr.strip()}")
    return listed.stdout.split()


def marked(text: str) -> bool:
    return any(PATTERN.search(line) for line in text.split("\n"))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("\n\n", 1)[1],
    )
    for name in ("event", "base", "head", "before"):
        parser.add_argument(name, nargs="?", default="")
    parser.add_argument("sha", nargs="?", default="HEAD")
    args = parser.parse_args(argv)
    try:
        commits = revisions(args.event, args.base, args.head, args.before, args.sha or "HEAD")
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 2
    failed = False
    for commit in commits:
        identity = git("log", "-1", "--format=%an %ae %cn %ce", commit).stdout.rstrip("\n")
        body = git("log", "-1", "--format=%B", commit).stdout.rstrip("\n")
        if marked(identity):
            print(f"no-ai-authorship: FAIL {commit} — author/committer field matches AI marker", file=sys.stderr)
            failed = True
        if marked(body):
            print(f"no-ai-authorship: FAIL {commit} — commit message matches AI marker", file=sys.stderr)
            failed = True
    if failed:
        print("no-ai-authorship: remove AI-tool authorship from the offending commits.", file=sys.stderr)
        return 1
    print("no-ai-authorship: clean — no AI-authorship markers in range.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
