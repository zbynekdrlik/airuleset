---
paths:
  - "*.rs"
  - "Cargo.toml"
---

### Rust code quality

- CI runs `cargo fmt --all -- --check` and `cargo clippy --workspace --all-targets -- -D warnings`.
- Remove unused code instead of `#[allow(dead_code)]`. No `todo!()` or `unimplemented!()` in production code.
- At most 1000 lines per `.rs` file.
- Errors: `thiserror` in library crates, `anyhow` in applications.
