//! `sweep_fees`: pays out the fees the market has taken from bets.
use anchor_lang::prelude::*;

use crate::errors::MarketError;
use crate::events::*;
use crate::math;
use crate::state::*;
use crate::util::pay_wallet;

/// Accounts for `sweep_fees`.
#[derive(Accounts)]
pub struct SweepFees<'info> {
    /// Whoever calls it. Anyone may.
    pub caller: Signer<'info>,
    /// The settings, which hold the split.
    #[account(seeds = [b"config"], bump = config.bump)]
    pub config: Account<'info, Config>,
    #[account(mut, seeds = [b"market", market.market_id.as_bytes()], bump = market.bump)]
    pub market: Account<'info, Market>,
    /// CHECK: must be the treasury wallet saved in the config. It is paid plain SOL.
    #[account(mut, address = config.split.treasury_wallet)]
    pub treasury_wallet: UncheckedAccount<'info>,
    /// CHECK: must be the solvers wallet saved in the config. It is paid plain SOL.
    #[account(mut, address = config.split.solvers_wallet)]
    pub solvers_wallet: UncheckedAccount<'info>,
    /// CHECK: must be the buyback wallet saved in the config. It is paid plain SOL.
    #[account(mut, address = config.split.buyback_wallet)]
    pub buyback_wallet: UncheckedAccount<'info>,
}

/// Pays every fee not yet swept, split by the config. Only fees move: the pools stay where they
/// are, so this can run at any time, even before the market is settled.
pub fn do_sweep_fees(ctx: Context<SweepFees>) -> Result<()> {
    let split = ctx.accounts.config.split;
    let market = &mut ctx.accounts.market;
    let owed = market
        .fees_accrued
        .checked_sub(market.fees_swept)
        .ok_or(MarketError::Overflow)?;
    require!(owed > 0, MarketError::NothingToSweep);
    let shares = math::split_fees(owed, split.solvers_bps, split.buyback_bps)
        .ok_or(MarketError::Overflow)?;

    // Record the sweep before paying, then pay. A failed payment undoes the whole call.
    market.fees_swept = market.fees_accrued;
    let from = market.to_account_info();
    pay_wallet(
        &from,
        &ctx.accounts.treasury_wallet.to_account_info(),
        shares.treasury,
    )?;
    pay_wallet(
        &from,
        &ctx.accounts.solvers_wallet.to_account_info(),
        shares.solvers,
    )?;
    pay_wallet(
        &from,
        &ctx.accounts.buyback_wallet.to_account_info(),
        shares.buyback,
    )?;
    emit!(FeesSwept {
        market_id: market.market_id.clone(),
        swept: owed,
        to_treasury: shares.treasury,
        to_solvers: shares.solvers,
        to_buyback: shares.buyback,
    });
    Ok(())
}
