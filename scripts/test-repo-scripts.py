#!/usr/bin/env python3
"""Pin the repository scripts: hooks, authorship scan, CI wait, greengate, safe-commit, release archive.

Every test copies the script under test into a scratch Git repository and
replaces gh, cargo, rustup, rustc and python3 with recording fakes, so nothing
touches this checkout or the network. ``DELOREIS_SHELL_SOURCE=DIR`` runs the
same tests against the retired shell scripts in DIR (a checkout that still has
them), which is how these tests were pinned before the port.

    python3 scripts/test-repo-scripts.py
"""

from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import unittest

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
SHELL_SOURCE = os.environ.get("DELOREIS_SHELL_SOURCE")
OLD = bool(SHELL_SOURCE)
SUFFIX = ".sh" if OLD else ".py"
GIT_ENV = {
    "GIT_AUTHOR_NAME": "Example Person", "GIT_AUTHOR_EMAIL": "person@example.com",
    "GIT_COMMITTER_NAME": "Example Person", "GIT_COMMITTER_EMAIL": "person@example.com",
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
}

RECORDER = textwrap.dedent(
    """\
    #!{python}
    import json, os, sys
    name = os.path.basename(sys.argv[0])
    with open(os.environ["FAKE_LOG"], "a") as log:
        log.write(json.dumps({{"tool": name, "argv": sys.argv[1:], "cwd": os.getcwd(),
                               "target": os.environ.get("CARGO_TARGET_DIR")}}) + "\\n")
    """
)


def source(name: str) -> Path:
    return Path(SHELL_SOURCE) / name if OLD else REPO / name


class Scratch(unittest.TestCase):
    scripts: tuple[str, ...] = ()

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "repo"
        self.root.mkdir()
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.log = self.base / "log.jsonl"
        self.env = {**os.environ, **GIT_ENV, "FAKE_LOG": str(self.log), "TMPDIR": str(self.base),
                    "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}
        for name in self.scripts:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source(name), target)
        self.git("init", "-q", "-b", "main")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def git(self, *args: str, cwd: Path | None = None) -> str:
        return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=cwd or self.root,
                              env=self.env, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message: str = "change", **identity: str) -> str:
        env = {**self.env, **identity}
        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "commit", "-q", "--allow-empty", "-m", message],
                       cwd=self.root, env=env, check=True)
        return self.git("rev-parse", "HEAD")

    def fake(self, name: str, body: str = "") -> None:
        path = self.bin / name
        path.write_text(RECORDER.format(python=sys.executable) + textwrap.dedent(body))
        path.chmod(0o755)

    def calls(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def run_script(self, name: str, *args: str, cwd: Path | None = None,
                   **env: str) -> subprocess.CompletedProcess[str]:
        path = self.root / name
        interpreter = "bash" if path.read_text().startswith("#!/usr/bin/env bash") else sys.executable
        return subprocess.run([interpreter, str(path), *args], cwd=cwd or self.root, env={**self.env, **env},
                              capture_output=True, text=True)


class CommitMsgHook(Scratch):
    scripts = (".githooks/commit-msg",)

    def hook(self, message: str) -> subprocess.CompletedProcess[str]:
        path = self.base / "MSG"
        path.write_text(message, encoding="utf-8")
        return self.run_script(".githooks/commit-msg", str(path))

    def test_markers_are_rejected_with_the_first_reason(self) -> None:
        cases = {
            "x\n\nCo-Authored-By: Claude <c@example.com>\n": "Co-Authored-By names an AI tool",
            "x\n\nco-authored-by: Robot bot <r@example.com>\n": "Co-Authored-By names an AI tool",
            "x\n\nClaude-Session: abc\n": "contains a Claude-Session / session-id trailer",
            "x session_ABCDEFGHIJKLMNOPQRST1 y\n": "contains a Claude-Session / session-id trailer",
            "Generated with care by Copilot\n": "'generated with' names an AI tool",
            "Ship it \U0001F916\n": "contains the robot emoji",
            "Co-Authored-By: Codex\nClaude-Session: 1\n": "Co-Authored-By names an AI tool",
        }
        for message, reason in cases.items():
            with self.subTest(message=message):
                run = self.hook(message)
                self.assertEqual(run.returncode, 1)
                self.assertEqual(run.stdout, "")
                self.assertEqual(run.stderr, f"commit-msg: REJECTED — {reason}\n"
                                 "commit-msg: this repo keeps plain commit messages; no AI-authorship trailers.\n")

    def test_plain_messages_pass(self) -> None:
        for message in ("Fix the parser\n", "Mention Claude in prose\n", "x Co-Authored-By: Claude\n",
                        "session_short\n", "Generated with care\n", "Co-Authored-By: Jane <j@example.com>\n"):
            with self.subTest(message=message):
                run = self.hook(message)
                self.assertEqual((run.returncode, run.stdout, run.stderr), (0, "", ""))


class InstallHooks(Scratch):
    scripts = (f"scripts/install-hooks{SUFFIX}",)

    def test_sets_hooks_path_from_any_directory(self) -> None:
        (self.root / "sub").mkdir()
        run = self.run_script(self.scripts[0], cwd=self.root / "sub")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.git("config", "--file", ".git/config", "core.hooksPath"), ".githooks")
        self.assertEqual(run.stdout, "install-hooks: core.hooksPath = .githooks\n"
                         "install-hooks: commit-msg hook active (AI-authorship markers are rejected).\n")


class NoAiAuthorship(Scratch):
    scripts = (f"scripts/no-ai-authorship{SUFFIX}",)

    def scan(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self.run_script(self.scripts[0], *args)

    def test_clean_pull_request_range(self) -> None:
        base = self.commit("base")
        self.commit("Fix the parser")
        head = self.commit("Mention mail and sail")
        run = self.scan("pull_request", base, head, "", head)
        self.assertEqual((run.returncode, run.stdout, run.stderr),
                         (0, "no-ai-authorship: clean — no AI-authorship markers in range.\n", ""))

    def test_message_and_identity_markers_fail(self) -> None:
        base = self.commit("base")
        bad_message = self.commit("Tune the LLM prompt")
        bad_identity = self.commit("plain", GIT_AUTHOR_NAME="Claude")
        both = self.commit("Ask chatgpt", GIT_COMMITTER_EMAIL="bot@openai.com")
        run = self.scan("pull_request", base, both, "", both)
        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stdout, "")
        self.assertEqual(run.stderr,
                         f"no-ai-authorship: FAIL {both} — author/committer field matches AI marker\n"
                         f"no-ai-authorship: FAIL {both} — commit message matches AI marker\n"
                         f"no-ai-authorship: FAIL {bad_identity} — author/committer field matches AI marker\n"
                         f"no-ai-authorship: FAIL {bad_message} — commit message matches AI marker\n"
                         "no-ai-authorship: remove AI-tool authorship from the offending commits.\n")

    def test_word_boundaries_for_ai_and_llm(self) -> None:
        base = self.commit("base")
        for message in ("AI at the start", "said ai", "maintain the mail", "gpt-four", "llms"):
            self.commit(message)
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.scan("pull_request", base, head, "", head).returncode, 0)
        self.commit("uses an ai model")
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.scan("pull_request", base, head, "", head).returncode, 1)
        self.commit("fix")
        self.assertEqual(self.scan("push", "", "", base, head).returncode, 1)

    def test_push_uses_before_or_the_last_twenty_commits(self) -> None:
        self.commit("Claude wrote this")
        for n in range(20):
            self.commit(f"c{n}")
        tip = self.git("rev-parse", "HEAD")
        self.assertEqual(self.scan("push", "", "", "0" * 40, tip).returncode, 0)
        self.assertEqual(self.scan("push", "", "", "", tip).returncode, 0)
        short = self.base / "short"
        short.mkdir()
        self.git("init", "-q", "-b", "main", cwd=short)
        subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "Claude"], cwd=short, env=self.env, check=True)
        run = self.run_script(self.scripts[0], "push", "", "", "", "HEAD", cwd=short)
        self.assertEqual(run.returncode, 1)

    @unittest.skipIf(OLD, "the shell version reported an unreadable range as clean")
    def test_unreadable_range_fails(self) -> None:
        self.commit("base")
        run = self.scan("pull_request", "1" * 40, "2" * 40, "", "HEAD")
        self.assertEqual(run.returncode, 2)


GH = """\
state = os.environ["FAKE_GH_STATE"]
with open(state) as f:
    data = json.load(f)
snap = data["snapshots"][min(data["calls"], len(data["snapshots"]) - 1)]
data["calls"] += 1
with open(state, "w") as f:
    json.dump(data, f)
jq = sys.argv[sys.argv.index("--jq") + 1]
if os.environ.get("FAKE_GH_FAIL"):
    sys.exit(1)
if jq == "length":
    print(len(snap))
elif jq == '[.[] | select(.status != "completed")] | length':
    print(sum(r["status"] != "completed" for r in snap))
elif jq == '[.[] | select(.conclusion != "success")] | length':
    print(sum(r.get("conclusion") != "success" for r in snap))
else:
    for r in snap:
        if r.get("conclusion") != "success":
            print(f"  {r['name']}: {r.get('conclusion')} {r['url']}")
"""


class CiWait(Scratch):
    scripts = (f"scripts/ci-wait{SUFFIX}",)

    def setUp(self) -> None:
        super().setUp()
        self.fake("gh", GH)
        self.sha = self.commit("tip")
        self.env.update(DELOREIS_CI_WAIT_POLL_INTERVAL="0")

    def wait(self, snapshots: list[list[dict]], *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        state = self.base / "gh.json"
        state.write_text(json.dumps({"calls": 0, "snapshots": snapshots}))
        return self.run_script(self.scripts[0], *args, FAKE_GH_STATE=str(state), **env)

    def test_green_after_runs_appear_and_finish(self) -> None:
        done = {"status": "completed", "conclusion": "success", "name": "ci", "url": "u"}
        running = dict(done, status="in_progress")
        run = self.wait([[], [running], [running], [done]])
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout, f"ci-wait: waiting for CI runs of {self.sha}\n"
                         "ci-wait: 1 run(s) still in progress ...\n"
                         f"ci-wait: GREEN — all runs for {self.sha} passed CI\n")
        gh = [c["argv"] for c in self.calls() if c["tool"] == "gh"]
        self.assertEqual(gh[0], ["run", "list", "--commit", self.sha, "--json", "databaseId", "--jq", "length"])

    def test_red_lists_the_failed_runs(self) -> None:
        runs = [{"status": "completed", "conclusion": "success", "name": "ci", "url": "u1"},
                {"status": "completed", "conclusion": "failure", "name": "deny", "url": "u2"}]
        run = self.wait([runs], "HEAD")
        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stderr, f"ci-wait: RED — 1 run(s) for {self.sha} did not pass CI.\n"
                         "ci-wait: red main is a drop-everything event: fix forward or revert NOW.\n"
                         "  deny: failure u2\n")

    def test_no_run_registers_before_the_timeout(self) -> None:
        run = self.wait([[]], DELOREIS_CI_WAIT_APPEAR_TIMEOUT="0")
        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stderr, f"ci-wait: TIMEOUT — no run registered for {self.sha} after 0s.\n"
                         "ci-wait: was this SHA actually pushed as the branch tip?\n")

    def test_runs_never_finish(self) -> None:
        run = self.wait([[{"status": "queued", "name": "ci", "url": "u"}]], DELOREIS_CI_WAIT_TIMEOUT="0")
        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stderr, f"ci-wait: TIMEOUT — runs for {self.sha} still incomplete after 0s.\n")

    def test_unknown_hex_is_used_as_is_and_other_refs_fail(self) -> None:
        done = [{"status": "completed", "conclusion": "success", "name": "ci", "url": "u"}]
        run = self.wait([done], "abcdef1")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("all runs for abcdef1 passed", run.stdout)
        run = self.wait([done], "no-such-branch")
        self.assertEqual((run.returncode, run.stderr), (1, "ci-wait: cannot resolve 'no-such-branch' to a commit\n"))


CARGO_GATE = """\
import pathlib
pathlib.Path(os.environ["FAKE_LOG"] + ".tree").write_text(
    json.dumps(sorted(p.name for p in pathlib.Path.cwd().iterdir())))
sys.exit(int(os.environ.get("FAKE_CARGO_EXIT", "0")))
"""


class Greengate(Scratch):
    scripts = (f"scripts/greengate{SUFFIX}",)

    def setUp(self) -> None:
        super().setUp()
        self.fake("cargo", CARGO_GATE)
        (self.root / "committed.txt").write_text("x")
        self.git("add", "committed.txt")
        self.sha = self.commit("tip")
        (self.root / "wip.txt").write_text("uncommitted")
        self.target = str(self.base / "target")
        self.env.update(DELOREIS_GREENGATE_TARGET_DIR=self.target)

    def worktrees(self) -> int:
        return len(self.git("worktree", "list").splitlines())

    def test_green_gate_runs_in_a_clean_worktree(self) -> None:
        (self.root / "sub").mkdir()
        run = self.run_script(self.scripts[0], cwd=self.root / "sub")
        self.assertEqual(run.returncode, 0, run.stderr)
        short = self.git("rev-parse", "--short", self.sha)
        (call,) = self.calls()
        self.assertEqual(call["argv"], ["run", "-p", "xtask", "--locked", "--", "gate", "--ci", "--receipt",
                                        f"{self.root}/out/greengate/{self.sha}"])
        self.assertEqual(call["target"], self.target)
        tree = json.loads(Path(str(self.log) + ".tree").read_text())
        self.assertIn("committed.txt", tree)
        self.assertNotIn("wip.txt", tree)
        worktree = call["cwd"]
        self.assertFalse(Path(worktree).exists())
        self.assertFalse(Path(worktree).parent.exists())
        self.assertEqual(self.worktrees(), 1)
        lines = run.stdout.splitlines()
        self.assertEqual(lines[0], f"greengate: testing committed tree {short} ({self.sha})")
        self.assertEqual(lines[1], f"greengate: worktree {worktree}  target {self.target}")
        self.assertEqual(lines[2:], ["", f"greengate: PASSED — commit {short} is green (full gate, clean tree)"])

    def test_red_gate_fails_and_still_cleans_up(self) -> None:
        run = self.run_script(self.scripts[0], "HEAD", FAKE_CARGO_EXIT="3")
        self.assertEqual(run.returncode, 1)
        short = self.git("rev-parse", "--short", self.sha)
        self.assertTrue(run.stdout.endswith("\n\n"))
        self.assertTrue(run.stderr.endswith(f"greengate: FAILED — the COMMITTED tree {short} is red — do not push.\n"
                         "greengate: fix forward, commit, and re-run scripts/greengate"
                         f"{SUFFIX} before pushing.\n"), run.stderr)
        self.assertEqual(self.worktrees(), 1)

    def test_bad_ref_fails_before_any_worktree(self) -> None:
        run = self.run_script(self.scripts[0], "no-such-ref")
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(self.calls(), [])


FAKE_GREENGATE = """\
#!{python}
import os, pathlib, subprocess, sys
sha = sys.argv[1]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write('{{"tool": "greengate", "argv": ["' + sha + '"], "cwd": "", "target": null}}\\n')
root = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip()
receipt = pathlib.Path(root) / "out" / "greengate" / sha / "receipt.json"
receipt.parent.mkdir(parents=True, exist_ok=True)
receipt.write_text('{{"result" : "' + os.environ.get("FAKE_RESULT", "green") + '"}}')
sys.exit(int(os.environ.get("FAKE_GREENGATE_EXIT", "0")))
"""


class SafeCommit(Scratch):
    scripts = (f"scripts/safe-commit{SUFFIX}",)

    def setUp(self) -> None:
        super().setUp()
        gate = self.root / "scripts" / f"greengate{SUFFIX}"
        gate.write_text(FAKE_GREENGATE.format(python=sys.executable))
        gate.chmod(0o755)
        (self.root / ".gitignore").write_text("out/\n")
        self.git("add", ".gitignore", "scripts")
        self.commit("base")
        self.origin = self.base / "origin.git"
        self.git("init", "-q", "--bare", "-b", "main", str(self.origin))
        self.git("remote", "add", "origin", str(self.origin))
        self.git("push", "-q", "origin", "main")
        self.locks = self.base / "locks"
        self.env.update(DELOREIS_DELIVERY_LOCK_DIR=str(self.locks))
        (self.root / "a.txt").write_text("a")
        (self.root / "b.txt").write_text("b")

    def safe(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        return self.run_script(self.scripts[0], *args, **env)

    def remote_head(self) -> str:
        return self.git("rev-parse", "main", cwd=self.origin)

    def test_commits_named_files_gates_and_pushes(self) -> None:
        run = self.safe("Add a", "a.txt")
        self.assertEqual(run.returncode, 0, run.stderr)
        sha = self.git("rev-parse", "HEAD")
        short = self.git("rev-parse", "--short", sha)
        self.assertEqual(self.remote_head(), sha)
        self.assertEqual(self.git("log", "-1", "--format=%B"), "Add a")
        self.assertEqual(self.git("show", "--name-only", "--format=", "HEAD"), "a.txt")
        self.assertEqual([c["argv"] for c in self.calls()], [[sha]])
        lines = run.stdout.splitlines()
        lock = lines[0].rsplit(" ", 1)[1]
        self.assertEqual(lines[0], f"safe-commit: waiting up to 1800s for repository delivery lock {lock}")
        self.assertEqual(lines[1], f"safe-commit: acquired repository delivery lock {lock}")
        self.assertEqual(lines[2], "safe-commit: fetching origin/main and verifying the delivery base")
        self.assertEqual(lines[3], "safe-commit: committing on 'main' with message: Add a")
        self.assertIn("a.txt", lines[4])
        self.assertIn(f"safe-commit: running greengate on {short} (full gate, clean worktree)", lines)
        self.assertEqual(lines[-2:], [f"safe-commit: pushed {short} to origin/main",
                                      f"safe-commit: verify CI manually: scripts/ci-wait{SUFFIX} {short}"])
        held = (self.locks / f"{lock}.lock").read_text().splitlines()
        self.assertEqual([line.split("=", 1)[0] for line in held], ["pid", "started", "worktree", "command"])
        self.assertEqual(held[2:], [f"worktree={self.root}", "command=safe-commit"])
        self.assertEqual(oct(self.locks.stat().st_mode & 0o777), "0o700")

    def test_lock_is_keyed_by_the_push_url(self) -> None:
        import hashlib
        self.safe("Add a", "a.txt")
        expected = hashlib.sha256(f"origin:{self.origin}".encode()).hexdigest()
        self.assertTrue((self.locks / f"{expected}.lock").exists())

    def test_red_gate_keeps_the_commit_local(self) -> None:
        before = self.remote_head()
        run = self.safe("Add a", "a.txt", FAKE_GREENGATE_EXIT="1")
        self.assertEqual(run.returncode, 1)
        short = self.git("rev-parse", "--short", "HEAD")
        self.assertIn(f"safe-commit: RED — {short} fails the gate. NOT pushing (commit is local).\n", run.stderr)
        self.assertEqual(self.remote_head(), before)

    def test_receipt_that_is_not_green_stops_the_push(self) -> None:
        run = self.safe("Add a", "a.txt", FAKE_RESULT="red")
        self.assertEqual(run.returncode, 1)
        self.assertIn("safe-commit: ABORT — greengate receipt is not green:", run.stderr)
        self.assertNotEqual(self.remote_head(), self.git("rev-parse", "HEAD"))

    def test_nonempty_staging_area_aborts(self) -> None:
        self.git("add", "b.txt")
        run = self.safe("Add a", "a.txt")
        self.assertEqual(run.returncode, 1)
        self.assertIn("safe-commit: ABORT — the staging area is not empty:\nA\tb.txt\n"
                      "safe-commit: unstage with 'git restore --staged .' then re-run.\n", run.stderr)
        self.assertEqual(self.git("log", "-1", "--format=%s"), "base")

    def test_unchanged_files_abort(self) -> None:
        run = self.safe("Nothing", ".gitignore")
        self.assertEqual(run.returncode, 1)
        self.assertIn("safe-commit: ABORT — named files have no changes to commit.\n", run.stderr)

    def test_detached_head_and_stale_base_abort(self) -> None:
        self.git("checkout", "-q", "--detach")
        run = self.safe("Add a", "a.txt")
        self.assertEqual((run.returncode, run.stderr.splitlines()[-1]),
                         (1, "safe-commit: detached HEAD — check out a branch first."))
        self.git("checkout", "-q", "main")
        other = self.base / "other"
        self.git("clone", "-q", str(self.origin), str(other))
        subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "ahead"], cwd=other, env=self.env, check=True)
        subprocess.run(["git", "push", "-q", "origin", "main"], cwd=other, env=self.env, check=True)
        run = self.safe("Add a", "a.txt")
        self.assertEqual(run.returncode, 1)
        self.assertIn("safe-commit: ABORT — stale base: HEAD is not a fast-forward of origin/main.\n", run.stderr)

    def test_usage_and_invalid_timeout(self) -> None:
        run = self.safe("only a message")
        self.assertEqual(run.returncode, 1)
        self.assertTrue(run.stderr.startswith("usage: "), run.stderr)
        run = self.safe("m", "a.txt", DELOREIS_DELIVERY_LOCK_TIMEOUT="soon")
        self.assertEqual((run.returncode, run.stderr),
                         (1, "safe-commit: invalid DELOREIS_DELIVERY_LOCK_TIMEOUT 'soon'\n"))

    def test_held_lock_times_out_and_names_the_holder(self) -> None:
        self.safe("Add a", "a.txt")
        (lock,) = self.locks.iterdir()
        with open(lock, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            run = self.safe("Add b", "b.txt", DELOREIS_DELIVERY_LOCK_TIMEOUT="0")
        self.assertEqual(run.returncode, 1)
        lines = run.stderr.splitlines()
        self.assertEqual(lines[0], f"safe-commit: TIMEOUT waiting for repository delivery lock {lock.stem}")
        self.assertEqual(lines[-1], "safe-commit: lock holder: command=safe-commit")
        self.assertEqual(self.git("log", "-1", "--format=%s"), "Add a")


FAKE_CARGO_BUILD = """\
import pathlib, shutil
if sys.argv[1:2] == ["build"]:
    binary = pathlib.Path("target/release/deloreis")
    binary.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(os.environ["FAKE_DELOREIS"], binary)
"""
FAKE_DELOREIS = """\
import pathlib
if sys.argv[1] == "init":
    pathlib.Path(sys.argv[2]).mkdir(parents=True)
if sys.argv[1] == "--version":
    print("deloreis 9.9.9")
"""
FAKE_PYTHON3 = """\
if sys.argv[1:2] == ["-"]:
    os.execv({real!r}, [{real!r}, "-"])
if sys.argv[1] == "scripts/third-party-notices.py":
    with open(sys.argv[sys.argv.index("--output") + 1], "w") as out:
        out.write("notices\\n")
"""
FAKE_RUSTC = """\
print(os.environ["FAKE_SYSROOT"])
"""


class BuildReleaseArchive(Scratch):
    scripts = (f"scripts/build-release-archive{SUFFIX}",)

    def setUp(self) -> None:
        super().setUp()
        self.fake("cargo", FAKE_CARGO_BUILD)
        self.fake("python3", FAKE_PYTHON3.format(real=sys.executable))
        self.fake("rustup")
        self.fake("rustc", FAKE_RUSTC)
        self.fake("deloreis", FAKE_DELOREIS)
        template = self.base / "deloreis-template"
        (self.bin / "deloreis").rename(template)
        sysroot = self.base / "sysroot"
        (sysroot / "share/doc/rust").mkdir(parents=True)
        (sysroot / "share/doc/rust/COPYRIGHT-library.html").write_text("<p>std</p>")
        (self.root / "LICENSE").write_text("license\n")
        (self.root / "README.md").write_text("readme\n")
        self.env.update(RELEASE_TAG="v1.2.3", RELEASE_TARGET="x86_64-unknown-linux-gnu", FAKE_SYSROOT=str(sysroot),
                        FAKE_DELOREIS=str(template))

    def test_validates_builds_and_packages(self) -> None:
        run = self.run_script(self.scripts[0])
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout, "deloreis 9.9.9\n")
        name = "deloreis-1.2.3-x86_64-unknown-linux-gnu"
        # The shell computed the digest in an inline `python3 -`; only the result is pinned.
        steps = [(c["tool"], c["argv"]) for c in self.calls() if c["argv"] != ["-"]]
        scratch = steps[4][1][1]
        self.assertEqual(steps, [
            ("python3", ["scripts/release-control.py"]),
            ("cargo", ["build", "--release", "--locked", "-p", "deloreis"]),
            ("deloreis", ["--version"]),
            ("deloreis", ["check", "examples/holmes/holmes.dli"]),
            ("deloreis", ["init", scratch]),
            ("deloreis", ["mcp", "--help"]),
            ("python3", ["scripts/third-party-notices.py", "--target", "x86_64-unknown-linux-gnu",
                         "--output", f"dist/{name}/THIRD-PARTY-NOTICES"]),
            ("rustup", ["component", "add", "rust-docs"]),
            ("rustc", ["--print", "sysroot"]),
        ])
        self.assertTrue(scratch.endswith("/story"))
        self.assertFalse(Path(scratch).parent.exists())
        archive = self.root / "dist" / f"{name}.tar.gz"
        with tarfile.open(archive) as tar:
            members = sorted(tar.getnames())
        self.assertEqual(members, sorted([name, f"{name}/bin", f"{name}/bin/deloreis", f"{name}/LICENSE",
                                          f"{name}/README.md", f"{name}/THIRD-PARTY-NOTICES",
                                          f"{name}/RUST-STANDARD-LIBRARY-NOTICES.html"]))
        import hashlib
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        self.assertEqual((self.root / "dist" / f"{name}.tar.gz.sha256").read_text(), f"{digest}  {name}.tar.gz\n")

    def test_failed_step_stops_the_build(self) -> None:
        self.fake("rustup", "sys.exit(4)\n")
        run = self.run_script(self.scripts[0])
        self.assertEqual(run.returncode, 4)
        self.assertFalse((self.root / "dist" / "deloreis-1.2.3-x86_64-unknown-linux-gnu.tar.gz").exists())


del Scratch

if __name__ == "__main__":
    unittest.main()
