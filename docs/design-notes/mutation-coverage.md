---
status: reference
verdict: "The fiction-reset mutation suite checks eight explicit core cases, including one strict expected miss for unstructured paraphrase."
---

# Mutation coverage

The deterministic suite in `crates/dli-world/tests/mutation_harness.rs` checks
that the retained engine detects a malformed ruling, a duplicate entity, a
conflicting ruled value, an unknown entity, a proposed claim presented as fact,
an unknown decision, a prior-episode contradiction, and a retired form. It
also records an explicit strict expected miss: a
paraphrase expressed with unrelated predicates is not recognized as a
contradiction. The assertion fails if that behavior changes, so the result must
be reclassified rather than silently hidden.

This suite does not claim prose, style, or craft coverage.
