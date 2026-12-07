#!/usr/bin/env python3
"""Exercise release tag, draft and target controls without a network."""

import importlib.util
from pathlib import Path
import sys
import unittest

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("release_control", Path(__file__).with_name("release-control.py"))
control = importlib.util.module_from_spec(spec)
spec.loader.exec_module(control)


class ReleaseControls(unittest.TestCase):
    def setUp(self):
        self.commit = "a" * 40
        self.rc = {"tagName": "v0.1.0-rc.1", "isDraft": True, "isPrerelease": True}
        self.stable = {"tagName": "v0.1.0", "isDraft": True, "isPrerelease": False}

    def check(self, tag, release, target, *, head=None, tagged=None, ancestor=True):
        control.validate(tag, self.commit, "0.1.0", head or self.commit,
                         tagged or self.commit, ancestor, release, target)

    def test_linux_accepts_the_matching_stable_or_rc_draft(self):
        for target in ["x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu"]:
            for tag, release in [("v0.1.0", self.stable), ("v0.1.0-rc.1", self.rc)]:
                self.check(tag, release, target)
            with self.assertRaises(ValueError):
                self.check("v0.1.1", dict(self.stable, tagName="v0.1.1"), target)

    def test_rejects_published_wrong_commit_and_unsupported_architectures(self):
        for release in [dict(self.rc, isDraft=False), dict(self.rc, tagName="v0.1.0-rc.2")]:
            with self.assertRaises(ValueError):
                self.check("v0.1.0-rc.1", release, "x86_64-unknown-linux-gnu")
        for kwargs in [{"head": "b" * 40}, {"tagged": "b" * 40}, {"ancestor": False}]:
            with self.assertRaises(ValueError):
                self.check("v0.1.0-rc.1", self.rc, "x86_64-unknown-linux-gnu", **kwargs)
        for target in ["aarch64-apple-darwin", "x86_64-apple-darwin", "x86_64-pc-windows-msvc"]:
            with self.assertRaises(ValueError):
                self.check("v0.1.0-rc.1", self.rc, target)

    def test_workflows_use_no_macos_runners(self):
        root = Path(__file__).resolve().parent.parent
        for workflow in (root / ".github/workflows").glob("*.yml"):
            self.assertNotIn("macos", workflow.read_text().lower(), workflow.name)

    def test_archive_workflow_builds_both_linux_targets(self):
        root = Path(__file__).resolve().parent.parent
        workflow = (root / ".github/workflows/release-binaries.yml").read_text()
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("target: x86_64-unknown-linux-gnu", workflow)
        self.assertIn("target: aarch64-unknown-linux-gnu", workflow)
        self.assertNotIn("push:", workflow)

    def test_only_a_published_stable_release_can_publish_crates(self):
        release = {"tagName": "v0.1.0", "isDraft": False,
                   "isPrerelease": False, "publishedAt": "2026-11-03T12:00:00Z"}
        control.validate_published_release("v0.1.0", release)
        for broken in [dict(release, isPrerelease=True), dict(release, isDraft=True),
                       dict(release, publishedAt=None), dict(release, tagName="v0.1.1"),
                       dict(release, isPrerelease=None)]:
            with self.assertRaises(ValueError):
                control.validate_published_release("v0.1.0", broken)

    def test_crate_publish_job_uses_protected_environment(self):
        root = Path(__file__).resolve().parent.parent
        workflow = (root / ".github/workflows/publish-crates.yml").read_text()
        self.assertIn("    environment: crates-io\n", workflow)


if __name__ == "__main__":
    unittest.main()
