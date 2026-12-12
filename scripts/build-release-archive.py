#!/usr/bin/env python3
"""Validate, build and package one release archive for RELEASE_TAG and RELEASE_TARGET.

    RELEASE_TAG=v0.1.0 RELEASE_TARGET=x86_64-unknown-linux-gnu python3 scripts/build-release-archive.py

Runs scripts/release-control.py, builds `deloreis` in release mode and smoke
tests it (--version, check the Holmes example, init a scratch story, mcp
--help). Then writes dist/deloreis-<version>-<target>/ with the binary,
LICENSE, README.md, THIRD-PARTY-NOTICES and the Rust standard library notices,
packs it as dist/<name>.tar.gz and writes its sha256 beside it. The release
workflow runs this; any failing step's exit status is returned.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

BINARY = "target/release/deloreis"


class Failed(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


def run(*command: str) -> None:
    sys.stdout.flush()
    status = subprocess.run(command).returncode
    if status:
        raise Failed(status)


def build(tag: str, target: str) -> None:
    run("python3", "scripts/release-control.py")
    run("cargo", "build", "--release", "--locked", "-p", "deloreis")
    run(BINARY, "--version")
    run(BINARY, "check", "examples/holmes/holmes.dli")
    with tempfile.TemporaryDirectory() as scratch:
        run(BINARY, "init", f"{scratch}/story")
        sys.stdout.flush()
        status = subprocess.run([BINARY, "mcp", "--help"], stdout=subprocess.DEVNULL).returncode
        if status:
            raise Failed(status)
    name = f"deloreis-{tag.removeprefix('v')}-{target}"
    package = Path("dist") / name
    (package / "bin").mkdir(parents=True, exist_ok=True)
    shutil.copy(BINARY, package / "bin")
    for notice in ("LICENSE", "README.md"):
        shutil.copy(notice, package)
    run("python3", "scripts/third-party-notices.py", "--target", target, "--output", f"dist/{name}/THIRD-PARTY-NOTICES")
    run("rustup", "component", "add", "rust-docs")
    sysroot = subprocess.run(["rustc", "--print", "sysroot"], stdout=subprocess.PIPE, text=True)
    if sysroot.returncode:
        raise Failed(sysroot.returncode)
    shutil.copy(Path(sysroot.stdout.strip()) / "share/doc/rust/COPYRIGHT-library.html",
                package / "RUST-STANDARD-LIBRARY-NOTICES.html")
    run("tar", "-C", "dist", "-czf", f"dist/{name}.tar.gz", name)
    archive = Path("dist") / f"{name}.tar.gz"
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    Path(f"{archive}.sha256").write_text(f"{digest}  {archive.name}\n")


def main(argv: list[str]) -> int:
    argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("\n\n", 1)[1],
    ).parse_args(argv)
    try:
        build(os.environ["RELEASE_TAG"], os.environ["RELEASE_TARGET"])
    except KeyError as missing:
        print(f"build-release-archive: {missing.args[0]} is not set", file=sys.stderr)
        return 1
    except Failed as failure:
        return failure.status
    except OSError as error:
        print(f"build-release-archive: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
