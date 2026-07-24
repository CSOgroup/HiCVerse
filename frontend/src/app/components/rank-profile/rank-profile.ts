import { Component,
  Input,
  OnChanges,
  AfterViewInit,
  ElementRef,
  ViewChild, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { area as d3Area, axisBottom, axisLeft, curveMonotoneX, line as d3Line, max, min, pointer, scaleLinear, select } from 'd3';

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

      // Shaded band
      const area = d3Area<RankBin>()
        .defined(isDefined)
        .x(d => xScale((d.start + d.end) / 2))
        .y0(d => yScale(Math.max(0, d.mean_rank - (d.std_rank ?? 0))))
        .y1(d => yScale(Math.min(1, d.mean_rank + (d.std_rank ?? 0))))
        .curve(curveMonotoneX);

      g.append('path')
        .datum(data)
        .attr('d', area)
        .attr('fill', color)
        .attr('fill-opacity', 0.18);

      // Mean line
      const line = d3Line<RankBin>()
        .defined(isDefined)
        .x(d => xScale((d.start + d.end) / 2))
        .y(d => yScale(d.mean_rank))
        .curve(curveMonotoneX);

      g.append('path')
        .datum(data)
        .attr('d', line)
        .attr('fill', 'none')
        .attr('stroke', color)
        .attr('stroke-width', 1.8);

      // Hit area for tooltip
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
              `<b style="color:${color}">${profile.label}</b> (${profile.n_matched}/${profile.n_samples})<br>` +
              `${chrom}:${mbFmt(nearest.start)}–${mbFmt(nearest.end)}<br>` +
              `rank: ${nearest.mean_rank.toFixed(4)} ± ${(nearest.std_rank ?? 0).toFixed(4)}`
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
