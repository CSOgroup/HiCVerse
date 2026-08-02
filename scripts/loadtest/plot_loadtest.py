#!/usr/bin/env python3
"""
Load-test figure for the thesis (chapter 4).

Reads a summary_<stamp>.md produced by bench.py and renders a 3-panel figure:
  A  concurrency saturation — p95 latency vs throughput (the case for the limit)
  B  peak memory vs concurrency (the case for mem_limit)
  C  p95 vs cohort size (a single query scales gently; concurrency is the binding axis)

Uses the pre-fix run by default — it characterises the raw compute and motivates
the concurrency limit that was then set to the measured knee.

Usage:
    python3 plot_loadtest.py [results/summary_<stamp>.md]
Outputs: figures/loadtest.pdf (vector, for LaTeX) and figures/loadtest.png
"""
from __future__ import annotations

import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).parent
DEFAULT_SUMMARY = HERE / "results" / "summary_20260723T143613Z.md"
OUTDIR = HERE / "figures"

VIOLET = "#9333ea"
ORANGE = "#ff8f6b"
INK = "#1f2430"
GRID = "#d7d9e0"


def parse_summary(path: Path) -> list[dict]:
    """Parse the pipe-table rows out of a bench.py markdown summary."""
    rows: list[dict] = []
    cols: list[str] | None = None
    for line in path.read_text().splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if "scenario" in cells and cols is None:
            cols = cells
            continue
        if cols is None or set("".join(cells)) <= set("-: "):
            continue
        if len(cells) == len(cols):
            rows.append(dict(zip(cols, cells)))
    return rows


def num(v: str):
    try:
        return float(v)
    except (ValueError, TypeError):
        return None


def main() -> None:
    summary = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SUMMARY
    rows = parse_summary(summary)

    conc = sorted(
        (r for r in rows if r.get("kind") == "concurrency"),
        key=lambda r: num(r["concurrency"]),
    )
    cohort = sorted(
        (r for r in rows if r.get("kind") == "cohort_sweep"
         and r["scenario"].startswith("compare_cohort")),
        key=lambda r: num(r["cohort_n"]),
    )
    if not conc:
        sys.exit(f"No concurrency rows found in {summary}")

    c_x = [num(r["concurrency"]) for r in conc]
    c_p95 = [num(r["p95_s"]) for r in conc]
    c_rps = [num(r["rps"]) for r in conc]
    c_mem = [num(r["peak_mb"]) / 1024 for r in conc]  # GB

    plt.rcParams.update({
        "font.size": 9, "axes.edgecolor": INK, "axes.labelcolor": INK,
        "xtick.color": INK, "ytick.color": INK, "axes.linewidth": 0.8,
        "svg.fonttype": "none",
    })
    fig, (axA, axB, axC) = plt.subplots(1, 3, figsize=(9.6, 2.9))

    # ── Panel A: concurrency saturation ─────────────────────────────────
    axA.plot(c_x, c_p95, "o-", color=VIOLET, lw=2, label="p95 latency")
    axA.set_xscale("log", base=2)
    axA.set_xticks(c_x); axA.set_xticklabels([str(int(x)) for x in c_x])
    axA.set_xlabel("concurrent region comparisons")
    axA.set_ylabel("p95 latency (s)", color=VIOLET)
    axA.tick_params(axis="y", labelcolor=VIOLET)
    axA.grid(True, color=GRID, lw=0.6, alpha=0.7)

    axA2 = axA.twinx()
    axA2.plot(c_x, c_rps, "s--", color=ORANGE, lw=2, label="throughput")
    axA2.set_ylabel("throughput (req/s)", color=ORANGE)
    axA2.tick_params(axis="y", labelcolor=ORANGE)
    axA2.set_ylim(0, max(c_rps) * 1.6)

    axA.axvline(2, color=INK, ls=":", lw=1)
    axA.annotate("operating\nlimit (2)", xy=(2, max(c_p95) * 0.5),
                 xytext=(2.4, max(c_p95) * 0.62), fontsize=7.5, color=INK)
    axA.set_title("$\\mathbf{A}$  Throughput saturates at 2;\nlatency does not", fontsize=9, loc="left")

    # ── Panel B: peak memory vs concurrency ─────────────────────────────
    bars = axB.bar([str(int(x)) for x in c_x], c_mem, color=VIOLET, alpha=0.85, width=0.62)
    axB.set_xlabel("concurrent region comparisons")
    axB.set_ylabel("peak container memory (GB)")
    axB.grid(True, axis="y", color=GRID, lw=0.6, alpha=0.7)
    for b, m in zip(bars, c_mem):
        axB.text(b.get_x() + b.get_width() / 2, m + 0.3, f"{m:.1f}",
                 ha="center", va="bottom", fontsize=7.5, color=INK)
    axB.set_ylim(0, max(c_mem) * 1.15)
    axB.set_title("$\\mathbf{B}$  Peak memory grows ~7$\\times$\nwith concurrency", fontsize=9, loc="left")

    # ── Panel C: latency vs cohort size ─────────────────────────────────
    if cohort:
        n_x = [num(r["cohort_n"]) for r in cohort]
        n_p95 = [num(r["p95_s"]) for r in cohort]
        axC.plot(n_x, n_p95, "o-", color=ORANGE, lw=2)
        axC.set_xlabel("samples per group")
        axC.set_ylabel("p95 latency (s)")
        axC.set_ylim(0, max(n_p95) * 1.4)
        axC.grid(True, color=GRID, lw=0.6, alpha=0.7)
        axC.set_title("$\\mathbf{C}$  A single comparison scales\ngently with group size", fontsize=9, loc="left")
    else:
        axC.axis("off")

    fig.tight_layout()
    OUTDIR.mkdir(exist_ok=True)
    for ext in ("pdf", "png"):
        fig.savefig(OUTDIR / f"loadtest.{ext}", dpi=200, bbox_inches="tight")
    print(f"wrote {OUTDIR/'loadtest.pdf'} and {OUTDIR/'loadtest.png'}")


if __name__ == "__main__":
    main()
