import { Component,
  Input,
  OnChanges,
  ElementRef,
  ViewChild,
  AfterViewInit, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Selection, axisBottom, interpolateRdBu, interpolateRgb, pointer, range, scaleLinear, select } from 'd3';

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
  n_samples: number;
  n_contacts: number;
}

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  selector: 'app-region-compare',
  standalone: true,
  imports: [CommonModule],
  templateUrl: './region-compare.html',
  styleUrl: './region-compare.css',
})
export class RegionCompareComponent implements OnChanges, AfterViewInit {
  @Input() result: any = null;
  @Input() maxDist: number = 0;
  @Input() showDiff = false;

  @ViewChild('chart', { static: false }) chartRef!: ElementRef<HTMLDivElement>;

  currentPalette: Palette = 'rdbu';
  autoMaxAbs = 1;
  userMaxAbs: number | null = null;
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

  sliderMax(): number {
    return Math.max(3, Math.round(this.autoMaxAbs * 2 * 10) / 10);
  }

  onRangeInput(event: Event) {
    this.userMaxAbs = parseFloat((event.target as HTMLInputElement).value);
    this.draw();
  }

  resetRange() {
    this.userMaxAbs = null;
    this.draw();
  }

  ngAfterViewInit(): void {
    this.ready = true;
    this.draw();
  }

  ngOnChanges(): void {
    if (this.ready) this.draw();
  }

  // ── Core draw ──────────────────────────────────────────────────────────────
  private draw(): void {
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
    const nBins = Math.round((regionEnd - regionStart) / binSize);

    // ci/cj helpers
    const ci = (d: ContactBin) => Math.round((d.start1 - regionStart) / binSize);
    const cj = (d: ContactBin) => Math.round((d.start2 - regionStart) / binSize);

    // Compute auto maxAbs from raw data (used by both modes)
    const rawVals = allData
      .map(d => d.log2_median)
      .filter((v): v is number => v !== null && isFinite(v));
    this.autoMaxAbs = rawVals.length
      ? rawVals.reduce((m, v) => Math.max(m, Math.abs(v)), 0.01)
      : 1;
    const maxAbs = this.userMaxAbs ?? this.autoMaxAbs;

    // Layout
    const containerW = el.clientWidth || 900;
    const margin = { top: 64, right: 30, bottom: 72, left: 90 };
    const innerW = containerW - margin.left - margin.right;
    const cellW = Math.max(1, Math.floor(innerW / nBins));
    const matrixPx = nBins * cellW;
    const totalW = margin.left + matrixPx + margin.right;
    const totalH = margin.top + matrixPx + margin.bottom;
    const pal = this.currentPalette;

    if (this.showDiff) {
      this.drawDiff(el, dataA, dataB, chrom, nBins, binSize, regionStart,
                    ci, cj, cellW, matrixPx, totalW, totalH, margin,
                    group_a?.label ?? 'A', group_b?.label ?? 'B', maxAbs, pal);
    } else {
      this.drawSplit(el, dataA, dataB, chrom, nBins, binSize, regionStart,
                     ci, cj, cellW, matrixPx, totalW, totalH, margin,
                     group_a?.label ?? 'A', group_b?.label ?? 'B', maxAbs, pal);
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
    maxAbs: number, label: string,
    marginLeft: number, innerW: number,
    legendY: number, palette: Palette,
  ) {
    const lW = Math.min(200, innerW * 0.4);
    const lH = 10;
    const lX = marginLeft + (innerW - lW) / 2;
    const interp = paletteInterp(palette);

    const gradId = `rc-g-${Math.random().toString(36).slice(2)}`;
    const grad = defs.append('linearGradient').attr('id', gradId);
    range(11).forEach(i => {
      const t = i / 10;
      grad.append('stop').attr('offset', `${i * 10}%`)
        .attr('stop-color', palette === 'rdbu' ? interp(1 - t) : interp(t));
    });

    const lt = (s: Selection<SVGTextElement, unknown, null, undefined>) =>
      s.attr('font-size', 9).attr('fill', '#94a3b8').attr('font-family', 'Inter, system-ui, sans-serif');

    svg.append('rect').attr('x', lX).attr('y', legendY).attr('width', lW).attr('height', lH)
      .attr('rx', 4).attr('fill', `url(#${gradId})`);
    lt(svg.append('text').attr('x', lX).attr('y', legendY - 3).attr('text-anchor', 'start').text(`−${maxAbs.toFixed(2)}`));
    lt(svg.append('text').attr('x', lX + lW / 2).attr('y', legendY - 3).attr('text-anchor', 'middle').text(label));
    lt(svg.append('text').attr('x', lX + lW).attr('y', legendY - 3).attr('text-anchor', 'end').text(`+${maxAbs.toFixed(2)}`));
    svg.append('rect').attr('x', lX + lW + 12).attr('y', legendY).attr('width', lH).attr('height', lH)
      .attr('rx', 2).attr('fill', '#6b7280');
    lt(svg.append('text').attr('x', lX + lW + 26).attr('y', legendY + lH - 1).attr('text-anchor', 'start').text('no data'));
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
    axisG.selectAll('text').attr('fill', '#94a3b8').attr('font-size', 10);
    axisG.selectAll('line,path').attr('stroke', 'rgba(255,255,255,0.18)');
    axisG.append('text').attr('x', matrixPx / 2).attr('y', 36)
      .attr('text-anchor', 'middle').attr('fill', '#94a3b8').attr('font-size', 10).text(chrom);
  }

  private appendGroupLabels(
    g: Selection<SVGGElement, unknown, null, undefined>,
    matrixPx: number, labelA: string, labelB: string,
  ) {
    // Labels sit in the top margin (negative y) above the matrix
    const lbl = (s: Selection<SVGTextElement, unknown, null, undefined>) =>
      s.attr('font-size', 13).attr('font-weight', 700)
       .attr('font-family', 'Inter, system-ui, sans-serif');

    // A = upper triangle → label on the left
    lbl(g.append('text')
      .attr('x', 0).attr('y', -38)
      .attr('text-anchor', 'start').attr('fill', '#a78bfa')
      .text(`▲ Group A (upper): ${labelA}`));

    // B = lower triangle → label on the right
    lbl(g.append('text')
      .attr('x', matrixPx).attr('y', -18)
      .attr('text-anchor', 'end').attr('fill', '#f9a8d4')
      .text(`▼ Group B (lower): ${labelB}`));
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

    const cells = g.append('g').attr('shape-rendering', 'crispEdges');

    cells.selectAll<SVGRectElement, ContactBin>('rect.cA').data(dataA).join('rect').attr('class', 'cA')
      .attr('x', d => cj(d) * cellW).attr('y', d => ci(d) * cellW)
      .attr('width', cellW).attr('height', cellW).attr('fill', d => colorFn(d.log2_median));

    cells.selectAll<SVGRectElement, ContactBin>('rect.cB').data(dataB).join('rect').attr('class', 'cB')
      .attr('x', d => ci(d) * cellW).attr('y', d => cj(d) * cellW)
      .attr('width', cellW).attr('height', cellW).attr('fill', d => colorFn(d.log2_median));

    g.append('line').attr('x1', 0).attr('y1', 0).attr('x2', matrixPx).attr('y2', matrixPx)
      .attr('stroke', 'rgba(255,255,255,0.45)').attr('stroke-width', 1);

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
        const data = isUpper ? dataA : dataB;
        const grpLabel = isUpper ? `A: ${labelA}` : `B: ${labelB}`;
        const s1 = regionStart + (isUpper ? bi : bj) * binSize;
        const s2 = regionStart + (isUpper ? bj : bi) * binSize;
        const cell = data.find(d => d.start1 === s1 && d.start2 === s2);
        if (!cell) { tooltip.style('display', 'none'); return; }
        const mbF = (bp: number) => (bp / 1e6).toFixed(3);
        const valStr = cell.log2_median !== null ? cell.log2_median.toFixed(3) : '0 (no data)';
        tooltip.style('display', 'block').html(
          `<b style="color:#a78bfa">${grpLabel}</b><br>` +
          `${chrom}:${mbF(cell.start1)}–${mbF(cell.end1)} × ${mbF(cell.start2)}–${mbF(cell.end2)}<br>` +
          `dist: ${cell.dist} bins &nbsp; log₂ KR OE: ${valStr}<br>contacts: ${cell.n_contacts} | samples: ${cell.n_samples}`
        );
        const r = el.getBoundingClientRect();
        tooltip.style('left', `${event.clientX - r.left + 12}px`).style('top', `${event.clientY - r.top - 10}px`);
      })
      .on('mouseleave', () => tooltip.style('display', 'none'));

    this.appendXAxis(g, regionStart, matrixPx, nBins, binSize, chrom);
    this.appendLegend(svg, defs, maxAbs, 'log₂ KR OE', margin.left, totalW - margin.left - margin.right, margin.top + matrixPx + 50, palette);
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

    interface DiffCell { i: number; j: number; diff: number | null; aVal: number | null; bVal: number | null }
    const allKeys = new Set([...mapA.keys(), ...mapB.keys()]);
    const diffData: DiffCell[] = [];
    for (const key of allKeys) {
      const a = mapA.get(key); const b = mapB.get(key);
      const ref = a ?? b!;
      const i = ci(ref); const j = cj(ref);
      const aVal = a?.log2_median ?? null;
      const bVal = b?.log2_median ?? null;
      diffData.push({ i, j, diff: (aVal !== null && bVal !== null) ? aVal - bVal : null, aVal, bVal });
    }

    // For diff mode, recompute maxAbs from diff values if not user-overridden
    let effectiveMax = maxAbs;
    if (this.userMaxAbs === null) {
      const diffVals = diffData.map(d => d.diff).filter((v): v is number => v !== null && isFinite(v));
      effectiveMax = diffVals.length ? diffVals.reduce((m, v) => Math.max(m, Math.abs(v)), 0.01) : 1;
      this.autoMaxAbs = effectiveMax;
    }

    const colorFn = this.colorScale(effectiveMax, palette);

    const svg = select(el).append('svg')
      .attr('viewBox', `0 0 ${totalW} ${totalH}`)
      .style('width', '100%').style('height', 'auto');

    const defs = svg.append('defs');
    const g = svg.append('g').attr('transform', `translate(${margin.left},${margin.top})`);

    const cells = g.append('g').attr('shape-rendering', 'crispEdges');
    cells.selectAll<SVGRectElement, DiffCell>('rect.du').data(diffData).join('rect').attr('class', 'du')
      .attr('x', d => d.j * cellW).attr('y', d => d.i * cellW)
      .attr('width', cellW).attr('height', cellW).attr('fill', d => colorFn(d.diff));
    cells.selectAll<SVGRectElement, DiffCell>('rect.dl').data(diffData).join('rect').attr('class', 'dl')
      .attr('x', d => d.i * cellW).attr('y', d => d.j * cellW)
      .attr('width', cellW).attr('height', cellW).attr('fill', d => colorFn(d.diff));

    g.append('line').attr('x1', 0).attr('y1', 0).attr('x2', matrixPx).attr('y2', matrixPx)
      .attr('stroke', 'rgba(255,255,255,0.35)').attr('stroke-width', 1);

    // Diff title
    const t = g.append('text').attr('x', matrixPx / 2).attr('y', -24)
      .attr('text-anchor', 'middle').attr('font-size', 13).attr('font-weight', 700)
      .attr('font-family', 'Inter, system-ui, sans-serif').attr('fill', '#a78bfa');
    t.text(`Diff: A (${labelA}) − B (${labelB})`);

    const tooltip = this.appendTooltip(el);
    g.append('rect').attr('x', 0).attr('y', 0).attr('width', matrixPx).attr('height', matrixPx)
      .attr('fill', 'transparent')
      .on('mousemove', (event: MouseEvent) => {
        const [mx, my] = pointer(event);
        const bi = Math.min(Math.floor(my / cellW), nBins - 1);
        const bj = Math.min(Math.floor(mx / cellW), nBins - 1);
        if (bi < 0 || bj < 0) { tooltip.style('display', 'none'); return; }
        const i = Math.min(bi, bj); const j = Math.max(bi, bj);
        const s1 = regionStart + i * binSize; const s2 = regionStart + j * binSize;
        const cell = diffData.find(d => d.i === i && d.j === j);
        if (!cell) { tooltip.style('display', 'none'); return; }
        const mbF = (bp: number) => (bp / 1e6).toFixed(3);
        const fmt = (v: number | null) => v !== null ? v.toFixed(3) : 'n/a';
        tooltip.style('display', 'block').html(
          `<b style="color:#a78bfa">A − B diff</b><br>` +
          `${chrom}:${mbF(s1)} × ${mbF(s2)}<br>` +
          `A: ${fmt(cell.aVal)} &nbsp; B: ${fmt(cell.bVal)}<br>` +
          `diff: <b>${fmt(cell.diff)}</b>`
        );
        const r = el.getBoundingClientRect();
        tooltip.style('left', `${event.clientX - r.left + 12}px`).style('top', `${event.clientY - r.top - 10}px`);
      })
      .on('mouseleave', () => tooltip.style('display', 'none'));

    this.appendXAxis(g, regionStart, matrixPx, nBins, binSize, chrom);
    this.appendLegend(svg, defs, effectiveMax, 'log₂ diff (A−B)', margin.left, totalW - margin.left - margin.right, margin.top + matrixPx + 50, palette);
  }
}
