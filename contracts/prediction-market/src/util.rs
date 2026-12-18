//! Small helpers: moving lamports out of the market account. The share maths is in `math`.
use anchor_lang::prelude::*;

use crate::errors::MarketError;

/// Moves `amount` lamports from `from` to `to` by editing both balances. Only the program that
/// owns `from` may take lamports out of it, so this is used on the market account, which this
/// program owns. Anyone's account may be credited. Does nothing for zero.
pub fn move_lamports(from: &AccountInfo, to: &AccountInfo, amount: u64) -> Result<()> {
    if amount == 0 {
        return Ok(());
    }
    // Both new balances come from the old ones, so a move from an account to itself would credit
    // it and never debit it. Refuse it by name.
    require!(from.key != to.key, MarketError::SameAccount);
    let new_from = from
        .lamports()
        .checked_sub(amount)
        .ok_or(MarketError::Overflow)?;
    let new_to = to
        .lamports()
        .checked_add(amount)
        .ok_or(MarketError::Overflow)?;
    **from.try_borrow_mut_lamports()? = new_from;
    **to.try_borrow_mut_lamports()? = new_to;
    Ok(())
}

/// Like `move_lamports`, for a wallet: refuses a payment that would leave the wallet with less
/// than the rent-exempt minimum, because the runtime would reject the whole transaction anyway.
/// It also refuses to take the market account below its own rent-exempt minimum.
pub fn pay_wallet(from: &AccountInfo, wallet: &AccountInfo, amount: u64) -> Result<()> {
    if amount == 0 {
        return Ok(());
    }
    let rent = Rent::get()?;
    require!(
        wallet.lamports().saturating_add(amount) >= rent.minimum_balance(wallet.data_len()),
        MarketError::RecipientBelowRent
    );
    require!(
        from.lamports().saturating_sub(amount) >= rent.minimum_balance(from.data_len()),
        MarketError::VaultBelowRent
    );
    move_lamports(from, wallet, amount)
}
