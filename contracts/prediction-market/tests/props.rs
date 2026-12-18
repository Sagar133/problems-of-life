//! Property tests for the pure maths: the fee, the three-way split and the payout. No chain.
//! Run: `cargo test -p prediction-market --test props`.
use prediction_market::math::{bps_add_up, payout, share, split_fees, BPS_TOTAL};
use proptest::prelude::*;

proptest! {
    /// A share is never more than the amount, and 100% is the whole amount.
    #[test]
    fn a_share_is_at_most_the_amount(amount in any::<u64>(), bps in 0u16..=BPS_TOTAL) {
        prop_assert!(share(amount, bps) <= amount);
        prop_assert_eq!(share(amount, BPS_TOTAL), amount);
        prop_assert_eq!(share(amount, 0), 0);
    }

    /// The three parts always add up to what was swept, whatever the split.
    #[test]
    fn the_three_parts_add_up(owed in any::<u64>(), a in 0u16..=BPS_TOTAL, b in 0u16..=BPS_TOTAL) {
        prop_assume!(a as u32 + b as u32 <= BPS_TOTAL as u32);
        let s = split_fees(owed, a, b).unwrap();
        prop_assert_eq!(s.treasury as u128 + s.solvers as u128 + s.buyback as u128, owed as u128);
        if b == 0 { prop_assert_eq!(s.buyback, 0); }
    }

    /// A split over 100% is refused, never wrapped around.
    #[test]
    fn a_split_over_one_hundred_percent_is_refused(owed in 1_000u64.., a in 5_001u16..=BPS_TOTAL, b in 5_001u16..=BPS_TOTAL) {
        prop_assert!(split_fees(owed, a, b).is_none());
    }

    /// Whatever the pools, the winners together are paid no more than the pool holds.
    #[test]
    fn winners_are_never_paid_more_than_the_pool(
        stakes in prop::collection::vec(1u64..1_000_000_000_000, 1..20),
        losing in 0u64..1_000_000_000_000_000,
    ) {
        let winning: u64 = stakes.iter().sum();
        let total = winning + losing;
        let paid: u128 = stakes.iter().map(|s| payout(*s, winning, total).unwrap() as u128).sum();
        prop_assert!(paid <= total as u128);
        // Rounding loses less than one lamport per winner.
        prop_assert!(total as u128 - paid < stakes.len() as u128);
    }

    /// Winning is never worse than getting the stake back, and a bigger stake never pays less.
    #[test]
    fn a_win_pays_at_least_the_stake(stake in 1u64..u32::MAX as u64, rest in 0u64..u32::MAX as u64, losing in 0u64..u64::MAX / 4) {
        let winning = stake + rest;
        let total = winning + losing;
        let p = payout(stake, winning, total).unwrap();
        prop_assert!(p >= stake);
        if stake > 1 {
            prop_assert!(payout(stake - 1, winning, total).unwrap() <= p);
        }
    }

    /// An empty winning pool has no payout.
    #[test]
    fn an_empty_winning_pool_pays_nothing(stake in any::<u64>(), total in any::<u64>()) {
        prop_assert!(payout(stake, 0, total).is_none());
    }

    #[test]
    fn bps_add_up_means_exactly_one_hundred_percent(a in any::<u16>(), b in any::<u16>(), c in any::<u16>()) {
        prop_assert_eq!(bps_add_up(a, b, c), a as u32 + b as u32 + c as u32 == 10_000);
    }
}
