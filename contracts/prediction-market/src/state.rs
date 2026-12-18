//! The accounts this program stores.
use anchor_lang::prelude::*;

use crate::errors::MarketError;

/// Which side of a market. Yes means the event happened.
#[derive(AnchorSerialize, AnchorDeserialize, InitSpace, Clone, Copy, Debug, PartialEq, Eq)]
pub enum Side {
    Yes,
    No,
}

/// Where swept fees go. The three shares are in basis points and add up to 10,000 (100%). The
/// same shape as the token launchpad's split: 40% treasury, 50% solvers, 10% buyback and burn.
#[derive(AnchorSerialize, AnchorDeserialize, InitSpace, Clone, Copy, Debug, PartialEq, Eq)]
pub struct FeeSplit {
    /// Gets the treasury's share, and the rounding remainder. Plain SOL.
    pub treasury_wallet: Pubkey,
    /// Gets the solvers' share. A plain wallet for now; the plan is to feed the problem's
    /// solver payouts (see `problem-token`'s distribution account).
    pub solvers_wallet: Pubkey,
    /// Gets the buyback-and-burn share. A plain wallet until a contract does the buying.
    pub buyback_wallet: Pubkey,
    pub treasury_bps: u16,
    pub solvers_bps: u16,
    pub buyback_bps: u16,
}

impl FeeSplit {
    /// The shares must add up to exactly 100%, or fees would be lost or over-paid.
    pub fn validate(&self) -> Result<()> {
        require!(
            crate::math::bps_add_up(self.treasury_bps, self.solvers_bps, self.buyback_bps),
            MarketError::BadSplit
        );
        Ok(())
    }
}

/// Program-wide settings. One account, at the PDA `["config"]`.
#[account]
#[derive(InitSpace)]
pub struct Config {
    /// May change the fee, the split and the resolver.
    pub admin: Pubkey,
    /// Makes markets, resolves them and voids them. This is the trust the program rests on: the
    /// resolver decides what happened. Put it behind the same review as solver payouts.
    pub resolver: Pubkey,
    /// Where swept fees go.
    pub split: FeeSplit,
    /// The fee taken from every bet, in basis points (300 is 3%).
    pub fee_bps: u16,
    /// The PDA bump.
    pub bump: u8,
}

/// Where a market stands.
#[derive(AnchorSerialize, AnchorDeserialize, InitSpace, Clone, Copy, Debug, PartialEq, Eq)]
pub enum Status {
    /// Taking bets until `closes_at`.
    Open,
    /// Over. Yes won: Yes bettors share the whole pool.
    YesWon,
    /// Over. No won: No bettors share the whole pool.
    NoWon,
    /// Called off, or nobody bet on the winning side. Everyone gets their stake back.
    Voided,
}

/// One market. One account per market, at `["market", market_id]`. It also holds the SOL: its
/// lamports are its rent, plus both pools, plus fees not yet swept.
#[account]
#[derive(InitSpace)]
pub struct Market {
    /// The market's id, as the site names it. It may be a problem's id. At most 32 bytes.
    #[max_len(32)]
    pub market_id: String,
    /// When betting stops, as a Unix time in seconds.
    pub closes_at: i64,
    pub status: Status,
    /// SOL bet on Yes, after the fee, in lamports.
    pub yes_pool: u64,
    /// SOL bet on No, after the fee, in lamports.
    pub no_pool: u64,
    /// Every fee taken from bets so far.
    pub fees_accrued: u64,
    /// How much of `fees_accrued` has been swept out.
    pub fees_swept: u64,
    /// The PDA bump.
    pub bump: u8,
}

/// What one wallet has bet on one market. At `["position", market, owner]`. Closed on payout.
#[account]
#[derive(InitSpace)]
pub struct Position {
    pub market: Pubkey,
    pub owner: Pubkey,
    /// Their SOL on Yes, after the fee.
    pub yes: u64,
    /// Their SOL on No, after the fee.
    pub no: u64,
}
