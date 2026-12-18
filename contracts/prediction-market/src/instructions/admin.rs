//! Admin instructions: set up the program, and change its settings later.
use anchor_lang::prelude::*;

use crate::errors::MarketError;
use crate::state::*;
use crate::MAX_FEE_BPS;

/// Accounts for `init_config`.
#[derive(Accounts)]
pub struct InitConfig<'info> {
    /// The admin. Pays for the config account, and becomes its admin.
    #[account(mut)]
    pub admin: Signer<'info>,
    /// The config account, made here. Making it twice fails, so this runs once.
    #[account(init, payer = admin, space = 8 + Config::INIT_SPACE, seeds = [b"config"], bump)]
    pub config: Account<'info, Config>,
    pub system_program: Program<'info, System>,
}

/// Accounts for the admin-only changes.
#[derive(Accounts)]
pub struct AdminOnly<'info> {
    /// Must be the admin saved in the config.
    pub admin: Signer<'info>,
    /// The config account to change.
    #[account(mut, seeds = [b"config"], bump = config.bump, has_one = admin)]
    pub config: Account<'info, Config>,
}

/// Sets up the program once. The caller becomes the admin. `fee_bps` is the fee on every bet
/// (300 is 3%). The admin can change all three settings later.
pub fn do_init_config(
    ctx: Context<InitConfig>,
    resolver: Pubkey,
    split: FeeSplit,
    fee_bps: u16,
) -> Result<()> {
    split.validate()?;
    require!(fee_bps <= MAX_FEE_BPS, MarketError::FeeTooHigh);
    let config = &mut ctx.accounts.config;
    config.admin = ctx.accounts.admin.key();
    config.resolver = resolver;
    config.split = split;
    config.fee_bps = fee_bps;
    config.bump = ctx.bumps.config;
    Ok(())
}

/// Changes how fees split. Admin only. It applies to fees swept from now on, including fees
/// already waiting in a market.
pub fn do_set_split(ctx: Context<AdminOnly>, split: FeeSplit) -> Result<()> {
    split.validate()?;
    ctx.accounts.config.split = split;
    Ok(())
}

/// Changes the fee on bets. Admin only. It applies to bets placed from now on.
pub fn do_set_fee(ctx: Context<AdminOnly>, fee_bps: u16) -> Result<()> {
    require!(fee_bps <= MAX_FEE_BPS, MarketError::FeeTooHigh);
    ctx.accounts.config.fee_bps = fee_bps;
    Ok(())
}

/// Changes the key that makes and resolves markets. Admin only.
pub fn do_set_resolver(ctx: Context<AdminOnly>, resolver: Pubkey) -> Result<()> {
    ctx.accounts.config.resolver = resolver;
    Ok(())
}
