import { AfterViewInit, Component, signal } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { NgIf } from '@angular/common';
import * as d3 from 'd3';

type MapRow = {
  Source?: string;
  Assay?: string;
  AtlasOrgan?: string;
  AtlasCellLineage?: string;
  AtlasID?: string;
  AtlasEntry?: string;
  total_cis_contacts?: number;
  total_long_range_gt20kb?: number;
  short_long_ratio?: number;
};

type CountRow = {
  label: string;
  value: number;
};

@Component({
  selector: 'app-stats',
  standalone: true,
  imports: [NgIf],
  templateUrl: './stats.html',
  styleUrl: './stats.css'
})
export class Stats implements AfterViewInit {
  loading = signal(false);
  error = signal('');

  constructor(private http: HttpClient) {}

  ngAfterViewInit(): void {
    this.loadData();
  }

  loadData(): void {
    this.loading.set(true);
    this.error.set('');

    this.http.get<MapRow[]>('/api/v1/metadata').subscribe({
      next: (data) => {
        if (!Array.isArray(data) || data.length === 0) {
          this.error.set('No metadata available for stats.');
          this.loading.set(false);
          return;
        }

        this.loading.set(false);

        setTimeout(() => {
          this.drawBarChart('#chart-source', this.countByField(data, 'Source'), 'Sample count by Source');
          this.drawBarChart('#chart-assay', this.countByField(data, 'Assay'), 'Sample count by Assay');
          this.drawBarChart('#chart-organ', this.countByField(data, 'AtlasOrgan'), 'Sample count by Organ');
          this.drawBarChart('#chart-lineage', this.countByField(data, 'AtlasCellLineage'), 'Sample count by Cell Lineage');
          this.drawMetricScatter('#chart-qc-scatter', data, 'short_long_ratio');
        });
      },

      error: (err) => {
        console.error(err);
        this.error.set('Failed to load stats from API.');
        this.loading.set(false);
      }
    });
  }

  countByField(data: MapRow[], field: keyof MapRow): CountRow[] {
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

  drawBarChart(container: string, data: CountRow[], title: string): void {
    const root = d3.select(container);
    root.selectAll('*').remove();

    if (data.length === 0) {
      root.append('p').text('No data available.');
      return;
    }

    const margin = { top: 50, right: 20, bottom: 120, left: 70 };
    const width = 520 - margin.left - margin.right;
    const height = 360 - margin.top - margin.bottom;

    const svg = root
      .append('svg')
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

    const x = d3
      .scaleBand<string>()
      .domain(data.map(d => d.label))
      .range([0, width])
      .padding(0.2);

    const y = d3
      .scaleLinear()
      .domain([0, d3.max(data, d => d.value) ?? 0])
      .nice()
      .range([height, 0]);

    g.append('g')
      .attr('transform', `translate(0,${height})`)
      .call(d3.axisBottom(x))
      .selectAll('text')
      .attr('transform', 'rotate(-40)')
      .style('text-anchor', 'end');

    g.append('g').call(d3.axisLeft(y));

    const tooltip = d3
      .select('body')
      .append('div')
      .attr('class', 'd3-tooltip')
      .style('position', 'absolute')
      .style('background', '#fff')
      .style('border', '1px solid #ccc')
      .style('padding', '6px 8px')
      .style('border-radius', '6px')
      .style('pointer-events', 'none')
	.style('opacity', 0);
      
      g.selectAll('rect')
	  .data(data)
	  .enter()
	  .append('rect')

      /* BAR COLORS */
	  .attr('fill', '#f5f7ff')
	  .attr('stroke', '#c7ccef')
	  .attr('opacity', 0.85)
	  .attr('stroke-width', 1)

      /* POSITION + SIZE */
	  .attr('x', d => x(d.label) ?? 0)
	  .attr('y', d => y(d.value))
	  .attr('width', x.bandwidth())
	  .attr('height', d => height - y(d.value))

      /* HOVER */
	  .on('mouseover', function(event, d) {
	      d3.select(this)
		  .attr('fill', '#c084fc');

	      tooltip
		  .style('opacity', 1)
		  .html(`<strong>${d.label}</strong><br/>Count: ${d.value}`);
	  })

	  .on('mousemove', event => {
	      tooltip
		  .style('left', `${event.pageX + 12}px`)
		  .style('top', `${event.pageY - 20}px`);
	  })

	  .on('mouseout', function() {
	      d3.select(this)
		  .attr('fill', '#f5f7ff');

	      tooltip.style('opacity', 0);
	  });

  }
  drawMetricScatter(container: string, data: MapRow[], metric: keyof MapRow): void {
    const root = d3.select(container);
    root.selectAll('*').remove();
    d3.selectAll('.d3-tooltip').remove();

    const metrics: (keyof MapRow)[] = [
      'total_long_range_gt20kb',
      'short_long_ratio'
    ];

    const cleanData = data
      .map(d => ({
        ...d,
        xValue: Number(d.total_cis_contacts),
        yValue: Number(d[metric])
      }))
      .filter(d =>
        Number.isFinite(d.xValue) &&
        Number.isFinite(d.yValue) &&
        d.xValue > 0 &&
        d.yValue > 0
      );

    if (cleanData.length === 0) {
      root.append('p').text('No numeric QC data available.');
      return;
    }

    const margin = { top: 70, right: 40, bottom: 80, left: 110 };
    const width = 1100 - margin.left - margin.right;
    const height = 650 - margin.top - margin.bottom;

    const controls = root.append('div').style('margin-bottom', '8px');

    controls
      .append('label')
      .style('margin-right', '8px')
      .style('font-weight', '600')
      .text('Y metric:');

    controls
      .append('select')
      .on('change', (event) => {
        const selectedMetric = (event.target as HTMLSelectElement).value as keyof MapRow;
        this.drawMetricScatter(container, data, selectedMetric);
      })
      .selectAll('option')
      .data(metrics)
      .enter()
      .append('option')
      .attr('value', d => d as string)
      .property('selected', d => d === metric)
      .text(d => d as string);

    const svg = root
      .append('svg')
      .attr('width', width + margin.left + margin.right)
      .attr('height', height + margin.top + margin.bottom);

    svg
      .append('text')
      .attr('x', (width + margin.left + margin.right) / 2)
      .attr('y', 28)
	.attr('text-anchor', 'middle')
      .style('fill', '#f5f7ff')
      .style('font-size', '16px')
      .style('font-weight', '600')
      .text(`total_cis_contacts vs ${metric}`);

    const g = svg
      .append('g')
      .attr('transform', `translate(${margin.left},${margin.top})`);

    const xMin = d3.min(cleanData, d => d.xValue) ?? 1;
    const xMax = d3.max(cleanData, d => d.xValue) ?? 10;
    const yMin = d3.min(cleanData, d => d.yValue) ?? 1;
    const yMax = d3.max(cleanData, d => d.yValue) ?? 10;

    const x = d3.scaleLog().domain([xMin, xMax]).range([0, width]).nice();
    const y = d3.scaleLog().domain([yMin, yMax]).range([height, 0]).nice();

    const color = d3
      .scaleOrdinal<string>()
      .domain(Array.from(new Set(cleanData.map(d => d.AtlasCellLineage || 'Unknown'))))
      .range(d3.schemeTableau10);

    g.append('g')
      .attr('transform', `translate(0,${height})`)
      .call(d3.axisBottom(x).ticks(6, '~s'));

    g.append('g')
      .call(d3.axisLeft(y).ticks(6, '~s'));

    g.append('text')
      .attr('x', width / 2)
      .attr('y', height + 48)
      .attr('text-anchor', 'middle')
      .text('Total cis contacts');

    g.append('text')
      .attr('transform', 'rotate(-90)')
      .attr('x', -height / 2)
      .attr('y', -70)
      .attr('text-anchor', 'middle')
      .text(metric as string);

    const tooltip = d3
      .select('body')
      .append('div')
      .attr('class', 'd3-tooltip')
      .style('position', 'absolute')
      .style('background', '#fff')
      .style('border', '1px solid #ccc')
      .style('padding', '6px 8px')
      .style('border-radius', '6px')
      .style('pointer-events', 'none')
      .style('opacity', 0);

    g.selectAll('circle')
      .data(cleanData)
      .enter()
      .append('circle')
      .attr('cx', d => x(d.xValue))
      .attr('cy', d => y(d.yValue))
      .attr('r', 3)
      .attr('fill', d => color(d.AtlasCellLineage || 'Unknown'))
      .attr('opacity', 0.45)
      .on('mouseover', (event, d) => {
        tooltip
          .style('opacity', 1)
          .html(`
            <strong>${d.AtlasID || 'Unknown sample'}</strong><br/>
            AtlasEntry: ${d.AtlasEntry || 'Unknown'}<br/>
            Lineage: ${d.AtlasCellLineage || 'Unknown'}<br/>
            total_cis_contacts: ${d.xValue}<br/>
            ${metric}: ${d.yValue}
          `);
      })
      .on('mousemove', event => {
        tooltip
          .style('left', `${event.pageX + 12}px`)
          .style('top', `${event.pageY - 20}px`);
      })
      .on('mouseout', () => {
        tooltip.style('opacity', 0);
      });     
  }
}

