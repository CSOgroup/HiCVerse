import {
  Component,
  ElementRef,
  Input,
  OnChanges,
  HostListener,
  ViewChild,
} from '@angular/core';
import * as d3 from 'd3';

type HeatmapRow = {
  AtlasID: string;
  relative_bin: number;
  log2_KR_OE: number | null;
  target_start: number;
  target_end: number;
  AtlasCellLineage: string | null;
  AtlasCellType: string | null;
  DiseaseType: string | null;
  AtlasOrgan: string | null;
};

type SampleMeta = {
  lineage: string;
  cellType: string;
  disease: string;
  organ: string;
};

@Component({
  selector: 'app-promoter-heatmap',
  standalone: true,
  templateUrl: './promoter-heatmap.html',
  styleUrl: './promoter-heatmap.css',
})
export class PromoterHeatmapComponent implements OnChanges {
  @Input() data: HeatmapRow[] = [];
  @Input() anchorName: string = 'anchor';
  @Input() sortBy: 'lineage' | 'cellType' | 'disease' | 'organ' = 'lineage';

  @ViewChild('chart', { static: true })
  chartRef!: ElementRef<HTMLDivElement>;

  @HostListener('window:resize')
  onResize(): void { this.draw(); }

  ngOnChanges(): void { this.draw(); }

  private draw(): void {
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
          organ: row.AtlasOrgan ?? 'Unknown',
        });
      }
    }

    // Sort samples with the chosen primary key, always breaking ties with lineage → cellType → organ
    const sortKeys: Record<string, (keyof SampleMeta)[]> = {
      lineage:  ['lineage', 'cellType', 'organ', 'disease'],
      cellType: ['cellType', 'lineage', 'organ', 'disease'],
      disease:  ['disease', 'lineage', 'cellType', 'organ'],
      organ:    ['organ', 'lineage', 'cellType', 'disease'],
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

    const lookup = new Map<string, number | null>();
    for (const row of this.data) {
      lookup.set(`${row.AtlasID}|${row.relative_bin}`, row.log2_KR_OE ?? null);
    }

    const binIdx = new Map(bins.map((b, i) => [b, i]));
    const sampleIdx = new Map(samples.map((s, i) => [s, i]));

    // ---- Annotation value sets (computed first — needed for margin.bottom) ----
    const lineages  = [...new Set([...sampleMeta.values()].map(m => m.lineage))].sort();
    const cellTypes = [...new Set([...sampleMeta.values()].map(m => m.cellType))].sort();
    const diseases  = [...new Set([...sampleMeta.values()].map(m => m.disease))].sort();
    const organs    = [...new Set([...sampleMeta.values()].map(m => m.organ))].sort();

    // ---- Layout — 4 annotation bars ----
    const CELL_H = Math.max(8, Math.min(16, Math.floor(600 / samples.length)));
    const LABEL_W = 112;
    const BAR_W = 10;
    const INTER_BAR = 2;
    const ANNO_PAD = 8;
    const N_BARS = 4;
    const ANNO_TOTAL = N_BARS * BAR_W + (N_BARS - 1) * INTER_BAR + ANNO_PAD;

    const barX = (i: number) => -((i + 1) * BAR_W + i * INTER_BAR + ANNO_PAD);
    // i=0: organ (rightmost), i=1: disease, i=2: cellType, i=3: lineage (leftmost)
    const ORGAN_X   = barX(0);
    const DISEASE_X = barX(1);
    const CTYPE_X   = barX(2);
    const LINEAGE_X = barX(3);

    // Compute bottom margin dynamically to fit all annotation legends
    const COLS = 5;
    const ROW_H = 17;
    const legendBlockH = (items: string[]) => Math.ceil(items.length / COLS) * ROW_H + 22;
    const computedBottom =
      42 +                       // gradient legend bar + labels
      legendBlockH(lineages) +
      legendBlockH(cellTypes) +
      legendBlockH(diseases) +
      legendBlockH(organs) +
      24;                        // final padding

    const containerW = el.clientWidth || 1000;
    const margin = { top: 55, right: 30, bottom: computedBottom, left: LABEL_W + ANNO_TOTAL };
    const innerW = containerW - margin.left - margin.right;
    const CELL_W = Math.max(2, Math.floor(innerW / bins.length));
    const totalW = margin.left + bins.length * CELL_W + margin.right;
    const totalH = margin.top + samples.length * CELL_H + margin.bottom;

    // ---- Heatmap color scale ----
    const allVals = this.data
      .map(d => d.log2_KR_OE)
      .filter((v): v is number => v !== null && isFinite(v));

    const maxAbs = allVals.length ? allVals.reduce((m, v) => Math.max(m, Math.abs(v)), 0.01) : 1;

    // blue = depleted, red = enriched
    const heatColor = (v: number | null): string => {
      if (v === null || !isFinite(v)) return 'rgba(255,255,255,0.05)';
      const t = Math.max(0, Math.min(1, (v + maxAbs) / (2 * maxAbs)));
      return d3.interpolateRdBu(1 - t);
    };

    // ---- Annotation color scales ----

    const lineageColor = d3.scaleOrdinal<string>()
      .domain(lineages)
      .range(d3.schemeTableau10 as string[]);

    const cellTypeColor = d3.scaleOrdinal<string>()
      .domain(cellTypes)
      .range(['#8dd3c7','#ffffb3','#bebada','#fb8072','#80b1d3','#fdb462',
              '#b3de69','#fccde5','#d9d9d9','#bc80bd','#ccebc5','#ffed6f']);

    const diseaseColor = d3.scaleOrdinal<string>()
      .domain(diseases)
      .range(['#4ade80','#f87171','#fb923c','#60a5fa','#e879f9','#facc15','#94a3b8']);

    const organColor = d3.scaleOrdinal<string>()
      .domain(organs)
      .range(['#c4b5fd','#93c5fd','#6ee7b7','#fca5a5','#fde68a','#f9a8d4',
              '#a5b4fc','#86efac','#fdba74','#67e8f9','#d1d5db','#cbd5e1']);

    // ---- SVG ----
    const svg = d3.select(el)
      .append('svg')
      .attr('width', totalW)
      .attr('height', totalH);

    const tooltip = d3.select(el)
      .append('div')
      .attr('class', 'hm-tooltip')
      .style('display', 'none');

    const g = svg.append('g').attr('transform', `translate(${margin.left},${margin.top})`);

    // ---- Heatmap cells ----
    const cellData = samples.flatMap(s =>
      bins.map(b => ({ s, b, v: lookup.get(`${s}|${b}`) ?? null }))
    );

    g.selectAll('rect.cell')
      .data(cellData)
      .join('rect')
      .attr('class', 'cell')
      .attr('x', d => binIdx.get(d.b)! * CELL_W)
      .attr('y', d => sampleIdx.get(d.s)! * CELL_H)
      .attr('width', CELL_W)
      .attr('height', CELL_H)
      .attr('fill', d => heatColor(d.v))
      .on('mouseenter', (event: MouseEvent, d) => {
        const meta = sampleMeta.get(d.s)!;
        tooltip.style('display', 'block').html(`
          <strong>${d.s}</strong><br>
          ${meta.lineage} · ${meta.cellType}<br>
          ${meta.organ} · ${meta.disease}<br>
          bin: ${d.b}<br>
          log₂ KR OE: ${d.v !== null ? d.v.toFixed(3) : 'n/a'}
        `);
      })
      .on('mousemove', (event: MouseEvent) => {
        tooltip
          .style('left', `${event.offsetX + 14}px`)
          .style('top', `${event.offsetY + 10}px`);
      })
      .on('mouseleave', () => tooltip.style('display', 'none'));

    // ---- Annotation bars ----
    g.append('line')
      .attr('x1', -2).attr('x2', -2)
      .attr('y1', 0).attr('y2', samples.length * CELL_H)
      .attr('stroke', 'rgba(255,255,255,0.1)')
      .attr('stroke-width', 1);

    samples.forEach((sample, i) => {
      const meta = sampleMeta.get(sample)!;
      const y = i * CELL_H;
      const h = CELL_H;

      g.append('rect').attr('x', LINEAGE_X).attr('y', y).attr('width', BAR_W).attr('height', h).attr('fill', lineageColor(meta.lineage));
      g.append('rect').attr('x', CTYPE_X).attr('y', y).attr('width', BAR_W).attr('height', h).attr('fill', cellTypeColor(meta.cellType));
      g.append('rect').attr('x', DISEASE_X).attr('y', y).attr('width', BAR_W).attr('height', h).attr('fill', diseaseColor(meta.disease));
      g.append('rect').attr('x', ORGAN_X).attr('y', y).attr('width', BAR_W).attr('height', h).attr('fill', organColor(meta.organ));
    });

    // Bar type labels (rotated, above the bars in the top margin)
    const barLabels: [number, string][] = [
      [LINEAGE_X, 'Lineage'],
      [CTYPE_X,   'Cell type'],
      [DISEASE_X, 'Disease'],
      [ORGAN_X,   'Organ'],
    ];
    barLabels.forEach(([x, label]) => {
      g.append('text')
        .attr('transform', `translate(${x + BAR_W / 2}, -6) rotate(-45)`)
        .attr('text-anchor', 'start')
        .attr('fill', '#94a3b8')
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
      .attr('fill', '#b7bdd3')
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
        .attr('stroke', 'rgba(255,255,255,0.25)');
      axisG.append('text')
        .attr('x', xPos).attr('y', -10)
        .attr('text-anchor', 'middle')
        .attr('fill', '#b7bdd3').attr('font-size', '10px')
        .text(String(bin));
    });

    g.append('text')
      .attr('x', (bins.length * CELL_W) / 2).attr('y', -34)
      .attr('text-anchor', 'middle')
      .attr('fill', '#b7bdd3').attr('font-size', '11px')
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
    const LW = 180;
    const LH = 12;
    const legendX = (bins.length * CELL_W - LW) / 2;

    const defs = svg.append('defs');
    const grad = defs.append('linearGradient').attr('id', 'hm-grad');
    d3.range(21).forEach(i => {
      const t = i / 20;
      grad.append('stop')
        .attr('offset', `${t * 100}%`)
        .attr('stop-color', heatColor(-maxAbs + t * 2 * maxAbs));
    });

    const legG = g.append('g').attr('transform', `translate(${legendX},${legendY})`);
    legG.append('rect').attr('width', LW).attr('height', LH).attr('fill', 'url(#hm-grad)');
    legG.append('text').attr('x', 0).attr('y', LH + 13).attr('text-anchor', 'start').attr('fill', '#b7bdd3').attr('font-size', '10px').text(`−${maxAbs.toFixed(2)}`);
    legG.append('text').attr('x', LW / 2).attr('y', LH + 13).attr('text-anchor', 'middle').attr('fill', '#b7bdd3').attr('font-size', '10px').text('0');
    legG.append('text').attr('x', LW).attr('y', LH + 13).attr('text-anchor', 'end').attr('fill', '#b7bdd3').attr('font-size', '10px').text(`+${maxAbs.toFixed(2)}`);
    legG.append('text').attr('x', LW / 2).attr('y', -5).attr('text-anchor', 'middle').attr('fill', '#b7bdd3').attr('font-size', '10px').text('log₂ KR OE');

    // ---- Annotation legends (below gradient) ----
    const COL_W = 140;

    const drawAnnoLegend = (
      parent: d3.Selection<SVGGElement, unknown, null, undefined>,
      title: string,
      items: string[],
      colorFn: (s: string) => string,
    ) => {
      parent.append('text').attr('x', 0).attr('y', -4)
        .attr('fill', '#f97316').attr('font-size', '10px').attr('font-weight', '700')
        .text(title);
      items.forEach((item, i) => {
        const lx = (i % COLS) * COL_W;
        const ly = Math.floor(i / COLS) * ROW_H;
        parent.append('rect').attr('x', lx).attr('y', ly + 1).attr('width', 9).attr('height', 9).attr('fill', colorFn(item));
        parent.append('text').attr('x', lx + 13).attr('y', ly + 9).attr('fill', '#b7bdd3').attr('font-size', '10px')
          .text(item.length > 17 ? item.slice(0, 16) + '…' : item);
      });
      return Math.ceil(items.length / COLS) * ROW_H + 10;
    };

    let annoY = legendY + 42;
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
    addLegend('Organ',        organs,    organColor);
  }
}
