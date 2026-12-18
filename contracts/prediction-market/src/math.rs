//! The program's pure arithmetic: no Solana types, no accounts. Property tests hammer it
//! (`tests/props.rs`) and every instruction calls it, so no rule is written twice.

/// Shares are in basis points and add up to this (100%).
pub const BPS_TOTAL: u16 = 10_000;

/// `amount * bps / 10_000`, rounded down. Done in u128, so it cannot overflow for `bps <= 10_000`.
pub fn share(amount: u64, bps: u16) -> u64 {
    (amount as u128 * bps as u128 / BPS_TOTAL as u128) as u64
}

/// True if the three shares add up to exactly 100%. Summed in u32, so it cannot overflow.
pub fn bps_add_up(treasury_bps: u16, solvers_bps: u16, buyback_bps: u16) -> bool {
    treasury_bps as u32 + solvers_bps as u32 + buyback_bps as u32 == BPS_TOTAL as u32
}

/// What each of the three recipients gets when fees are swept, in lamports.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Shares {
    /// The treasury's part. It takes the rounding remainder.
    pub treasury: u64,
    /// The solvers' part.
    pub solvers: u64,
    /// The buyback wallet's part. Exactly 0 when its basis points are 0.
    pub buyback: u64,
}

/// Splits `owed` lamports three ways. The solvers and the buyback wallet get their share rounded
/// down; the treasury gets what is left, so the three always add up to `owed`.
/// `None` only if `solvers_bps + buyback_bps` is over 100%, which a valid split never is.
pub fn split_fees(owed: u64, solvers_bps: u16, buyback_bps: u16) -> Option<Shares> {
    let solvers = share(owed, solvers_bps);
    let buyback = share(owed, buyback_bps);
    let treasury = owed.checked_sub(solvers)?.checked_sub(buyback)?;
    Some(Shares {
        treasury,
        solvers,
        buyback,
    })
}

/// What a winner is paid: their stake's share of the whole pool, rounded down.
/// `stake * total / winning_pool`, in u128. `None` if the winning pool is empty (then there is no
/// winner, and the market is voided instead) or the result does not fit in u64 (it cannot when
/// `stake <= winning_pool <= total`).
pub fn payout(stake: u64, winning_pool: u64, total_pool: u64) -> Option<u64> {
    if winning_pool == 0 {
        return None;
    }
    let paid = stake as u128 * total_pool as u128 / winning_pool as u128;
    u64::try_from(paid).ok()
}
