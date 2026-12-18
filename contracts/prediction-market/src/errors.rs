//! Every error the program returns.
use anchor_lang::prelude::*;

/// Every way these instructions can refuse.
#[error_code]
pub enum MarketError {
    #[msg("The market id must be 1 to 32 bytes.")]
    BadMarketId,
    #[msg("The three shares must add up to 10,000 basis points.")]
    BadSplit,
    #[msg("The fee is over the most the program allows.")]
    FeeTooHigh,
    #[msg("The close time must be in the future.")]
    BadCloseTime,
    #[msg("The market is closed to bets.")]
    MarketClosed,
    #[msg("The market is not open.")]
    NotOpen,
    #[msg("The market is still open: it has not been resolved or voided.")]
    StillOpen,
    #[msg("The market cannot be resolved before its close time.")]
    TooEarly,
    #[msg("The bet is below the smallest allowed.")]
    BetTooSmall,
    #[msg("There are no fees to sweep.")]
    NothingToSweep,
    #[msg("A number overflowed.")]
    Overflow,
    #[msg("The payment would leave the receiving wallet below the rent-exempt minimum.")]
    RecipientBelowRent,
    #[msg("The market account would fall below its rent-exempt minimum.")]
    VaultBelowRent,
    #[msg("A payment cannot go from an account to itself.")]
    SameAccount,
}
