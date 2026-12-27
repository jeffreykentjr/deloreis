#!/usr/bin/env python3
"""Point git at the tracked hooks in .githooks/ (core.hooksPath = .githooks).

    python3 scripts/install-hooks.py
"""

from __future__ import annotations

import argparse
import subprocess
import sys


def main(argv: list[str]) -> int:
    argparse.ArgumentParser(description=__doc__.split("\n\n")[0]).parse_args(argv)
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], stdout=subprocess.PIPE, text=True)
    if top.returncode:
        return top.returncode
    status = subprocess.run(["git", "config", "core.hooksPath", ".githooks"], cwd=top.stdout.strip()).returncode
    if status:
        return status
    print("install-hooks: core.hooksPath = .githooks")
    print("install-hooks: commit-msg hook active (AI-authorship markers are rejected).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
