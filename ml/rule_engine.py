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
    R01 — Structuring:       Multiple sub-$3,000 transfers in 24hrs
    R02 — Large cash:        Single cash transaction >= $10,000
    R03 — Rapid in-out:      Funds received and sent out within 2hrs
    R04 — Round numbers:     Exact round-number amounts (laundering tells)
    R05 — Cross-currency:    Payment currency differs from receiving currency
    R06 — High velocity:     Account makes 10+ transactions in 1 hour
    R07 — Jurisdiction:      Transaction involves a high-risk currency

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
DATA_FILE   = BASE_DIR / "data" / "processed" / "transactions_pseudonymized.parquet"

# ── BSA Thresholds ─────────────────────────────────────────────────
# These mirror real Bank Secrecy Act reporting thresholds.
# In production these would be loaded from a config file.
CTR_THRESHOLD        = 10_000   # Currency Transaction Report threshold ($)
STRUCTURING_LIMIT    = 3_000    # Sub-threshold split amount ($)
STRUCTURING_MIN_TXN  = 3        # Minimum transactions to flag structuring
STRUCTURING_WINDOW   = "24h"    # Time window for structuring detection
RAPID_INOUT_WINDOW   = "2h"     # Time window for rapid in-out detection
RAPID_INOUT_PCT      = 0.90     # 90% of received amount sent back out
VELOCITY_WINDOW      = "1h"     # Time window for velocity check
VELOCITY_LIMIT       = 10       # Max transactions per hour before flagging

# Currencies associated with high-risk / secrecy jurisdictions
HIGH_RISK_CURRENCIES = {
    "Bitcoin",
    "Ethereum",
    "Monero",          # privacy coin — highest risk
    "Zcash",           # privacy coin
}

# Payment formats associated with cash (hardest to trace)
CASH_FORMATS = {"Cash", "Bitcoin"}


class RuleEngine:
    """
    Applies all BSA-style AML rules to the transaction DataFrame.

    Usage:
        engine = RuleEngine()
        flagged_df = engine.run_all_rules()

    The returned DataFrame has one row per transaction that was
    flagged by at least one rule, with a 'rule_flags' column
    containing a list of rule codes that fired.
    """

    def __init__(self, data_path: Path = DATA_FILE):
        """
        Loads the pseudonymized transaction parquet and prepares it
        for rule evaluation.

        Why sort by from_account + txn_timestamp?
            All window-based rules (structuring, velocity, rapid in-out)
            need transactions ordered within each account's timeline.
            Sorting once here is cheaper than sorting inside each rule.
        """
        print("[RuleEngine] Loading transaction data ...")
        self.df = pd.read_parquet(data_path)

        # Sort once — used by all time-window rules
        self.df = self.df.sort_values(
            ["from_account", "txn_timestamp"]
        ).reset_index(drop=True)

        print(f"[RuleEngine] Loaded {len(self.df):,} transactions")
        self._flag_results = {}   # stores rule_code → flagged index sets


    def _rule_large_cash(self) -> pd.Index:
        """
        R02 — Large Cash Transaction
        ───────────────────────────
        Flags any single cash transaction >= $10,000.

        BSA basis: The Bank Secrecy Act requires financial institutions
        to file a Currency Transaction Report (CTR) for any cash
        transaction >= $10,000. Our rule flags these for investigator
        review even though they may be legitimate.

        Logic:
            payment_format IN ('Cash', 'Bitcoin')
            AND amount_paid >= 10,000
        """
        mask = (
            self.df["payment_format"].isin(CASH_FORMATS) &
            (self.df["amount_paid"] >= CTR_THRESHOLD)
        )
        flagged = self.df[mask].index
        print(f"  [R02] Large cash: {len(flagged):,} flags")
        return flagged


    def _rule_round_numbers(self) -> pd.Index:
        """
        R04 — Round Number Transactions
        ────────────────────────────────
        Flags transactions where the amount is an exact round number
        (no cents) above $1,000.

        Why this matters: Legitimate transactions rarely land on exact
        round numbers — people pay $1,247.83 for goods, not $1,000.00.
        Round numbers suggest manually constructed amounts, which is
        a classic laundering tell.

        Logic:
            amount_paid > 1000
            AND amount_paid % 1000 == 0   (exact multiple of 1000)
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
        Flags transactions where the payment currency differs from
        the receiving currency.

        Why this matters: Currency conversion is a common layering
        technique — it adds a step that obscures the money trail
        and can exploit exchange rate fluctuations.

        Logic:
            payment_currency != receiving_currency
        """
        mask = (
            self.df["payment_currency"] != self.df["receiving_currency"]
        )
        flagged = self.df[mask].index
        print(f"  [R05] Cross-currency: {len(flagged):,} flags")
        return flagged


    def _rule_high_risk_currency(self) -> pd.Index:
        """
        R07 — High-Risk / Privacy Currency
        ────────────────────────────────────
        Flags transactions using currencies associated with
        anonymity or high-risk jurisdictions.

        Why this matters: Privacy coins (Monero, Zcash) and
        crypto-assets make transaction tracing extremely difficult.
        FATF guidance requires enhanced due diligence on these.

        Logic:
            payment_currency IN HIGH_RISK_CURRENCIES
        """
        mask = self.df["payment_currency"].isin(HIGH_RISK_CURRENCIES)
        flagged = self.df[mask].index
        print(f"  [R07] High-risk currency: {len(flagged):,} flags")
        return flagged


    def _rule_structuring(self) -> pd.Index:
        """
        R01 — Structuring (Smurfing)
        ─────────────────────────────
        Flags accounts that make 3+ sub-$3,000 transfers within
        24 hours where the total exceeds $10,000.

        BSA basis: Structuring (31 USC 5324) is the practice of
        breaking up large transactions to avoid CTR filing.
        It is illegal regardless of whether the underlying funds
        are legitimate.

        Logic (mirrors CTE 1 from Phase 3):
            1. Filter to transactions < $3,000
            2. Rolling 24-hour window per account
            3. If count >= 3 AND sum > $10,000 → flag

        Implementation note:
            We use pandas rolling() with a time-based window.
            The df must be sorted by [from_account, txn_timestamp]
            before this runs — done in __init__.
        """
        flagged_indices = []

        # Work on sub-threshold transactions only
        sub = self.df[self.df["amount_paid"] < STRUCTURING_LIMIT].copy()
        sub = sub.set_index("txn_timestamp")

        for account, group in sub.groupby("from_account"):
            # Rolling 24-hour window — count and sum
            rolling_count = group["amount_paid"].rolling(
                STRUCTURING_WINDOW, min_periods=1
            ).count()
            rolling_sum = group["amount_paid"].rolling(
                STRUCTURING_WINDOW, min_periods=1
            ).sum()

            # Flag rows where BOTH thresholds are breached
            breach = group[
                (rolling_count >= STRUCTURING_MIN_TXN) &
                (rolling_sum   >  CTR_THRESHOLD)
            ]
            flagged_indices.extend(breach["txn_id"].tolist()
                                   if "txn_id" in breach.columns
                                   else breach.index.tolist())

        # Map back to main df indices
        flagged = self.df[
            self.df.index.isin(flagged_indices)
        ].index

        print(f"  [R01] Structuring: {len(flagged):,} flags")
        return flagged


    def _rule_rapid_inout(self) -> pd.Index:
        """
        R03 — Rapid In-Out (Layering)
        ──────────────────────────────
        Flags accounts that receive funds and send 90%+ back out
        within 2 hours.

        This mirrors CTE 2 from Phase 3 but operates on the
        full DataFrame in Python for per-transaction flagging
        (SQL CTE returned account-level aggregates).

        Logic:
            For each inbound transaction to account X:
                Find outbound transactions from account X
                within 2 hours
                where outbound amount >= 90% of inbound amount
        """
        # Build inbound and outbound views
        inbound = self.df[["txn_timestamp", "to_account", "amount_received"]].copy()
        inbound.columns = ["in_time", "account", "in_amount"]

        outbound = self.df[["txn_timestamp", "from_account", "amount_paid"]].copy()
        outbound.columns = ["out_time", "account", "out_amount"]

        # Merge on same account
        merged = pd.merge(inbound, outbound, on="account")

        # Apply time and amount conditions
        time_diff = (merged["out_time"] - merged["in_time"])
        mask = (
            (time_diff >= pd.Timedelta(0)) &
            (time_diff <= pd.Timedelta("2h")) &
            (merged["out_amount"] >= merged["in_amount"] * RAPID_INOUT_PCT)
        )
        rapid_accounts = merged[mask]["account"].unique()

        flagged = self.df[
            self.df["to_account"].isin(rapid_accounts) |
            self.df["from_account"].isin(rapid_accounts)
        ].index

        print(f"  [R03] Rapid in-out: {len(flagged):,} flags")
        return flagged


    def _rule_high_velocity(self) -> pd.Index:
        """
        R06 — High Transaction Velocity
        ────────────────────────────────
        Flags accounts that send 10+ transactions within 1 hour.

        Why this matters: Normal account behaviour doesn't involve
        10+ outbound transfers in an hour. This pattern suggests
        automated layering or a mule account being rapidly emptied.

        Logic:
            Rolling 1-hour window per from_account
            Count of transactions >= 10 → flag
        """
        flagged_indices = []
        df_sorted = self.df.copy().set_index("txn_timestamp")

        for account, group in df_sorted.groupby("from_account"):
            rolling_count = group["amount_paid"].rolling(
                VELOCITY_WINDOW, min_periods=1
            ).count()
            breach = group[rolling_count >= VELOCITY_LIMIT]
            flagged_indices.extend(breach.index.tolist())

        flagged = self.df[
            self.df["txn_timestamp"].isin(flagged_indices)
        ].index

        print(f"  [R06] High velocity: {len(flagged):,} flags")
        return flagged


    def _combine_flags(self, rule_results: dict) -> pd.DataFrame:
        """
        Merges all rule flag sets into a single DataFrame.

        For each transaction, collects all rule codes that fired
        and stores them as a list in the 'rule_flags' column.

        Args:
            rule_results: dict of {rule_code: pd.Index of flagged rows}

        Returns:
            DataFrame with columns:
                - all original transaction columns
                - rule_flags: list of rule codes that fired
                - rule_score: float 0.0→1.0 based on number of rules fired
        """
        # Build a flag column per rule (True/False)
        flag_df = self.df.copy()
        for rule_code, flagged_index in rule_results.items():
            flag_df[rule_code] = flag_df.index.isin(flagged_index)

        rule_cols = list(rule_results.keys())

        # Combine into a list of fired rules per row
        flag_df["rule_flags"] = flag_df[rule_cols].apply(
            lambda row: [col for col in rule_cols if row[col]],
            axis=1
        )

        # Rule score: fraction of rules fired (0.0 → 1.0)
        flag_df["rule_score"] = flag_df[rule_cols].sum(axis=1) / len(rule_cols)

        # Keep only flagged transactions (at least 1 rule fired)
        flagged_df = flag_df[flag_df["rule_flags"].map(len) > 0].copy()
        flagged_df = flagged_df.drop(columns=rule_cols)

        return flagged_df


    def run_all_rules(self) -> pd.DataFrame:
        """
        Master method — runs all 7 BSA rules and combines results.

        Returns a DataFrame of flagged transactions with:
            - All original columns
            - rule_flags:  list of rule codes that fired
            - rule_score:  normalised score 0.0→1.0

        This output feeds into Layer 2A (Isolation Forest) and
        Layer 2B (Graph Engine).
        """
        print("\n[RuleEngine] Running BSA rules ...")
        print(f"  Thresholds: CTR=${CTR_THRESHOLD:,} | "
              f"Structuring<${STRUCTURING_LIMIT:,} | "
              f"Velocity={VELOCITY_LIMIT} txn/hr")

        rule_results = {
            "R01_STRUCTURING":      self._rule_structuring(),
            "R02_LARGE_CASH":       self._rule_large_cash(),
            "R03_RAPID_INOUT":      self._rule_rapid_inout(),
            "R04_ROUND_NUMBERS":    self._rule_round_numbers(),
            "R05_CROSS_CURRENCY":   self._rule_cross_currency(),
            "R06_HIGH_VELOCITY":    self._rule_high_velocity(),
            "R07_HIGH_RISK_CCY":    self._rule_high_risk_currency(),
        }

        flagged_df = self._combine_flags(rule_results)

        total_flags  = len(flagged_df)
        total_txns   = len(self.df)
        flag_rate    = (total_flags / total_txns) * 100

        print(f"\n[RuleEngine] Results:")
        print(f"  Total transactions:  {total_txns:>12,}")
        print(f"  Flagged:             {total_flags:>12,}  ({flag_rate:.3f}%)")
        print(f"  Multi-rule flags:    "
              f"{(flagged_df['rule_flags'].map(len) > 1).sum():>12,}")

        return flagged_df
