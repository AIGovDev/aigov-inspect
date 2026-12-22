# Local validation record — 2026-12-22

- Core immutable revision: 296fc39571f77113e5ef5fee9c41a51b729d9056
- Native Core: `cargo build --locked --bin aigov_audit`; success (dev profile)
- Rust 1.100.1, PostgreSQL 18.7, CPython 3.12.16, Inspect AI 0.3.298
- Core SDK installed from the pinned source: 0.4.0rc1
- Test entry: actual Inspect `eval()` and registered YAML approver
- `5 passed in 11.60s`
- Allow: 1 real SQLite state change, receipt recorded.
- Tampered arguments: 0 changes, Core denied, no receipt.
- Unavailable Core: 0 changes, unknown authorization, no receipt.
- No approval: 0 changes, no authorization attempt, no receipt.
- Unwrapped tool: rejected by Inspect approval guard, 0 changes.
- Tests verify the server build revision from /health, and check the Core ledger
  for applicable runs; no external model or service contacted.
- No production credentials, test configurations, private databases, logs,
  authorization tokens, model outputs or dependencies in this distribution.
