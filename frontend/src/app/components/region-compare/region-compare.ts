import { Component, effect, inject, signal,
  Input,
  OnChanges,
  ElementRef,
  ViewChild,
  AfterViewInit, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Selection, axisBottom, interpolateRdBu, interpolateRgb, pointer, range, scaleLinear, select } from 'd3';

import { drawGeneTrack, drawRankBand, RANK_HIGH_LABEL, RANK_LOW_LABEL }
  from '../shared/genomic-tracks';
import { escapeHtml } from '../shared/escape-html';
import { WidthWatcher } from '../shared/width-watcher';
import { rasterImage, stripeFill } from '../shared/raster';
import { exportChartSvg, safeFilename } from '../shared/svg-export';
import { chartColors, ChartColors, fgAlpha } from '../shared/theme-colors';
import { ThemeService } from '../../services/theme.service';

type Palette = 'rdbu' | 'hicverse';
const PALETTES: Palette[] = ['rdbu', 'hicverse'];

function hicverseInterp(t: number): string {
  if (t <= 0.5) return interpolateRgb('#5b21b6', '#f8f8f8')(t * 2);
  return interpolateRgb('#f8f8f8', '#ff4500')((t - 0.5) * 2);
}

function paletteInterp(p: Palette): (t: number) => string {
  return p === 'hicverse' ? hicverseInterp : (t: number) => interpolateRdBu(t);
}

interface ContactBin {
  start1: number; end1: number;
  start2: number; end2: number;
  dist: number;
  log2_median: number | null;
  /** Group median, linear. 0 = most samples in the group saw no contact here; log2 is
   *  then undefined (log2_median null) but the pixel is not missing data. */
  median?: number | null;
  n_samples: number;
  n_contacts: number;
}

/** The group sizes /regions/compare_groups reports alongside each group's data. */
interface GroupCounts { n_samples?: number; n_requested?: number; n_unbalanced?: number }

/** "label (n=…)" — n is the group the medians were taken over; samples not balanced on this
 *  chromosome (null balanced values) are excluded server-side, and the title says so. */
function withN(label: string, g: GroupCounts | undefined): string {
  if (g?.n_samples == null) return label;
  return g.n_unbalanced
    ? `${label} (n=${g.n_samples}, ${g.n_unbalanced} unbalanced excluded)`
    : `${label} (n=${g.n_samples})`;
}

/** Fill for a group median of 0 — distinct from the grey of "no data". */
const ZERO_FILL = '#1f2937';
const isZero = (d: ContactBin | undefined) => d?.median === 0;

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  selector: 'app-region-compare',
  standalone: true,
  imports: [CommonModule],
  templateUrl: './region-compare.html',
  styleUrl: './region-compare.css',
})
export class RegionCompareComponent implements OnChanges, AfterViewInit {
  private readonly themeSvc = inject(ThemeService);

  /** Chart chrome for the active theme. A field, not a getter: chartColors()
      calls getComputedStyle, which must not run once per rendered datum. */
  private TC: ChartColors = chartColors();

  /** The SVG carries baked-in colours, so swapping the CSS tokens does not
      reach it — repaint whenever the theme changes. */
  private readonly themeRepaint = effect(() => {
    this.themeSvc.theme();
    if (this.chartRef) this.draw();
  });

  @Input() result: any = null;
  @Input() maxDist: number = 0;
  @Input() showDiff = false;

  // Annotation tracks drawn above the matrix. All optional and additive — the matrix must
  // still render if a fetch failed or returned nothing.
  /** Raw rows from /api/v1/annotations/genes. */
  @Input() genes: any[] = [];
  /** RankProfileResponse for each group, from /api/v1/compartments/rank_profile. */
  @Input() rankA: any = null;
  @Input() rankB: any = null;

  @ViewChild('chart', { static: false }) chartRef!: ElementRef<HTMLDivElement>;

  currentPalette: Palette = 'rdbu';
  /** Colour range (±) actually used, the user's override, and the data's largest |value|.
   *  Signals, not fields: autoMaxAbs is computed while drawing, and in this zoneless OnPush
   *  component a plain field changed there never reached the template, so the slider kept
   *  showing ±1.00 while the colours and the legend used the real range. */
  autoMaxAbs = signal(1);
  userMaxAbs = signal<number | null>(null);
  dataMaxAbs = signal(1);

  /** Auto colour range: the 98th percentile of |value|, so a few extreme pixels no longer set the
   *  scale and leave the rest of the map near white (it was the single largest |value|). Values
   *  beyond the range are drawn at the end colours, and the legend says so (≤ / ≥). */
  private static robustMax(vals: number[]): number {
    const a = vals.map(Math.abs).sort((x, y) => x - y);
    if (!a.length) return 1;
    return Math.max(0.1, a[Math.min(a.length - 1, Math.floor(0.98 * (a.length - 1)))]);
  }
  private ready = false;

  // ── Public helpers bound to template ───────────────────────────────────────
  cyclePalette() {
    const idx = (PALETTES.indexOf(this.currentPalette) + 1) % PALETTES.length;
    this.currentPalette = PALETTES[idx];
    this.draw();
  }

  paletteLabel(): string {
    return this.currentPalette === 'rdbu' ? 'RdBu palette' : 'HiCverse palette';
  }

  paletteSwatch(): string {
    const interp = paletteInterp(this.currentPalette);
    const stops = [0, 0.25, 0.5, 0.75, 1].map(t => interp(t)).join(', ');
    return `linear-gradient(to right, ${stops})`;
  }

  /** The slider reaches the data's largest |value|, so the full range stays one drag away. */
  sliderMax(): number {
    return Math.max(3, Math.ceil(this.dataMaxAbs() * 10) / 10);
  }

  onRangeInput(event: Event) {
    this.userMaxAbs.set(parseFloat((event.target as HTMLInputElement).value));
    this.draw();
  }

  resetRange() {
    this.userMaxAbs.set(null);
    this.draw();
  }

  /** Re-measure when the container's width changes (it was measured once, so a resize or a
   *  phone rotation left the chart overflowing or short until the next data change). */
  private readonly widthWatch = new WidthWatcher(() => { if (this.ready) this.draw(); });

  ngAfterViewInit(): void {
    this.ready = true;
    this.draw();
    this.widthWatch.observe(this.chartRef?.nativeElement);
  }

  ngOnChanges(): void {
    if (this.ready) this.draw();
  }

  // ── Core draw ──────────────────────────────────────────────────────────────
  /** Download this figure as a standalone SVG on a white ground. */
  exportSvg(): void {
    const r = this.result ?? {};
    exportChartSvg(
      this.chartRef.nativeElement,
      safeFilename(['hicverse', 'region', r.chrom, r.start, r.end,
                    this.showDiff ? 'diff' : 'split']),
      () => this.draw(),
    );
  }

  private draw(): void {
    this.TC = chartColors();
    const el = this.chartRef?.nativeElement;
    if (!el || !this.result) return;

    el.innerHTML = '';

    const { group_a, group_b, chrom, start: regionStart, end: regionEnd } = this.result;
    const dataA: ContactBin[] = (group_a?.data ?? []).filter((d: ContactBin) => d.dist > 0);
    const dataB: ContactBin[] = (group_b?.data ?? []).filter((d: ContactBin) => d.dist > 0);

    if (!dataA.length && !dataB.length) {
      el.innerHTML = '<p style="color:#94a3b8;padding:1rem">No contact data returned.</p>';
      return;
    }

    const allData = [...dataA, ...dataB];
    const binSize = allData[0].end1 - allData[0].start1;

    // The matrix is spanned by the bins actually returned, not by the requested
    // coordinates. The backend selects every bin *overlapping* the region, so when the
    // requested start is not a multiple of the bin size the first bin begins before it and
    // the last ends after it. Indexing off `regionStart` then produced negative indices and
    // indices of exactly nBins, both of which fall outside the drawn area — the matrix
    // appeared trimmed. That is invisible at 10kbp for round coordinates and shows up at
    // 50kbp and 100kbp, where far fewer starts happen to be bin-aligned.
    // reduce, not Math.min(...arr): the array reaches tens of thousands of bins and spread
    // would blow the argument limit.
    const gridStart = allData.reduce(
      (m, d) => Math.min(m, d.start1, d.start2), Number.POSITIVE_INFINITY);
    const gridEnd = allData.reduce(
      (m, d) => Math.max(m, d.end1, d.end2), Number.NEGATIVE_INFINITY);
    const nBins = Math.max(1, Math.round((gridEnd - gridStart) / binSize));

    // ci/cj helpers
    const ci = (d: ContactBin) => Math.round((d.start1 - gridStart) / binSize);
    const cj = (d: ContactBin) => Math.round((d.start2 - gridStart) / binSize);

    // Compute auto maxAbs from raw data (used by both modes)
    const rawVals = allData
      .map(d => d.log2_median)
      .filter((v): v is number => v !== null && isFinite(v));
    this.autoMaxAbs.set(RegionCompareComponent.robustMax(rawVals));
    this.dataMaxAbs.set(rawVals.length ? rawVals.reduce((m, v) => Math.max(m, Math.abs(v)), 0.01) : 1);
    const maxAbs = this.userMaxAbs() ?? this.autoMaxAbs();

    // Layout. Annotation tracks are stacked into extra headroom above the matrix, so the
    // geometry is unchanged when there is nothing to show.
    const containerW = el.clientWidth || 900;
    const tracksH = this.tracksHeight();
    // right margin holds the rotated Group A label, mirroring Group B on the left
    const margin = { top: 64 + tracksH, right: 64, bottom: 96, left: 90 };
    const innerW = containerW - margin.left - margin.right;
    // Matrix size is set first and the cell step derived from it, rather than the reverse.
    //
    // cellW used to be floored to a whole pixel and matrixPx built up from it, which
    // discarded the remainder of innerW / nBins on every column — up to nBins - 1 pixels
    // in total. At 200 bins in a 780px area that is floor(3.9) = 3, giving a 600px matrix
    // in a 780px panel. The waste grows with bin count, which is why it showed at 50kbp and
    // 100kbp (10 Mb and 20 Mb region caps, so counts run near the 200-bin ceiling) and not
    // at 10kbp, where the 2 Mb cap keeps counts low and the remainder rounds away.
    //
    // The 0.9 inset is deliberate: a square map running edge to edge crowds the panel and
    // leaves the annotation stack above it looking cramped.
    //
    // SVG is happy with a fractional step; cells are drawn a hair wider than it (cellDraw)
    // so crispEdges rounding cannot leave hairline seams between neighbours.
    const matrixPx = innerW * 0.9;
    const cellW = matrixPx / nBins;
    const totalW = margin.left + matrixPx + margin.right;
    const totalH = margin.top + matrixPx + margin.bottom;
    const pal = this.currentPalette;

    if (this.showDiff) {
      this.drawDiff(el, dataA, dataB, chrom, nBins, binSize, gridStart,
                    ci, cj, cellW, matrixPx, totalW, totalH, margin,
                    group_a?.label ?? 'A', group_b?.label ?? 'B', maxAbs, pal);
    } else {
      this.drawSplit(el, dataA, dataB, chrom, nBins, binSize, gridStart,
                     ci, cj, cellW, matrixPx, totalW, totalH, margin,
                     group_a?.label ?? 'A', group_b?.label ?? 'B', maxAbs, pal);
    }
  }

  // ── Annotation tracks ──────────────────────────────────────────────────────

  private static readonly GENE_H = 30;
  private static readonly RANK_H = 96;
  private static readonly TRACK_GAP = 22;   // room for the rank legend below the panel

  private hasGenes(): boolean { return (this.genes?.length ?? 0) > 0; }
  private rankProfiles(): { data: any[]; label: string; color: string }[] {
    // Group colours match the chips in the controls and the split-view corner labels.
    return [
      { p: this.rankA, color: '#a78bfa', fallback: 'Group A' },
      { p: this.rankB, color: '#f9a8d4', fallback: 'Group B' },
    ]
      .filter(x => (x.p?.data?.length ?? 0) > 0)
      .map(x => ({ data: x.p.data, label: x.p.label || x.fallback, color: x.color }));
  }

  /** Extra headroom the tracks need above the matrix; 0 when there is nothing to draw. */
  private tracksHeight(): number {
    const C = RegionCompareComponent;
    let h = 0;
    if (this.rankProfiles().length) h += C.RANK_H + C.TRACK_GAP;
    if (this.hasGenes())            h += C.GENE_H + C.TRACK_GAP;
    return h;
  }

  /**
   * Draw the gene and rank tracks in the headroom above the matrix.
   *
   * `g` is the matrix group, so its origin is the matrix's top-left corner and the tracks
   * live at negative y. They are drawn on the matrix's own x scale, which is what makes
   * them align with the columns by construction rather than by coincidence — reusing
   * RankProfileComponent as a sibling would not, since it hardcodes different margins and
   * derives its x domain from the data's own extent.
   */
  private drawTopTracks(
    g:           Selection<SVGGElement, unknown, null, undefined>,
    matrixPx:    number,
    regionStart: number,
    regionEnd:   number,
  ): void {
    const C = RegionCompareComponent;
    const profiles = this.rankProfiles();
    const xScale = scaleLinear().domain([regionStart, regionEnd]).range([0, matrixPx]);

    // Stack upward from the matrix edge: genes nearest the matrix, rank panel above.
    let yTop = -C.TRACK_GAP;

    if (this.hasGenes()) {
      yTop -= C.GENE_H;
      const geneG = g.append('g').attr('transform', `translate(0, ${yTop})`);
      drawGeneTrack(geneG, this.genes, xScale, {
        width:     matrixPx,
        viewStart: regionStart,
        viewEnd:   regionEnd,
        height:    C.GENE_H,
        showLanes: true,
      });
      g.append('text')
        .attr('x', -8).attr('y', yTop + C.GENE_H / 2 + 3)
        .attr('text-anchor', 'end')
        .attr('fill', '#60a5fa').attr('font-size', 13).attr('font-weight', '700')
        .attr('font-family', 'Inter, system-ui, sans-serif')
        .text('RefSeq');
      yTop -= C.TRACK_GAP;
    }

    if (profiles.length) {
      yTop -= C.RANK_H;
      const rankG = g.append('g').attr('transform', `translate(0, ${yTop})`);
      const yScale = scaleLinear().domain([0, 1]).range([C.RANK_H, 0]);

      // Frame + 0.5 reference, matching the standalone rank chart.
      rankG.append('rect')
        .attr('x', 0).attr('y', 0).attr('width', matrixPx).attr('height', C.RANK_H)
        .attr('fill', fgAlpha(0.015))
        .attr('stroke', fgAlpha(0.06));
      rankG.append('line')
        .attr('x1', 0).attr('x2', matrixPx)
        .attr('y1', yScale(0.5)).attr('y2', yScale(0.5))
        .attr('stroke', fgAlpha(0.12)).attr('stroke-dasharray', '4 3');

      for (const prof of profiles) {
        drawRankBand(rankG, prof.data, xScale, yScale, prof.color);
      }

      [0, 1].forEach(v => {
        rankG.append('text')
          .attr('x', -6).attr('y', yScale(v) + 3)
          .attr('text-anchor', 'end')
          .attr('fill', this.TC.textFaint).attr('font-size', 13)
          .attr('font-family', 'Inter, system-ui, sans-serif')
          .text(v.toFixed(0));
      });
      rankG.append('text')
        .attr('transform', `rotate(-90) translate(${-C.RANK_H / 2}, -28)`)
        .attr('text-anchor', 'middle')
        .attr('fill', this.TC.textMuted).attr('font-size', 13)
        .attr('font-family', 'Inter, system-ui, sans-serif')
        .text('Rank');

      // What 0 and 1 mean. The numerals stay in the left margin, which is too narrow
      // for the words; these sit inside the panel at its right edge instead, matching
      // the standalone rank chart so the two read the same way.
      ([[1, RANK_HIGH_LABEL, 10], [0, RANK_LOW_LABEL, -4]] as [number, string, number][])
        .forEach(([v, text, dy]) => {
          rankG.append('text')
            .attr('x', matrixPx - 4)
            .attr('y', yScale(v) + dy)
            .attr('text-anchor', 'end')
            .attr('fill', this.TC.textMuted).attr('font-size', 12).attr('opacity', 0.75)
            .attr('font-family', 'Inter, system-ui, sans-serif')
            .text(text);
        });

      // Legend sits *outside* the panel — one label above it, one below — rather than
      // floating inside the top-right corner, where it overlapped both the bands and the
      // other group's label whenever the traces ran high.
      profiles.forEach((prof, i) => {
        const above = i === 0;
        rankG.append('text')
          .attr('x', 0)
          .attr('y', above ? -5 : C.RANK_H + 11)
          .attr('text-anchor', 'start')
          .attr('fill', prof.color).attr('font-size', 13).attr('font-weight', '700')
          .attr('font-family', 'Inter, system-ui, sans-serif')
          .text(`${above ? '▲' : '▼'} ${prof.label.length > 34 ? prof.label.slice(0, 33) + '…' : prof.label}`);
      });
    }
  }

  // ── Color helpers ──────────────────────────────────────────────────────────
  private colorScale(maxAbs: number, palette: Palette): (v: number | null) => string {
    const interp = paletteInterp(palette);
    return (v: number | null): string => {
      if (v === null || !isFinite(v)) return '#6b7280';
      const t = Math.max(0, Math.min(1, (v + maxAbs) / (2 * maxAbs)));
      return palette === 'rdbu' ? interp(1 - t) : interp(t);
    };
  }

  private appendLegend(
    svg: Selection<SVGSVGElement, unknown, null, undefined>,
    defs: Selection<SVGDefsElement, unknown, null, undefined>,
    maxAbs: number, label: string, clamped: boolean,
    marginLeft: number, innerW: number,
    legendY: number, palette: Palette,
  ) {
    // Sized to be read beside the plot: 16 px text, 16 px swatches. The gradient and the two
    // swatches are centred as one block.
    const lW = Math.min(300, innerW * 0.4);
    const lH = 16;
    const keysW = 300;
    const lX = marginLeft + Math.max(0, (innerW - lW - keysW) / 2);
    const interp = paletteInterp(palette);

    const gradId = `rc-g-${Math.random().toString(36).slice(2)}`;
    const grad = defs.append('linearGradient').attr('id', gradId);
    range(11).forEach(i => {
      const t = i / 10;
      grad.append('stop').attr('offset', `${i * 10}%`)
        .attr('stop-color', palette === 'rdbu' ? interp(1 - t) : interp(t));
    });

    const lt = (s: Selection<SVGTextElement, unknown, null, undefined>) =>
      s.attr('font-size', 16).attr('fill', this.TC.textMuted).attr('font-family', 'Inter, system-ui, sans-serif');

    svg.append('rect').attr('x', lX).attr('y', legendY).attr('width', lW).attr('height', lH)
      .attr('rx', 4).attr('fill', `url(#${gradId})`);
    lt(svg.append('text').attr('x', lX).attr('y', legendY - 5).attr('text-anchor', 'start').text(`${clamped ? '≤ ' : ''}−${maxAbs.toFixed(2)}`));
    lt(svg.append('text').attr('x', lX + lW / 2).attr('y', legendY - 5).attr('text-anchor', 'middle').text(label));
    lt(svg.append('text').attr('x', lX + lW).attr('y', legendY - 5).attr('text-anchor', 'end').text(`${clamped ? '≥ ' : ''}+${maxAbs.toFixed(2)}`));
    svg.append('rect').attr('x', lX + lW + 20).attr('y', legendY).attr('width', lH).attr('height', lH)
      .attr('rx', 2).attr('fill', this.TC.missing);
    lt(svg.append('text').attr('x', lX + lW + 42).attr('y', legendY + lH - 2).attr('text-anchor', 'start').text('no data'));
    // Median 0 (most of the group saw no contact) is a value, not missing data; at long range
    // at 10 kb it covers large areas, which read as holes when the key did not name it.
    svg.append('rect').attr('x', lX + lW + 120).attr('y', legendY).attr('width', lH).attr('height', lH)
      .attr('rx', 2).attr('fill', ZERO_FILL).attr('stroke', fgAlpha(0.45)).attr('stroke-width', 0.75);
    lt(svg.append('text').attr('x', lX + lW + 142).attr('y', legendY + lH - 2).attr('text-anchor', 'start').text('no contacts (median 0)'));
  }

  private appendXAxis(
    g: Selection<SVGGElement, unknown, null, undefined>,
    regionStart: number, matrixPx: number, nBins: number, binSize: number, chrom: string,
  ) {
    const xScale = scaleLinear()
      .domain([regionStart, regionStart + nBins * binSize]).range([0, matrixPx]);
    const axisG = g.append('g').attr('transform', `translate(0,${matrixPx})`).call(
      axisBottom(xScale).ticks(6).tickFormat(v => `${(+v / 1e6).toFixed(2)} Mb`)
    );
    axisG.selectAll('text').attr('fill', this.TC.textMuted).attr('font-size', 14);
    axisG.selectAll('line,path').attr('stroke', fgAlpha(0.18));
    axisG.append('text').attr('x', matrixPx / 2).attr('y', 36)
      .attr('text-anchor', 'middle').attr('fill', this.TC.textMuted).attr('font-size', 14).text(chrom);
  }

  /** Group name and sample count, as a title above everything and again beside the
   *  triangle each group occupies.
   *
   *  The counts used to live in a separate result bar under the controls, which repeated
   *  information the plot itself should carry — and put it far enough from the matrix that
   *  the reader had to look in two places to know what they were seeing. */
  private appendGroupLabels(
    g: Selection<SVGGElement, unknown, null, undefined>,
    matrixPx: number, labelA: string, labelB: string,
  ) {
    const nA = this.result?.group_a as GroupCounts | undefined;
    const nB = this.result?.group_b as GroupCounts | undefined;
    const textA = withN(labelA, nA);
    const textB = withN(labelB, nB);

    // Title above the annotation tracks, so it reads as the title of the whole figure
    // rather than of the matrix alone.
    const titleY = -(this.tracksHeight() + 26);
    const title = g.append('text')
      .attr('x', matrixPx / 2).attr('y', titleY)
      .attr('text-anchor', 'middle')
      .attr('font-size', 17).attr('font-weight', 800)
      .attr('font-family', 'Inter, system-ui, sans-serif');
    title.append('tspan').attr('fill', this.TC.groupA).text(textA);
    title.append('tspan').attr('fill', this.TC.textFaint).text('  vs  ');
    title.append('tspan').attr('fill', this.TC.groupB).text(textB);

    this.appendSideLabels(g, matrixPx, textA, textB);
  }

  /** Figure title alone — diff mode has one triangle, so per-triangle labels do not apply. */
  private appendTitleOnly(
    g: Selection<SVGGElement, unknown, null, undefined>,
    matrixPx: number, labelA: string, labelB: string,
  ) {
    const nA = this.result?.group_a as GroupCounts | undefined;
    const nB = this.result?.group_b as GroupCounts | undefined;
    const title = g.append('text')
      .attr('x', matrixPx / 2).attr('y', -(this.tracksHeight() + 26))
      .attr('text-anchor', 'middle')
      .attr('font-size', 17).attr('font-weight', 800)
      .attr('font-family', 'Inter, system-ui, sans-serif');
    title.append('tspan').attr('fill', this.TC.groupA).text(withN(labelA, nA));
    title.append('tspan').attr('fill', this.TC.textFaint).text('  −  ');
    title.append('tspan').attr('fill', this.TC.groupB).text(withN(labelB, nB));
  }

  /** Per-triangle labels — split view only; diff mode has a single triangle. */
  private appendSideLabels(
    g: Selection<SVGGElement, unknown, null, undefined>,
    matrixPx: number, textA: string, textB: string,
  ) {
    const side = (s: Selection<SVGTextElement, unknown, null, undefined>) =>
      s.attr('font-size', 14).attr('font-weight', 700)
       .attr('font-family', 'Inter, system-ui, sans-serif');

    // A occupies the upper-right triangle → rotated down the right edge, mirroring B on
    // the left. It sat horizontally in the top-right corner before, which read as a stray
    // caption rather than an axis label and collided with the annotation stack.
    side(g.append('text')
      .attr('transform', `rotate(90) translate(${matrixPx / 2}, ${-(matrixPx + 18)})`)
      .attr('text-anchor', 'middle').attr('fill', this.TC.groupA)
      .text(`▲ ${textA}`));

    // B occupies the lower-left triangle → rotated down the left edge, clear of the y axis.
    side(g.append('text')
      .attr('transform', `rotate(-90) translate(${-matrixPx / 2}, -62)`)
      .attr('text-anchor', 'middle').attr('fill', this.TC.groupB)
      .text(`▼ ${textB}`));
  }

  private appendTooltip(el: HTMLDivElement) {
    return select(el).append('div').attr('class', 'rc-tooltip').style('display', 'none');
  }

  // ── Split view ─────────────────────────────────────────────────────────────
  private drawSplit(
    el: HTMLDivElement,
    dataA: ContactBin[], dataB: ContactBin[],
    chrom: string, nBins: number, binSize: number, regionStart: number,
    ci: (d: ContactBin) => number, cj: (d: ContactBin) => number,
    cellW: number, matrixPx: number, totalW: number, totalH: number,
    margin: { top: number; right: number; bottom: number; left: number },
    labelA: string, labelB: string, maxAbs: number, palette: Palette,
  ) {
    const colorFn = this.colorScale(maxAbs, palette);

    const svg = select(el).append('svg')
      .attr('viewBox', `0 0 ${totalW} ${totalH}`)
      .style('width', '100%').style('height', 'auto');

    const defs = svg.append('defs');
    const g = svg.append('g').attr('transform', `translate(${margin.left},${margin.top})`);

    this.drawTopTracks(g, matrixPx, regionStart, regionStart + nBins * binSize);

    // Half a pixel of overlap: with a fractional step, crispEdges snapping can otherwise
    // leave hairline gaps between neighbouring cells.
    // Fill each triangle with the no-data grey *before* the cells. The backend drops bin
    // pairs whose aggregated value is not > 0, so those never reach the client and the page
    // background used to show through as holes. They cluster at maximum genomic separation
    // — the far corner — which is why they are obvious at 50kbp (10 Mb region cap) and rare
    // at 10kbp (2 Mb). One polygon per triangle rather than a grid of empty cells: the
    // visual is identical and it costs two elements instead of nBins squared.
    const noData = '#6b7280';
    g.append('polygon')
      .attr('points', `0,0 ${matrixPx},0 ${matrixPx},${matrixPx}`)
      .attr('fill', noData).attr('opacity', 0.5);
    g.append('polygon')
      .attr('points', `0,0 0,${matrixPx} ${matrixPx},${matrixPx}`)
      .attr('fill', noData).attr('opacity', 0.5);

    // One bitmap for both triangles (shared/raster.ts): a 1.8 Mb window at 10 kb is ~16k
    // pixels per group, and one <rect> each froze the page on every redraw.
    rasterImage(g, nBins, nBins, 1, matrixPx, matrixPx, (ctx) => {
      for (const d of dataA) {
        ctx.fillStyle = isZero(d) ? ZERO_FILL : colorFn(d.log2_median);
        ctx.fillRect(cj(d), ci(d), 1, 1);
      }
      for (const d of dataB) {
        ctx.fillStyle = isZero(d) ? ZERO_FILL : colorFn(d.log2_median);
        ctx.fillRect(ci(d), cj(d), 1, 1);
      }
    });
    const byStartA = new Map(dataA.map(d => [`${d.start1}|${d.start2}`, d] as const));
    const byStartB = new Map(dataB.map(d => [`${d.start1}|${d.start2}`, d] as const));

    g.append('line').attr('x1', 0).attr('y1', 0).attr('x2', matrixPx).attr('y2', matrixPx)
      .attr('stroke', fgAlpha(0.45)).attr('stroke-width', 1);

    this.appendGroupLabels(g, matrixPx, labelA, labelB);

    const tooltip = this.appendTooltip(el);
    g.append('rect').attr('x', 0).attr('y', 0).attr('width', matrixPx).attr('height', matrixPx)
      .attr('fill', 'transparent')
      .on('mousemove', (event: MouseEvent) => {
        const [mx, my] = pointer(event);
        const bi = Math.floor(my / cellW);
        const bj = Math.floor(mx / cellW);
        if (bi < 0 || bj < 0 || bi >= nBins || bj >= nBins) { tooltip.style('display', 'none'); return; }
        const isUpper = bj >= bi;
        const lookup = isUpper ? byStartA : byStartB;
        const grpLabel = isUpper ? `A: ${labelA}` : `B: ${labelB}`;
        const s1 = regionStart + (isUpper ? bi : bj) * binSize;
        const s2 = regionStart + (isUpper ? bj : bi) * binSize;
        const cell = lookup.get(`${s1}|${s2}`);
        if (!cell) { tooltip.style('display', 'none'); return; }
        const mbF = (bp: number) => (bp / 1e6).toFixed(3);
        const valStr = cell.log2_median !== null ? cell.log2_median.toFixed(3)
          : isZero(cell) ? 'undefined — median 0, most samples saw no contact' : 'no data';
        tooltip.style('display', 'block').html(
          `<b style="color:#a78bfa">${escapeHtml(grpLabel)}</b><br>` +
          `${escapeHtml(chrom)}:${mbF(cell.start1)}–${mbF(cell.end1)} × ${mbF(cell.start2)}–${mbF(cell.end2)}<br>` +
          `dist: ${cell.dist} bins &nbsp; log₂ O/E: ${valStr}<br>contacts: ${cell.n_contacts} | samples: ${cell.n_samples}`
        );
        const r = el.getBoundingClientRect();
        tooltip.style('left', `${event.clientX - r.left + 12}px`).style('top', `${event.clientY - r.top - 10}px`);
      })
      .on('mouseleave', () => tooltip.style('display', 'none'));

    this.appendXAxis(g, regionStart, matrixPx, nBins, binSize, chrom);
    this.appendLegend(svg, defs, maxAbs, 'log₂ O/E', this.dataMaxAbs() > maxAbs, margin.left, totalW - margin.left - margin.right, margin.top + matrixPx + 68, palette);
  }

  // ── Diff view ──────────────────────────────────────────────────────────────
  private drawDiff(
    el: HTMLDivElement,
    dataA: ContactBin[], dataB: ContactBin[],
    chrom: string, nBins: number, binSize: number, regionStart: number,
    ci: (d: ContactBin) => number, cj: (d: ContactBin) => number,
    cellW: number, matrixPx: number, totalW: number, totalH: number,
    margin: { top: number; right: number; bottom: number; left: number },
    labelA: string, labelB: string, maxAbs: number, palette: Palette,
  ) {
    const mapA = new Map<string, ContactBin>();
    const mapB = new Map<string, ContactBin>();
    for (const d of dataA) mapA.set(`${d.start1}|${d.start2}`, d);
    for (const d of dataB) mapB.set(`${d.start1}|${d.start2}`, d);

    // A − B is a log ratio, so it is undefined where either median is 0. Those pixels are
    // not all alike: "A has contacts, B has none" is often the strongest difference in the
    // map, and must not look like "neither has contacts". `kind` keeps them apart.
    type DiffKind = 'value' | 'aOnly' | 'bOnly' | 'bothZero' | 'missing';
    interface DiffCell { i: number; j: number; diff: number | null; aVal: number | null; bVal: number | null; aZero: boolean; bZero: boolean; kind: DiffKind }
    const allKeys = new Set([...mapA.keys(), ...mapB.keys()]);
    const diffData: DiffCell[] = [];
    for (const key of allKeys) {
      const a = mapA.get(key); const b = mapB.get(key);
      const ref = a ?? b!;
      const i = ci(ref); const j = cj(ref);
      const aVal = a?.log2_median ?? null;
      const bVal = b?.log2_median ?? null;
      const diff = (aVal !== null && bVal !== null) ? aVal - bVal : null;
      const aZero = isZero(a); const bZero = isZero(b);
      const kind: DiffKind = diff !== null ? 'value'
        : aZero && bZero ? 'bothZero'
        : bZero && aVal !== null ? 'aOnly'
        : aZero && bVal !== null ? 'bOnly'
        : 'missing';
      diffData.push({ i, j, diff, aVal, bVal, aZero, bZero, kind });
    }

    // For diff mode, recompute maxAbs from diff values if not user-overridden
    let effectiveMax = maxAbs;
    const diffVals = diffData.map(d => d.diff).filter((v): v is number => v !== null && isFinite(v));
    const diffDataMax = diffVals.length ? diffVals.reduce((m, v) => Math.max(m, Math.abs(v)), 0.01) : 1;
    if (this.userMaxAbs() === null) {
      effectiveMax = RegionCompareComponent.robustMax(diffVals);
      this.autoMaxAbs.set(effectiveMax);
      this.dataMaxAbs.set(diffDataMax);
    }

    const colorFn = this.colorScale(effectiveMax, palette);

    const svg = select(el).append('svg')
      .attr('viewBox', `0 0 ${totalW} ${totalH}`)
      .style('width', '100%').style('height', 'auto');

    const defs = svg.append('defs');
    const g = svg.append('g').attr('transform', `translate(${margin.left},${margin.top})`);

    this.drawTopTracks(g, matrixPx, regionStart, regionStart + nBins * binSize);

    // Upper-right triangle only. A − B is symmetric, so the mirrored lower half carried no
    // information and doubled the element count (40,000 rects at the 200-bin cap where
    // 20,000 will do). One triangle also reads as a single derived quantity, which is what
    // a difference is — split view keeps triangle-against-triangle for its two groups.
    // The j >= i filter is what guarantees a triangle: it does not rely on the contact rows
    // happening to be stored with start1 <= start2.
    const upper = diffData.filter(d => d.j >= d.i);

    // Fill the triangle with the no-data grey *before* the cells. The backend now returns
    // every pixel of the window (median 0 where no sample saw a contact), so this only shows
    // through where a group has no median at all -- every sample masked there. One polygon
    // rather than a grid of empty cells: same visual, one element.
    const noData = '#6b7280';

    // One-sided zeros: stripes in the colour of the group that does have contacts. A plain
    // group colour would read as a value on the diff scale; stripes cannot. The SVG patterns
    // are only used by the key below; the cells are painted on canvas with the same stripes.
    const stripe = (id: string, colour: string) => {
      const pat = defs.append('pattern').attr('id', id).attr('patternUnits', 'userSpaceOnUse')
        .attr('width', 4).attr('height', 4).attr('patternTransform', 'rotate(45)');
      pat.append('rect').attr('width', 4).attr('height', 4).attr('fill', ZERO_FILL);
      pat.append('rect').attr('width', 2).attr('height', 4).attr('fill', colour);
      return `url(#${id})`;
    };
    const onlyFill: Record<'aOnly' | 'bOnly', string> = {
      aOnly: stripe('rc-a-only', this.TC.groupA),
      bOnly: stripe('rc-b-only', this.TC.groupB),
    };
    g.append('polygon')
      .attr('points', `0,0 ${matrixPx},0 ${matrixPx},${matrixPx}`)
      .attr('fill', noData).attr('opacity', 0.5);

    // Canvas, 4 px per cell so the one-sided stripes fit inside a cell (shared/raster.ts).
    rasterImage(g, nBins, nBins, 4, matrixPx, matrixPx, (ctx, px) => {
      const canvasFill: Record<DiffKind, string | CanvasPattern | null> = {
        value: null,
        aOnly: stripeFill(ctx, ZERO_FILL, this.TC.groupA),
        bOnly: stripeFill(ctx, ZERO_FILL, this.TC.groupB),
        bothZero: ZERO_FILL,
        missing: noData,
      };
      for (const d of upper) {
        ctx.fillStyle = d.kind === 'value' ? colorFn(d.diff) : canvasFill[d.kind]!;
        ctx.fillRect(d.j * px, d.i * px, px, px);
      }
    });
    const byCell = new Map(diffData.map(d => [`${d.i}|${d.j}`, d] as const));

    g.append('line').attr('x1', 0).attr('y1', 0).attr('x2', matrixPx).attr('y2', matrixPx)
      .attr('stroke', fgAlpha(0.35)).attr('stroke-width', 1);

    this.appendTitleOnly(g, matrixPx, labelA, labelB);

    // Title sits in the now-empty lower-left half, where split view puts its group labels.
    // That space is otherwise dead, and it keeps the two modes visually parallel.
    g.append('text')
      .attr('x', matrixPx * 0.30).attr('y', matrixPx * 0.72)
      .attr('text-anchor', 'middle').attr('font-size', 16).attr('font-weight', 700)
      .attr('font-family', 'Inter, system-ui, sans-serif').attr('fill', this.TC.groupA)
      .text(`A (${labelA}) − B (${labelB})`);

    // Key for the pixels the colour scale cannot express.
    const keyItems: [string, string][] = [
      [onlyFill.aOnly, `contacts in A only (${labelA})`],
      [onlyFill.bOnly, `contacts in B only (${labelB})`],
      [ZERO_FILL, 'no contacts in either'],
      [noData, 'no data'],
    ];
    const key = g.append('g').attr('transform', `translate(${matrixPx * 0.06},${matrixPx * 0.80})`)
      .attr('font-family', 'Inter, system-ui, sans-serif').attr('font-size', 15);
    keyItems.forEach(([fill, text], k) => {
      const row = key.append('g').attr('transform', `translate(0,${k * 24})`);
      row.append('rect').attr('width', 16).attr('height', 16).attr('fill', fill)
        .attr('stroke', fgAlpha(0.35)).attr('stroke-width', 0.5);
      row.append('text').attr('x', 23).attr('y', 13).attr('fill', this.TC.textMuted).text(text);
    });

    const tooltip = this.appendTooltip(el);
    g.append('rect').attr('x', 0).attr('y', 0).attr('width', matrixPx).attr('height', matrixPx)
      .attr('fill', 'transparent')
      .on('mousemove', (event: MouseEvent) => {
        const [mx, my] = pointer(event);
        const bi = Math.min(Math.floor(my / cellW), nBins - 1);
        const bj = Math.min(Math.floor(mx / cellW), nBins - 1);
        // Only the upper-right triangle is drawn, so the blank half must not report values.
        if (bi < 0 || bj < 0 || bj < bi) { tooltip.style('display', 'none'); return; }
        const i = Math.min(bi, bj); const j = Math.max(bi, bj);
        const s1 = regionStart + i * binSize; const s2 = regionStart + j * binSize;
        const cell = byCell.get(`${i}|${j}`);
        if (!cell) { tooltip.style('display', 'none'); return; }
        const mbF = (bp: number) => (bp / 1e6).toFixed(3);
        const fmt = (v: number | null, zero = false) => v !== null ? v.toFixed(3) : zero ? '0 contacts' : 'n/a';
        const diffStr = {
          value: cell.diff?.toFixed(3) ?? 'n/a',
          aOnly: 'undefined — contacts in A, none in B',
          bOnly: 'undefined — contacts in B, none in A',
          bothZero: 'undefined — no contacts in either group',
          missing: 'n/a',
        }[cell.kind];
        tooltip.style('display', 'block').html(
          `<b style="color:#a78bfa">A − B diff</b><br>` +
          `${escapeHtml(chrom)}:${mbF(s1)} × ${mbF(s2)}<br>` +
          `A: ${fmt(cell.aVal, cell.aZero)} &nbsp; B: ${fmt(cell.bVal, cell.bZero)}<br>` +
          `diff: <b>${diffStr}</b>`
        );
        const r = el.getBoundingClientRect();
        tooltip.style('left', `${event.clientX - r.left + 12}px`).style('top', `${event.clientY - r.top - 10}px`);
      })
      .on('mouseleave', () => tooltip.style('display', 'none'));

    this.appendXAxis(g, regionStart, matrixPx, nBins, binSize, chrom);
    this.appendLegend(svg, defs, effectiveMax, 'log₂ diff (A−B)', diffDataMax > effectiveMax, margin.left, totalW - margin.left - margin.right, margin.top + matrixPx + 68, palette);
  }
}
