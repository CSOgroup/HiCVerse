import { Component, ElementRef, Input, OnChanges, ViewChild, effect, inject } from '@angular/core';
import { extent, max, scaleLinear, select } from 'd3';
import { escapeHtml } from '../shared/escape-html';
import { WidthWatcher } from '../shared/width-watcher';
import { chartColors, ChartColors, fgAlpha } from '../shared/theme-colors';
import { ThemeService } from '../../services/theme.service';

export type ConstellationPoint = {
  relative_bin: number;
  log2_median_oe: number;
  target_start: number;
  target_end: number;
  n_samples: number;
  n_contacts: number;
  seriesLabel: string;
  seriesColor: string;
};

const MAX_BINS = 50;
const SPOKE_MAX_R = 220;
const STROKE_MIN  = 0.8;
const STROKE_MAX  = 4.5;

@Component({
  selector: 'app-constellation-chart',
  standalone: true,
  templateUrl: './constellation-chart.html',
  styleUrl: './constellation-chart.css',
})
export class ConstellationChartComponent implements OnChanges {
  private readonly themeSvc = inject(ThemeService);

  /** Chart chrome for the active theme. A field, not a getter: chartColors()
      calls getComputedStyle, which must not run once per rendered datum. */
  private TC: ChartColors = chartColors();

  /** The SVG carries baked-in colours, so swapping the CSS tokens does not
      reach it — repaint whenever the theme changes. */
  private readonly themeRepaint = effect(() => {
    this.themeSvc.theme();
    if (this.canvasRef) this.draw();
  });


  @Input() selectedBins: ConstellationPoint[] = [];
  @Input() anchorName: string = 'anchor';

  @ViewChild('canvas', { static: true })
  canvasRef!: ElementRef<HTMLDivElement>;

  ngOnChanges(): void { this.draw(); }

  /** Redraw when the container's width changes (once per frame), not on every window resize event. */
  private readonly widthWatch = new WidthWatcher(() => this.draw());
  ngAfterViewInit(): void { this.widthWatch.observe(this.canvasRef.nativeElement); }

  private draw(): void {
    this.TC = chartColors();
    const el = this.canvasRef.nativeElement;
    el.innerHTML = '';

    const bins = [...this.selectedBins]
      .sort((a, b) => b.log2_median_oe - a.log2_median_oe)
      .slice(0, MAX_BINS);

    const width  = el.clientWidth  || 560;
    const height = el.clientHeight || 560;
    const cx = width  / 2;
    const cy = height / 2;

    const svg = select(el)
      .append('svg')
      .attr('width',  width)
      .attr('height', height);

    if (!bins.length) {
      svg.append('text')
        .attr('x', cx).attr('y', cy)
        .attr('text-anchor', 'middle')
        .attr('fill', this.TC.textFaint)
        .attr('font-size', '13px')
        .text('Drag the threshold line to select bins');
      return;
    }

    // ── Scales ────────────────────────────────────────────────────────────────

    const maxAbsBin = max(bins, d => Math.abs(d.relative_bin)) ?? 1;

    // Radial distance = genomic distance from anchor
    const rScale = scaleLinear()
      .domain([0, maxAbsBin])
      .range([48, SPOKE_MAX_R]);

    const log2Extent = extent(bins, d => d.log2_median_oe) as [number, number];

    const strokeScale = scaleLinear()
      .domain(log2Extent)
      .range([STROKE_MIN, STROKE_MAX]);

    const opacityScale = scaleLinear()
      .domain(log2Extent)
      .range([0.35, 1]);

    // ── Angular layout ────────────────────────────────────────────────────────
    // Left bins (negative): fan from -150° to +150° on the LEFT side (180° ± 150°)
    // Right bins (positive): fan from -150° to +150° on the RIGHT side (0° ± 150°)
    // Closest bins near horizontal (0°), furthest bins near vertical (±90°)
    // Fan spread: ±75° from horizontal axis on each side

    const FAN_HALF = 75 * (Math.PI / 180); // max angular spread from horizontal

    const angleForBin = (bin: ConstellationPoint): number => {
      const absBin = Math.abs(bin.relative_bin);
      // t: 0 = closest bin, 1 = most distant bin
      const t = maxAbsBin > 0 ? absBin / maxAbsBin : 0;
      // angle from horizontal: closer = near 0, further = near ±FAN_HALF
      // distribute evenly within the fan based on rank among same-side bins
      const side = bin.relative_bin < 0 ? Math.PI : 0; // left=180°, right=0°
      return side; // will be adjusted per-rank below
    };

    // Rank bins within each side and assign angles
    const leftBins  = bins.filter(d => d.relative_bin < 0)
      .sort((a, b) => Math.abs(a.relative_bin) - Math.abs(b.relative_bin));
    const rightBins = bins.filter(d => d.relative_bin > 0)
      .sort((a, b) => Math.abs(a.relative_bin) - Math.abs(b.relative_bin));

    const angles = new Map<ConstellationPoint, number>();

    // For each side: spread bins evenly in a fan of ±FAN_HALF around the horizontal
    const assignAngles = (arr: ConstellationPoint[], baseAngle: number) => {
      if (!arr.length) return;
      arr.forEach((b, i) => {
        const t = arr.length === 1 ? 0 : i / (arr.length - 1); // 0..1
        const spread = (t - 0.5) * 2 * FAN_HALF;               // -FAN_HALF..+FAN_HALF
        angles.set(b, baseAngle + spread);
      });
    };

    assignAngles(leftBins,  Math.PI);  // left wing centered on 180°
    assignAngles(rightBins, 0);        // right wing centered on 0°

    // ── Defs: glow ────────────────────────────────────────────────────────────

    const defs = svg.append('defs');
    const filter = defs.append('filter').attr('id', 'glow');
    filter.append('feGaussianBlur').attr('stdDeviation', '2.5').attr('result', 'blur');
    const merge = filter.append('feMerge');
    merge.append('feMergeNode').attr('in', 'blur');
    merge.append('feMergeNode').attr('in', 'SourceGraphic');

    // ── Guide rings ───────────────────────────────────────────────────────────

    const ringG = svg.append('g').attr('transform', `translate(${cx},${cy})`);
    [0.25, 0.5, 0.75, 1].forEach(t => {
      ringG.append('circle')
        .attr('r', rScale(maxAbsBin * t))
        .attr('fill', 'none')
        .attr('stroke', fgAlpha(0.05))
        .attr('stroke-width', 1)
        .attr('stroke-dasharray', '4 4');
    });

    // Horizontal axis line for reference
    ringG.append('line')
      .attr('x1', -SPOKE_MAX_R - 10).attr('x2', SPOKE_MAX_R + 10)
      .attr('y1', 0).attr('y2', 0)
      .attr('stroke', fgAlpha(0.06))
      .attr('stroke-width', 1);

    // ── Tooltip ───────────────────────────────────────────────────────────────

    const tooltip = select(el)
      .append('div')
      .attr('class', 'constellation-tooltip')
      .style('opacity', 0);

    // ── Spokes + dots ─────────────────────────────────────────────────────────

    const spokeG = svg.append('g').attr('transform', `translate(${cx},${cy})`);

    bins.forEach(b => {
      const angle  = angles.get(b) ?? 0;
      const r      = rScale(Math.abs(b.relative_bin));
      const dx     = Math.cos(angle) * r;
      const dy     = Math.sin(angle) * r;
      const stroke = strokeScale(b.log2_median_oe);
      const op     = opacityScale(b.log2_median_oe);

      spokeG.append('line')
        .attr('x1', 0).attr('y1', 0)
        .attr('x2', dx).attr('y2', dy)
        .attr('stroke', b.seriesColor)
        .attr('stroke-width', stroke)
        .attr('stroke-linecap', 'round')
        .attr('opacity', op * 0.6);

      const dot = spokeG.append('circle')
        .attr('cx', dx).attr('cy', dy)
        .attr('r', Math.max(3.5, stroke * 1.6))
        .attr('fill', b.seriesColor)
        .attr('opacity', op)
        .attr('filter', 'url(#glow)')
        .attr('cursor', 'pointer');

      // Bin distance label on dot
      spokeG.append('text')
        .attr('x', dx + (dx > 0 ? 8 : -8))
        .attr('y', dy + 4)
        .attr('text-anchor', dx > 0 ? 'start' : 'end')
        .attr('fill', this.TC.text)
        .attr('font-size', '9px')
        .attr('opacity', op * 0.75)
        .text(`${b.relative_bin > 0 ? '+' : ''}${b.relative_bin}`);

      dot.on('mouseover', (event: MouseEvent) => {
          tooltip.style('opacity', 1).html(`
            <div class="tt-label">${escapeHtml(b.seriesLabel)}</div>
            <div class="tt-row"><span>Bin</span><strong>${b.relative_bin > 0 ? '+' : ''}${b.relative_bin}</strong></div>
            <div class="tt-row"><span>log₂ OE</span><strong>${b.log2_median_oe.toFixed(3)}</strong></div>
            <div class="tt-row"><span>Position</span><strong>${b.target_start.toLocaleString()}–${b.target_end.toLocaleString()}</strong></div>
            <div class="tt-row"><span>Samples</span><strong>${b.n_samples}</strong></div>
          `);
        })
        .on('mousemove', (event: MouseEvent) => {
          tooltip
            .style('left', `${event.offsetX + 14}px`)
            .style('top',  `${event.offsetY - 10}px`);
        })
        .on('mouseleave', () => tooltip.style('opacity', 0));
    });

    // ── Anchor node ───────────────────────────────────────────────────────────

    const anchorG = svg.append('g').attr('transform', `translate(${cx},${cy})`);

    anchorG.append('circle')
      .attr('r', 20)
      .attr('fill', 'none')
      .attr('stroke', fgAlpha(0.2))
      .attr('stroke-width', 1.5)
      .attr('stroke-dasharray', '3 3');

    anchorG.append('circle')
      .attr('r', 12)
      .attr('fill', this.TC.text)
      .attr('filter', 'drop-shadow(0 0 6px rgba(255,255,255,0.8))');

    anchorG.append('text')
      .attr('y', 36)
      .attr('text-anchor', 'middle')
      .attr('fill', this.TC.text)
      .attr('font-size', '11px')
      .attr('font-weight', '700')
      .attr('letter-spacing', '0.04em')
      .text(this.anchorName);

    // ── Side labels ───────────────────────────────────────────────────────────

    svg.append('text')
      .attr('x', cx - SPOKE_MAX_R - 14).attr('y', cy + 4)
      .attr('text-anchor', 'end')
      .attr('fill', fgAlpha(0.3))
      .attr('font-size', '10px')
      .attr('font-weight', '700')
      .attr('letter-spacing', '0.08em')
      .text('UPSTREAM');

    svg.append('text')
      .attr('x', cx + SPOKE_MAX_R + 14).attr('y', cy + 4)
      .attr('text-anchor', 'start')
      .attr('fill', fgAlpha(0.3))
      .attr('font-size', '10px')
      .attr('font-weight', '700')
      .attr('letter-spacing', '0.08em')
      .text('DOWNSTREAM');

    // ── Count badge ───────────────────────────────────────────────────────────

    svg.append('text')
      .attr('x', 10).attr('y', 18)
      .attr('fill', this.TC.textFaint)
      .attr('font-size', '11px')
      .attr('font-weight', '600')
      .text(`${bins.length} bin${bins.length !== 1 ? 's' : ''} selected`);
  }
}
