import { Component, effect, inject, signal,
  ElementRef,
  Input,
  OnChanges,
  ViewChild, ChangeDetectionStrategy } from '@angular/core';
import { Selection, interpolateRdBu, interpolateRgb, pointer, range, scaleOrdinal, schemeTableau10, select } from 'd3';
import { escapeHtml } from '../shared/escape-html';
import { WidthWatcher } from '../shared/width-watcher';
import { rasterImage } from '../shared/raster';
import { exportChartSvg, safeFilename } from '../shared/svg-export';
import { chartColors, ChartColors, fgAlpha } from '../shared/theme-colors';
import { ThemeService } from '../../services/theme.service';

type HmPalette = 'rdbu' | 'hicverse';

function hicverseInterp(t: number): string {
  if (t <= 0.5) return interpolateRgb('#5b21b6', '#f8f8f8')(t * 2);
  return interpolateRgb('#f8f8f8', '#ff4500')((t - 0.5) * 2);
}

/** Sentinel for "no contact stored" (zero contacts); null stays "masked, no value". */
const NO_CONTACT = Number.NEGATIVE_INFINITY;
const NO_CONTACT_FILL = '#1f2937';   // as the region-compare "median 0" fill
const MASKED_FILL = '#6b7280';

type HeatmapRow = {
  AtlasID: string;
  relative_bin: number;
  log2_oe: number | null;
  oe?: number | null;
  target_start: number;
  target_end: number;
  AtlasCellLineage: string | null;
  AtlasCellType: string | null;
  DiseaseType: string | null;
  AtlasTissue: string | null;
};

type SampleMeta = {
  lineage: string;
  cellType: string;
  disease: string;
  tissue: string;
};

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  selector: 'app-promoter-heatmap',
  standalone: true,
  templateUrl: './promoter-heatmap.html',
  styleUrl: './promoter-heatmap.css',
})
export class PromoterHeatmapComponent implements OnChanges {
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

  @Input() data: HeatmapRow[] = [];
  @Input() anchorName: string = 'anchor';
  @Input() sortBy: 'lineage' | 'cellType' | 'disease' | 'tissue' = 'lineage';

  @ViewChild('chart', { static: true })
  chartRef!: ElementRef<HTMLDivElement>;

  currentPalette: HmPalette = 'rdbu';
  /** Signals, not fields (see region-compare): computed while drawing, so as plain fields the
   *  slider label stayed at ±1.00 in this zoneless OnPush component. */
  autoMaxAbs = signal(1);
  userMaxAbs = signal<number | null>(null);
  dataMaxAbs = signal(1);

  cyclePalette(): void {
    this.currentPalette = this.currentPalette === 'rdbu' ? 'hicverse' : 'rdbu';
    this.draw();
  }

  sliderMax(): number {
    return Math.max(3, Math.ceil(this.dataMaxAbs() * 10) / 10);
  }

  onRangeInput(event: Event): void {
    this.userMaxAbs.set(parseFloat((event.target as HTMLInputElement).value));
    this.draw();
  }

  resetRange(): void {
    this.userMaxAbs.set(null);
    this.draw();
  }

  paletteLabel(): string {
    return this.currentPalette === 'rdbu' ? 'RdBu palette' : 'HiCverse palette';
  }

  paletteSwatch(): string {
    const interp = this.currentPalette === 'hicverse' ? hicverseInterp
      : (t: number) => interpolateRdBu(t);
    const stops = [0, 0.25, 0.5, 0.75, 1].map(t => interp(t)).join(', ');
    return `linear-gradient(to right, ${stops})`;
  }

  /** Redraw when the container's width changes (once per frame), not on every window resize event. */
  private readonly widthWatch = new WidthWatcher(() => this.draw());
  ngAfterViewInit(): void { this.widthWatch.observe(this.chartRef.nativeElement); }

  ngOnChanges(): void { this.draw(); }

  /** Download this figure as a standalone SVG on a white ground. */

  exportSvg(): void {
    exportChartSvg(
      this.chartRef.nativeElement,
      safeFilename(['hicverse', 'promoter-heatmap', this.anchorName, this.sortBy]),
      () => this.draw(),
    );
  }


  private draw(): void {
    this.TC = chartColors();
    const el = this.chartRef.nativeElement;
    el.innerHTML = '';
    if (!this.data?.length) return;

    // ---- Metadata per sample ----
    const sampleMeta = new Map<string, SampleMeta>();
    for (const row of this.data) {
      if (!sampleMeta.has(row.AtlasID)) {
        sampleMeta.set(row.AtlasID, {
          lineage: row.AtlasCellLineage ?? 'Unknown',
          cellType: row.AtlasCellType ?? 'Unknown',
          disease: row.DiseaseType ?? 'Unknown',
          tissue: row.AtlasTissue ?? 'Unknown',
        });
      }
    }

    // Sort samples with the chosen primary key, always breaking ties with lineage → cellType → tissue
    const sortKeys: Record<string, (keyof SampleMeta)[]> = {
      lineage:  ['lineage', 'cellType', 'tissue', 'disease'],
      cellType: ['cellType', 'lineage', 'tissue', 'disease'],
      disease:  ['disease', 'lineage', 'cellType', 'tissue'],
      tissue:    ['tissue', 'lineage', 'cellType', 'disease'],
    };
    const keyOrder = sortKeys[this.sortBy] ?? sortKeys['lineage'];

    const samples = [...sampleMeta.keys()].sort((a, b) => {
      const ma = sampleMeta.get(a)!;
      const mb = sampleMeta.get(b)!;
      for (const k of keyOrder) {
        const cmp = ma[k].localeCompare(mb[k]);
        if (cmp !== 0) return cmp;
      }
      return 0;
    });

    const bins = [...new Set(this.data.map(d => d.relative_bin))].sort((a, b) => a - b);

    // Contacts are stored sparse: a sample with no contact at a bin has no row at all. That
    // is a value (zero contacts), not missing data, and it is drawn as such. Only a row whose
    // value is null is missing: the bin was masked by balancing for that sample.
    const lookup = new Map<string, number | null>();
    for (const row of this.data) {
      const zero = row.oe === 0;
      lookup.set(`${row.AtlasID}|${row.relative_bin}`, zero ? NO_CONTACT : (row.log2_oe ?? null));
    }
    const cellValue = (s: string, b: number): number | null | undefined => {
      const v = lookup.get(`${s}|${b}`);
      return v === undefined ? NO_CONTACT : v;
    };

    const binIdx = new Map(bins.map((b, i) => [b, i]));
    const sampleIdx = new Map(samples.map((s, i) => [s, i]));

    // ---- Annotation value sets (computed first — needed for margin.bottom) ----
    const lineages  = [...new Set([...sampleMeta.values()].map(m => m.lineage))].sort();
    const cellTypes = [...new Set([...sampleMeta.values()].map(m => m.cellType))].sort();
    const diseases  = [...new Set([...sampleMeta.values()].map(m => m.disease))].sort();
    const tissues    = [...new Set([...sampleMeta.values()].map(m => m.tissue))].sort();

    // ---- Layout — 4 annotation bars ----
    const CELL_H = Math.max(8, Math.min(16, Math.floor(600 / samples.length)));
    const LABEL_W = 112;
    const BAR_W = 10;
    const INTER_BAR = 2;
    const ANNO_PAD = 8;
    const N_BARS = 4;
    const ANNO_TOTAL = N_BARS * BAR_W + (N_BARS - 1) * INTER_BAR + ANNO_PAD;

    const barX = (i: number) => -((i + 1) * BAR_W + i * INTER_BAR + ANNO_PAD);
    // i=0: tissue (rightmost), i=1: disease, i=2: cellType, i=3: lineage (leftmost)
    const ORGAN_X   = barX(0);
    const DISEASE_X = barX(1);
    const CTYPE_X   = barX(2);
    const LINEAGE_X = barX(3);

    // Compute bottom margin dynamically to fit all annotation legends. Legend text is sized to
    // be read next to the plot (14 px, 13 px swatches); columns follow the available width.
    const LEG_FONT = 14;
    const LEG_SW = 13;
    const COL_W = 215;
    const COLS = Math.max(2, Math.floor(((el.clientWidth || 1000) - 60) / COL_W));
    const ROW_H = 24;
    const legendBlockH = (items: string[]) => Math.ceil(items.length / COLS) * ROW_H + 30;
    const computedBottom =
      60 +                       // gradient legend bar + labels
      legendBlockH(lineages) +
      legendBlockH(cellTypes) +
      legendBlockH(diseases) +
      legendBlockH(tissues) +
      24;                        // final padding

    const containerW = el.clientWidth || 1000;
    const margin = { top: 55, right: 30, bottom: computedBottom, left: LABEL_W + ANNO_TOTAL };
    const innerW = containerW - margin.left - margin.right;
    const CELL_W = Math.max(2, Math.floor(innerW / bins.length));
    const totalW = margin.left + bins.length * CELL_W + margin.right;
    const totalH = margin.top + samples.length * CELL_H + margin.bottom;

    // ---- Heatmap color scale ----
    const allVals = this.data
      .map(d => d.log2_oe)
      .filter((v): v is number => v !== null && isFinite(v));

    // Auto range: 98th percentile of |log2 O/E| (was the single largest value, so a few extreme
    // cells set the scale); values beyond it take the end colours and the legend says so.
    const absSorted = allVals.map(Math.abs).sort((x, y) => x - y);
    this.autoMaxAbs.set(absSorted.length ? Math.max(0.1, absSorted[Math.floor(0.98 * (absSorted.length - 1))]) : 1);
    this.dataMaxAbs.set(absSorted.length ? Math.max(absSorted[absSorted.length - 1], 0.01) : 1);
    const maxAbs = this.userMaxAbs() ?? this.autoMaxAbs();
    const clamped = this.dataMaxAbs() > maxAbs;

    // blue/purple depleted → white → red/orange enriched; gray for no data
    const pal = this.currentPalette;
    const heatInterp = pal === 'hicverse' ? hicverseInterp : (t: number) => interpolateRdBu(1 - t);
    const heatColor = (v: number | null | undefined): string => {
      if (v === NO_CONTACT) return NO_CONTACT_FILL;
      if (v === null || v === undefined || !isFinite(v)) return MASKED_FILL;
      const t = Math.max(0, Math.min(1, (v + maxAbs) / (2 * maxAbs)));
      return heatInterp(t);
    };

    // ---- Annotation color scales ----

    const lineageColor = scaleOrdinal<string>()
      .domain(lineages)
      .range(schemeTableau10 as string[]);

    const cellTypeColor = scaleOrdinal<string>()
      .domain(cellTypes)
      .range(['#8dd3c7','#ffffb3','#bebada','#fb8072','#80b1d3','#fdb462',
              '#b3de69','#fccde5','#d9d9d9','#bc80bd','#ccebc5','#ffed6f']);

    // Semantic disease colors: cancer/tumor → red, healthy/normal → green, others → palette
    const _diseaseExtra = ['#fb923c','#60a5fa','#e879f9','#facc15','#94a3b8','#a5b4fc','#fdba74'];
    let _extraIdx = 0;
    const _diseaseCache = new Map<string, string>();
    const diseaseColor = (d: string): string => {
      if (_diseaseCache.has(d)) return _diseaseCache.get(d)!;
      const lower = d.toLowerCase();
      let color: string;
      if (lower.includes('cancer') || lower.includes('tumor') || lower.includes('tumour') || lower.includes('malignant')) {
        color = '#ef4444'; // red-500
      } else if (lower.includes('healthy') || lower.includes('normal') || lower.includes('control') || lower.includes('benign')) {
        color = '#22c55e'; // green-500
      } else {
        color = _diseaseExtra[_extraIdx++ % _diseaseExtra.length];
      }
      _diseaseCache.set(d, color);
      return color;
    };

    const tissueColor = scaleOrdinal<string>()
      .domain(tissues)
      .range(['#c4b5fd','#93c5fd','#6ee7b7','#fca5a5','#fde68a','#f9a8d4',
              '#a5b4fc','#86efac','#fdba74','#67e8f9','#d1d5db','#cbd5e1']);

    // ---- SVG ----
    const svg = select(el)
      .append('svg')
      .attr('width', totalW)
      .attr('height', totalH);

    const tooltip = select(el)
      .append('div')
      .attr('class', 'hm-tooltip')
      .style('display', 'none');

    const g = svg.append('g').attr('transform', `translate(${margin.left},${margin.top})`);

    // ---- Heatmap cells ----
    // One bitmap (shared/raster.ts): up to 600 samples x 201 bins = 120k cells, which as
    // individual <rect>s with listeners froze the page on every redraw.
    rasterImage(g, bins.length, samples.length, 1, bins.length * CELL_W, samples.length * CELL_H, (ctx) => {
      samples.forEach((s, r) => bins.forEach((b, c) => {
        ctx.fillStyle = heatColor(cellValue(s, b));
        ctx.fillRect(c, r, 1, 1);
      }));
    });

    g.append('rect')
      .attr('width', bins.length * CELL_W).attr('height', samples.length * CELL_H)
      .attr('fill', 'transparent')
      .on('mousemove', (event: MouseEvent) => {
        const [mx, my] = pointer(event);
        const c = Math.floor(mx / CELL_W); const r = Math.floor(my / CELL_H);
        if (c < 0 || r < 0 || c >= bins.length || r >= samples.length) { tooltip.style('display', 'none'); return; }
        const s = samples[r]; const b = bins[c];
        const v = cellValue(s, b);
        const meta = sampleMeta.get(s)!;
        const valStr = v === NO_CONTACT ? 'none (0 contacts at this bin for this sample)'
          : v === null || v === undefined ? 'no value (bin masked by balancing)'
          : v.toFixed(3);
        // Escaped: sample id and the four metadata fields are server-supplied, and the
        // metadata ones originate in the public submission form. See escape-html.ts.
        tooltip.style('display', 'block').html(`
          <strong>${escapeHtml(s)}</strong><br>
          ${escapeHtml(meta.lineage)} · ${escapeHtml(meta.cellType)}<br>
          ${escapeHtml(meta.tissue)} · ${escapeHtml(meta.disease)}<br>
          bin: ${b}<br>
          log₂ O/E: ${valStr}
        `)
          .style('left', `${event.offsetX + 14}px`)
          .style('top', `${event.offsetY + 10}px`);
      })
      .on('mouseleave', () => tooltip.style('display', 'none'));

    // ---- Annotation bars ----
    g.append('line')
      .attr('x1', -2).attr('x2', -2)
      .attr('y1', 0).attr('y2', samples.length * CELL_H)
      .attr('stroke', fgAlpha(0.1))
      .attr('stroke-width', 1);

    samples.forEach((sample, i) => {
      const meta = sampleMeta.get(sample)!;
      const y = i * CELL_H;
      const h = CELL_H;

      g.append('rect').attr('x', LINEAGE_X).attr('y', y).attr('width', BAR_W).attr('height', h).attr('fill', lineageColor(meta.lineage));
      g.append('rect').attr('x', CTYPE_X).attr('y', y).attr('width', BAR_W).attr('height', h).attr('fill', cellTypeColor(meta.cellType));
      g.append('rect').attr('x', DISEASE_X).attr('y', y).attr('width', BAR_W).attr('height', h).attr('fill', diseaseColor(meta.disease));
      g.append('rect').attr('x', ORGAN_X).attr('y', y).attr('width', BAR_W).attr('height', h).attr('fill', tissueColor(meta.tissue));
    });

    // Bar type labels (rotated, above the bars in the top margin)
    const barLabels: [number, string][] = [
      [LINEAGE_X, 'Lineage'],
      [CTYPE_X,   'Cell type'],
      [DISEASE_X, 'Disease'],
      [ORGAN_X,   'Tissue'],
    ];
    barLabels.forEach(([x, label]) => {
      g.append('text')
        .attr('transform', `translate(${x + BAR_W / 2}, -6) rotate(-45)`)
        .attr('text-anchor', 'start')
        .attr('fill', this.TC.textMuted)
        .attr('font-size', '9px')
        .text(label);
    });

    // ---- Sample labels ----
    const labelFontSize = Math.max(7, Math.min(10, CELL_H - 2));
    g.selectAll('text.sample-label')
      .data(samples)
      .join('text')
      .attr('class', 'sample-label')
      .attr('x', LINEAGE_X - 5)
      .attr('y', (_, i) => i * CELL_H + CELL_H / 2)
      .attr('dy', '0.35em')
      .attr('text-anchor', 'end')
      .attr('fill', this.TC.text)
      .attr('font-size', `${labelFontSize}px`)
      .attr('font-family', 'Inter, system-ui, sans-serif')
      .text(d => d.length > 15 ? d.slice(0, 14) + '…' : d);

    // ---- X axis (top) ----
    const tickEvery = Math.max(1, Math.round(bins.length / 14));
    const axisG = g.append('g');
    bins.forEach((bin, i) => {
      if (i % tickEvery !== 0 && bin !== 0) return;
      const xPos = i * CELL_W + CELL_W / 2;
      axisG.append('line')
        .attr('x1', xPos).attr('x2', xPos)
        .attr('y1', -1).attr('y2', -6)
        .attr('stroke', fgAlpha(0.25));
      axisG.append('text')
        .attr('x', xPos).attr('y', -10)
        .attr('text-anchor', 'middle')
        .attr('fill', this.TC.text).attr('font-size', '10px')
        .text(String(bin));
    });

    g.append('text')
      .attr('x', (bins.length * CELL_W) / 2).attr('y', -34)
      .attr('text-anchor', 'middle')
      .attr('fill', this.TC.text).attr('font-size', '11px')
      .text('Distance from promoter [10kbp bins]');

    // ---- Promoter anchor line (purple) ----
    const anchorBinPos = binIdx.get(0);
    if (anchorBinPos !== undefined) {
      const ax = anchorBinPos * CELL_W + CELL_W / 2;
      g.append('line')
        .attr('x1', ax).attr('x2', ax)
        .attr('y1', 0).attr('y2', samples.length * CELL_H)
        .attr('stroke', '#a855f7')
        .attr('stroke-width', 2)
        .attr('stroke-dasharray', '4 3');
      g.append('text')
        .attr('x', ax + 4).attr('y', -10)
        .attr('fill', '#a855f7').attr('font-size', '10px').attr('font-weight', '700')
        .text(this.anchorName || 'Anchor');
    }

    // ---- Heatmap color gradient legend ----
    const legendY = samples.length * CELL_H + 20;
    const LW = 260;
    const LH = 16;
    const legendX = Math.max(0, (bins.length * CELL_W - (LW + 380)) / 2);   // gradient + the two swatches

    const defs = svg.append('defs');
    const grad = defs.append('linearGradient').attr('id', 'hm-grad');
    range(21).forEach(i => {
      grad.append('stop')
        .attr('offset', `${i * 5}%`)
        .attr('stop-color', heatInterp(i / 20));
    });

    const legG = g.append('g').attr('transform', `translate(${legendX},${legendY})`);
    legG.append('rect').attr('width', LW).attr('height', LH).attr('fill', 'url(#hm-grad)');
    legG.append('text').attr('x', 0).attr('y', LH + 16).attr('text-anchor', 'start').attr('fill', this.TC.text).attr('font-size', '13px').text(`${clamped ? '≤ ' : ''}−${maxAbs.toFixed(2)}`);
    legG.append('text').attr('x', LW / 2).attr('y', LH + 16).attr('text-anchor', 'middle').attr('fill', this.TC.text).attr('font-size', '13px').text('0');
    legG.append('text').attr('x', LW).attr('y', LH + 16).attr('text-anchor', 'end').attr('fill', this.TC.text).attr('font-size', '13px').text(`${clamped ? '≥ ' : ''}+${maxAbs.toFixed(2)}`);
    legG.append('text').attr('x', LW / 2).attr('y', -5).attr('text-anchor', 'middle').attr('fill', this.TC.text).attr('font-size', '13px').text('log₂ O/E');
    // The two cell kinds the colour scale cannot express.
    ([[NO_CONTACT_FILL, 'no contacts'], [MASKED_FILL, 'masked bin (no value)']] as const).forEach(([fill, text], k) => {
      const kx = LW + 28 + k * 150;
      legG.append('rect').attr('x', kx).attr('y', 0).attr('width', LH).attr('height', LH).attr('fill', fill)
        .attr('stroke', fgAlpha(0.35)).attr('stroke-width', 0.5);
      legG.append('text').attr('x', kx + LH + 5).attr('y', LH - 2).attr('fill', this.TC.text).attr('font-size', '13px').text(text);
    });

    // ---- Annotation legends (below gradient) ----

    const drawAnnoLegend = (
      parent: Selection<SVGGElement, unknown, null, undefined>,
      title: string,
      items: string[],
      colorFn: (s: string) => string,
    ) => {
      parent.append('text').attr('x', 0).attr('y', -4)
        .attr('fill', '#f97316').attr('font-size', `${LEG_FONT + 1}px`).attr('font-weight', '700')
        .text(title);
      items.forEach((item, i) => {
        const lx = (i % COLS) * COL_W;
        const ly = Math.floor(i / COLS) * ROW_H;
        parent.append('rect').attr('x', lx).attr('y', ly + 4).attr('width', LEG_SW).attr('height', LEG_SW).attr('fill', colorFn(item));
        parent.append('text').attr('x', lx + LEG_SW + 6).attr('y', ly + 15).attr('fill', this.TC.text).attr('font-size', `${LEG_FONT}px`)
          .text(item.length > 24 ? item.slice(0, 23) + '…' : item)
          .append('title').text(item);
      });
      return Math.ceil(items.length / COLS) * ROW_H + 14;
    };

    let annoY = legendY + 62;
    const addLegend = (
      title: string, items: string[], colorFn: (s: string) => string
    ) => {
      const lg = g.append('g').attr('transform', `translate(0,${annoY})`);
      const usedH = drawAnnoLegend(lg, title, items, colorFn);
      annoY += usedH + 8;
    };

    addLegend('Cell Lineage', lineages, lineageColor);
    addLegend('Cell Type',    cellTypes, cellTypeColor);
    addLegend('Disease Type', diseases,  diseaseColor);
    addLegend('Tissue',        tissues,    tissueColor);
  }
}
