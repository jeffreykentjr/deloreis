#!/usr/bin/env python3
"""Wait for the GitHub Actions runs of one commit and report their conclusion.

    python3 scripts/ci-wait.py [SHA-OR-REF]   # default: HEAD

`gh run list` right after a push races the webhook and can return the previous
commit's run, so runs are looked up by head SHA: poll until at least one
registers, then until all complete. A 7-40 digit hex value that is not a local
commit is used as given. Timeouts and the poll interval come from
DELOREIS_CI_WAIT_APPEAR_TIMEOUT (900 s), DELOREIS_CI_WAIT_TIMEOUT (1500 s) and
DELOREIS_CI_WAIT_POLL_INTERVAL (15 s). Exit 0 only if every run concluded
success; 1 otherwise.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time


class Exit(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


def runs(sha: str, fields: str, jq: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["gh", "run", "list", "--commit", sha, "--json", fields, "--jq", jq],
                          stdout=subprocess.PIPE, text=True)


def count(sha: str, fields: str, jq: str, fallback: int, *, strict: bool) -> int:
    result = runs(sha, fields, jq)
    if result.returncode and strict:
        raise Exit(result.returncode)
    value = result.stdout.strip() if result.returncode == 0 else ""
    return int(value) if value.isdigit() else fallback


def setting(name: str, default: str) -> tuple[str, float]:
    """The variable as written (for messages) and as seconds."""
    raw = os.environ.get(name) or default
    return raw, float(raw)


def wait(ref: str) -> int:
    resolved = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
                              stdout=subprocess.PIPE, text=True)
    if resolved.returncode == 0:
        sha = resolved.stdout.strip()
    elif re.fullmatch(r"[0-9a-f]{7,40}", ref):
        sha = ref
    else:
        print(f"ci-wait: cannot resolve '{ref}' to a commit", file=sys.stderr)
        return 1
    appear_text, appear = setting("DELOREIS_CI_WAIT_APPEAR_TIMEOUT", "900")
    complete_text, complete = setting("DELOREIS_CI_WAIT_TIMEOUT", "1500")
    interval = setting("DELOREIS_CI_WAIT_POLL_INTERVAL", "15")[1]
    print(f"ci-wait: waiting for CI runs of {sha}", flush=True)

    deadline = time.monotonic() + appear
    while count(sha, "databaseId", "length", 0, strict=False) == 0:
        if time.monotonic() >= deadline:
            print(f"ci-wait: TIMEOUT — no run registered for {sha} after {appear_text}s.", file=sys.stderr)
            print("ci-wait: was this SHA actually pushed as the branch tip?", file=sys.stderr)
            return 1
        time.sleep(interval)

    deadline = time.monotonic() + complete
    while True:
        incomplete = count(sha, "status", '[.[] | select(.status != "completed")] | length', 1, strict=True)
        if incomplete == 0:
            break
        if time.monotonic() >= deadline:
            print(f"ci-wait: TIMEOUT — runs for {sha} still incomplete after {complete_text}s.", file=sys.stderr)
            return 1
        print(f"ci-wait: {incomplete} run(s) still in progress ...", flush=True)
        time.sleep(interval)

    failed = runs(sha, "conclusion", '[.[] | select(.conclusion != "success")] | length')
    if failed.returncode:
        return failed.returncode
    if failed.stdout.strip() == "0":
        print(f"ci-wait: GREEN — all runs for {sha} passed CI")
        return 0
    print(f"ci-wait: RED — {failed.stdout.strip()} run(s) for {sha} did not pass CI.", file=sys.stderr)
    print("ci-wait: red main is a drop-everything event: fix forward or revert NOW.", file=sys.stderr, flush=True)
    listing = runs(sha, "name,conclusion,url",
                   '.[] | select(.conclusion != "success") | "  \\(.name): \\(.conclusion) \\(.url)"')
    sys.stderr.write(listing.stdout)
    return 1


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("\n\n", 1)[1],
    )
    parser.add_argument("ref", nargs="?", default="HEAD")
    try:
        return wait(parser.parse_args(argv).ref)
    except Exit as stop:
        return stop.status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
