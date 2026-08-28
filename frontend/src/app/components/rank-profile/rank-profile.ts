import { Component,
  Input,
  OnChanges,
  AfterViewInit,
  ElementRef,
  ViewChild, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { axisBottom, axisLeft, curveMonotoneX, line as d3Line, max, min, pointer, scaleLinear, select } from 'd3';

import { drawRankBand, rankLabel, RANK_HIGH_LABEL, RANK_MID_LABEL, RANK_LOW_LABEL }
  from '../shared/genomic-tracks';
import { escapeHtml } from '../shared/escape-html';

interface RankBin {
  start: number;
  end: number;
  mean_rank: number;
  std_rank: number | null;
  n_samples: number;
}

interface RankProfile {
  chrom: string;
  label: string;
  n_samples: number;
  n_matched: number;
  data: RankBin[];
}

const PROFILE_COLORS = ['#818cf8', '#fb923c', '#34d399', '#f472b6', '#60a5fa'] as const;

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  selector: 'app-rank-profile',
  standalone: true,
  imports: [CommonModule],
  templateUrl: './rank-profile.html',
  styleUrl: './rank-profile.css',
})
export class RankProfileComponent implements OnChanges, AfterViewInit {
  @Input() profiles: RankProfile[] = [];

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
    if (!el) return;

    el.innerHTML = '';

    const activeProfiles = (this.profiles ?? []).filter(p => p?.data?.length > 0);

    if (!activeProfiles.length) {
      el.innerHTML = '<p style="color:#94a3b8;padding:1rem">No rank data returned.</p>';
      return;
    }

    const chrom = activeProfiles[0].chrom;
    const containerW = el.clientWidth || 900;
    const margin = { top: 24, right: 200, bottom: 48, left: 52 };
    const innerW = containerW - margin.left - margin.right;
    const innerH = 200;
    const totalH = innerH + margin.top + margin.bottom;

    const allBins = activeProfiles.flatMap(p => p.data);
    const xMin = min(allBins, d => d.start) ?? 0;
    const xMax = max(allBins, d => d.end) ?? 1;

    const xScale = scaleLinear().domain([xMin, xMax]).range([0, innerW]);
    const yScale = scaleLinear().domain([0, 1]).range([innerH, 0]).nice();

    const svg = select(el)
      .append('svg')
      .attr('width', containerW)
      .attr('height', totalH);

    const g = svg.append('g').attr('transform', `translate(${margin.left},${margin.top})`);

    // 0.5 reference line
    g.append('line')
      .attr('x1', 0).attr('x2', innerW)
      .attr('y1', yScale(0.5)).attr('y2', yScale(0.5))
      .attr('stroke', 'rgba(255,255,255,0.12)')
      .attr('stroke-dasharray', '4 3')
      .attr('stroke-width', 1);

    const tooltip = select(el)
      .append('div')
      .attr('class', 'rp-tooltip')
      .style('display', 'none')
      .style('position', 'absolute')
      .style('background', 'rgba(15,23,42,0.92)')
      .style('border', '1px solid rgba(255,255,255,0.1)')
      .style('border-radius', '6px')
      .style('padding', '6px 10px')
      .style('font-size', '11px')
      .style('color', '#e2e8f0')
      .style('pointer-events', 'none')
      .style('white-space', 'nowrap')
      .style('z-index', '10');

    activeProfiles.forEach((profile, pi) => {
      const color = PROFILE_COLORS[pi % PROFILE_COLORS.length];
      const data = profile.data;

      const isDefined = (d: RankBin) =>
        d.mean_rank != null && isFinite(d.mean_rank);

      // Band + mean line come from the shared renderer, so this chart and the rank panel
      // above the compare-regions matrix cannot drift apart visually.
      drawRankBand(g, data, xScale, yScale, color);

      // Hit area for tooltip — kept here because the interaction is specific to this
      // chart; the shared renderer draws no event targets.
      const line = d3Line<RankBin>()
        .defined(isDefined)
        .x(d => xScale((d.start + d.end) / 2))
        .y(d => yScale(d.mean_rank))
        .curve(curveMonotoneX);

      g.append('path')
        .datum(data)
        .attr('d', line)
        .attr('fill', 'none')
        .attr('stroke', 'transparent')
        .attr('stroke-width', 10)
        .on('mousemove', function (event: MouseEvent) {
          const [mx] = pointer(event);
          const pos = xScale.invert(mx);
          const defined = data.filter(isDefined);
          if (!defined.length) return;
          const nearest = defined.reduce((a, b) =>
            Math.abs((a.start + a.end) / 2 - pos) < Math.abs((b.start + b.end) / 2 - pos) ? a : b
          );
          const mbFmt = (bp: number) => (bp / 1e6).toFixed(3);
          tooltip
            .style('display', 'block')
            .html(
              `<b style="color:${color}">${escapeHtml(profile.label)}</b> (${profile.n_matched}/${profile.n_samples})<br>` +
              `${escapeHtml(chrom)}:${mbFmt(nearest.start)}–${mbFmt(nearest.end)}<br>` +
              `rank: ${nearest.mean_rank.toFixed(4)} ± ${(nearest.std_rank ?? 0).toFixed(4)}<br>` +
              `<span style="opacity:.8">${escapeHtml(rankLabel(nearest.mean_rank))}</span>`
            );
          const rect = el.getBoundingClientRect();
          tooltip
            .style('left', `${event.clientX - rect.left + 12}px`)
            .style('top', `${event.clientY - rect.top - 10}px`);
        })
        .on('mouseleave', () => tooltip.style('display', 'none'));
    });

    // Axes
    const xAxis = axisBottom(xScale)
      .ticks(6)
      .tickFormat(v => `${(+v / 1e6).toFixed(2)} Mb`);

    const xAxisG = g.append('g')
      .attr('transform', `translate(0,${innerH})`)
      .call(xAxis);
    xAxisG.selectAll('text').attr('fill', '#94a3b8').attr('font-size', 10);
    xAxisG.selectAll('line,path').attr('stroke', 'rgba(255,255,255,0.15)');

    xAxisG.append('text')
      .attr('x', innerW / 2).attr('y', 38)
      .attr('text-anchor', 'middle')
      .attr('fill', '#94a3b8').attr('font-size', 10)
      .text(chrom);

    const yAxis = axisLeft(yScale).ticks(4);
    const yAxisG = g.append('g').call(yAxis);
    yAxisG.selectAll('text').attr('fill', '#94a3b8').attr('font-size', 10);
    yAxisG.selectAll('line,path').attr('stroke', 'rgba(255,255,255,0.15)');

    yAxisG.append('text')
      .attr('transform', 'rotate(-90)')
      .attr('x', -innerH / 2).attr('y', -38)
      .attr('text-anchor', 'middle')
      .attr('fill', '#94a3b8').attr('font-size', 10)
      .text('Compartment rank');

    // What the 0-1 scale actually means. The number alone is opaque unless you already
    // know the convention, so the two ends and the midline are named in the plot.
    //
    // Drawn here, at the end, and not next to the 0.5 reference line where it belongs
    // logically: SVG paints in document order, so anything appended before the profiles
    // is painted *under* their shaded bands and simply disappears behind them. Each
    // label also gets a small backing rect, because at the right edge it can still land
    // on a line, and low-opacity grey text on a coloured trace is unreadable.
    const semantic: [number, string, number][] = [
      [yScale(1),   RANK_HIGH_LABEL, 10],
      [yScale(0.5), RANK_MID_LABEL,  -4],
      [yScale(0),   RANK_LOW_LABEL,  -5],
    ];
    for (const [sy, text, dy] of semantic) {
      const ly = sy + dy;
      const w  = text.length * 5.4 + 8;
      g.append('rect')
        .attr('x', innerW - 4 - w).attr('y', ly - 10)
        .attr('width', w).attr('height', 14)
        .attr('rx', 3)
        .attr('fill', 'rgba(17, 18, 24, 0.78)');
      g.append('text')
        .attr('x', innerW - 8)
        .attr('y', ly)
        .attr('text-anchor', 'end')
        .attr('fill', '#cbd5e1')
        .attr('font-size', 10)
        .attr('font-family', 'Inter, system-ui, sans-serif')
        .text(text);
    }

    // Legend
    const legX = innerW + 12;
    activeProfiles.forEach((profile, i) => {
      const color = PROFILE_COLORS[i % PROFILE_COLORS.length];
      const defined = profile.data.filter(d => d.mean_rank != null && isFinite(d.mean_rank));
      const overallMean = defined.length
        ? (defined.reduce((s, d) => s + d.mean_rank, 0) / defined.length).toFixed(3)
        : 'n/a';
      const ly = i * 40;
      const shortLabel = profile.label.length > 20 ? profile.label.slice(0, 18) + '…' : profile.label;

      g.append('line')
        .attr('x1', legX).attr('x2', legX + 18)
        .attr('y1', ly + 8).attr('y2', ly + 8)
        .attr('stroke', color).attr('stroke-width', 2);
      g.append('rect')
        .attr('x', legX).attr('y', ly + 2)
        .attr('width', 18).attr('height', 12)
        .attr('fill', color).attr('fill-opacity', 0.18);
      g.append('text')
        .attr('x', legX + 22).attr('y', ly + 10)
        .attr('fill', '#a855f7').attr('font-size', 10)
        .attr('font-family', 'Inter, system-ui, sans-serif')
        .text(shortLabel);
      g.append('text')
        .attr('x', legX + 22).attr('y', ly + 22)
        .attr('fill', '#94a3b8').attr('font-size', 9)
        .attr('font-family', 'Inter, system-ui, sans-serif')
        .text(`n=${profile.n_matched}  mean=${overallMean}`);
    });
  }
}
