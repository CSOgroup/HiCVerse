import { AfterViewInit, Component, ElementRef, Input, OnChanges, OnDestroy, SimpleChanges, ChangeDetectionStrategy, effect, inject } from '@angular/core';
import { NgFor, NgIf } from '@angular/common';
import { axisBottom, axisLeft, max, scaleBand, scaleLinear, select, selectAll } from 'd3';
import { escapeHtml } from '../shared/escape-html';
import { chartColors, ChartColors, surfaceAlpha } from '../shared/theme-colors';
import { ThemeService } from '../../services/theme.service';
import { countPureCategories } from '../shared/taxonomy';

type MapRow = {
  [key: string]: any;
};

type CountRow = {
  label: string;
  value: number;
};

type FieldDef = { key: string; label: string };
type FieldGroup = { name: string; fields: FieldDef[] };

/**
 * "Collection in numbers": sample-count bar chart for a selectable metadata
 * field, grouped into Biological / Disease / Technical categories. Draws purely
 * from the metadata `data` input (sourced from /api/v1/metadata), so it can be
 * embedded wherever that data is already loaded.
 */
@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  selector: 'app-collection-overview',
  standalone: true,
  imports: [NgIf, NgFor],
  templateUrl: './collection-overview.html',
  styleUrl: './collection-overview.css',
})
export class CollectionOverviewComponent implements AfterViewInit, OnChanges, OnDestroy {
  private readonly themeSvc = inject(ThemeService);

  /** Chart chrome for the active theme. A field, not a getter: chartColors()
      calls getComputedStyle, which must not run once per rendered datum. */
  private TC: ChartColors = chartColors();

  /** The SVG carries baked-in colours, so swapping the CSS tokens does not
      reach it — repaint whenever the theme changes. */
  private readonly themeRepaint = effect(() => {
    this.themeSvc.theme();
    this.draw();
  });

  @Input() data: MapRow[] = [];

  private viewReady = false;

  // Headline numbers shown above the chart.
  totalSamples = 0;
  nTissues = 0;
  nLineages = 0;
  nAssays = 0;

  readonly groups: FieldGroup[] = [
    {
      name: 'Biological',
      fields: [
        { key: 'AtlasCellLineage', label: 'Cell lineage' },
        { key: 'AtlasCellType', label: 'Cell type' },
        { key: 'AtlasCellSubtype', label: 'Cell subtype' },
        { key: 'AtlasTissue', label: 'Tissue' },
        { key: 'AtlasSampleGroup', label: 'Sample group' },
        { key: 'AtlasSampleType', label: 'Sample type' },
        { key: 'AtlasSampleSubtype', label: 'Sample subtype' },
        { key: 'AtlasGermline', label: 'Germline' },
      ],
    },
    {
      name: 'Disease',
      fields: [
        { key: 'DiseaseType', label: 'Disease type' },
        { key: 'CancerType', label: 'Cancer type' },
        { key: 'TCGAcode', label: 'TCGA code' },
      ],
    },
    {
      name: 'Technical',
      fields: [
        { key: 'Assay', label: 'Assay' },
        { key: 'Source', label: 'Source' },
        { key: 'RE_type', label: 'RE type' },
        // File properties come from the release file manifest (attached by chromAPI), not the sample table.
        { key: 'Normalizations', label: 'Normalizations' },
        { key: 'AvailableResolutions', label: 'Resolutions' },
      ],
    },
  ];

  selectedField = 'AtlasCellLineage';

  constructor(private el: ElementRef<HTMLElement>) {}

  ngAfterViewInit(): void {
    this.viewReady = true;
    this.draw();
  }

  ngOnChanges(_: SimpleChanges): void {
    if (this.viewReady) this.draw();
  }

  ngOnDestroy(): void {
    // The chart appends a floating tooltip to <body>; remove it so it doesn't
    // leak when the panel is toggled/destroyed.
    selectAll('body > .d3-tooltip').remove();
  }

  selectField(key: string): void {
    if (this.selectedField === key) return;
    this.selectedField = key;
    this.drawSelected();
  }

  private currentLabel(): string {
    for (const g of this.groups) {
      const f = g.fields.find(f => f.key === this.selectedField);
      if (f) return f.label;
    }
    return this.selectedField;
  }

  private draw(): void {
    this.TC = chartColors();
    const data = this.data ?? [];

    this.totalSamples = data.length;
    this.nTissues = this.distinctCount(data, 'AtlasTissue');
    // Mixtures like "Glial+Neural" are not a lineage of their own — see taxonomy.ts.
    this.nLineages = countPureCategories(data, 'AtlasCellLineage' as keyof MapRow);
    this.nAssays = this.distinctCount(data, 'Assay');

    if (data.length === 0) return;
    this.drawSelected();
  }

  private drawSelected(): void {
    this.drawBarChart(
      '.chart-main',
      this.countByField(this.data ?? [], this.selectedField),
      `Sample count by ${this.currentLabel()}`,
    );
  }

  private distinctCount(data: MapRow[], field: string): number {
    return new Set(
      data
        .map(row => row[field])
        .filter((v): v is string => typeof v === 'string' && v.trim().length > 0)
    ).size;
  }

  private countByField(data: MapRow[], field: string): CountRow[] {
    const counts = new Map<string, number>();

    for (const row of data) {
      const rawValue = row[field];
      const key =
        rawValue === undefined || rawValue === null || rawValue === ''
          ? 'Unknown'
          : String(rawValue).trim();

      counts.set(key, (counts.get(key) || 0) + 1);
    }

    return Array.from(counts.entries())
      .map(([label, value]) => ({ label, value }))
      .sort((a, b) => b.value - a.value)
      .slice(0, 20);
  }

  /** Resolve a chart container scoped to this component's DOM (no global ids). */
  private container(selector: string) {
    return select(this.el.nativeElement).select(selector);
  }

  /**
   * Floating tooltip attached to <body> (the chart renders outside Angular's
   * view encapsulation, so styling is inlined here rather than in the CSS file).
   */
  private makeTooltip() {
    selectAll('body > .d3-tooltip').remove();
    return select('body')
      .append('div')
      .attr('class', 'd3-tooltip')
      .style('position', 'absolute')
      .style('pointer-events', 'none')
      .style('opacity', 0)
      .style('background', surfaceAlpha(0.96))
      .style('color', this.TC.text)
      .style('border', '1px solid rgba(168, 85, 247, 0.35)')
      .style('border-radius', '12px')
      .style('padding', '10px 12px')
      .style('backdrop-filter', 'blur(12px)')
      .style('box-shadow', '0 10px 35px rgba(0,0,0,0.55), 0 0 18px rgba(168, 85, 247, 0.15)')
      .style('font-size', '0.9rem')
      .style('z-index', '3000');
  }

  private drawBarChart(selector: string, data: CountRow[], title: string): void {
    const root = this.container(selector);
    if (root.empty()) return;
    root.selectAll('*').remove();

    if (data.length === 0) {
      root.append('p').text('No data available.');
      return;
    }

    const margin = { top: 50, right: 20, bottom: 160, left: 80 };
    const width = 900 - margin.left - margin.right;
    const height = 460 - margin.top - margin.bottom;

    const svg = root
      .append('svg')
      .attr('viewBox', `0 0 ${width + margin.left + margin.right} ${height + margin.top + margin.bottom}`)
      .attr('width', width + margin.left + margin.right)
      .attr('height', height + margin.top + margin.bottom);

    svg
      .append('text')
      .attr('x', (width + margin.left + margin.right) / 2)
      .attr('y', 24)
      .attr('text-anchor', 'middle')
      .style('fill', '#ffb089')
      .style('font-size', '16px')
      .style('font-weight', '600')
      .text(title);

    const g = svg
      .append('g')
      .attr('transform', `translate(${margin.left},${margin.top})`);

    const x = scaleBand<string>()
      .domain(data.map(d => d.label))
      .range([0, width])
      .padding(0.2);

    const y = scaleLinear()
      .domain([0, max(data, d => d.value) ?? 0])
      .nice()
      .range([height, 0]);

    g.append('g')
      .attr('transform', `translate(0,${height})`)
      .call(axisBottom(x))
      .selectAll('text')
      .attr('transform', 'rotate(-40)')
      .style('text-anchor', 'end');

    g.append('g').call(axisLeft(y));

    const tooltip = this.makeTooltip();

    g.selectAll('rect')
      .data(data)
      .enter()
      .append('rect')
      .attr('fill', this.TC.text)
      .attr('stroke', '#c7ccef')
      .attr('opacity', 0.85)
      .attr('stroke-width', 1)
      .attr('x', d => x(d.label) ?? 0)
      .attr('y', d => y(d.value))
      .attr('width', x.bandwidth())
      .attr('height', d => height - y(d.value))
      .on('mouseover', function (_event, d) {
        select(this).attr('fill', '#c084fc');
        tooltip
          .style('opacity', 1)
          .html(`<strong>${escapeHtml(d.label)}</strong><br/>Count: ${d.value}`);
      })
      .on('mousemove', event => {
        tooltip
          .style('left', `${event.pageX + 12}px`)
          .style('top', `${event.pageY - 20}px`);
      })
      .on('mouseout', (event: MouseEvent) => {
        // Arrow function so `this` stays the component: the bar colour now comes
        // from the theme palette, and a `function () {}` here would bind `this`
        // to the DOM node instead. The element comes off the event.
        select(event.currentTarget as SVGRectElement).attr('fill', this.TC.text);
        tooltip.style('opacity', 0);
      });
  }
}
