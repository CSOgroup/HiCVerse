/**
 * Renderers shared by the genome browser, the compare-regions matrix and the rank-profile
 * chart. Each of these draws into a caller-supplied <g> using a caller-supplied scale, so
 * the same visual can be aligned to whatever geometry the host component already has.
 *
 * These live here rather than as private methods on one component because they are now
 * needed by three. The backend already demonstrates what the alternative costs: three
 * definitions of the parquet shard size, three `group_path` functions with three different
 * argument orders, two `validate_resolution`s — all agreeing today, none guaranteed to keep
 * agreeing. See notes/critical.org.
 */
import { ScaleLinear, Selection, area as d3Area, curveMonotoneX, line as d3Line, pointer } from 'd3';
import { chartColors } from './theme-colors';

export const GENE_PLUS_COLOR  = '#60a5fa';
export const GENE_MINUS_COLOR = '#f472b6';

/** Past this many visible genes (after collapsing transcripts) the detailed form is
 *  unreadable and slow, so the renderer switches to a density band — the same handoff IGV
 *  makes past its expanded threshold. chr1 holds 2,975 symbols across 8,739 transcripts;
 *  drawn in detail that is tens of thousands of SVG nodes repainted on every interaction. */
export const DENSE_GENE_LIMIT = 250;

export interface GeneTrackOpts {
  /** Pixel width of the plot area — features are clamped to it. */
  width: number;
  /** Genomic window actually on screen; features outside it are dropped. */
  viewStart: number;
  viewEnd: number;
  /** Total track height. Two lanes are packed into it: + above, − below. */
  height: number;
  /** Draw the +/− lane markers and the centre line. Off for compact hosts. */
  showLanes?: boolean;
}

/**
 * RefSeq-style gene track: transcript spine, CDS block, strand arrow and a symbol label,
 * degrading to a density band when the view holds too many features to draw distinctly.
 *
 * `genes` is the raw annotation payload — field names are read defensively because the
 * shipped table and the older UCSC responses disagree on some of them.
 */
export function drawGeneTrack(
  geneG:  Selection<SVGGElement, unknown, null, undefined>,
  genes:  any[],
  xScale: ScaleLinear<number, number>,
  opts:   GeneTrackOpts,
): void {
  const { width, viewStart, viewEnd, height, showLanes = true } = opts;

  const barH     = 6;
  const plusMid  = Math.floor(height * 0.26);
  const minusMid = Math.floor(height * 0.74);

  if (showLanes) {
    geneG.append('line')
      .attr('x1', 0).attr('x2', width)
      .attr('y1', height / 2).attr('y2', height / 2)
      .attr('stroke', 'rgba(255,255,255,0.04)');

    geneG.append('text').attr('x', -4).attr('y', plusMid + 3)
      .attr('text-anchor', 'end').attr('fill', GENE_PLUS_COLOR).attr('font-size', 7)
      .attr('font-family', 'Inter, system-ui, sans-serif').text('+');
    geneG.append('text').attr('x', -4).attr('y', minusMid + 3)
      .attr('text-anchor', 'end').attr('fill', GENE_MINUS_COLOR).attr('font-size', 7)
      .attr('font-family', 'Inter, system-ui, sans-serif').text('−');
  }

  // Sorted and uncapped. An earlier version capped at 80 *after* filtering but *before*
  // ordering, so which features survived depended on the order rows arrived in and they
  // appeared and vanished while panning.
  const inView = genes.filter((gene: any) => {
    const s = gene.txStart ?? gene.chromStart ?? 0;
    const e = gene.txEnd   ?? gene.chromEnd   ?? 0;
    return e >= viewStart && s <= viewEnd;
  });

  // Collapse transcripts to one feature per gene symbol per strand. The annotation holds
  // one row per *transcript* — 93,455 rows for 29,949 symbols — so drawing rows directly
  // painted every multi-transcript gene several times over, stacking spines, CDS blocks
  // and arrows on the same pixels. Collapsing to the union span is IGV's collapsed mode
  // and is what makes a single clean box per gene.
  const merged = new Map<string, any>();
  for (const gene of inView) {
    const s      = gene.txStart ?? gene.chromStart ?? 0;
    const e      = gene.txEnd   ?? gene.chromEnd   ?? 0;
    const strand = gene.strand ?? '+';
    const name   = gene.name2 ?? gene.geneName ?? gene.name ?? '';
    // Unnamed rows cannot be grouped by symbol, so key them by position to keep them distinct.
    const key    = name ? `${name}|${strand}` : `@${s}-${e}|${strand}`;
    const prev   = merged.get(key);
    if (!prev) {
      merged.set(key, {
        ...gene, name2: name, strand,
        txStart: s, txEnd: e,
        cdsStart: gene.cdsStart ?? s, cdsEnd: gene.cdsEnd ?? e,
      });
    } else {
      prev.txStart  = Math.min(prev.txStart, s);
      prev.txEnd    = Math.max(prev.txEnd, e);
      prev.cdsStart = Math.min(prev.cdsStart, gene.cdsStart ?? s);
      prev.cdsEnd   = Math.max(prev.cdsEnd, gene.cdsEnd ?? e);
    }
  }

  const visible = [...merged.values()].sort((a: any, b: any) => a.txStart - b.txStart);

  if (visible.length > DENSE_GENE_LIMIT) {
    drawGenesDense(geneG, visible, xScale, { width, plusMid, minusMid, barH });
    return;
  }

  // One label per symbol per lane (the source holds one row per transcript), and only
  // where it will not collide with the previous label in that lane.
  const drawnNamesPlus  = new Set<string>();
  const drawnNamesMinus = new Set<string>();
  const labelRight = { plus: -Infinity, minus: -Infinity };

  visible.forEach((gene: any) => {
    const txS  = gene.txStart  ?? gene.chromStart ?? 0;
    const txE  = gene.txEnd    ?? gene.chromEnd   ?? 0;
    const cdsS = gene.cdsStart ?? txS;
    const cdsE = gene.cdsEnd   ?? txE;
    const isPlus = (gene.strand ?? '+') === '+';
    const color  = isPlus ? GENE_PLUS_COLOR : GENE_MINUS_COLOR;
    const ymid   = isPlus ? plusMid : minusMid;

    const x1 = Math.max(0, Math.min(xScale(txS), width));
    const x2 = Math.max(0, Math.min(xScale(txE), width));
    const w  = x2 - x1;
    if (w <= 0) return;

    geneG.append('line')
      .attr('x1', x1).attr('x2', x2)
      .attr('y1', ymid).attr('y2', ymid)
      .attr('stroke', color).attr('stroke-width', 1).attr('opacity', 0.45);

    const cx1 = Math.max(0, Math.min(xScale(cdsS), width));
    const cx2 = Math.max(0, Math.min(xScale(cdsE), width));
    const cw  = cx2 - cx1;
    if (cw > 0) {
      geneG.append('rect')
        .attr('x', cx1).attr('y', ymid - Math.floor(barH / 2))
        .attr('width', cw).attr('height', barH)
        .attr('fill', color).attr('opacity', 0.65)
        .attr('rx', 1.5);
    }

    const aw = isPlus ? Math.min(x2 + 5, width) : Math.max(x1 - 5, 0);
    geneG.append('polygon')
      .attr('points', isPlus
        ? `${aw - 6},${ymid - 3} ${aw},${ymid} ${aw - 6},${ymid + 3}`
        : `${aw + 6},${ymid - 3} ${aw},${ymid} ${aw + 6},${ymid + 3}`)
      .attr('fill', color).attr('opacity', 0.80);

    // Label width is estimated from the character count rather than measured: getBBox
    // forces a synchronous layout per label, which this redraw path cannot afford.
    const name       = gene.name2 ?? gene.geneName ?? gene.name ?? '';
    const drawnNames = isPlus ? drawnNamesPlus : drawnNamesMinus;
    const shown      = name.length > 14 ? name.slice(0, 13) + '…' : name;
    const halfLabel  = (shown.length * 4.6) / 2;
    const lxWanted   = Math.max(2, Math.min((x1 + x2) / 2, width - 2));
    const lane       = isPlus ? 'plus' : 'minus';
    const fits       = lxWanted - halfLabel > labelRight[lane] + 4;

    if (w > 20 && name && !drawnNames.has(name) && fits) {
      drawnNames.add(name);
      labelRight[lane] = lxWanted + halfLabel;
      const ly = isPlus ? ymid - Math.floor(barH / 2) - 3 : ymid + Math.floor(barH / 2) + 9;
      geneG.append('text')
        .attr('x', lxWanted).attr('y', ly)
        .attr('text-anchor', 'middle')
        .attr('fill', chartColors().textMuted).attr('font-size', 9)
        .attr('font-family', 'Inter, system-ui, sans-serif')
        .text(shown);
    }
  });

  drawGeneHover(geneG, visible, xScale, { width, plusMid, minusMid, barH });
}

/**
 * Hover-to-name layer for the gene track.
 *
 * A static label is only painted when the gene renders wider than 20px and clears the
 * previous label in its lane, so short genes and dense stretches are silently unnamed —
 * which is precisely when you want to know what you are looking at. This gives every
 * gene a name on hover regardless of how narrow it is.
 *
 * The hit target is widened to MIN_HIT px around narrow genes. Without that, a 7.5 kb
 * gene at whole-chromosome zoom is a sub-pixel sliver that cannot realistically be
 * pointed at, and the feature would help exactly the cases it was added for least.
 */
function drawGeneHover(
  geneG:  Selection<SVGGElement, unknown, null, undefined>,
  visible: any[],
  xScale: ScaleLinear<number, number>,
  dims:   { width: number; plusMid: number; minusMid: number; barH: number },
): void {
  const { width, plusMid, minusMid, barH } = dims;
  const MIN_HIT = 7;
  // Clamped to the lane separation. In region-compare the whole track is 30px, putting
  // the two lane centres 15px apart, so an unclamped 16px hit row would overlap its
  // neighbour and one strand would intercept hovers meant for the other.
  const laneGap = Math.abs(minusMid - plusMid);
  const rowH    = Math.max(8, Math.min(barH + 10, laneGap - 1));

  // Appended last so it sits above the glyphs and receives the pointer first.
  const hoverG = geneG.append('g').attr('class', 'gene-hover');
  const labelG = hoverG.append('g')
    .attr('class', 'gene-hover__label')
    .style('display', 'none')
    .style('pointer-events', 'none');

  const labelBg = labelG.append('rect')
    .attr('rx', 3)
    .attr('fill', 'rgba(10, 12, 18, 0.92)')
    .attr('stroke', 'rgba(255,255,255,0.18)');

  const labelTx = labelG.append('text')
    .attr('font-size', 11)
    .attr('font-weight', 600)
    .attr('font-family', 'Inter, system-ui, sans-serif')
    .attr('dominant-baseline', 'middle');

  const show = (px: number, py: number, name: string, color: string) => {
    labelTx.attr('fill', color).text(name);
    // Width is estimated from character count for the same reason the static labels
    // are: getBBox on every pointermove forces a synchronous layout.
    const w = Math.max(24, name.length * 6.4 + 12);
    const h = 18;
    // Clamp inside the plot so a gene near either edge does not push the label out.
    const bx = Math.max(0, Math.min(px - w / 2, width - w));
    const by = py - h - 6;
    labelBg.attr('x', bx).attr('y', by).attr('width', w).attr('height', h);
    labelTx.attr('x', bx + w / 2).attr('y', by + h / 2).attr('text-anchor', 'middle');
    labelG.style('display', null);
  };

  visible.forEach((gene: any) => {
    const txS = gene.txStart ?? gene.chromStart ?? 0;
    const txE = gene.txEnd   ?? gene.chromEnd   ?? 0;
    const name = gene.name2 ?? gene.geneName ?? gene.name ?? '';
    if (!name) return;

    const isPlus = (gene.strand ?? '+') === '+';
    const color  = isPlus ? GENE_PLUS_COLOR : GENE_MINUS_COLOR;
    const ymid   = isPlus ? plusMid : minusMid;

    const x1 = Math.max(0, Math.min(xScale(txS), width));
    const x2 = Math.max(0, Math.min(xScale(txE), width));
    if (x2 - x1 <= 0 && x2 <= 0) return;

    const hitW = Math.max(MIN_HIT, x2 - x1);
    const hitX = Math.max(0, Math.min((x1 + x2) / 2 - hitW / 2, width - hitW));

    hoverG.append('rect')
      .attr('x', hitX)
      .attr('y', ymid - rowH / 2)
      .attr('width', hitW)
      .attr('height', rowH)
      .attr('fill', 'transparent')
      .style('cursor', 'pointer')
      .on('mouseenter mousemove', function (event: any) {
        const [mx] = pointer(event, geneG.node() as any);
        show(mx, ymid - barH / 2, name, color);
      })
      .on('mouseleave', () => labelG.style('display', 'none'));
  });

  // Keep the label above the hit rects, which are appended as the loop runs.
  labelG.raise();
}

/**
 * Dense fallback: every transcript is rasterised into a per-strand column mask, then
 * contiguous runs are emitted as single rects, so element count is bounded by the pixel
 * width rather than the feature count. Exon structure, arrows and labels are dropped —
 * none survive being drawn sub-pixel.
 */
function drawGenesDense(
  geneG:  Selection<SVGGElement, unknown, null, undefined>,
  genes:  any[],
  xScale: ScaleLinear<number, number>,
  geom:   { width: number; plusMid: number; minusMid: number; barH: number },
): void {
  const w = Math.max(1, Math.round(geom.width));
  const mask = { plus: new Uint8Array(w + 1), minus: new Uint8Array(w + 1) };

  for (const gene of genes) {
    const txS = gene.txStart ?? gene.chromStart ?? 0;
    const txE = gene.txEnd   ?? gene.chromEnd   ?? 0;
    const a   = Math.max(0, Math.min(w, Math.floor(xScale(txS))));
    const b   = Math.max(0, Math.min(w, Math.ceil(xScale(txE))));
    const m   = (gene.strand ?? '+') === '+' ? mask.plus : mask.minus;
    for (let x = a; x <= b; x++) m[x] = 1;
  }

  ([['plus', geom.plusMid, GENE_PLUS_COLOR], ['minus', geom.minusMid, GENE_MINUS_COLOR]] as const)
    .forEach(([lane, ymid, color]) => {
      const m = mask[lane];
      let runStart = -1;
      for (let x = 0; x <= w + 1; x++) {
        const on = x <= w && m[x] === 1;
        if (on && runStart < 0) runStart = x;
        if (!on && runStart >= 0) {
          geneG.append('rect')
            .attr('x', runStart)
            .attr('y', ymid - Math.floor(geom.barH / 2))
            .attr('width', Math.max(1, x - runStart))
            .attr('height', geom.barH)
            .attr('fill', color).attr('opacity', 0.55)
            .attr('rx', 1);
          runStart = -1;
        }
      }
    });

  geneG.append('text')
    .attr('x', w - 2).attr('y', Math.floor(geom.barH / 2))
    .attr('text-anchor', 'end')
    .attr('fill', chartColors().textFaint).attr('font-size', 7).attr('font-style', 'italic')
    .attr('font-family', 'Inter, system-ui, sans-serif')
    .text(`${genes.length.toLocaleString()} genes — zoom in for detail`);
}

/**
 * Plain-language meaning of a Calder compartment rank.
 *
 * The rank is continuous on [0, 1] and the number alone says nothing to a reader who
 * does not already know the convention. 1 is the A end (open, active chromatin) and 0
 * the B end (closed, inactive), with the A/B split at 0.5 — so values sitting on that
 * boundary are genuinely ambiguous rather than weakly one or the other, and are named
 * as such instead of being rounded into a side.
 */
export function rankLabel(rank: number): string {
  if (rank > 0.55) return 'euchromatin (active)';
  if (rank < 0.45) return 'heterochromatin (inactive)';
  return 'intermediate';
}

/** Short form, for axis ends and other places without room for the parenthetical. */
export const RANK_HIGH_LABEL = 'euchromatin (active)';
export const RANK_MID_LABEL  = 'intermediate';
export const RANK_LOW_LABEL  = 'heterochromatin (inactive)';

export interface RankBinLike {
  start: number;
  end: number;
  mean_rank?: number | null;
  std_rank?: number | null;
}

/**
 * Compartment rank as a mean line with a shaded ±std band, clamped to [0, 1].
 *
 * Bins with a null mean are treated as undefined rather than zero, so gaps in Calder
 * coverage break the line instead of dragging it to the floor.
 */
export function drawRankBand(
  g:      Selection<SVGGElement, unknown, null, undefined>,
  data:   RankBinLike[],
  xScale: ScaleLinear<number, number>,
  yScale: ScaleLinear<number, number>,
  color:  string,
  opts:   { lineWidth?: number; fillOpacity?: number } = {},
): void {
  const isDefined = (d: RankBinLike) => d.mean_rank != null && isFinite(d.mean_rank);
  const mid = (d: RankBinLike) => xScale((d.start + d.end) / 2);

  const area = d3Area<RankBinLike>()
    .defined(isDefined)
    .x(mid)
    .y0(d => yScale(Math.max(0, (d.mean_rank as number) - (d.std_rank ?? 0))))
    .y1(d => yScale(Math.min(1, (d.mean_rank as number) + (d.std_rank ?? 0))))
    .curve(curveMonotoneX);

  g.append('path')
    .datum(data)
    .attr('d', area)
    .attr('fill', color)
    .attr('fill-opacity', opts.fillOpacity ?? 0.18);

  const line = d3Line<RankBinLike>()
    .defined(isDefined)
    .x(mid)
    .y(d => yScale(d.mean_rank as number))
    .curve(curveMonotoneX);

  g.append('path')
    .datum(data)
    .attr('d', line)
    .attr('fill', 'none')
    .attr('stroke', color)
    .attr('stroke-width', opts.lineWidth ?? 1.8);
}
