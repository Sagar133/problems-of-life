//! Events the program logs. Indexers and the backend read these.
use anchor_lang::prelude::*;

use crate::state::Side;

/// Logged when a market is made.
#[event]
pub struct MarketCreated {
    pub market_id: String,
    pub closes_at: i64,
}

/// Logged when a bet is placed.
#[event]
pub struct BetPlaced {
    pub market_id: String,
    pub bettor: Pubkey,
    pub side: Side,
    /// What the bettor paid, in lamports.
    pub amount: u64,
    /// The part that went to fees.
    pub fee: u64,
}

/// Logged when a market is resolved. `outcome` is `None` if it was voided.
#[event]
pub struct MarketSettled {
    pub market_id: String,
    pub outcome: Option<Side>,
}

/// Logged when a bettor takes their payout (0 for a loser).
#[event]
pub struct PayoutClaimed {
    pub market_id: String,
    pub bettor: Pubkey,
    pub amount: u64,
}

/// Logged when fees are swept and split.
#[event]
pub struct FeesSwept {
    pub market_id: String,
    pub swept: u64,
    pub to_treasury: u64,
    pub to_solvers: u64,
    pub to_buyback: u64,
}
