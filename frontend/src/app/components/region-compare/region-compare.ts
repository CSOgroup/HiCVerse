import {
  Component,
  Input,
  OnChanges,
  ElementRef,
  ViewChild,
  AfterViewInit,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import * as d3 from 'd3';

interface ContactBin {
  start1: number;
  end1: number;
  start2: number;
  end2: number;
  dist: number;
  log2_median: number | null;
  n_samples: number;
  n_contacts: number;
}

@Component({
  selector: 'app-region-compare',
  standalone: true,
  imports: [CommonModule],
  templateUrl: './region-compare.html',
  styleUrl: './region-compare.css',
})
export class RegionCompareComponent implements OnChanges, AfterViewInit {
  @Input() result: any = null;
  @Input() maxDist: number = 0;

  @ViewChild('chart', { static: false }) chartRef!: ElementRef<HTMLDivElement>;

  private ready = false;

  ngAfterViewInit(): void {
    this.ready = true;
    this.draw();
  }

  ngOnChanges(): void {
    if (this.ready) this.draw();
  }

  private draw(): void {
    const el = this.chartRef?.nativeElement;
    if (!el || !this.result) return;

    el.innerHTML = '';
    el.querySelectorAll('.rc-tooltip').forEach(t => t.remove());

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

    // Shared diverging color scale
    const allVals = allData
      .map(d => d.log2_median)
      .filter((v): v is number => v !== null && isFinite(v));
    const maxAbs = allVals.length
      ? allVals.reduce((m, v) => Math.max(m, Math.abs(v)), 0.01)
      : 1;
    const colorFn = (v: number | null): string => {
      if (v === null || !isFinite(v)) return 'rgba(255,255,255,0.04)';
      const t = Math.max(0, Math.min(1, (v + maxAbs) / (2 * maxAbs)));
      return d3.interpolateRdBu(1 - t);
    };

    // Layout
    const containerW = el.clientWidth || 900;
    const margin = { top: 52, right: 30, bottom: 64, left: 90 };
    const innerW = containerW - margin.left - margin.right;

    // Cell size so the diagonal of the rotated grid fits innerW:
    //   screen_x of diagonal bin k ≈ (k + 0.5) * innerW/nBins  (linear)
    //   → cellPx = innerW / (nBins * √2)
    const cellPx = innerW / (nBins * Math.SQRT2);

    // Triangle height: dist-d bin pair sits at screen y offset = d * cellPx / √2
    const maxDistBins = this.maxDist > 0 && this.maxDist < nBins
      ? this.maxDist
      : Math.max(...allData.map(d => d.dist), 1);

    const triangleH = maxDistBins * cellPx / Math.SQRT2;
    const centerY = margin.top + triangleH;
    const totalH = margin.top + 2 * triangleH + margin.bottom;

    const svg = d3.select(el)
      .append('svg')
      .attr('width', containerW)
      .attr('height', totalH);

    // Clip paths — split at centerY
    const defs = svg.append('defs');
    defs.append('clipPath').attr('id', 'rc-upper')
      .append('rect')
      .attr('x', 0).attr('y', 0)
      .attr('width', containerW).attr('height', centerY);
    defs.append('clipPath').attr('id', 'rc-lower')
      .append('rect')
      .attr('x', 0).attr('y', centerY)
      .attr('width', containerW).attr('height', totalH - centerY);

    // Helpers: bin index from genomic position
    const col = (d: ContactBin) => Math.round((d.start2 - regionStart) / binSize); // j (larger)
    const row = (d: ContactBin) => Math.round((d.start1 - regionStart) / binSize); // i (smaller)

    // Group A — rotate(-45°): upper triangle appears above centerY
    svg.append('g')
      .attr('clip-path', 'url(#rc-upper)')
      .attr('transform', `translate(${margin.left},${centerY}) rotate(-45)`)
      .selectAll<SVGRectElement, ContactBin>('rect')
      .data(dataA)
      .join('rect')
      .attr('x', d => col(d) * cellPx)
      .attr('y', d => row(d) * cellPx)
      .attr('width', cellPx)
      .attr('height', cellPx)
      .attr('fill', d => colorFn(d.log2_median))
      .attr('stroke', 'none');

    // Group B — scale(1,-1) rotate(-45°): same upper triangle mirrored below centerY
    svg.append('g')
      .attr('clip-path', 'url(#rc-lower)')
      .attr('transform', `translate(${margin.left},${centerY}) scale(1,-1) rotate(-45)`)
      .selectAll<SVGRectElement, ContactBin>('rect')
      .data(dataB)
      .join('rect')
      .attr('x', d => col(d) * cellPx)
      .attr('y', d => row(d) * cellPx)
      .attr('width', cellPx)
      .attr('height', cellPx)
      .attr('fill', d => colorFn(d.log2_median))
      .attr('stroke', 'none');

    // Diagonal line
    svg.append('line')
      .attr('x1', margin.left).attr('x2', margin.left + innerW)
      .attr('y1', centerY).attr('y2', centerY)
      .attr('stroke', 'rgba(255,255,255,0.35)')
      .attr('stroke-width', 1);

    // Tooltip
    const tooltip = d3.select(el)
      .append('div')
      .attr('class', 'rc-tooltip')
      .style('display', 'none');

    // Invisible overlay for tooltip hit-testing
    // Inverse transforms to recover bin indices from mouse position:
    //   Group A (rotate -45°): x_local = (dx-dy)/√2, y_local = (dx+dy)/√2
    //   Group B (scale(1,-1) rotate(-45°)): x_local = (dx+dy)/√2, y_local = (dx-dy)/√2
    svg.append('rect')
      .attr('x', margin.left).attr('y', margin.top)
      .attr('width', innerW).attr('height', 2 * triangleH)
      .attr('fill', 'transparent')
      .on('mousemove', function (event: MouseEvent) {
        const [mx, my] = d3.pointer(event);
        const dx = mx - margin.left;
        const dy = my - centerY;

        let bj: number, bi: number, data: ContactBin[], groupLabel: string;
        if (my <= centerY) {
          // Group A
          bj = Math.floor((dx - dy) / (cellPx * Math.SQRT2));
          bi = Math.floor((dx + dy) / (cellPx * Math.SQRT2));
          data = dataA;
          groupLabel = group_a?.label ?? 'Group A';
        } else {
          // Group B
          bj = Math.floor((dx + dy) / (cellPx * Math.SQRT2));
          bi = Math.floor((dx - dy) / (cellPx * Math.SQRT2));
          data = dataB;
          groupLabel = group_b?.label ?? 'Group B';
        }

        const s1 = regionStart + bi * binSize;
        const s2 = regionStart + bj * binSize;
        const cell = data.find(d => d.start1 === s1 && d.start2 === s2);
        if (!cell || bi < 0 || bj < bi) {
          tooltip.style('display', 'none');
          return;
        }

        const mbFmt = (bp: number) => (bp / 1e6).toFixed(3);
        tooltip
          .style('display', 'block')
          .html(
            `<b style="color:#a855f7">${groupLabel}</b><br>` +
            `${chrom}:${mbFmt(cell.start1)}–${mbFmt(cell.end1)} × ${mbFmt(cell.start2)}–${mbFmt(cell.end2)}<br>` +
            `dist: ${cell.dist} bins<br>` +
            `log₂ KR OE: ${cell.log2_median !== null ? cell.log2_median.toFixed(3) : 'n/a'}<br>` +
            `contacts: ${cell.n_contacts} | samples: ${cell.n_samples}`
          );
        const rect = el.getBoundingClientRect();
        tooltip
          .style('left', `${event.clientX - rect.left + 12}px`)
          .style('top', `${event.clientY - rect.top - 10}px`);
      })
      .on('mouseleave', () => tooltip.style('display', 'none'));

    // Group labels (purple)
    const labelStyle = (sel: d3.Selection<SVGTextElement, unknown, null, undefined>) =>
      sel
        .attr('font-size', 11)
        .attr('font-weight', 700)
        .attr('font-family', 'Inter, system-ui, sans-serif')
        .attr('fill', '#a855f7');

    labelStyle(
      svg.append('text')
        .attr('x', margin.left - 8)
        .attr('y', centerY - triangleH * 0.5)
        .attr('text-anchor', 'end')
        .attr('dominant-baseline', 'middle')
        .text(`A: ${group_a?.label ?? ''}`)
    );
    labelStyle(
      svg.append('text')
        .attr('x', margin.left - 8)
        .attr('y', centerY + triangleH * 0.5)
        .attr('text-anchor', 'end')
        .attr('dominant-baseline', 'middle')
        .text(`B: ${group_b?.label ?? ''}`)
    );

    // X axis along the diagonal (genomic positions)
    const xScale = d3.scaleLinear()
      .domain([regionStart, regionEnd])
      .range([margin.left, margin.left + innerW]);

    const xAxis = d3.axisBottom(xScale)
      .ticks(6)
      .tickFormat(v => `${(+v / 1e6).toFixed(2)} Mb`);

    const axisG = svg.append('g')
      .attr('transform', `translate(0,${totalH - margin.bottom})`)
      .call(xAxis);
    axisG.selectAll('text').attr('fill', '#94a3b8').attr('font-size', 10);
    axisG.selectAll('line,path').attr('stroke', 'rgba(255,255,255,0.18)');
    axisG.append('text')
      .attr('x', margin.left + innerW / 2).attr('y', 38)
      .attr('text-anchor', 'middle')
      .attr('fill', '#94a3b8').attr('font-size', 10)
      .text(chrom);

    // Color scale legend
    const legendW = Math.min(200, innerW * 0.4);
    const legendH = 10;
    const legendX = margin.left + (innerW - legendW) / 2;
    const legendY = totalH - margin.bottom + 46;

    const gradId = `rc-grad-${Math.random().toString(36).slice(2)}`;
    const grad = defs.append('linearGradient').attr('id', gradId);
    d3.range(11).forEach(i => {
      grad.append('stop')
        .attr('offset', `${i * 10}%`)
        .attr('stop-color', d3.interpolateRdBu(i / 10));
    });

    svg.append('rect')
      .attr('x', legendX).attr('y', legendY)
      .attr('width', legendW).attr('height', legendH)
      .attr('rx', 4).attr('fill', `url(#${gradId})`);

    const lt = (sel: d3.Selection<SVGTextElement, unknown, null, undefined>) =>
      sel.attr('font-size', 9).attr('fill', '#94a3b8').attr('font-family', 'Inter, system-ui, sans-serif');

    lt(svg.append('text').attr('x', legendX).attr('y', legendY - 3).attr('text-anchor', 'start')
      .text(`−${maxAbs.toFixed(2)}`));
    lt(svg.append('text').attr('x', legendX + legendW / 2).attr('y', legendY - 3).attr('text-anchor', 'middle')
      .text('log₂ KR OE'));
    lt(svg.append('text').attr('x', legendX + legendW).attr('y', legendY - 3).attr('text-anchor', 'end')
      .text(`+${maxAbs.toFixed(2)}`));
  }
}
