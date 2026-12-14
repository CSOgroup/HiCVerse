"""Your regions: annotate a BED of genomic regions against the domains of every selected map.

For each region and a cohort of maps (overall, and per lineage):
  - the share of maps in which the region lies in each CALDER sub-compartment (8 levels) and in A / B.
    When a region spans several domains of one map, the label covering most of it counts for that map.
  - the share of maps (among those with TAD calls) in which at least half of the region lies inside a TAD.

The interval work is one polars-bio SQL interval join per chromosome against the domains table
(scripts/utils/build_domains_table.py), aggregated inside polars-bio's DataFusion engine, so region x map
pairs are never materialised in Python. Coordinates are 0-based, half-open throughout; the SQL route does
not run polars-bio's coordinate-system check, so the overlap condition is written out explicitly.

Only aggregates over maps are returned, never a map's own domains: per-map domain calls are held back with
the downloads while the embargo is on. With the embargo on, a group (the cohort, or a lineage within it)
needs at least `min_group` maps to be reported.
"""
from __future__ import annotations

import gzip
import io
import uuid

import polars as pl

CHROMS = [f"chr{i}" for i in range(1, 23)] + ["chrX"]
LEVELS = ["A.1.1", "A.1.2", "A.2.1", "A.2.2", "B.1.1", "B.1.2", "B.2.1", "B.2.2"]
_ALIASES = {**{str(i): f"chr{i}" for i in range(1, 23)}, "X": "chrX", "x": "chrX"}


class RegionInputError(ValueError):
    """The uploaded file is at fault; the message is safe to show to the caller."""


def read_bed(data: bytes, max_regions: int, max_width: int) -> tuple[pl.DataFrame, dict]:
    """Parse a BED (plain or gzip). Returns (regions, notes). Columns 1-3 required, column 4 kept as name."""
    if data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)
        except OSError:
            raise RegionInputError("The file looks gzip-compressed but could not be decompressed.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise RegionInputError("The file is not text (UTF-8).")
    rows, skipped_chrom, header_seen = [], 0, False
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.startswith(("#", "track", "browser")):
            continue
        f = line.rstrip("\n").split("\t")
        if len(f) < 3:
            f = line.split()
        if len(f) < 3:
            raise RegionInputError(f"Line {n}: expected at least 3 columns (chrom, start, end).")
        chrom = _ALIASES.get(f[0], f[0])
        try:
            start, end = int(f[1]), int(f[2])
        except ValueError:
            if not rows and not header_seen:   # one header line without '#', before any data
                header_seen = True
                continue
            raise RegionInputError(f"Line {n}: start and end must be integers.")
        if start < 0 or end <= start:
            raise RegionInputError(f"Line {n}: need 0 <= start < end.")
        if end - start > max_width:
            raise RegionInputError(f"Line {n}: region of {end - start:,} bp; the maximum is {max_width:,} bp.")
        if chrom not in CHROMS:
            skipped_chrom += 1
            continue
        name = f[3].strip()[:200] if len(f) > 3 else ""
        rows.append((chrom, start, end, name if name not in ("", ".") else None))   # "." = no name in BED
        if len(rows) > max_regions:
            raise RegionInputError(f"More than {max_regions:,} regions; split the file.")
    if not rows:
        raise RegionInputError("No regions on chr1-22 or chrX in the file.")
    df = pl.DataFrame(rows, schema={"chrom": pl.Utf8, "start": pl.Int64, "end": pl.Int64, "name": pl.Utf8},
                      orient="row").with_row_index("region_id").with_columns(pl.col("region_id").cast(pl.Int64))
    return df, {"n_regions": df.height, "skipped_other_chromosomes": skipped_chrom}


def _shares(counts: pl.DataFrame, keys: list[str]) -> pl.DataFrame:
    """counts: keys + label + n  ->  keys + n_maps + frac_A + frac_B + frac_<level> (wide)."""
    wide = counts.pivot(on="label", index=keys, values="n", aggregate_function="sum").fill_null(0)
    for lv in LEVELS:
        if lv not in wide.columns:
            wide = wide.with_columns(pl.lit(0, pl.UInt32).alias(lv))
    tot = pl.sum_horizontal(LEVELS)
    return wide.select(
        *keys, tot.alias("n_maps"),
        (pl.sum_horizontal([l for l in LEVELS if l.startswith("A")]) / tot).alias("frac_A"),
        (pl.sum_horizontal([l for l in LEVELS if l.startswith("B")]) / tot).alias("frac_B"),
        *[(pl.col(l) / tot).alias(f"frac_{l}") for l in LEVELS])


def annotate(regions: pl.DataFrame, lineage_of: dict[str, str], domains_uri, storage_options=None,
             min_group: int = 1) -> tuple[pl.DataFrame, dict]:
    """Annotate regions against the domains of the maps in `lineage_of` (AtlasID -> lineage).

    Returns one long table (one row per region and group; group "all" first, then each lineage) and a summary.
    """
    import polars_bio as pb

    ids = sorted(lineage_of)
    lin = pl.DataFrame({"AtlasID": ids, "lineage": [lineage_of[a] or "unknown" for a in ids]})
    tag = uuid.uuid4().hex[:10]
    t_reg, t_dom = f"reg_{tag}", f"dom_{tag}"
    cal_parts, tad_parts, tad_den = [], [], []

    scan = pl.scan_parquet(domains_uri, storage_options=storage_options) if storage_options else pl.scan_parquet(domains_uri)
    for chrom in [c for c in CHROMS if c in set(regions["chrom"].to_list())]:
        reg = regions.filter(pl.col("chrom") == chrom).select("region_id", "chrom", "start", "end") \
                     .with_columns(pl.col("start", "end").cast(pl.Int32))
        dom = (scan.filter((pl.col("chrom") == chrom) & pl.col("AtlasID").is_in(ids))
                   .select("AtlasID", "kind", "chrom", "start", "end", "label").collect()
                   .join(lin, on="AtlasID", how="inner")
                   .with_columns(pl.col("start", "end").cast(pl.Int32), pl.col("label").fill_null(""),
                                 pl.col("kind").cast(pl.Utf8)))
        # denominators for TAD shares: maps (per lineage) with TAD calls on this chromosome
        tad_den.append(dom.filter(pl.col("kind") == "tad").select("AtlasID", "lineage").unique()
                          .group_by("lineage").len("n_tad_maps").with_columns(pl.lit(chrom).alias("chrom")))
        pb.from_polars(t_reg, reg)
        pb.from_polars(t_dom, dom)
        try:
            out = pb.sql(f"""
                WITH ov AS (
                    SELECT p.region_id, d."AtlasID" AS aid, d.lineage, d.kind, d.label,
                           SUM(LEAST(p."end", d."end") - GREATEST(p.start, d.start)) AS bp
                    FROM {t_reg} p JOIN {t_dom} d
                      ON p.chrom = d.chrom AND p.start < d."end" AND p."end" > d.start
                    GROUP BY p.region_id, d."AtlasID", d.lineage, d.kind, d.label),
                cal AS (
                    SELECT region_id, lineage, label,
                           ROW_NUMBER() OVER (PARTITION BY region_id, aid ORDER BY bp DESC, label) AS rn
                    FROM ov WHERE kind = 'calder'),
                tad AS (
                    SELECT o.region_id, o.lineage, SUM(o.bp) AS bp, MAX(r."end" - r.start) AS width
                    FROM ov o JOIN {t_reg} r ON o.region_id = r.region_id
                    WHERE o.kind = 'tad' GROUP BY o.region_id, o.aid, o.lineage)
                SELECT 'calder' AS src, region_id, lineage, label, COUNT(*) AS n FROM cal WHERE rn = 1
                    GROUP BY region_id, lineage, label
                UNION ALL
                SELECT 'tad' AS src, region_id, lineage, '' AS label, COUNT(*) AS n FROM tad WHERE 2 * bp >= width
                    GROUP BY region_id, lineage""").collect()
        finally:
            pb.ctx.deregister_table(t_reg)
            pb.ctx.deregister_table(t_dom)
        out = out.rename({c: c.lower() for c in out.columns}).with_columns(pl.col("n").cast(pl.UInt32))
        cal_parts.append(out.filter(pl.col("src") == "calder").drop("src"))
        tad_parts.append(out.filter(pl.col("src") == "tad").select("region_id", "lineage", pl.col("n").alias("n_in_tad")))

    cal = pl.concat(cal_parts) if cal_parts else pl.DataFrame(schema={"region_id": pl.Int64, "lineage": pl.Utf8, "label": pl.Utf8, "n": pl.UInt32})
    tad = pl.concat(tad_parts) if tad_parts else pl.DataFrame(schema={"region_id": pl.Int64, "lineage": pl.Utf8, "n_in_tad": pl.UInt32})
    den = pl.concat(tad_den) if tad_den else pl.DataFrame(schema={"lineage": pl.Utf8, "n_tad_maps": pl.UInt32, "chrom": pl.Utf8})

    by_lin = _shares(cal, ["region_id", "lineage"])
    overall = _shares(cal.group_by("region_id", "label").agg(pl.col("n").sum()), ["region_id"]).with_columns(pl.lit("all").alias("lineage"))
    tad_lin = tad.group_by("region_id", "lineage").agg(pl.col("n_in_tad").sum())
    tad_all = tad.group_by("region_id").agg(pl.col("n_in_tad").sum()).with_columns(pl.lit("all").alias("lineage"))
    den_all = den.group_by("chrom").agg(pl.col("n_tad_maps").sum()).with_columns(pl.lit("all").alias("lineage"))

    def finish(shares, tads, dens):
        return (regions.select("region_id", "chrom", "start", "end", "name")
                .join(shares, on="region_id", how="inner")
                .join(tads, on=["region_id", "lineage"], how="left")
                .join(dens, on=["chrom", "lineage"], how="left")
                .with_columns(pl.col("n_in_tad").fill_null(0))
                .with_columns((pl.col("n_in_tad") / pl.col("n_tad_maps")).alias("frac_in_tad")))

    res = pl.concat([finish(overall, tad_all, den_all), finish(by_lin, tad_lin, den)], how="diagonal_relaxed")
    frac_cols = [c for c in res.columns if c.startswith("frac_")]
    small = pl.col("n_maps") < min_group
    res = res.with_columns([pl.when(small).then(None).otherwise(pl.col(c)).alias(c) for c in frac_cols]
                           + [pl.when(small).then(None).otherwise(pl.col("n_in_tad")).alias("n_in_tad"),
                              small.alias("suppressed")])
    res = (res.with_columns((pl.col("lineage") != "all").alias("_o"))
              .sort("_o", "region_id", "lineage").drop("_o")
              .select("region_id", "chrom", "start", "end", "name", "lineage", "n_maps", "frac_A", "frac_B",
                      *[f"frac_{l}" for l in LEVELS], "n_tad_maps", "n_in_tad", "frac_in_tad", "suppressed"))

    allrows = res.filter(pl.col("lineage") == "all")
    hist = (allrows.select((pl.col("frac_A") * 10).floor().clip(0, 9).cast(pl.Int32).alias("bin"))
                   .drop_nulls().group_by("bin").len().sort("bin"))
    counts = dict(zip(hist["bin"].to_list(), hist["len"].to_list()))
    lin_mean = (res.filter((pl.col("lineage") != "all") & ~pl.col("suppressed"))
                   .group_by("lineage").agg(pl.col("frac_A").mean().alias("mean_frac_A"),
                                            pl.col("frac_in_tad").mean().alias("mean_frac_in_tad"),
                                            pl.col("n_maps").max().alias("n_maps"))
                   .sort("mean_frac_A", descending=True))
    summary = {
        "n_regions": regions.height,
        "n_regions_annotated": allrows.height,
        "n_maps": len(ids),
        "median_frac_A": allrows["frac_A"].median(),
        "median_frac_in_tad": allrows["frac_in_tad"].median(),
        "frac_A_histogram": [counts.get(i, 0) for i in range(10)],
        "level_share": {l: allrows[f"frac_{l}"].mean() for l in LEVELS},
        "by_lineage": lin_mean.to_dicts(),
        "min_group": min_group,
    }
    return res, summary


def to_tsv(df: pl.DataFrame) -> bytes:
    buf = io.BytesIO()
    df.write_csv(buf, separator="\t")
    return buf.getvalue()
