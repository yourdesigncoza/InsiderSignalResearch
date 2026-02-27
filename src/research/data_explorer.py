"""
Data loading and factor analysis for research experiments.

Loads enriched backtest signals and provides statistical tools
for exploring factor-return relationships.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import pandas as pd
from sqlalchemy import text

from src.config import get_engine


BACKTEST_DIR = Path(__file__).resolve().parents[2] / "exports" / "backtest"
RETURN_COLS = ["return_30d", "return_60d", "return_90d"]


def load_enriched_signals(
    backtest_dir: Optional[Path] = None,
    enrich_from_db: bool = False,
) -> pd.DataFrame:
    """
    Load all enriched backtest signals into a DataFrame.

    Args:
        backtest_dir: Override path to backtest JSONs.
        enrich_from_db: If True, join sector/SIC data from sector_lookup table.

    Returns:
        DataFrame with one row per signal, only enrichment_status=='ok' rows.
    """
    bdir = backtest_dir or BACKTEST_DIR
    all_rows = []
    for f in sorted(bdir.glob("backtest_*_enriched.json")):
        data = json.loads(f.read_text())
        all_rows.extend(data.get("rows", []))

    df = pd.DataFrame(all_rows)
    df = df[df["enrichment_status"] == "ok"].copy()

    # Parse dates
    for col in ["entry_date", "signal_filing_date", "window_start", "window_end"]:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors="coerce")

    # Derived columns
    if "entry_date" in df.columns:
        df["year"] = df["entry_date"].dt.year

    if "num_trades" in df.columns and "num_insiders" in df.columns:
        df["trades_per_insider"] = df["num_trades"] / df["num_insiders"].clip(lower=1)

    if enrich_from_db:
        df = _enrich_with_sector(df)

    return df.reset_index(drop=True)


def split_is_oos(
    df: pd.DataFrame,
    is_years: tuple[int, ...] = (2021, 2022, 2023),
    oos_years: tuple[int, ...] = (2024, 2025),
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Split signals into In-Sample and Out-of-Sample sets by entry_date year.

    Args:
        df: Full signals DataFrame (must have 'entry_date' column).
        is_years: Years for in-sample (factor discovery). Default 2021-2023.
        oos_years: Years for out-of-sample (validation). Default 2024-2025.

    Returns:
        (is_df, oos_df) tuple of DataFrames.
    """
    year = df["entry_date"].dt.year
    is_df = df[year.isin(is_years)].copy().reset_index(drop=True)
    oos_df = df[year.isin(oos_years)].copy().reset_index(drop=True)
    return is_df, oos_df


def load_in_sample_signals(enrich_from_db: bool = False) -> pd.DataFrame:
    """
    Load only the In-Sample split (2021-2023) for factor discovery.

    Agents MUST use this for Phases 1-4 to prevent data leakage.
    The OOS set (2024-2025) should only be accessed via split_is_oos()
    during validation phases.
    """
    df = load_enriched_signals(enrich_from_db=enrich_from_db)
    is_df, _ = split_is_oos(df)
    return is_df


def _enrich_with_sector(df: pd.DataFrame) -> pd.DataFrame:
    """Join SIC code and sector info from the sector_lookup table."""
    engine = get_engine()
    query = text("SELECT issuer_cik, sic_code, sic_description FROM sector_lookup")
    with engine.connect() as conn:
        sector_df = pd.read_sql(query, conn)

    sector_df["issuer_cik"] = sector_df["issuer_cik"].astype(str).str.zfill(10)
    df["issuer_cik"] = df["issuer_cik"].astype(str).str.zfill(10)

    return df.merge(sector_df, on="issuer_cik", how="left")


def compute_factor_stats(
    df: pd.DataFrame,
    factor_col: str,
    n_buckets: int = 5,
    return_col: str = "return_90d",
) -> pd.DataFrame:
    """
    Bucket signals by factor quintiles and compute stats per bucket.

    Args:
        df: Signals DataFrame.
        factor_col: Column to bucket by.
        n_buckets: Number of equal-frequency buckets.
        return_col: Which return horizon to measure.

    Returns:
        DataFrame with columns: bucket, n, win_rate, mean_return, median_return, range_min, range_max.
    """
    valid = df[[factor_col, return_col]].dropna()
    if valid.empty:
        return pd.DataFrame()

    valid = valid.copy()
    valid["bucket"] = pd.qcut(valid[factor_col], n_buckets, labels=False, duplicates="drop")

    stats = []
    for bucket_id in sorted(valid["bucket"].unique()):
        group = valid[valid["bucket"] == bucket_id]
        returns = group[return_col]
        factor_vals = group[factor_col]
        stats.append({
            "bucket": int(bucket_id),
            "n": len(group),
            "win_rate": round((returns > 0).mean() * 100, 1),
            "mean_return": round(returns.mean(), 2),
            "median_return": round(returns.median(), 2),
            "range_min": round(factor_vals.min(), 2),
            "range_max": round(factor_vals.max(), 2),
        })

    return pd.DataFrame(stats)


def cross_tabulate(
    df: pd.DataFrame,
    row_col: str,
    col_col: str,
    metric: str = "return_90d",
    row_bins: int = 3,
    col_bins: int = 3,
) -> pd.DataFrame:
    """
    2D factor interaction table — mean metric for each cell of row_col x col_col buckets.

    Returns pivot table with row_col buckets as index, col_col buckets as columns.
    """
    valid = df[[row_col, col_col, metric]].dropna().copy()
    if valid.empty:
        return pd.DataFrame()

    valid["row_bucket"] = pd.qcut(valid[row_col], row_bins, labels=False, duplicates="drop")
    valid["col_bucket"] = pd.qcut(valid[col_col], col_bins, labels=False, duplicates="drop")

    pivot = valid.pivot_table(
        values=metric, index="row_bucket", columns="col_bucket", aggfunc="mean"
    ).round(2)

    return pivot
