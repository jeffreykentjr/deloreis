#!/usr/bin/env python3
"""Stage named files, gate the commit on a clean tree, and push only if green.

    python3 scripts/safe-commit.py "<commit message>" FILE [FILE...]

1. Hold a repository-identity delivery lock (multi-agent safety): a flock on
   $DELOREIS_DELIVERY_LOCK_DIR (default $XDG_RUNTIME_DIR or /tmp, then
   /deloreis-delivery-locks)/<sha256 of the push URL>.lock, waiting up to
   DELOREIS_DELIVERY_LOCK_TIMEOUT seconds (default 1800).
2. Require a branch whose HEAD fast-forwards origin/<branch>.
3. Abort if the staging area is not empty, so nothing rides along.
4. Stage only the named files and commit them.
5. Run scripts/greengate.py on the new commit and require a green receipt.
6. Push only if green, then print the SHA to check with scripts/ci-wait.py.

Exit 0 after the push; CI on the pushed commit is the caller's to check.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import IO

SCRIPTS = Path(__file__).resolve().parent
TIMEOUT = re.compile(r"[0-9]+([.][0-9]+)?")
GREEN = re.compile(r'"result"\s*:\s*"green"')


class Abort(Exception):
    """Print each line to stderr and exit 1."""


def say(line: str = "") -> None:
    print(line, flush=True)


def git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], stdout=subprocess.PIPE, text=True)


def ok(*args: str) -> bool:
    sys.stdout.flush()
    return subprocess.run(["git", *args]).returncode == 0


def lock_id() -> str:
    url = subprocess.run(["git", "remote", "get-url", "--push", "origin"], capture_output=True, text=True)
    if url.returncode == 0 and url.stdout.strip():
        identity = f"origin:{url.stdout.strip()}"
    else:
        common = git("rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
        identity = f"git-common-dir:{common}"
    return hashlib.sha256(identity.encode()).hexdigest()


def acquire_lock(root: str) -> IO[str]:
    root_dir = Path(os.environ.get("DELOREIS_DELIVERY_LOCK_DIR")
                    or f"{os.environ.get('XDG_RUNTIME_DIR') or '/tmp'}/deloreis-delivery-locks")
    timeout = os.environ.get("DELOREIS_DELIVERY_LOCK_TIMEOUT") or "1800"
    if not TIMEOUT.fullmatch(timeout):
        raise Abort(f"safe-commit: invalid DELOREIS_DELIVERY_LOCK_TIMEOUT '{timeout}'")
    os.umask(0o077)
    root_dir.mkdir(parents=True, exist_ok=True)
    root_dir.chmod(0o700)
    ident = lock_id()
    path = root_dir / f"{ident}.lock"
    handle = open(path, "a", encoding="utf-8")
    say(f"safe-commit: waiting up to {timeout}s for repository delivery lock {ident}")
    deadline = time.monotonic() + float(timeout)
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                lines = [f"safe-commit: TIMEOUT waiting for repository delivery lock {ident}"]
                lines += [f"safe-commit: lock holder: {line}" for line in path.read_text().splitlines()]
                raise Abort(*lines) from None
            time.sleep(0.1)
    handle.truncate(0)
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    handle.write(f"pid={os.getpid()}\nstarted={started}\nworktree={root}\ncommand=safe-commit\n")
    handle.flush()
    os.environ["DELOREIS_DELIVERY_LOCK_ID"] = ident
    say(f"safe-commit: acquired repository delivery lock {ident}")
    return handle


def deliver(message: str, files: list[str]) -> None:
    top = git("rev-parse", "--show-toplevel")
    if top.returncode:
        raise Abort()
    root = top.stdout.strip()
    os.chdir(root)
    lock = acquire_lock(root)  # held until the process exits
    branch = subprocess.run(["git", "symbolic-ref", "--quiet", "--short", "HEAD"],
                            stdout=subprocess.PIPE, text=True).stdout.strip()
    if not branch:
        raise Abort("safe-commit: detached HEAD — check out a branch first.")
    say(f"safe-commit: fetching origin/{branch} and verifying the delivery base")
    if not ok("fetch", "--quiet", "origin", branch):
        raise Abort(f"safe-commit: ABORT — cannot fetch origin/{branch}.")
    upstream = git("rev-parse", f"refs/remotes/origin/{branch}").stdout.strip()
    base = git("rev-parse", "HEAD").stdout.strip()
    if not ok("merge-base", "--is-ancestor", upstream, base):
        raise Abort(f"safe-commit: ABORT — stale base: HEAD is not a fast-forward of origin/{branch}.",
                    "safe-commit: refresh/rebase before committing; nothing was staged.")
    if not ok("diff", "--cached", "--quiet"):
        print("safe-commit: ABORT — the staging area is not empty:", file=sys.stderr, flush=True)
        subprocess.run(["git", "diff", "--cached", "--name-status"], stdout=sys.stderr)
        raise Abort("safe-commit: unstage with 'git restore --staged .' then re-run.")
    if not ok("add", "--", *files):
        raise Abort()
    if ok("diff", "--cached", "--quiet"):
        raise Abort("safe-commit: ABORT — named files have no changes to commit.")
    say(f"safe-commit: committing on '{branch}' with message: {message}")
    if not ok("diff", "--cached", "--stat") or not ok("commit", "-m", message):
        raise Abort()
    sha = git("rev-parse", "HEAD").stdout.strip()
    short = git("rev-parse", "--short", sha).stdout.strip()
    say()
    say(f"safe-commit: running greengate on {short} (full gate, clean worktree)")
    if subprocess.run([sys.executable, str(SCRIPTS / "greengate.py"), sha]).returncode:
        raise Abort(f"safe-commit: RED — {short} fails the gate. NOT pushing (commit is local).")
    receipt = Path(root) / "out" / "greengate" / sha / "receipt.json"
    try:
        green = bool(GREEN.search(receipt.read_text(encoding="utf-8")))
    except OSError:
        green = False
    if not green:
        raise Abort(f"safe-commit: ABORT — greengate receipt is not green: {receipt}")
    say()
    say(f"safe-commit: green — pushing {short} to origin/{branch}")
    if not ok("push", "origin", branch):
        raise Abort(f"safe-commit: push failed (probably behind origin/{branch}).",
                    "safe-commit: pull --rebase, re-run greengate, push, then ci-wait.")
    say()
    say(f"safe-commit: pushed {short} to origin/{branch}")
    say(f"safe-commit: verify CI manually: scripts/ci-wait.py {short}")
    lock.close()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        usage='python3 scripts/safe-commit.py "<commit message>" <file> [file...]',
        description=__doc__.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("\n\n", 1)[1],
    )
    if argv[:1] in (["-h"], ["--help"]):
        parser.print_help()
        return 0
    if len(argv) < 2:
        parser.print_usage(sys.stderr)
        return 1
    try:
        deliver(argv[0], argv[1:])
    except Abort as abort:
        for line in abort.args:
            print(line, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
