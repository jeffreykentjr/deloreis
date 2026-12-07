---
status: live
verdict: "How to prepare release candidates and publish De Lore Is."
---

# Publishing a release

The workspace version in `Cargo.toml` is the release version. The `deloreis`
command and its `dli-*` dependencies are published together. The wire contract
has its own version.

CI runs only on Linux runners; no workflow uses a macOS runner (DL-0123). It
does not run on a weekly schedule. `Build Linux release archives` runs only
when started manually. It accepts a matching draft release or release
candidate and builds two archives, each on its own architecture:

- `x86_64-unknown-linux-gnu` on `ubuntu-22.04`
- `aarch64-unknown-linux-gnu` on `ubuntu-22.04-arm`

Each job runs the same smoke test, packages the archive with its notices and
SHA-256 file, attests it and attaches it to the draft. On macOS, users install
with `cargo install deloreis --locked`.

The `crates-io` environment must require the owner's review. Store
`CARGO_REGISTRY_TOKEN` as a `crates-io` environment secret, not a repository
secret. An environment name by itself does not provide a review gate. Never
remove this protection or approve a run on the owner's behalf.

When a candidate is ready:

1. Merge the candidate changes and wait for main's checks to pass. Check the
   version, changelog and clean checkout.
2. Run `python3 scripts/publish-crates.py --dry-run --version VERSION`. It
   verifies all release crates without reading a token or publishing them.
3. Create an annotated `vVERSION-rc.N` tag on the checked commit and a draft
   GitHub prerelease for that tag. Run the Linux archive workflow if needed.
4. Verify both archives, their SHA-256 files and attestations. Test each
   archive in a clean environment on its architecture.
5. When the release is ready, tag the same checked commit `vVERSION` and
   create its stable release as a draft. Run the Linux archive workflow for the
   stable tag.
6. Check both archives and their checksums, then publish the stable release.
   The `Publish crates` workflow waits for the owner's `crates-io` environment
   review, then verifies and publishes the crates. Prereleases do not start
   publication.
7. Confirm `cargo install deloreis --locked` in a clean environment.

For a partial crate publication, rerun `Publish crates` with the published tag
and full commit SHA. It skips a published version only if the registry checksum
matches the locally verified package; a mismatch or yanked version stops the
release. Versions on crates.io cannot be replaced.

A checksum verifies that a download matches its accompanying checksum file.
To check GitHub's signed provenance as well, run:

```sh
gh attestation verify deloreis-0.1.0-x86_64-unknown-linux-gnu.tar.gz --repo jeffreykentjr/deloreis
```
