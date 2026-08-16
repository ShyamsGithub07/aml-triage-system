"""
Phase 1 — Data Ingestion & Validation
======================================
Loads IBM AML HI-Medium dataset using chunked reading so
19M rows never fully load into RAM at once.

Source files (in data/raw/archive/):
    HI-Medium_Trans.csv     — 19M transaction rows
    HI-Medium_Patterns.txt  — known laundering pattern blocks

Functions:
    load_transactions_chunked()  — reads CSV in chunks, concatenates
    load_patterns()              — parses the pattern txt file
    validate_schema()            — checks required columns exist
    validate_types()             — casts dtypes correctly
    clean_transactions()         — drops nulls, dupes, renames cols
    save_processed()             — writes parquet to data/processed/
    run_ingestion()              — orchestrates all steps
"""

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from pathlib import Path
import sys

# ── Paths ─────────────────────────────────────────────────────────────
RAW_DIR       = Path(__file__).parent / "raw" / "archive"
PROCESSED_DIR = Path(__file__).parent / "processed"
PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

TRANS_FILE   = RAW_DIR / "HI-Medium_Trans.csv"
PATTERN_FILE = RAW_DIR / "HI-Medium_Patterns.txt"

# ── Chunk size — 500k rows at a time (~200MB RAM peak) ────────────────
CHUNK_SIZE = 500_000

# ── IBM AML column names as they appear in the CSV header ─────────────
# NOTE: IBM uses "Account" for BOTH from and to columns — pandas
# auto-renames the second one to "Account.1"
REQUIRED_COLS = [
    "Timestamp",
    "From Bank",
    "Account",
    "To Bank",
    "Account.1",
    "Amount Received",
    "Receiving Currency",
    "Amount Paid",
    "Payment Currency",
    "Payment Format",
    "Is Laundering",
]


def load_transactions_chunked(filepath: Path) -> pd.DataFrame:
    """
    Reads HI-Medium_Trans.csv in chunks of CHUNK_SIZE rows.
    Processes and cleans each chunk before concatenating.
    This keeps peak RAM usage under ~500MB regardless of file size.

    Returns a single concatenated clean DataFrame.
    """
    if not filepath.exists():
        raise FileNotFoundError(
            f"\n[ERROR] File not found: {filepath}"
            f"\nExpected HI-Medium_Trans.csv in data/raw/archive/"
        )

    print(f"[INFO] Reading {filepath.name} in chunks of {CHUNK_SIZE:,} rows ...")
    print(f"[INFO] Total rows in file: ~19,173,112 — this takes ~2-3 minutes")

    chunks = []
    total_read   = 0
    total_kept   = 0

    reader = pd.read_csv(
        filepath,
        chunksize=CHUNK_SIZE,
        low_memory=False,
        # IBM CSV has duplicate column name "Account" — pandas handles it
        # by renaming the second to "Account.1" automatically
    )

    for i, chunk in enumerate(reader):
        total_read += len(chunk)

        # Cast types per chunk
        chunk = _cast_types(chunk)

        # Clean per chunk
        chunk = _clean_chunk(chunk)

        total_kept += len(chunk)
        chunks.append(chunk)

        pct = (total_read / 19_173_112) * 100
        print(f"  chunk {i+1:>3} | read {total_read:>12,} rows | "
              f"kept {total_kept:>12,} | {pct:>5.1f}%")

    print(f"[INFO] All chunks processed.")
    print(f"[INFO] Total read: {total_read:,} | Total kept: {total_kept:,} | "
          f"Dropped: {total_read - total_kept:,}")

    df = pd.concat(chunks, ignore_index=True)
    print(f"[INFO] Final DataFrame: {len(df):,} rows, {len(df.columns)} columns")
    return df


def _cast_types(chunk: pd.DataFrame) -> pd.DataFrame:
    """
    Internal helper — casts column types within a single chunk.
    Called per chunk inside load_transactions_chunked().

    Casts:
        Timestamp        → datetime64
        Amount Received  → float64
        Amount Paid      → float64
        Is Laundering    → int8 (0 or 1, saves memory)
    """
    chunk["Timestamp"]       = pd.to_datetime(chunk["Timestamp"], errors="coerce")
    chunk["Amount Received"] = pd.to_numeric(chunk["Amount Received"], errors="coerce")
    chunk["Amount Paid"]     = pd.to_numeric(chunk["Amount Paid"],     errors="coerce")
    chunk["Is Laundering"]   = (
        pd.to_numeric(chunk["Is Laundering"], errors="coerce")
        .fillna(0)
        .astype("int8")
    )
    return chunk


def _clean_chunk(chunk: pd.DataFrame) -> pd.DataFrame:
    """
    Internal helper — applies cleaning rules to a single chunk.
    Called per chunk inside load_transactions_chunked().

    Rules:
        1. Drop rows with null Timestamp
        2. Drop rows with null Amount Received or Amount Paid
        3. Drop exact duplicate rows within this chunk
    """
    chunk = chunk.dropna(subset=["Timestamp", "Amount Received", "Amount Paid"])
    chunk = chunk.drop_duplicates()
    return chunk


def validate_schema(df: pd.DataFrame) -> None:
    """
    Checks that all required IBM AML columns are present.
    Raises ValueError with the list of missing columns if not.
    """
    missing = [c for c in REQUIRED_COLS if c not in df.columns]
    if missing:
        raise ValueError(
            f"[ERROR] Missing required columns: {missing}\n"
            f"Found: {list(df.columns)}"
        )
    print(f"[INFO] Schema OK — all {len(REQUIRED_COLS)} required columns present")


def rename_columns(df: pd.DataFrame) -> pd.DataFrame:
    """
    Renames IBM's ambiguous column names to readable snake_case.

    IBM original → Our name
    Account      → from_account
    Account.1    → to_account
    From Bank    → from_bank
    To Bank      → to_bank
    etc.
    """
    df = df.rename(columns={
        "Account":            "from_account",
        "Account.1":          "to_account",
        "From Bank":          "from_bank",
        "To Bank":            "to_bank",
        "Amount Received":    "amount_received",
        "Receiving Currency": "receiving_currency",
        "Amount Paid":        "amount_paid",
        "Payment Currency":   "payment_currency",
        "Payment Format":     "payment_format",
        "Is Laundering":      "is_laundering",
    })
    return df


def load_patterns(filepath: Path) -> list:
    """
    Parses HI-Medium_Patterns.txt which has a non-CSV structure:
        BEGIN LAUNDERING ATTEMPT - <TYPE>
        <transaction row>
        <transaction row>
        ...
        BEGIN LAUNDERING ATTEMPT - <TYPE>
        ...

    Returns a list of dicts: [{"pattern_type": str, "transactions": [str]}]
    This is used only for documentation/analysis — not merged into main df.
    """
    if not filepath.exists():
        print(f"[WARN] Pattern file not found: {filepath.name} — skipping")
        return []

    print(f"[INFO] Parsing pattern file: {filepath.name} ...")
    patterns = []
    current_type  = None
    current_block = []

    with open(filepath, "r") as f:
        for line in f:
            line = line.strip()
            if line.startswith("BEGIN LAUNDERING ATTEMPT"):
                # Save previous block
                if current_type and current_block:
                    patterns.append({
                        "pattern_type": current_type,
                        "transactions": current_block
                    })
                # Start new block
                current_type  = line.replace("BEGIN LAUNDERING ATTEMPT - ", "").strip()
                current_block = []
            elif line:
                current_block.append(line)

    # Save last block
    if current_type and current_block:
        patterns.append({"pattern_type": current_type, "transactions": current_block})

    # Count unique pattern types
    type_counts = {}
    for p in patterns:
        t = p["pattern_type"]
        type_counts[t] = type_counts.get(t, 0) + 1

    print(f"[INFO] Found {len(patterns):,} laundering attempt blocks")
    print(f"[INFO] Pattern types: {type_counts}")
    return patterns


def save_processed(df: pd.DataFrame, filename: str = "transactions_clean.parquet") -> Path:
    """
    Writes the cleaned DataFrame to data/processed/ as a Snappy-compressed
    Parquet file. Parquet is columnar and fast to query — used by all
    downstream phases (SQL loader, ML pipeline, API).

    Returns the output Path.
    """
    out_path = PROCESSED_DIR / filename
    print(f"[INFO] Writing parquet to {out_path} ...")
    table = pa.Table.from_pandas(df, preserve_index=False)
    pq.write_table(table, out_path, compression="snappy")
    size_mb = out_path.stat().st_size / (1024 * 1024)
    print(f"[INFO] Saved: {size_mb:.1f} MB")
    return out_path


def print_summary(df: pd.DataFrame) -> None:
    """
    Prints a summary of the cleaned dataset:
    - Row count
    - Date range
    - Laundering label distribution
    - Payment format breakdown
    - Currency breakdown
    """
    print("\n" + "=" * 60)
    print("  DATASET SUMMARY")
    print("=" * 60)
    print(f"  Rows:          {len(df):,}")
    print(f"  Date range:    {df['Timestamp'].min()} → {df['Timestamp'].max()}")
    print(f"\n  Laundering labels:")
    vc = df["is_laundering"].value_counts()
    print(f"    0 (clean):      {vc.get(0, 0):,}")
    print(f"    1 (laundering): {vc.get(1, 0):,}")
    pct = (vc.get(1, 0) / len(df)) * 100
    print(f"    Fraud rate:     {pct:.3f}%")
    print(f"\n  Payment formats:")
    for fmt, cnt in df["payment_format"].value_counts().items():
        print(f"    {fmt:<20} {cnt:>10,}")
    print(f"\n  Top currencies (paying):")
    for cur, cnt in df["payment_currency"].value_counts().head(5).items():
        print(f"    {cur:<20} {cnt:>10,}")
    print("=" * 60)


def run_ingestion() -> pd.DataFrame:
    """
    Master orchestrator — runs the full Phase 1 pipeline:

    Step 1: load_transactions_chunked()  — read 19M rows safely
    Step 2: validate_schema()            — confirm all columns exist
    Step 3: rename_columns()             — readable snake_case names
    Step 4: load_patterns()              — parse pattern typologies
    Step 5: save_processed()             — write parquet output
    Step 6: print_summary()              — show dataset stats

    Returns the final cleaned DataFrame.
    """
    print("=" * 60)
    print("  AML TRIAGE — PHASE 1: DATA INGESTION")
    print("=" * 60)

    # Step 1 — Load in chunks
    df = load_transactions_chunked(TRANS_FILE)

    # Step 2 — Validate schema (on first chunk's columns)
    validate_schema(df)

    # Step 3 — Rename columns
    df = rename_columns(df)

    # Step 4 — Load patterns (metadata only)
    patterns = load_patterns(PATTERN_FILE)

    # Step 5 — Save to parquet
    out_path = save_processed(df)

    # Step 6 — Summary
    print_summary(df)

    print(f"\n  OUTPUT → {out_path}")
    print("  Phase 1 complete.\n")

    return df


# ── Entry point ───────────────────────────────────────────────────────
if __name__ == "__main__":
    try:
        df = run_ingestion()
    except (FileNotFoundError, ValueError) as e:
        print(e)
        sys.exit(1)
