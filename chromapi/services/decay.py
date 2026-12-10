"""Contact decay P(s) and the cooltools cis expected behind every served O/E.

Data (release-level product, versioned database releases/<version>/contacts/expected/):
    {EXPECTED_DB}/expected_<res>.parquet            AtlasID, ChromAPI_ID, chrom, dist, n_valid, balanced_sum, expected
    {EXPECTED_DB}/decay_autosomes_<res>.parquet     AtlasID, ChromAPI_ID, dist, n_valid, balanced_sum (chr1-22 pooled)
Both hold one row group per sample, sorted by AtlasID, so an AtlasID filter reads only those groups.

P(s) for one sample, chromosomes pooled: P(d) = sum(balanced_sum) / sum(n_valid) over distances
d >= 2 bins with n_valid > 0 and balanced_sum > 0, normalised to sum 1. This is cooltools' expected
(balanced, valid pixel pairs only), i.e. the same denominator the O/E uses. No distance cap.
Slopes: least-squares slope of log10 P vs log10 s (s in bp) over fixed ranges, on the unbinned
distances; a range needs >= 3 distances.
"""
from __future__ import annotations

import numpy as np
import polars as pl

from config import EXPECTED_DB, POLARS_S3_OPTIONS
from services.common import join_uri

BIN_BP = {"10kbp": 10_000, "50kbp": 50_000, "100kbp": 100_000}
AUTOSOMES = [f"chr{i}" for i in range(1, 23)]
# slope ranges (bp); the 20-200 kb range needs 10 or 50 kb bins to have >= 3 distances
SLOPES = {"s20_200k": (2e4, 2e5), "s200k_1M": (2e5, 1e6), "s200k_2M": (2e5, 2e6),
          "s2_10M": (2e6, 1e7), "s10_50M": (1e7, 5e7)}
META_COLS = ["AtlasCellLineage", "AtlasCellType", "AtlasTissue", "DiseaseType", "Assay", "AtlasSampleType",
             "LabOfOrigin", "total_cis_contacts"]


def _scan(kind: str, resolution: str) -> pl.LazyFrame:
    path = join_uri(EXPECTED_DB, f"{kind}_{resolution}.parquet")
    return pl.scan_parquet(str(path), storage_options=POLARS_S3_OPTIONS)


def pooled(atlas_ids: list[str], resolution: str, chroms: list[str] | None = None) -> pl.DataFrame:
    """Per sample and distance: summed n_valid and balanced_sum over `chroms` (default: autosomes, read
    from the pre-pooled table)."""
    if chroms is None or sorted(chroms) == sorted(AUTOSOMES):
        lf = _scan("decay_autosomes", resolution).filter(pl.col("AtlasID").is_in(atlas_ids))
    else:
        lf = (_scan("expected", resolution)
              .filter(pl.col("AtlasID").is_in(atlas_ids) & pl.col("chrom").is_in(chroms))
              .group_by("AtlasID", "dist").agg(pl.col("n_valid").sum(), pl.col("balanced_sum").sum()))
    return lf.select("AtlasID", "dist", "n_valid", "balanced_sum").collect()


def p_of_s(pool: pl.DataFrame, resolution: str) -> pl.DataFrame:
    """AtlasID, s (bp), P (normalised to sum 1 per sample over d >= 2)."""
    return (pool.filter((pl.col("dist") >= 2) & (pl.col("n_valid") > 0) & (pl.col("balanced_sum") > 0))
            .with_columns((pl.col("balanced_sum") / pl.col("n_valid")).alias("P"),
                          (pl.col("dist").cast(pl.Float64) * BIN_BP[resolution]).alias("s"))
            .with_columns(pl.col("P") / pl.col("P").sum().over("AtlasID"))
            .select("AtlasID", "s", "P").sort("AtlasID", "s"))


def _slope(s: np.ndarray, p: np.ndarray, lo: float, hi: float) -> float | None:
    m = (s >= lo) & (s <= hi)
    if m.sum() < 3:
        return None
    return float(np.polyfit(np.log10(s[m]), np.log10(p[m]), 1)[0])


def _log_bin(s: np.ndarray, p: np.ndarray, per_decade: int) -> tuple[np.ndarray, np.ndarray]:
    """Geometric-mean P per log10 bin (per_decade bins per decade); centre = geometric-mean s."""
    k = np.floor(np.log10(s) * per_decade).astype(np.int64)
    out_s, out_p = [], []
    for b in np.unique(k):
        m = k == b
        out_s.append(10 ** np.log10(s[m]).mean()); out_p.append(10 ** np.log10(p[m]).mean())
    return np.array(out_s), np.array(out_p)


def curves(ps: pl.DataFrame, log_bins: int) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    out = {}
    for (aid,), g in ps.group_by("AtlasID", maintain_order=True):
        s, p = g["s"].to_numpy(), g["P"].to_numpy()
        out[aid] = _log_bin(s, p, log_bins) if log_bins > 0 else (s, p)
    return out


def slopes(ps: pl.DataFrame) -> dict[str, dict[str, float | None]]:
    out = {}
    for (aid,), g in ps.group_by("AtlasID", maintain_order=True):
        s, p = g["s"].to_numpy(), g["P"].to_numpy()
        out[aid] = {k: _slope(s, p, lo, hi) for k, (lo, hi) in SLOPES.items()}
    return out


def local_slope(s: np.ndarray, p: np.ndarray) -> np.ndarray:
    """d log P / d log s between consecutive points (len - 1 values, at the midpoints)."""
    return np.diff(np.log10(p)) / np.diff(np.log10(s))


def group_summary(cv: dict[str, tuple[np.ndarray, np.ndarray]]) -> pl.DataFrame:
    """Median and IQR of P per (log-binned) distance across samples, with n."""
    long = pl.concat([pl.DataFrame({"AtlasID": aid, "s": s, "P": p}) for aid, (s, p) in cv.items()])
    long = long.with_columns(pl.col("s").log10().round(4).alias("_k"))
    return (long.group_by("_k").agg(pl.col("s").median().alias("s"), pl.col("P").median().alias("median"),
                                    pl.col("P").quantile(0.25).alias("q25"), pl.col("P").quantile(0.75).alias("q75"),
                                    pl.len().alias("n"))
            .sort("_k").drop("_k"))


def expected_rows(atlas_ids: list[str], resolution: str, chroms: list[str] | None) -> pl.DataFrame:
    lf = _scan("expected", resolution).filter(pl.col("AtlasID").is_in(atlas_ids))
    if chroms:
        lf = lf.filter(pl.col("chrom").is_in(chroms))
    return lf.select("AtlasID", "chrom", "dist", "n_valid", "balanced_sum", "expected").collect()
