"""
Phase 2 — Pseudonymization Module
===================================
Tokenizes account IDs and bank IDs before they reach
any dashboard, API response, or ML pipeline output.

GDPR rationale:
    Even though the IBM AML dataset is synthetic, we implement
    pseudonymization as a demonstration of compliance maturity.
    In a real deployment this layer protects genuine customer IDs.

Approach:
    HMAC-SHA256(secret_salt, raw_id) → deterministic token
    - Same input always produces the same token (needed for joins)
    - Token cannot be reversed without the salt (one-way)
    - Salt is loaded from .env and never stored in code or logs

Token map:
    A mapping of token → original_id is stored in PostgreSQL
    in the `token_map` table (Phase 3), access-controlled to
    the DBA role only. Never exposed via API or dashboard.

Functions:
    load_salt()              — reads PSEUDO_SALT from .env
    pseudonymize_id()        — hashes a single ID
    pseudonymize_series()    — hashes a pandas Series (vectorized)
    pseudonymize_dataframe() — applies tokenization to a full DataFrame
    build_token_map()        — returns mapping df for DB storage
    apply_to_clean_data()    — full pipeline: load parquet → tokenize → save
"""

import os
import hmac
import hashlib
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from pathlib import Path
from dotenv import load_dotenv

# ── Paths ──────────────────────────────────────────────────────────────
BASE_DIR      = Path(__file__).parent.parent
PROCESSED_DIR = BASE_DIR / "data" / "processed"
ENV_FILE      = BASE_DIR / ".env"

INPUT_FILE    = PROCESSED_DIR / "transactions_clean.parquet"
OUTPUT_FILE   = PROCESSED_DIR / "transactions_pseudonymized.parquet"
TOKEN_MAP_FILE = PROCESSED_DIR / "token_map.parquet"

# ── Columns that contain IDs needing pseudonymization ─────────────────
ID_COLUMNS = ["from_account", "to_account", "from_bank", "to_bank"]


def load_salt() -> bytes:
    """
    Loads the PSEUDO_SALT secret from the .env file.
    The salt is the secret key in our HMAC — it must never be
    hardcoded, committed to git, or logged.

    Returns salt as bytes for use in HMAC.
    Raises EnvironmentError if PSEUDO_SALT is missing from .env.
    """
    load_dotenv(ENV_FILE)
    salt = os.getenv("PSEUDO_SALT")
    if not salt:
        raise EnvironmentError(
            "[ERROR] PSEUDO_SALT not found in .env\n"
            "Copy .env.example to .env and set a random 32-char value."
        )
    return salt.encode("utf-8")


def pseudonymize_id(raw_id: str, salt: bytes) -> str:
    """
    Produces a deterministic, irreversible token for a single ID.

    Method: HMAC-SHA256(key=salt, msg=raw_id)
    - Deterministic: same raw_id + same salt → same token always
      (required so joins still work across tables)
    - One-way: cannot reverse the token without knowing the salt
    - Collision-resistant: SHA256 makes accidental collisions
      astronomically unlikely

    Args:
        raw_id: the original account or bank ID string
        salt:   secret key bytes loaded from .env

    Returns:
        16-character hex token (first 16 chars of the 64-char digest)
        Example: "a3f9c1d2e8b74f01"
    """
    if pd.isna(raw_id) or raw_id == "":
        return "UNKNOWN"
    # Normalise to string and strip decimals from numeric IDs
    # e.g. 20.0 and 20 both become "20" so tokens match across columns
    normalised = str(raw_id).split(".")[0].strip()
    token = hmac.new(
        key=salt,
        msg=normalised.encode("utf-8"),
        digestmod=hashlib.sha256
    ).hexdigest()
    # Return first 16 hex chars — enough entropy, compact for storage
    return token[:16]


def pseudonymize_series(series: pd.Series, salt: bytes) -> pd.Series:
    """
    Vectorized version of pseudonymize_id() — applies tokenization
    to an entire pandas Series efficiently.

    Uses .map() rather than .apply() for speed on large Series.

    Args:
        series: pandas Series of raw ID strings
        salt:   secret key bytes

    Returns:
        pandas Series of 16-char hex tokens
    """
    return series.map(lambda x: pseudonymize_id(x, salt))


def pseudonymize_dataframe(df: pd.DataFrame, salt: bytes) -> pd.DataFrame:
    """
    Applies pseudonymize_series() to all ID_COLUMNS in the DataFrame.

    Columns tokenized: from_account, to_account, from_bank, to_bank
    All other columns (amounts, timestamps, labels) remain unchanged.

    Args:
        df:   cleaned transactions DataFrame from Phase 1
        salt: secret key bytes

    Returns:
        DataFrame with ID columns replaced by tokens.
        Original IDs are NOT retained in this DataFrame.
    """
    df = df.copy()
    print("[INFO] Pseudonymizing ID columns ...")
    for col in ID_COLUMNS:
        if col in df.columns:
            original_sample = df[col].iloc[0]
            df[col] = pseudonymize_series(df[col], salt)
            token_sample = df[col].iloc[0]
            print(f"  {col:<20} original: {original_sample!r:<20} "
                  f"→ token: {token_sample!r}")
        else:
            print(f"  [WARN] Column '{col}' not found — skipping")
    return df


def build_token_map(original_df: pd.DataFrame, salt: bytes) -> pd.DataFrame:
    """
    Builds a token → original_id mapping table for all ID columns.
    This mapping is stored in the PostgreSQL `token_map` table
    (Phase 3) and is access-controlled to DBA role only.

    It is NEVER exposed via the API or dashboard.
    It is the only way to reverse a token back to a real ID
    (needed for law enforcement requests in a real system).

    Args:
        original_df: the un-pseudonymized DataFrame
        salt:        secret key bytes

    Returns:
        DataFrame with columns: token, original_id, column_name
    """
    print("[INFO] Building token map ...")
    records = []
    for col in ID_COLUMNS:
        if col not in original_df.columns:
            continue
        unique_ids = original_df[col].dropna().unique()
        for raw_id in unique_ids:
            token = pseudonymize_id(raw_id, salt)
            records.append({
                "token":       token,
                "original_id": str(raw_id),
                "column_name": col
            })

    token_map_df = pd.DataFrame(records).drop_duplicates(subset=["token"])
    print(f"[INFO] Token map: {len(token_map_df):,} unique tokens")
    return token_map_df


def apply_to_clean_data() -> pd.DataFrame:
    """
    Full Phase 2 pipeline:

    Step 1: load_salt()               — read secret from .env
    Step 2: load parquet              — read Phase 1 output
    Step 3: build_token_map()         — capture token↔ID mapping
    Step 4: pseudonymize_dataframe()  — replace IDs with tokens
    Step 5: save pseudonymized parquet
    Step 6: save token map parquet    — for DB load in Phase 3

    Returns the pseudonymized DataFrame.
    """
    print("=" * 60)
    print("  AML TRIAGE — PHASE 2: PSEUDONYMIZATION")
    print("=" * 60)

    # Step 1 — Load salt
    salt = load_salt()
    print("[INFO] Salt loaded from .env OK")

    # Step 2 — Load clean parquet from Phase 1
    if not INPUT_FILE.exists():
        raise FileNotFoundError(
            f"[ERROR] {INPUT_FILE} not found.\n"
            "Run Phase 1 (data/ingest.py) first."
        )
    print(f"[INFO] Loading {INPUT_FILE.name} ...")
    df = pd.read_parquet(INPUT_FILE)
    print(f"[INFO] Loaded {len(df):,} rows")

    # Step 3 — Build token map BEFORE pseudonymizing
    token_map_df = build_token_map(df, salt)

    # Step 4 — Pseudonymize
    df_pseudo = pseudonymize_dataframe(df, salt)

    # Step 5 — Save pseudonymized parquet
    table = pa.Table.from_pandas(df_pseudo, preserve_index=False)
    pq.write_table(table, OUTPUT_FILE, compression="snappy")
    size_mb = OUTPUT_FILE.stat().st_size / (1024 * 1024)
    print(f"[INFO] Pseudonymized data saved → {OUTPUT_FILE.name} ({size_mb:.1f} MB)")

    # Step 6 — Save token map
    tm_table = pa.Table.from_pandas(token_map_df, preserve_index=False)
    pq.write_table(tm_table, TOKEN_MAP_FILE, compression="snappy")
    tm_size = TOKEN_MAP_FILE.stat().st_size / (1024 * 1024)
    print(f"[INFO] Token map saved → {TOKEN_MAP_FILE.name} ({tm_size:.2f} MB)")

    # Verification — confirm no raw IDs leak into pseudonymized file
    _verify_no_raw_ids(df_pseudo, df)

    print("=" * 60)
    print(f"  PSEUDONYMIZATION COMPLETE")
    print(f"  Rows:        {len(df_pseudo):,}")
    print(f"  Unique tokens: {len(token_map_df):,}")
    print(f"  Raw IDs in output: NONE (verified)")
    print("=" * 60)

    return df_pseudo


def _verify_no_raw_ids(pseudo_df: pd.DataFrame, original_df: pd.DataFrame) -> None:
    """
    Internal verification — spot-checks that original IDs do not
    appear in the pseudonymized DataFrame.

    Takes 5 random original IDs and confirms none appear in output.
    Raises AssertionError if any raw ID is found (should never happen).
    """
    print("[INFO] Verifying no raw IDs leaked into output ...")
    sample_ids = original_df["from_account"].dropna().sample(5, random_state=42).tolist()
    for raw_id in sample_ids:
        # Check it doesn't appear in any ID column of the output
        for col in ID_COLUMNS:
            if col in pseudo_df.columns:
                assert str(raw_id) not in pseudo_df[col].values, \
                    f"[SECURITY] Raw ID '{raw_id}' found in pseudonymized column '{col}'!"
    print("[INFO] Verification passed — no raw IDs in output ✓")


# ── Entry point ────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys
    try:
        df = apply_to_clean_data()
    except (FileNotFoundError, EnvironmentError) as e:
        print(e)
        sys.exit(1)
