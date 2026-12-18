//! prediction-market: simple yes/no markets paid in SOL, with a 3% fee on every bet that is split
//! between the treasury, the solvers and a buyback-and-burn wallet.
//!
//! # The flow
//!
//! 1. `init_config` (once): the admin sets the resolver, the fee (300 basis points) and the split.
//! 2. `create_market` (the resolver): opens a market with a close time.
//! 3. `bet` (anyone, before the close): puts SOL on Yes or No. The fee is taken off the top; the
//!    rest joins that side's pool.
//! 4. `resolve` (the resolver, after the close): says which side won. `void` (the resolver, any
//!    time while open) calls the market off.
//! 5. `claim` (each bettor): winners share the whole pool by their stake; a voided market pays
//!    every stake back. A paid position is closed.
//! 6. `sweep_fees` (anyone, any time): pays the fees out by the split.
//!
//! # What this program does not do
//!
//! It does not know what happened. The resolver does, and it can resolve a market wrongly or void
//! it. That is the trust a bettor places in the resolver, so the resolver key belongs behind the
//! same review as solver payouts (docs/answer-protocol.md). There is no price curve and no
//! trading of positions: it is a pari-mutuel pool, where the payout is a share of the final pool.
use anchor_lang::prelude::*;

pub mod errors;
pub mod events;
pub mod instructions;
pub mod math;
pub mod state;
pub mod util;

pub use errors::MarketError;
pub use events::*;
pub use instructions::*;
pub use state::*;

// The development program id. Replace it with a fresh key before a mainnet deploy.
declare_id!("82xJji6aGd26DEXayEjx6GnPosidd64zVD1eSzqujjY");

/// The longest market id, in bytes. A PDA seed is at most 32 bytes.
pub const MAX_MARKET_ID: usize = 32;
/// The smallest bet, in lamports (0.001 SOL). It keeps dust bets and rounding noise out.
pub const MIN_BET: u64 = 1_000_000;
/// The highest fee the admin may set, in basis points (10%). The plan is 300 (3%).
pub const MAX_FEE_BPS: u16 = 1_000;
/// Shares are in basis points and add up to this (100%). Defined in `math`.
pub use math::BPS_TOTAL;

#[program]
pub mod prediction_market {
    use super::*;

    /// Sets up the program once. The caller becomes the admin.
    pub fn init_config(
        ctx: Context<InitConfig>,
        resolver: Pubkey,
        split: FeeSplit,
        fee_bps: u16,
    ) -> Result<()> {
        instructions::do_init_config(ctx, resolver, split, fee_bps)
    }

    /// Changes how fees split. Admin only.
    pub fn set_split(ctx: Context<AdminOnly>, split: FeeSplit) -> Result<()> {
        instructions::do_set_split(ctx, split)
    }

    /// Changes the fee on bets, in basis points. Admin only. Applies to later bets.
    pub fn set_fee(ctx: Context<AdminOnly>, fee_bps: u16) -> Result<()> {
        instructions::do_set_fee(ctx, fee_bps)
    }

    /// Changes the key that makes and resolves markets. Admin only.
    pub fn set_resolver(ctx: Context<AdminOnly>, resolver: Pubkey) -> Result<()> {
        instructions::do_set_resolver(ctx, resolver)
    }

    /// Opens a market that takes bets until `closes_at`. Resolver only.
    pub fn create_market(
        ctx: Context<CreateMarket>,
        market_id: String,
        closes_at: i64,
    ) -> Result<()> {
        instructions::do_create_market(ctx, market_id, closes_at)
    }

    /// Bets SOL on Yes or No while the market is open.
    pub fn bet(ctx: Context<Bet>, side: Side, amount: u64) -> Result<()> {
        instructions::do_bet(ctx, side, amount)
    }

    /// Says which side won. Resolver only, after the close.
    pub fn resolve(ctx: Context<Settle>, outcome: Side) -> Result<()> {
        instructions::do_resolve(ctx, outcome)
    }

    /// Calls the market off. Resolver only, while it is open.
    pub fn void(ctx: Context<Settle>) -> Result<()> {
        instructions::do_void(ctx)
    }

    /// Pays a bettor what they are owed and closes their position.
    pub fn claim(ctx: Context<Claim>) -> Result<()> {
        instructions::do_claim(ctx)
    }

    /// Pays the fees out by the split. Anyone may call it.
    pub fn sweep_fees(ctx: Context<SweepFees>) -> Result<()> {
        instructions::do_sweep_fees(ctx)
    }
}
