#!/usr/bin/env python3
"""Cluster the subcompartment UMAP and write AtlasID -> cluster as a sidecar table.

Deliberately NOT a change to the master. The master already carries a `clusters` column
from release 1 (18 clusters, filled for all 794 samples) which release 2 inherited with
267 nulls — the samples added since were never assigned. Rather than overwrite that or
half-fill it, this writes a separate table keyed by AtlasID, so a demo figure can join it
and nothing that reads the master sees a new column.

Clusters come from HDBSCAN on the 2-D UMAP coordinates rather than on the underlying
subcompartment features. That is the right choice *for a figure* and the wrong one for an
analysis: clustering the projection makes the labels agree with the blobs a viewer sees,
at the cost of inheriting whatever the projection distorted. Do not reuse these as an
analysis result.

Variant OBS (observed subcompartments, no imputation) — of the three variants covering all
1026 embedded samples it has the best lineage silhouette (-0.062 against -0.068 for CC and
-0.081 for IMP) and is the least processed. IMP_CLEAN scores similarly but covers only 796.

Usage:
    python3 scripts/utils/umap_clusters.py [--min-cluster-size 15] [--variant OBS]
"""
import argparse
from pathlib import Path

import numpy as np
import polars as pl
from sklearn.cluster import HDBSCAN

ROOT = Path(__file__).resolve().parents[2]
EMBEDDING = ROOT / "notes/umap_subcomp/embedding.tsv"
MASTER = ROOT / "data/release2/metadata/master/MasterTable_full_metadata.csv"
OUT = ROOT / "data/hv_metadata/MasterTable_umapClusters.tsv"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", default="OBS")
    ap.add_argument("--min-cluster-size", type=int, default=15)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()

    emb = (
        pl.read_csv(EMBEDDING, separator="\t", infer_schema_length=5000)
        .filter(pl.col("variant") == args.variant)
        .select("AtlasID", "UMAP1", "UMAP2")
    )
    if emb.is_empty():
        raise SystemExit(f"no rows for variant {args.variant!r} in {EMBEDDING}")

    xy = emb.select("UMAP1", "UMAP2").to_numpy()
    labels = HDBSCAN(min_cluster_size=args.min_cluster_size).fit_predict(xy)
    emb = emb.with_columns(pl.Series("umap_cluster", labels, dtype=pl.Int32))

    master = pl.read_csv(MASTER, infer_schema_length=5000).select(
        "AtlasID", "AtlasCellLineage", "AtlasCellType"
    )
    # Left join FROM the master: every sample gets a row, and the ones the embedding does
    # not cover are visibly null rather than silently absent.
    out = master.join(emb, on="AtlasID", how="left")

    # A cluster's dominant lineage, so a legend can read "c03 Lymphoid" instead of "3".
    named = (
        out.filter(pl.col("umap_cluster").is_not_null() & (pl.col("umap_cluster") >= 0))
        .group_by("umap_cluster", "AtlasCellLineage")
        .len()
        .sort("len", descending=True)
        .group_by("umap_cluster")
        .first()
        .select(
            "umap_cluster",
            pl.format("c{}", pl.col("umap_cluster").cast(pl.String).str.pad_start(2, "0"))
            .alias("_n"),
            pl.col("AtlasCellLineage").alias("_lin"),
            pl.col("len").alias("_n_dom"),
        )
        .with_columns(pl.format("{} {}", pl.col("_n"), pl.col("_lin")).alias("umap_cluster_label"))
        .select("umap_cluster", "umap_cluster_label")
    )

    out = (
        out.join(named, on="umap_cluster", how="left")
        .with_columns(
            pl.when(pl.col("umap_cluster").is_null())
            .then(pl.lit("not embedded"))
            .when(pl.col("umap_cluster") < 0)
            .then(pl.lit("unassigned"))
            .otherwise(pl.col("umap_cluster_label"))
            .alias("umap_cluster_label")
        )
        .select("AtlasID", "umap_cluster", "umap_cluster_label", "UMAP1", "UMAP2")
        .sort("AtlasID")
    )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    out.write_csv(args.out, separator="\t")

    embedded = out.filter(pl.col("umap_cluster").is_not_null()).height
    noise = out.filter(pl.col("umap_cluster") == -1).height
    k = out.filter(pl.col("umap_cluster") >= 0)["umap_cluster"].n_unique()
    print(f"{args.out}")
    print(f"  {out.height} samples in the master, {embedded} embedded "
          f"({out.height - embedded} not in the {args.variant} UMAP)")
    print(f"  {k} clusters, {noise} unassigned ({100 * noise / embedded:.1f}% of embedded)")
    summary = (
        out.filter(pl.col("umap_cluster") >= 0)
        .group_by("umap_cluster_label").len().sort("umap_cluster_label")
    )
    with pl.Config(tbl_rows=40):
        print(summary)


main()
