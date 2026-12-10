import { Component, effect, inject,
  ElementRef,
  Input,
  OnChanges,
  Output,
  EventEmitter,
  ViewChild,
  ChangeDetectionStrategy } from '@angular/core';
import { D3DragEvent, ScaleLinear, axisBottom, axisLeft, drag, extent, line as d3Line, max, min, scaleLinear, scaleOrdinal, schemeTableau10, select } from 'd3';
import { ConstellationPoint } from '../constellation-chart/constellation-chart';
import { escapeHtml } from '../shared/escape-html';
import { WidthWatcher } from '../shared/width-watcher';
import { exportChartSvg, safeFilename } from '../shared/svg-export';
import { chartColors, ChartColors, fgAlpha } from '../shared/theme-colors';
import { ThemeService } from '../../services/theme.service';

type ProfilePoint = {
  relative_bin: number;
  /** null where no group sample contacts the bin (median O/E 0, log2 undefined): drawn as a gap. */
  log2_median_oe: number | null;
  n_samples: number;
  n_contacts: number;
  target_start: number;
  target_end: number;
};

type ProfileSeries = {
  label: string;
  nSamples: number;
  color: string;
  data: ProfilePoint[];
};

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  selector: 'app-promoter-profile-chart',
  standalone: true,
  templateUrl: './promoter-profile-chart.html',
  styleUrl: './promoter-profile-chart.css'
})
export class PromoterProfileChartComponent implements OnChanges {
  private readonly themeSvc = inject(ThemeService);

  /** Chart chrome for the active theme. A field, not a getter: chartColors()
      calls getComputedStyle, which must not run once per rendered datum. */
  private TC: ChartColors = chartColors();

  /** The SVG carries baked-in colours, so swapping the CSS tokens does not
      reach it — repaint whenever the theme changes. */
  private readonly themeRepaint = effect(() => {
    this.themeSvc.theme();
    if (this.chart) this.draw();
  });

  @Input() profiles: any[] = [];
  @Input() anchorName: string = 'anchor';
  @Input() xLabel: string = 'Distance from anchor [in 10kbp bins]';

  @Output() selectedBinsChange = new EventEmitter<ConstellationPoint[]>();

  @ViewChild('chart', { static: true })
  chart!: ElementRef<HTMLDivElement>;

  private threshold = 0;
  private yScale!: ScaleLinear<number, number>;
  private profileSeries: ProfileSeries[] = [];

  ngOnChanges(): void { this.draw(); }

  /** Redraw when the container's width changes (once per frame), not on every window resize event. */
  private readonly widthWatch = new WidthWatcher(() => this.draw());
  ngAfterViewInit(): void { this.widthWatch.observe(this.chart.nativeElement); }

  /** Download this figure as a standalone SVG on a white ground. */

  exportSvg(): void {
    exportChartSvg(
      this.chart.nativeElement,
      safeFilename(['hicverse', 'promoter-profile', this.anchorName]),
      () => this.draw(),
    );
  }


  private draw(): void {
    this.TC = chartColors();
    if (!this.chart) return;
    const el = this.chart.nativeElement;
    el.innerHTML = '';
    if (!this.profiles?.length) return;

    const color = scaleOrdinal<string>()
      .domain(this.profiles.map((_, i) => String(i)))
      .range(schemeTableau10);

    this.profileSeries = this.profiles
      .map((profile, index) => ({
        label: profile.label ?? `Profile ${index + 1}`,
        nSamples: profile.nSamples ?? 0,
        color: color(String(index)),
        data: (profile.result?.data ?? [])
          .filter((d: any) => d.relative_bin !== null)
          .map((d: any) => ({
            relative_bin: Number(d.relative_bin),
            log2_median_oe: d.log2_median_oe === null || d.log2_median_oe === undefined
              ? null : Number(d.log2_median_oe),
            n_samples: Number(d.n_samples),
            n_contacts: Number(d.n_contacts),
            target_start: Number(d.target_start),
            target_end: Number(d.target_end),
          }))
          .sort((a: ProfilePoint, b: ProfilePoint) => a.relative_bin - b.relative_bin),
      }))
      .filter(s => s.data.some((d: ProfilePoint) => d.log2_median_oe !== null));

    if (!this.profileSeries.length) return;

    const allPoints = this.profileSeries.flatMap(s => s.data);
    const valued = allPoints.filter(d => d.log2_median_oe !== null) as (ProfilePoint & { log2_median_oe: number })[];
    const width = el.clientWidth || 900;
    const height = 420;
    const margin = { top: 35, right: 80, bottom: 60, left: 75 };

    const svg = select(el)
      .append('svg')
      .attr('width', width)
      .attr('height', height);

    const x = scaleLinear()
      .domain(extent(allPoints, d => d.relative_bin) as [number, number])
      .nice()
      .range([margin.left, width - margin.right]);

    const yMin = min(valued, d => d.log2_median_oe) ?? -1;
    const yMax = max(valued, d => d.log2_median_oe) ?? 1;

    this.yScale = scaleLinear()
      .domain([yMin, yMax])
      .nice()
      .range([height - margin.bottom, margin.top]);

    this.threshold = Math.max(yMin, Math.min(yMax, this.threshold));

    // Axes — colors set inline so no CSS encapsulation issues
    svg.append('g')
      .attr('transform', `translate(0,${height - margin.bottom})`)
      .call(axisBottom(x))
      .call(g => g.selectAll('text').attr('fill', this.TC.text))
      .call(g => g.selectAll('path, line').attr('stroke', fgAlpha(0.15)));

    svg.append('g')
      .attr('transform', `translate(${margin.left},0)`)
      .call(axisLeft(this.yScale).ticks(6))
      .call(g => g.selectAll('text').attr('fill', this.TC.text))
      .call(g => g.selectAll('path, line').attr('stroke', fgAlpha(0.15)));

    svg.append('text')
      .attr('x', width / 2).attr('y', height - 14)
      .attr('text-anchor', 'middle')
      .attr('fill', this.TC.text).attr('font-size', '12px')
      .text(this.xLabel);

    svg.append('text')
      .attr('transform', 'rotate(-90)')
      .attr('x', -height / 2).attr('y', 22)
      .attr('text-anchor', 'middle')
      .attr('fill', this.TC.text).attr('font-size', '12px')
      .text('log₂ median O/E');

    // Vertical anchor line
    svg.append('line')
      .attr('x1', x(0)).attr('x2', x(0))
      .attr('y1', margin.top).attr('y2', height - margin.bottom)
      .attr('stroke', fgAlpha(0.35))
      .attr('stroke-width', 1.5)
      .attr('stroke-dasharray', '4 4');

    svg.append('text')
      .attr('x', x(0) + 6).attr('y', margin.top + 14)
      .attr('fill', this.TC.text).attr('font-size', '12px').attr('font-weight', '700')
      .text(this.anchorName || 'Anchor');

    // Tooltip
    const tooltip = select(el)
      .append('div')
      .attr('class', 'tooltip')
      .style('display', 'none');

    // Lines + dots
    this.profileSeries.forEach((series, index) => {
      const line = d3Line<ProfilePoint>()
        .defined(d => d.log2_median_oe !== null)          // no contacts in the group: a gap, not O/E = 1
        .x(d => x(d.relative_bin))
        .y(d => this.yScale(d.log2_median_oe as number));
      const points = series.data.filter(d => d.log2_median_oe !== null) as (ProfilePoint & { log2_median_oe: number })[];

      svg.append('path')
        .datum(series.data)
        .attr('fill', 'none')
        .attr('stroke', series.color)
        .attr('stroke-width', 2.25)
        .attr('d', line);

      svg.selectAll(`circle.profile-${index}`)
        .data(points)
        .join('circle')
        .attr('class', `profile-dot profile-${index}`)
        .attr('cx', d => x(d.relative_bin))
        .attr('cy', d => this.yScale(d.log2_median_oe))
        .attr('r', 1.75)
        .attr('fill', series.color)
        .attr('opacity', d => d.log2_median_oe >= this.threshold ? 1 : 0.2)
        .on('mouseenter', (event, d) => {
          tooltip.style('display', 'block').html(`
            <strong>${escapeHtml(series.label)}</strong><br>
            relative bin: ${d.relative_bin}<br>
            log₂ median O/E: ${d.log2_median_oe.toFixed(3)}<br>
            samples: ${d.n_samples}<br>
            contacts: ${d.n_contacts}<br>
            ${d.target_start}–${d.target_end}
          `);
        })
        .on('mousemove', (event: MouseEvent) => {
          tooltip.style('left', `${event.offsetX + 12}px`).style('top', `${event.offsetY + 12}px`);
        })
        .on('mouseleave', () => tooltip.style('display', 'none'));
    });

    // Legend
    const legend = svg.append('g')
      .attr('transform', `translate(${margin.left}, ${margin.top})`);

    this.profileSeries.forEach((series, index) => {
      const row = legend.append('g').attr('transform', `translate(0, ${index * 22})`);
      row.append('line')
        .attr('x1', 0).attr('x2', 24).attr('y1', 0).attr('y2', 0)
        .attr('stroke', series.color).attr('stroke-width', 3);
      row.append('text')
        .attr('x', 32).attr('y', 4)
        .attr('fill', this.TC.text).attr('font-size', 12)
        .text(`${series.label} (n=${series.nSamples ?? 0})`);
    });

    // Threshold line — appended last so it sits on top
    const threshG = svg.append('g').attr('class', 'threshold-group');

    const threshLine = threshG.append('line')
      .attr('x1', margin.left).attr('x2', width - margin.right)
      .attr('y1', this.yScale(this.threshold)).attr('y2', this.yScale(this.threshold))
      .attr('stroke', '#f59e0b').attr('stroke-width', 1.5).attr('stroke-dasharray', '6 3');

    const threshLabel = threshG.append('text')
      .attr('x', width - margin.right + 6).attr('y', this.yScale(this.threshold) + 4)
      .attr('fill', '#f59e0b').attr('font-size', '11px').attr('font-weight', '700')
      .text(`▶ ${this.threshold.toFixed(2)}`);

    const dragHandle = threshG.append('rect')
      .attr('x', margin.left).attr('y', this.yScale(this.threshold) - 8)
      .attr('width', width - margin.left - margin.right).attr('height', 16)
      .attr('fill', 'transparent').attr('cursor', 'ns-resize');

    const updateThreshold = (newY: number) => {
      const clamped = Math.max(margin.top, Math.min(height - margin.bottom, newY));
      this.threshold = this.yScale.invert(clamped);
      threshLine.attr('y1', clamped).attr('y2', clamped);
      threshLabel.attr('y', clamped + 4).text(`▶ ${this.threshold.toFixed(2)}`);
      dragHandle.attr('y', clamped - 8);
      svg.selectAll<SVGCircleElement, ProfilePoint>('.profile-dot')
        .attr('opacity', d => d.log2_median_oe !== null && d.log2_median_oe >= this.threshold ? 1 : 0.2);
      this.emitSelected();
    };

    drag<SVGRectElement, unknown>()
      .on('drag', (event: D3DragEvent<SVGRectElement, unknown, unknown>) => {
        updateThreshold(event.y);
      })(dragHandle as any);

    this.emitSelected();
  }

  private emitSelected(): void {
    const selected: ConstellationPoint[] = [];
    this.profileSeries.forEach(series => {
      series.data
        .filter((d): d is ProfilePoint & { log2_median_oe: number } =>
          d.log2_median_oe !== null && d.log2_median_oe >= this.threshold)
        .forEach(d => selected.push({ ...d, seriesLabel: series.label, seriesColor: series.color }));
    });
    this.selectedBinsChange.emit(selected);
  }
}
