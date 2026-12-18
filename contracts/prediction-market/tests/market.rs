//! The program in LiteSVM: every instruction, and the ways each one must refuse.
//!
//! It needs only this program's `.so`: `cargo build-sbf` makes it at `target/deploy/`, or set
//! `PREDICTION_MARKET_SO`. Without it the tests fail; `POL_SKIP_CHAIN_TESTS=1` skips on purpose.
use anchor_lang::{prelude::Pubkey, InstructionData, ToAccountMetas};
use litesvm::LiteSVM;
use prediction_market::{accounts, instruction, FeeSplit, Side, MIN_BET};
use solana_keypair::Keypair;
use solana_message::Message;
use solana_signer::Signer;
use solana_transaction::Transaction;

type Ix = anchor_lang::solana_program::instruction::Instruction;

const SOL: u64 = 1_000_000_000;

/// The chain plus the people in it.
struct World {
    svm: LiteSVM,
    /// Pays every transaction fee, and is the admin.
    payer: Keypair,
    resolver: Keypair,
    split: FeeSplit,
}

fn pk(k: &Keypair) -> Pubkey {
    Pubkey::new_from_array(k.pubkey().to_bytes())
}

fn config_key() -> Pubkey {
    Pubkey::find_program_address(&[b"config"], &prediction_market::ID).0
}

fn market_key(id: &str) -> Pubkey {
    Pubkey::find_program_address(&[b"market", id.as_bytes()], &prediction_market::ID).0
}

fn position_key(market: Pubkey, owner: Pubkey) -> Pubkey {
    Pubkey::find_program_address(
        &[b"position", market.as_ref(), owner.as_ref()],
        &prediction_market::ID,
    )
    .0
}

/// A fresh chain with the program loaded, the config set to 3% and a 40/50/10 split.
fn world() -> Option<World> {
    let built = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../target/deploy/prediction_market.so"
    );
    let so =
        std::path::PathBuf::from(std::env::var("PREDICTION_MARKET_SO").unwrap_or(built.into()));
    if !so.exists() {
        assert!(
            std::env::var("POL_SKIP_CHAIN_TESTS").is_ok(),
            "missing {so:?}: run `cargo build-sbf`, or set POL_SKIP_CHAIN_TESTS=1"
        );
        return None;
    }
    let mut svm = LiteSVM::new();
    svm.add_program_from_file(prediction_market::ID.to_bytes(), so)
        .unwrap();
    let payer = Keypair::new();
    svm.airdrop(&payer.pubkey(), 100 * SOL).unwrap();
    let resolver = Keypair::new();
    svm.airdrop(&resolver.pubkey(), 10 * SOL).unwrap();
    // Each fee wallet starts with some SOL so a small share keeps it rent-exempt.
    let wallet = |svm: &mut LiteSVM| {
        let k = Keypair::new();
        svm.airdrop(&k.pubkey(), SOL).unwrap();
        pk(&k)
    };
    let split = FeeSplit {
        treasury_wallet: wallet(&mut svm),
        solvers_wallet: wallet(&mut svm),
        buyback_wallet: wallet(&mut svm),
        treasury_bps: 4_000,
        solvers_bps: 5_000,
        buyback_bps: 1_000,
    };
    let mut w = World {
        svm,
        payer,
        resolver,
        split,
    };
    let ix = Ix {
        program_id: prediction_market::ID,
        accounts: accounts::InitConfig {
            admin: pk(&w.payer),
            config: config_key(),
            system_program: anchor_lang::system_program::ID,
        }
        .to_account_metas(None),
        data: instruction::InitConfig {
            resolver: pk(&w.resolver),
            split,
            fee_bps: 300,
        }
        .data(),
    };
    send(&mut w, &[ix], &[]).expect("init_config");
    Some(w)
}

/// Sends one transaction paid by the payer, plus any extra signers. The error holds the logs.
fn send(w: &mut World, ixs: &[Ix], extra: &[&Keypair]) -> Result<(), String> {
    let ixs: Vec<solana_transaction::Instruction> = ixs
        .iter()
        .map(|i| solana_transaction::Instruction {
            program_id: i.program_id.to_bytes().into(),
            accounts: i
                .accounts
                .iter()
                .map(|a| solana_transaction::AccountMeta {
                    pubkey: a.pubkey.to_bytes().into(),
                    is_signer: a.is_signer,
                    is_writable: a.is_writable,
                })
                .collect(),
            data: i.data.clone(),
        })
        .collect();
    let msg = Message::new(&ixs, Some(&w.payer.pubkey()));
    let mut signers: Vec<&dyn Signer> = vec![&w.payer];
    signers.extend(extra.iter().map(|k| *k as &dyn Signer));
    let tx = Transaction::new(&signers, msg, w.svm.latest_blockhash());
    w.svm
        .send_transaction(tx)
        .map(|_| ())
        .map_err(|e| format!("{:?}\n{}", e.err, e.meta.logs.join("\n")))?;
    // A new blockhash, so two identical transactions in a row are not "already processed".
    w.svm.expire_blockhash();
    Ok(())
}

fn lamports(w: &World, k: Pubkey) -> u64 {
    w.svm.get_balance(&k.to_bytes().into()).unwrap_or(0)
}

/// The chain's clock, in seconds.
fn now(w: &World) -> i64 {
    w.svm.get_sysvar::<solana_clock::Clock>().unix_timestamp
}

fn set_time(w: &mut World, t: i64) {
    let mut c = w.svm.get_sysvar::<solana_clock::Clock>();
    c.unix_timestamp = t;
    w.svm.set_sysvar(&c);
}

fn create(w: &mut World, id: &str, closes_at: i64) -> Result<(), String> {
    let ix = Ix {
        program_id: prediction_market::ID,
        accounts: accounts::CreateMarket {
            resolver: pk(&w.resolver),
            config: config_key(),
            market: market_key(id),
            system_program: anchor_lang::system_program::ID,
        }
        .to_account_metas(None),
        data: instruction::CreateMarket {
            market_id: id.into(),
            closes_at,
        }
        .data(),
    };
    let r = Keypair::try_from(&w.resolver.to_bytes()[..]).unwrap();
    send(w, &[ix], &[&r])
}

fn bet(w: &mut World, id: &str, who: &Keypair, side: Side, amount: u64) -> Result<(), String> {
    let market = market_key(id);
    let ix = Ix {
        program_id: prediction_market::ID,
        accounts: accounts::Bet {
            bettor: pk(who),
            config: config_key(),
            market,
            position: position_key(market, pk(who)),
            system_program: anchor_lang::system_program::ID,
        }
        .to_account_metas(None),
        data: instruction::Bet { side, amount }.data(),
    };
    send(w, &[ix], &[who])
}

fn settle(w: &mut World, id: &str, who: &Keypair, outcome: Option<Side>) -> Result<(), String> {
    let accts = accounts::Settle {
        resolver: pk(who),
        config: config_key(),
        market: market_key(id),
    }
    .to_account_metas(None);
    let data = match outcome {
        Some(o) => instruction::Resolve { outcome: o }.data(),
        None => instruction::Void {}.data(),
    };
    let ix = Ix {
        program_id: prediction_market::ID,
        accounts: accts,
        data,
    };
    send(w, &[ix], &[who])
}

fn claim(w: &mut World, id: &str, who: &Keypair) -> Result<(), String> {
    let market = market_key(id);
    let ix = Ix {
        program_id: prediction_market::ID,
        accounts: accounts::Claim {
            owner: pk(who),
            market,
            position: position_key(market, pk(who)),
        }
        .to_account_metas(None),
        data: instruction::Claim {}.data(),
    };
    send(w, &[ix], &[who])
}

fn sweep(w: &mut World, id: &str) -> Result<(), String> {
    let ix = Ix {
        program_id: prediction_market::ID,
        accounts: accounts::SweepFees {
            caller: pk(&w.payer),
            config: config_key(),
            market: market_key(id),
            treasury_wallet: w.split.treasury_wallet,
            solvers_wallet: w.split.solvers_wallet,
            buyback_wallet: w.split.buyback_wallet,
        }
        .to_account_metas(None),
        data: instruction::SweepFees {}.data(),
    };
    send(w, &[ix], &[])
}

/// A funded person.
fn person(w: &mut World) -> Keypair {
    let k = Keypair::new();
    w.svm.airdrop(&k.pubkey(), 20 * SOL).unwrap();
    k
}

/// Reads the market account.
fn read_market(w: &World, id: &str) -> prediction_market::Market {
    use anchor_lang::AccountDeserialize;
    let a = w
        .svm
        .get_account(&market_key(id).to_bytes().into())
        .unwrap();
    prediction_market::Market::try_deserialize(&mut &a.data[..]).unwrap()
}

#[test]
fn a_bet_pays_three_percent_and_the_rest_joins_the_pool() {
    let Some(mut w) = world() else { return };
    let t = now(&w);
    create(&mut w, "m1", t + 1_000).unwrap();
    let alice = person(&mut w);
    bet(&mut w, "m1", &alice, Side::Yes, SOL).unwrap();
    let m = read_market(&w, "m1");
    assert_eq!(m.fees_accrued, 30_000_000, "3% of 1 SOL");
    assert_eq!(m.yes_pool, 970_000_000);
    assert_eq!(m.no_pool, 0);
}

#[test]
fn winners_share_the_whole_pool_by_stake() {
    let Some(mut w) = world() else { return };
    let t = now(&w);
    create(&mut w, "m2", t + 1_000).unwrap();
    let (a, b, c) = (person(&mut w), person(&mut w), person(&mut w));
    bet(&mut w, "m2", &a, Side::Yes, SOL).unwrap(); // net 0.97
    bet(&mut w, "m2", &b, Side::Yes, 3 * SOL).unwrap(); // net 2.91
    bet(&mut w, "m2", &c, Side::No, 4 * SOL).unwrap(); // net 3.88
    set_time(&mut w, t + 1_001);
    let r = Keypair::try_from(&w.resolver.to_bytes()[..]).unwrap();
    settle(&mut w, "m2", &r, Some(Side::Yes)).unwrap();

    let before_a = lamports(&w, pk(&a));
    claim(&mut w, "m2", &a).unwrap();
    let got_a = lamports(&w, pk(&a)) - before_a;
    // 0.97 of 3.88 winning stake, out of 7.76 total: exactly 1.94 SOL, plus the position rent back.
    let rent = w.svm.minimum_balance_for_rent_exemption(
        8 + <prediction_market::Position as anchor_lang::Space>::INIT_SPACE,
    );
    assert_eq!(
        got_a,
        1_940_000_000 + rent,
        "the payout and the position rent"
    );
    claim(&mut w, "m2", &b).unwrap();
    // A loser can claim to get their rent back, and gets no SOL from the pool.
    let before_c = lamports(&w, pk(&c));
    claim(&mut w, "m2", &c).unwrap();
    assert_eq!(lamports(&w, pk(&c)) - before_c, rent);
    // What is left is the rent, the unswept fees and rounding dust.
    let m = lamports(&w, market_key("m2"));
    let floor = w.svm.minimum_balance_for_rent_exemption(
        8 + <prediction_market::Market as anchor_lang::Space>::INIT_SPACE,
    );
    assert!(m >= floor + read_market(&w, "m2").fees_accrued);
}

#[test]
fn a_position_is_paid_once() {
    let Some(mut w) = world() else { return };
    let t = now(&w);
    create(&mut w, "m3", t + 10).unwrap();
    let a = person(&mut w);
    let b = person(&mut w);
    bet(&mut w, "m3", &a, Side::Yes, SOL).unwrap();
    bet(&mut w, "m3", &b, Side::No, SOL).unwrap();
    set_time(&mut w, t + 11);
    let r = Keypair::try_from(&w.resolver.to_bytes()[..]).unwrap();
    settle(&mut w, "m3", &r, Some(Side::Yes)).unwrap();
    claim(&mut w, "m3", &a).unwrap();
    assert!(
        claim(&mut w, "m3", &a).is_err(),
        "the position is closed, so a second claim fails"
    );
}

#[test]
fn nobody_can_bet_after_the_close_or_below_the_minimum() {
    let Some(mut w) = world() else { return };
    let t = now(&w);
    create(&mut w, "m4", t + 10).unwrap();
    let a = person(&mut w);
    let e = bet(&mut w, "m4", &a, Side::Yes, MIN_BET - 1).unwrap_err();
    assert!(e.contains("BetTooSmall"), "{e}");
    bet(&mut w, "m4", &a, Side::Yes, MIN_BET).unwrap();
    set_time(&mut w, t + 10);
    let e = bet(&mut w, "m4", &a, Side::No, SOL).unwrap_err();
    assert!(e.contains("MarketClosed"), "{e}");
}

#[test]
fn only_the_resolver_resolves_and_not_before_the_close() {
    let Some(mut w) = world() else { return };
    let t = now(&w);
    create(&mut w, "m5", t + 100).unwrap();
    let a = person(&mut w);
    bet(&mut w, "m5", &a, Side::Yes, SOL).unwrap();
    // Not the resolver.
    let e = settle(&mut w, "m5", &a, Some(Side::Yes)).unwrap_err();
    assert!(e.contains("ConstraintAddress"), "{e}");
    // The resolver, too early.
    let r = Keypair::try_from(&w.resolver.to_bytes()[..]).unwrap();
    let e = settle(&mut w, "m5", &r, Some(Side::Yes)).unwrap_err();
    assert!(e.contains("TooEarly"), "{e}");
    // Nobody else may make a market either.
    let mut other = Keypair::new();
    w.svm.airdrop(&other.pubkey(), SOL).unwrap();
    std::mem::swap(&mut w.resolver, &mut other);
    let e = create(&mut w, "m5b", t + 100).unwrap_err();
    assert!(e.contains("ConstraintAddress"), "{e}");
}

#[test]
fn a_market_nobody_won_is_voided_and_pays_every_stake_back() {
    let Some(mut w) = world() else { return };
    let t = now(&w);
    create(&mut w, "m6", t + 10).unwrap();
    let a = person(&mut w);
    bet(&mut w, "m6", &a, Side::No, SOL).unwrap();
    set_time(&mut w, t + 10);
    let r = Keypair::try_from(&w.resolver.to_bytes()[..]).unwrap();
    // Yes wins, but nobody bet Yes: the market is voided.
    settle(&mut w, "m6", &r, Some(Side::Yes)).unwrap();
    assert_eq!(
        read_market(&w, "m6").status,
        prediction_market::Status::Voided
    );
    let before = lamports(&w, pk(&a));
    claim(&mut w, "m6", &a).unwrap();
    assert!(
        lamports(&w, pk(&a)) > before + 970_000_000,
        "stake back, less the fee already taken"
    );
}

#[test]
fn the_resolver_can_void_an_open_market() {
    let Some(mut w) = world() else { return };
    let t = now(&w);
    create(&mut w, "m7", t + 1_000).unwrap();
    let a = person(&mut w);
    let b = person(&mut w);
    bet(&mut w, "m7", &a, Side::Yes, SOL).unwrap();
    bet(&mut w, "m7", &b, Side::No, 2 * SOL).unwrap();
    let r = Keypair::try_from(&w.resolver.to_bytes()[..]).unwrap();
    settle(&mut w, "m7", &r, None).unwrap();
    let (ba, bb) = (lamports(&w, pk(&a)), lamports(&w, pk(&b)));
    claim(&mut w, "m7", &a).unwrap();
    claim(&mut w, "m7", &b).unwrap();
    assert!(lamports(&w, pk(&a)) >= ba + 970_000_000);
    assert!(lamports(&w, pk(&b)) >= bb + 1_940_000_000);
    // And it cannot be resolved after that.
    assert!(settle(&mut w, "m7", &r, None).is_err());
}

#[test]
fn nothing_is_paid_while_the_market_is_open() {
    let Some(mut w) = world() else { return };
    let t = now(&w);
    create(&mut w, "m8", t + 1_000).unwrap();
    let a = person(&mut w);
    bet(&mut w, "m8", &a, Side::Yes, SOL).unwrap();
    let e = claim(&mut w, "m8", &a).unwrap_err();
    assert!(e.contains("StillOpen"), "{e}");
}

#[test]
fn fees_split_forty_fifty_ten_and_the_treasury_takes_the_remainder() {
    let Some(mut w) = world() else { return };
    let t = now(&w);
    create(&mut w, "m9", t + 1_000).unwrap();
    let a = person(&mut w);
    // 1.000000001 SOL: the fee is not a round number, so there is a remainder.
    bet(&mut w, "m9", &a, Side::Yes, SOL + 1).unwrap();
    let fee = read_market(&w, "m9").fees_accrued;
    assert_eq!(fee, (SOL + 1) * 300 / 10_000);
    let (t0, s0, b0) = (
        lamports(&w, w.split.treasury_wallet),
        lamports(&w, w.split.solvers_wallet),
        lamports(&w, w.split.buyback_wallet),
    );
    sweep(&mut w, "m9").unwrap();
    let t1 = lamports(&w, w.split.treasury_wallet) - t0;
    let s1 = lamports(&w, w.split.solvers_wallet) - s0;
    let b1 = lamports(&w, w.split.buyback_wallet) - b0;
    assert_eq!(s1, fee * 5_000 / 10_000);
    assert_eq!(b1, fee * 1_000 / 10_000);
    assert_eq!(t1 + s1 + b1, fee, "the three add up to the fee");
    assert_eq!(read_market(&w, "m9").fees_swept, fee);
    // Nothing left to sweep.
    let e = sweep(&mut w, "m9").unwrap_err();
    assert!(e.contains("NothingToSweep"), "{e}");
    // Sweeping did not touch the pool: the bettor's stake is still all there.
    assert!(lamports(&w, market_key("m9")) >= read_market(&w, "m9").yes_pool);
}

#[test]
fn a_sweep_never_dips_into_the_pools() {
    let Some(mut w) = world() else { return };
    let t = now(&w);
    create(&mut w, "m10", t + 10).unwrap();
    let (a, b) = (person(&mut w), person(&mut w));
    bet(&mut w, "m10", &a, Side::Yes, SOL).unwrap();
    bet(&mut w, "m10", &b, Side::No, SOL).unwrap();
    sweep(&mut w, "m10").unwrap();
    set_time(&mut w, t + 10);
    let r = Keypair::try_from(&w.resolver.to_bytes()[..]).unwrap();
    settle(&mut w, "m10", &r, Some(Side::No)).unwrap();
    // The winner is still paid in full after the fees left.
    let before = lamports(&w, pk(&b));
    claim(&mut w, "m10", &b).unwrap();
    assert!(lamports(&w, pk(&b)) > before + 1_940_000_000 - 10_000_000);
}

#[test]
fn a_fee_wallet_that_is_the_market_is_refused_by_name() {
    let Some(mut w) = world() else { return };
    let t = now(&w);
    create(&mut w, "m11", t + 1_000).unwrap();
    let a = person(&mut w);
    bet(&mut w, "m11", &a, Side::Yes, SOL).unwrap();
    // Point the treasury at the market account itself.
    let ix = Ix {
        program_id: prediction_market::ID,
        accounts: accounts::AdminOnly {
            admin: pk(&w.payer),
            config: config_key(),
        }
        .to_account_metas(None),
        data: instruction::SetSplit {
            split: FeeSplit {
                treasury_wallet: market_key("m11"),
                ..w.split
            },
        }
        .data(),
    };
    send(&mut w, &[ix], &[]).unwrap();
    w.split.treasury_wallet = market_key("m11");
    let e = sweep(&mut w, "m11").unwrap_err();
    assert!(e.contains("SameAccount"), "{e}");
}

#[test]
fn the_admin_settings_are_checked() {
    let Some(mut w) = world() else { return };
    // An admin-only call, signed (or not) by `signer`.
    fn admin_ix(data: Vec<u8>, signer: Pubkey) -> Ix {
        Ix {
            program_id: prediction_market::ID,
            accounts: accounts::AdminOnly {
                admin: signer,
                config: config_key(),
            }
            .to_account_metas(None),
            data,
        }
    }
    let admin = pk(&w.payer);
    // A split that does not add up, and a fee over the cap.
    let bad = FeeSplit {
        treasury_bps: 1,
        ..w.split
    };
    let ix = admin_ix(instruction::SetSplit { split: bad }.data(), admin);
    let e = send(&mut w, &[ix], &[]).unwrap_err();
    assert!(e.contains("BadSplit"), "{e}");
    let ix = admin_ix(instruction::SetFee { fee_bps: 1_001 }.data(), admin);
    let e = send(&mut w, &[ix], &[]).unwrap_err();
    assert!(e.contains("FeeTooHigh"), "{e}");
    // A stranger cannot change anything.
    let stranger = person(&mut w);
    let ix = admin_ix(instruction::SetFee { fee_bps: 100 }.data(), pk(&stranger));
    assert!(send(&mut w, &[ix], &[&stranger]).is_err());
    // The admin can change the fee, and later bets use it.
    let ix = admin_ix(instruction::SetFee { fee_bps: 100 }.data(), admin);
    send(&mut w, &[ix], &[]).unwrap();
    let t = now(&w);
    create(&mut w, "m12", t + 1_000).unwrap();
    bet(&mut w, "m12", &stranger, Side::Yes, SOL).unwrap();
    assert_eq!(read_market(&w, "m12").fees_accrued, 10_000_000, "1% now");
}

#[test]
fn a_market_id_can_be_used_once() {
    let Some(mut w) = world() else { return };
    let t = now(&w);
    create(&mut w, "same", t + 100).unwrap();
    let e = create(&mut w, "same", t + 100).unwrap_err();
    assert!(e.contains("already in use"), "{e}");
    let e = create(&mut w, "", t + 100).unwrap_err();
    assert!(!e.is_empty());
    let e = create(&mut w, "late", t - 1).unwrap_err();
    assert!(e.contains("BadCloseTime"), "{e}");
}
