"""
Phase 4 — Layer 1: BSA Rule Engine
=====================================
Applies Bank Secrecy Act-style rules to each transaction.
Returns a list of string flags for every transaction that
matches one or more rules.

Why rules first, ML second?
    Rules are explainable and auditable — a regulator can read
    them. ML catches what rules miss. Together they reduce both
    false negatives (missed fraud) and false positives (wasted
    analyst time).

BSA Rules implemented:
    R01 — Structuring:       3+ sub-$3,000 transfers summing > $10k in 24hrs
    R02 — Large cash:        Single cash transaction >= $10,000
    R03 — Rapid in-out:      Funds received and sent out within 2hrs at 95%+
    R04 — Round numbers:     Exact round-number amounts above $1,000
    R05 — Cross-currency:    Payment currency differs from receiving currency
    R06 — High velocity:     Account makes 100+ transactions in 1 hour
    R07 — High-risk currency: Privacy coins (Bitcoin, Monero, Zcash)

Functions:
    RuleEngine.__init__()        — loads data, sets thresholds
    RuleEngine.run_all_rules()   — runs all rules, returns flagged df
    _rule_structuring()          — R01
    _rule_large_cash()           — R02
    _rule_rapid_inout()          — R03
    _rule_round_numbers()        — R04
    _rule_cross_currency()       — R05
    _rule_high_velocity()        — R06
    _rule_high_risk_currency()   — R07
    _combine_flags()             — merges all rule results per txn
"""

import pandas as pd
import numpy as np
from pathlib import Path

# ── Paths ──────────────────────────────────────────────────────────
BASE_DIR    = Path(__file__).parent.parent
DATA_FILE   = BASE_DIR / "data" / "processed" / "transactions_sample.parquet"

# ── BSA Thresholds ─────────────────────────────────────────────────
CTR_THRESHOLD        = 10_000   # Currency Transaction Report threshold ($)
STRUCTURING_LIMIT    = 3_000    # Sub-threshold split (classic BSA definition)
STRUCTURING_MIN_TXN  = 3        # Minimum sub-threshold txns to flag
STRUCTURING_WINDOW   = "24h"    # Time window for structuring detection
RAPID_INOUT_PCT      = 0.95     # 95% of received amount sent back out
VELOCITY_WINDOW      = "1h"     # Time window for velocity check
VELOCITY_LIMIT       = 100      # Transactions per hour threshold

# Accounts with > this many total transactions are treated as
# synthetic exchange/market-maker accounts — excluded from rules
# that would fire trivially on them (R01, R06)
EXCHANGE_ACCT_LIMIT  = 1_000

HIGH_RISK_CURRENCIES = {"Bitcoin", "Ethereum", "Monero", "Zcash"}
CASH_FORMATS         = {"Cash", "Bitcoin"}


class RuleEngine:
    """
    Applies all BSA-style AML rules to the transaction DataFrame.

    Usage:
        engine = RuleEngine()
        flagged_df = engine.run_all_rules()
    """

    def __init__(self, data_path: Path = DATA_FILE):
        """
        Loads the pseudonymized transaction parquet and prepares it
        for rule evaluation.
        """
        print("[RuleEngine] Loading transaction data ...")
        self.df = pd.read_parquet(data_path)

        # Normalise column name — parquet uses 'Timestamp'
        if "Timestamp" in self.df.columns and "txn_timestamp" not in self.df.columns:
            self.df = self.df.rename(columns={"Timestamp": "txn_timestamp"})

        # Sort once — used by all time-window rules
        self.df = self.df.sort_values(
            ["from_account", "txn_timestamp"]
        ).reset_index(drop=True)

        # Identify exchange accounts to exclude from certain rules
        txn_counts = self.df["from_account"].value_counts()
        self._exchange_accounts = set(
            txn_counts[txn_counts > EXCHANGE_ACCT_LIMIT].index
        )
        print(f"[RuleEngine] Loaded {len(self.df):,} transactions")
        print(f"[RuleEngine] Exchange accounts excluded: "
              f"{len(self._exchange_accounts)}")


    def _rule_structuring(self) -> pd.Index:
        """
        R01 — Structuring (Smurfing)
        ─────────────────────────────
        Flags accounts with 3+ transfers each below $3,000 within
        24 hours where the rolling total exceeds $10,000.
        Excludes synthetic exchange accounts.
        """
        sub = self.df[
            (self.df["amount_paid"] < STRUCTURING_LIMIT) &
            (~self.df["from_account"].isin(self._exchange_accounts))
        ].copy()

        if sub.empty:
            print(f"  [R01] Structuring: 0 flags")
            return pd.Index([])

        sub = sub.sort_values(["from_account", "txn_timestamp"])
        sub = sub.set_index("txn_timestamp")

        sub["roll_count"] = (
            sub.groupby("from_account")["amount_paid"]
            .transform(lambda x: x.rolling("24h", min_periods=1).count())
        )
        sub["roll_sum"] = (
            sub.groupby("from_account")["amount_paid"]
            .transform(lambda x: x.rolling("24h", min_periods=1).sum())
        )

        breach = sub[
            (sub["roll_count"] >= STRUCTURING_MIN_TXN) &
            (sub["roll_sum"]   >  CTR_THRESHOLD)
        ]

        flagged = self.df[
            self.df["txn_timestamp"].isin(breach.index) &
            (self.df["amount_paid"] < STRUCTURING_LIMIT) &
            (~self.df["from_account"].isin(self._exchange_accounts))
        ].index

        print(f"  [R01] Structuring: {len(flagged):,} flags")
        return flagged


    def _rule_large_cash(self) -> pd.Index:
        """
        R02 — Large Cash Transaction
        ─────────────────────────────
        Flags cash transactions >= $10,000 (CTR threshold).
        """
        mask = (
            self.df["payment_format"].isin(CASH_FORMATS) &
            (self.df["amount_paid"] >= CTR_THRESHOLD)
        )
        flagged = self.df[mask].index
        print(f"  [R02] Large cash: {len(flagged):,} flags")
        return flagged


    def _rule_rapid_inout(self) -> pd.Index:
        """
        R03 — Rapid In-Out (Layering)
        ──────────────────────────────
        Flags accounts that receive funds and send 95%+ back out
        within 2 hours. Samples top 10k active accounts for performance.
        """
        senders   = set(self.df["from_account"].unique())
        receivers = set(self.df["to_account"].unique())
        both      = list(senders & receivers)

        top = (
            self.df[self.df["from_account"].isin(both)]
            ["from_account"].value_counts()
            .head(10_000).index
        )

        df_in = self.df[self.df["to_account"].isin(top)][[
            "txn_timestamp", "to_account", "amount_received"
        ]].copy().rename(columns={
            "to_account": "account", "txn_timestamp": "in_time"
        })

        df_out = self.df[self.df["from_account"].isin(top)][[
            "txn_timestamp", "from_account", "amount_paid"
        ]].copy().rename(columns={
            "from_account": "account", "txn_timestamp": "out_time"
        })

        merged = df_in.merge(df_out, on="account", how="inner")
        td = merged["out_time"] - merged["in_time"]
        mask = (
            (td >= pd.Timedelta(0)) &
            (td <= pd.Timedelta("2h")) &
            (merged["amount_paid"] >= merged["amount_received"] * RAPID_INOUT_PCT)
        )
        rapid_accounts = set(merged[mask]["account"].unique())

        flagged = self.df[
            self.df["to_account"].isin(rapid_accounts) |
            self.df["from_account"].isin(rapid_accounts)
        ].index

        print(f"  [R03] Rapid in-out: {len(flagged):,} flags "
              f"({len(rapid_accounts):,} accounts)")
        return flagged


    def _rule_round_numbers(self) -> pd.Index:
        """
        R04 — Round Number Transactions
        ────────────────────────────────
        Flags transactions where amount is an exact multiple of
        $1,000 above $1,000. Laundering tells — legitimate payments
        rarely land on round numbers.
        """
        mask = (
            (self.df["amount_paid"] > 1_000) &
            (self.df["amount_paid"] % 1_000 == 0)
        )
        flagged = self.df[mask].index
        print(f"  [R04] Round numbers: {len(flagged):,} flags")
        return flagged


    def _rule_cross_currency(self) -> pd.Index:
        """
        R05 — Cross-Currency Transaction
        ─────────────────────────────────
        Flags transactions where payment and receiving currencies differ.
        Currency conversion is a common layering technique.
        """
        mask = (
            self.df["payment_currency"] != self.df["receiving_currency"]
        )
        flagged = self.df[mask].index
        print(f"  [R05] Cross-currency: {len(flagged):,} flags")
        return flagged


    def _rule_high_velocity(self) -> pd.Index:
        """
        R06 — High Transaction Velocity
        ────────────────────────────────
        Flags accounts sending 100+ transactions in 1 hour.
        Excludes synthetic exchange accounts (>1000 total txns).
        """
        df_filtered = self.df[
            ~self.df["from_account"].isin(self._exchange_accounts)
        ].copy().set_index("txn_timestamp")

        flagged_times = []
        for account, group in df_filtered.groupby("from_account"):
            rolling_count = group["amount_paid"].rolling(
                VELOCITY_WINDOW, min_periods=1
            ).count()
            breach = group[rolling_count >= VELOCITY_LIMIT]
            flagged_times.extend(breach.index.tolist())

        flagged = self.df[
            self.df["txn_timestamp"].isin(flagged_times) &
            (~self.df["from_account"].isin(self._exchange_accounts))
        ].index

        print(f"  [R06] High velocity: {len(flagged):,} flags")
        return flagged


    def _rule_high_risk_currency(self) -> pd.Index:
        """
        R07 — High-Risk / Privacy Currency
        ────────────────────────────────────
        Flags transactions using privacy coins or high-risk
        crypto-assets (Bitcoin, Ethereum, Monero, Zcash).
        """
        mask = self.df["payment_currency"].isin(HIGH_RISK_CURRENCIES)
        flagged = self.df[mask].index
        print(f"  [R07] High-risk currency: {len(flagged):,} flags")
        return flagged


    def _combine_flags(self, rule_results: dict) -> pd.DataFrame:
        """
        Merges all rule flag sets into a single DataFrame.
        Each transaction gets a list of fired rule codes and
        a normalised rule_score (0.0→1.0).
        """
        flag_df = self.df.copy()
        for rule_code, flagged_index in rule_results.items():
            flag_df[rule_code] = flag_df.index.isin(flagged_index)

        rule_cols = list(rule_results.keys())

        flag_df["rule_flags"] = flag_df[rule_cols].apply(
            lambda row: [col for col in rule_cols if row[col]], axis=1
        )
        flag_df["rule_score"] = flag_df[rule_cols].sum(axis=1) / len(rule_cols)

        flagged_df = flag_df[flag_df["rule_flags"].map(len) > 0].copy()
        flagged_df = flagged_df.drop(columns=rule_cols)

        return flagged_df


    def run_all_rules(self) -> pd.DataFrame:
        """
        Master method — runs all 7 BSA rules and combines results.
        Returns DataFrame of flagged transactions with rule_flags
        and rule_score columns.
        """
        print(f"\n[RuleEngine] Running BSA rules ...")
        print(f"  Thresholds: CTR=${CTR_THRESHOLD:,} | "
              f"Structuring<${STRUCTURING_LIMIT:,} | "
              f"Velocity={VELOCITY_LIMIT} txn/hr")

        rule_results = {
            "R01_STRUCTURING":   self._rule_structuring(),
            "R02_LARGE_CASH":    self._rule_large_cash(),
            "R03_RAPID_INOUT":   self._rule_rapid_inout(),
            "R04_ROUND_NUMBERS": self._rule_round_numbers(),
            "R05_CROSS_CURRENCY":self._rule_cross_currency(),
            "R06_HIGH_VELOCITY": self._rule_high_velocity(),
            "R07_HIGH_RISK_CCY": self._rule_high_risk_currency(),
        }

        flagged_df = self._combine_flags(rule_results)

        total_flags = len(flagged_df)
        total_txns  = len(self.df)
        flag_rate   = (total_flags / total_txns) * 100

        print(f"\n[RuleEngine] Results:")
        print(f"  Total transactions:  {total_txns:>12,}")
        print(f"  Flagged:             {total_flags:>12,}  ({flag_rate:.3f}%)")
        print(f"  Multi-rule flags:    "
              f"{(flagged_df['rule_flags'].map(len) > 1).sum():>12,}")

        return flagged_df
