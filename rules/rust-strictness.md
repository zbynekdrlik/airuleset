---
paths:
  - "**/*.rs"
  - "**/Cargo.toml"
---

### Rust code quality

- CI runs `cargo fmt --all -- --check` and `cargo clippy --workspace --all-targets -- -D warnings`.
- Remove unused code instead of `#[allow(dead_code)]`. No `todo!()` or `unimplemented!()` in production code.
- Errors: `thiserror` in library crates, `anyhow` in applications.
