//! One file per group of instructions. Each holds the handlers and the accounts they take.
//!
//! The handlers are called from the `#[program]` block in `lib.rs`. They have unique names
//! (`do_bet`, ...) so the glob re-exports below never clash.
pub mod admin;
pub mod fees;
pub mod market;

pub use admin::*;
pub use fees::*;
pub use market::*;
