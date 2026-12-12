#!/usr/bin/env python3
"""Run the full gate against a committed tree, immune to workspace pollution.

    python3 scripts/greengate.py [REF]   # default: HEAD

Several agents share a checkout, so gating the live tree mixes your commit with
their uncommitted work. This checks REF out into a throwaway detached
`git worktree` and runs `cargo run -p xtask --locked -- gate --ci --receipt
out/greengate/<sha>` there, so only committed state is gated. CARGO_TARGET_DIR
is DELOREIS_GREENGATE_TARGET_DIR, else $XDG_CACHE_HOME (or ~/.cache)
/deloreis-greengate-target, so rebuilds stay cheap. The worktree is always
removed. Exit 0 on green, 1 on a gate failure.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def git(*args: str, capture: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], stdout=subprocess.PIPE if capture else subprocess.DEVNULL, text=True)


def target_dir() -> str:
    if os.environ.get("DELOREIS_GREENGATE_TARGET_DIR"):
        return os.environ["DELOREIS_GREENGATE_TARGET_DIR"]
    cache = os.environ.get("XDG_CACHE_HOME") or f"{os.environ['HOME']}/.cache"
    return f"{cache}/deloreis-greengate-target"


def gate(ref: str) -> int:
    top = git("rev-parse", "--show-toplevel")
    if top.returncode:
        return top.returncode
    root = top.stdout.strip()
    found = git("-C", root, "rev-parse", "--verify", f"{ref}^{{commit}}")
    if found.returncode:
        return found.returncode
    sha = found.stdout.strip()
    short = git("-C", root, "rev-parse", "--short", sha).stdout.strip()
    env = {**os.environ, "CARGO_TARGET_DIR": target_dir()}
    parent = tempfile.mkdtemp(prefix="deloreis-greengate.")
    worktree = f"{parent}/wt"
    try:
        print(f"greengate: testing committed tree {short} ({sha})")
        print(f"greengate: worktree {worktree}  target {env['CARGO_TARGET_DIR']}", flush=True)
        added = git("-C", root, "worktree", "add", "--detach", worktree, sha, capture=False)
        if added.returncode:
            return added.returncode
        status = subprocess.run(["cargo", "run", "-p", "xtask", "--locked", "--", "gate", "--ci", "--receipt",
                                 f"{root}/out/greengate/{sha}"], cwd=worktree, env=env).returncode
        print(flush=True)
        if status == 0:
            print(f"greengate: PASSED — commit {short} is green (full gate, clean tree)")
            return 0
        print(f"greengate: FAILED — the COMMITTED tree {short} is red — do not push.", file=sys.stderr)
        print("greengate: fix forward, commit, and re-run scripts/greengate.py before pushing.", file=sys.stderr)
        return 1
    finally:
        subprocess.run(["git", "-C", root, "worktree", "remove", "--force", worktree],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(parent, ignore_errors=True)
        subprocess.run(["git", "-C", root, "worktree", "prune"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("\n\n", 1)[1],
    )
    parser.add_argument("ref", nargs="?", default="HEAD")
    return gate(parser.parse_args(argv).ref)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
