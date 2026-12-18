//! Making a market, betting, settling it and paying out.
use anchor_lang::prelude::*;
use anchor_lang::system_program::{transfer, Transfer};

use crate::errors::MarketError;
use crate::events::*;
use crate::math;
use crate::state::*;
use crate::util::move_lamports;
use crate::{MAX_MARKET_ID, MIN_BET};

/// Accounts for `create_market`.
#[derive(Accounts)]
#[instruction(market_id: String)]
pub struct CreateMarket<'info> {
    /// The resolver. Only it may make markets.
    #[account(mut, address = config.resolver)]
    pub resolver: Signer<'info>,
    #[account(seeds = [b"config"], bump = config.bump)]
    pub config: Account<'info, Config>,
    /// The market, made here. A second market with the same id fails.
    #[account(
        init, payer = resolver, space = 8 + Market::INIT_SPACE,
        seeds = [b"market", market_id.as_bytes()], bump
    )]
    pub market: Account<'info, Market>,
    pub system_program: Program<'info, System>,
}

/// Opens a market that takes bets until `closes_at`.
pub fn do_create_market(
    ctx: Context<CreateMarket>,
    market_id: String,
    closes_at: i64,
) -> Result<()> {
    require!(
        !market_id.is_empty() && market_id.len() <= MAX_MARKET_ID,
        MarketError::BadMarketId
    );
    require!(
        closes_at > Clock::get()?.unix_timestamp,
        MarketError::BadCloseTime
    );
    let market = &mut ctx.accounts.market;
    market.market_id = market_id.clone();
    market.closes_at = closes_at;
    market.status = Status::Open;
    market.bump = ctx.bumps.market;
    emit!(MarketCreated {
        market_id,
        closes_at
    });
    Ok(())
}

/// Accounts for `bet`.
#[derive(Accounts)]
pub struct Bet<'info> {
    /// The bettor. Pays the bet and the rent for their position.
    #[account(mut)]
    pub bettor: Signer<'info>,
    #[account(seeds = [b"config"], bump = config.bump)]
    pub config: Account<'info, Config>,
    #[account(mut, seeds = [b"market", market.market_id.as_bytes()], bump = market.bump)]
    pub market: Account<'info, Market>,
    /// The bettor's position. Made on their first bet, and added to after that.
    #[account(
        init_if_needed, payer = bettor, space = 8 + Position::INIT_SPACE,
        seeds = [b"position", market.key().as_ref(), bettor.key().as_ref()], bump
    )]
    pub position: Account<'info, Position>,
    pub system_program: Program<'info, System>,
}

/// Bets `amount` lamports on `side`. The fee is taken off the top and kept in the market until
/// someone sweeps it; the rest joins that side's pool. A bettor may bet on both sides.
pub fn do_bet(ctx: Context<Bet>, side: Side, amount: u64) -> Result<()> {
    let market = &mut ctx.accounts.market;
    require!(market.status == Status::Open, MarketError::NotOpen);
    require!(
        Clock::get()?.unix_timestamp < market.closes_at,
        MarketError::MarketClosed
    );
    require!(amount >= MIN_BET, MarketError::BetTooSmall);

    let fee = math::share(amount, ctx.accounts.config.fee_bps);
    // The fee is at most 10% of the bet, so this never underflows.
    let net = amount - fee;

    // Take the SOL first. Everything after only edits numbers.
    transfer(
        CpiContext::new(
            ctx.accounts.system_program.key(),
            Transfer {
                from: ctx.accounts.bettor.to_account_info(),
                to: market.to_account_info(),
            },
        ),
        amount,
    )?;

    let position = &mut ctx.accounts.position;
    position.market = market.key();
    position.owner = ctx.accounts.bettor.key();
    match side {
        Side::Yes => {
            market.yes_pool = market
                .yes_pool
                .checked_add(net)
                .ok_or(MarketError::Overflow)?;
            position.yes = position.yes.checked_add(net).ok_or(MarketError::Overflow)?;
        }
        Side::No => {
            market.no_pool = market
                .no_pool
                .checked_add(net)
                .ok_or(MarketError::Overflow)?;
            position.no = position.no.checked_add(net).ok_or(MarketError::Overflow)?;
        }
    }
    market.fees_accrued = market
        .fees_accrued
        .checked_add(fee)
        .ok_or(MarketError::Overflow)?;
    emit!(BetPlaced {
        market_id: market.market_id.clone(),
        bettor: ctx.accounts.bettor.key(),
        side,
        amount,
        fee
    });
    Ok(())
}

/// Accounts for `resolve` and `void`: the resolver and the market.
#[derive(Accounts)]
pub struct Settle<'info> {
    /// Must be the resolver saved in the config.
    #[account(address = config.resolver)]
    pub resolver: Signer<'info>,
    #[account(seeds = [b"config"], bump = config.bump)]
    pub config: Account<'info, Config>,
    #[account(mut, seeds = [b"market", market.market_id.as_bytes()], bump = market.bump)]
    pub market: Account<'info, Market>,
}

/// Says what happened. Only after the close time. If nobody bet on the winning side there is
/// no one to pay, so the market is voided and everyone gets their stake back.
pub fn do_resolve(ctx: Context<Settle>, outcome: Side) -> Result<()> {
    let market = &mut ctx.accounts.market;
    require!(market.status == Status::Open, MarketError::NotOpen);
    require!(
        Clock::get()?.unix_timestamp >= market.closes_at,
        MarketError::TooEarly
    );
    let winning_pool = match outcome {
        Side::Yes => market.yes_pool,
        Side::No => market.no_pool,
    };
    market.status = match (winning_pool, outcome) {
        (0, _) => Status::Voided,
        (_, Side::Yes) => Status::YesWon,
        (_, Side::No) => Status::NoWon,
    };
    emit!(MarketSettled {
        market_id: market.market_id.clone(),
        outcome: (market.status != Status::Voided).then_some(outcome),
    });
    Ok(())
}

/// Calls the market off, at any time while it is open. Everyone gets their stake back, but the
/// fees already taken are kept: the fee pays for the bet being taken, not for it winning.
pub fn do_void(ctx: Context<Settle>) -> Result<()> {
    let market = &mut ctx.accounts.market;
    require!(market.status == Status::Open, MarketError::NotOpen);
    market.status = Status::Voided;
    emit!(MarketSettled {
        market_id: market.market_id.clone(),
        outcome: None,
    });
    Ok(())
}

/// Accounts for `claim`.
#[derive(Accounts)]
pub struct Claim<'info> {
    /// The bettor. Gets the payout and the rent of their position back.
    #[account(mut)]
    pub owner: Signer<'info>,
    #[account(mut, seeds = [b"market", market.market_id.as_bytes()], bump = market.bump)]
    pub market: Account<'info, Market>,
    /// Closed here, so a position can be paid once. Its rent goes back to the owner.
    #[account(
        mut, close = owner, has_one = owner, has_one = market,
        seeds = [b"position", market.key().as_ref(), owner.key().as_ref()], bump
    )]
    pub position: Account<'info, Position>,
}

/// What a position is owed once the market is settled. A loser is owed 0.
pub fn owed(market: &Market, position: &Position) -> Result<u64> {
    let total = market
        .yes_pool
        .checked_add(market.no_pool)
        .ok_or(MarketError::Overflow)?;
    let (stake, winning_pool) = match market.status {
        Status::Open => return err!(MarketError::StillOpen),
        // Called off: every stake comes back whole.
        Status::Voided => {
            return position
                .yes
                .checked_add(position.no)
                .ok_or_else(|| MarketError::Overflow.into())
        }
        Status::YesWon => (position.yes, market.yes_pool),
        Status::NoWon => (position.no, market.no_pool),
    };
    // A zero stake is owed nothing, even though a won market's pool is never empty.
    if stake == 0 {
        return Ok(0);
    }
    math::payout(stake, winning_pool, total).ok_or_else(|| MarketError::Overflow.into())
}

/// Pays the bettor from the market and closes their position. A loser gets 0 and their rent back.
pub fn do_claim(ctx: Context<Claim>) -> Result<()> {
    let amount = owed(&ctx.accounts.market, &ctx.accounts.position)?;
    let market_info = ctx.accounts.market.to_account_info();
    // The payout comes from the pools, so this holds; check it anyway before moving money.
    let floor = Rent::get()?.minimum_balance(market_info.data_len());
    require!(
        market_info.lamports().saturating_sub(amount) >= floor,
        MarketError::VaultBelowRent
    );
    move_lamports(&market_info, &ctx.accounts.owner.to_account_info(), amount)?;
    emit!(PayoutClaimed {
        market_id: ctx.accounts.market.market_id.clone(),
        bettor: ctx.accounts.owner.key(),
        amount
    });
    Ok(())
}
