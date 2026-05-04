import {
  Component,
  ElementRef,
  ViewChild,
  AfterViewInit,
  HostListener
} from '@angular/core';
import * as d3 from 'd3';

type RoadmapGroup = 'root' | 'bio' | 'tech' | 'disease';

type RoadmapNode = {
  id: string;
  label: string;
  subtitle?: string;
  group: RoadmapGroup;
  x: number;
  y: number;
};

type RoadmapLink = {
  source: string;
  target: string;
  dashed?: boolean;
};

@Component({
  selector: 'app-about',
  standalone: true,
  templateUrl: './about.html',
  styleUrl: './about.css'
})
export class About implements AfterViewInit {
  @ViewChild('metadataRoadmap', { static: true })
  metadataRoadmap!: ElementRef<HTMLDivElement>;
private nodes: RoadmapNode[] = [
  { id: 'Samples', label: 'Samples', subtitle: 'Atlas entries', group: 'root', x: 560, y: 40 },

  { id: 'Bio', label: 'Biological', subtitle: 'sample identity', group: 'bio', x: 210, y: 150 },
  { id: 'Tech', label: 'Technical', subtitle: 'experiment design', group: 'tech', x: 610, y: 150 },
  { id: 'Disease', label: 'Disease', subtitle: 'clinical context', group: 'disease', x: 940, y: 150 },

  // Biological curation path
  { id: 'AtlasGermline', label: 'AtlasGermline', subtitle: 'Step 1', group: 'bio', x: 210, y: 270 },
  { id: 'AtlasOrgan', label: 'AtlasOrgan', subtitle: 'Step 2', group: 'bio', x: 210, y: 390 },
  { id: 'AtlasCellLineage', label: 'AtlasCellLineage', subtitle: 'Step 3', group: 'bio', x: 210, y: 510 },
  { id: 'AtlasCellType', label: 'AtlasCellType', subtitle: 'Step 4', group: 'bio', x: 210, y: 630 },
  { id: 'AtlasCellSubtype', label: 'AtlasCellSubtype', subtitle: 'Step 5', group: 'bio', x: 210, y: 750 },

  // Technical sample metadata
  { id: 'SampleGroup', label: 'SampleGroup', subtitle: 'Step 1', group: 'tech', x: 500, y: 270 },
  { id: 'AtlasSampleType', label: 'AtlasSampleType', subtitle: 'Step 2', group: 'tech', x: 500, y: 390 },
  { id: 'AtlasSampleSubtype', label: 'AtlasSampleSubtype', subtitle: 'Step 3', group: 'tech', x: 500, y: 510 },

  // Technical assay metadata
  { id: 'AssayType', label: 'AssayType', subtitle: 'Step 1', group: 'tech', x: 730, y: 270 },
  { id: 'Restriction_Enzyme', label: 'Restriction Enzyme', subtitle: 'Step 2', group: 'tech', x: 730, y: 390 },

  // Disease metadata
  { id: 'DiseaseType', label: 'DiseaseType', subtitle: 'Step 1', group: 'disease', x: 940, y: 270 },
  { id: 'CancerType', label: 'CancerType', subtitle: 'Step 2', group: 'disease', x: 940, y: 390 },
];

private links: RoadmapLink[] = [
  { source: 'Samples', target: 'Bio' },
  { source: 'Samples', target: 'Tech' },
  { source: 'Samples', target: 'Disease' },

  { source: 'Bio', target: 'AtlasGermline' },
  { source: 'AtlasGermline', target: 'AtlasOrgan' },
  { source: 'AtlasOrgan', target: 'AtlasCellLineage' },
  { source: 'AtlasCellLineage', target: 'AtlasCellType' },
  { source: 'AtlasCellType', target: 'AtlasCellSubtype' },

  { source: 'Tech', target: 'SampleGroup' },
  { source: 'SampleGroup', target: 'AtlasSampleType' },
  { source: 'AtlasSampleType', target: 'AtlasSampleSubtype' },

  { source: 'Tech', target: 'AssayType' },
  { source: 'AssayType', target: 'Restriction_Enzyme' },

  { source: 'Disease', target: 'DiseaseType' },
  { source: 'DiseaseType', target: 'CancerType' },
];

  ngAfterViewInit(): void {
    this.drawMetadataRoadmap();
  }

  @HostListener('window:resize')
  onResize(): void {
    this.drawMetadataRoadmap();
  }

  private drawMetadataRoadmap(): void {
    const container = this.metadataRoadmap.nativeElement;
    container.innerHTML = '';

    const width = container.clientWidth || 1000;
      const viewBoxWidth = 1200;
    const viewBoxHeight = 780;

    const svg = d3
      .select(container)
      .append('svg')
      .attr('viewBox', `0 0 ${viewBoxWidth} ${viewBoxHeight}`)
      .attr('width', width)
      .attr('height', Math.max(520, width * 0.72))
      .attr('role', 'img')
      .attr('aria-label', 'Hierarchical atlas metadata annotation roadmap');

    const defs = svg.append('defs');

    defs.append('marker')
      .attr('id', 'arrow')
      .attr('viewBox', '0 -5 10 10')
      .attr('refX', 10)
      .attr('refY', 0)
      .attr('markerWidth', 7)
      .attr('markerHeight', 7)
      .attr('orient', 'auto')
      .append('path')
      .attr('d', 'M0,-5L10,0L0,5')
      .attr('fill', '#94a3b8');

    const color = (group: RoadmapGroup): string => {
      switch (group) {
        case 'root': return '#16a34a';
        case 'bio': return '#2563eb';
        case 'tech': return '#ea580c';
        case 'disease': return '#7c3aed';
      }
    };

    const fill = (group: RoadmapGroup): string => {
      switch (group) {
        case 'root': return '#dcfce7';
        case 'bio': return '#dbeafe';
        case 'tech': return '#ffedd5';
        case 'disease': return '#ede9fe';
      }
    };

    const nodeById = new Map(this.nodes.map(node => [node.id, node]));

    svg.append('text')
      .attr('x', 40)
      .attr('y', 28)
      .attr('class', 'roadmap-kicker')



    svg.append('g')
      .selectAll('path')
      .data(this.links)
      .join('path')
	.attr('class', d => d.dashed ? 'roadmap-link dashed' : 'roadmap-link')
      .attr('d', d => {
  const source = nodeById.get(d.source)!;
  const target = nodeById.get(d.target)!;

  const sx = source.x;
  const sy = source.y + 34;
  const tx = target.x;
  const ty = target.y - 34;

  if (sx === tx) {
    return `M${sx},${sy} L${tx},${ty}`;
  }

  const midY = (sy + ty) / 2;
  return `M${sx},${sy} L${sx},${midY} L${tx},${midY} L${tx},${ty}`;
})
      .attr('marker-end', 'url(#arrow)');

    const node = svg.append('g')
      .selectAll('g')
      .data(this.nodes)
      .join('g')
      .attr('class', 'roadmap-node')
      .attr('transform', d => `translate(${d.x}, ${d.y})`);

    node.append('rect')
      .attr('x', -100)
      .attr('y', -40)
      .attr('width', 200)
      .attr('height', 80)
      .attr('rx', 18)
      .attr('fill', d => fill(d.group))
      .attr('stroke', d => color(d.group))
      .attr('stroke-width', 2);

    node.append('text')
      .attr('class', 'node-label')
      .attr('text-anchor', 'middle')
      .attr('y', -4)
      .text(d => d.label);

    node.append('text')
      .attr('class', 'node-subtitle')
      .attr('text-anchor', 'middle')
      .attr('y', 18)
      .text(d => d.subtitle ?? '');

    node.append('title')
      .text(d => `${d.label}${d.subtitle ? ` — ${d.subtitle}` : ''}`);

    const legendItems = [
      { label: 'Biological annotation', group: 'bio' as RoadmapGroup },
      { label: 'Technical annotation', group: 'tech' as RoadmapGroup },
      { label: 'Disease annotation', group: 'disease' as RoadmapGroup },
    ];

    const legend = svg.append('g')
      .attr('class', 'roadmap-legend')
      .attr('transform', 'translate(480, 740)');

    const item = legend
      .selectAll('g')
      .data(legendItems)
      .join('g')
      .attr('transform', (_, i) => `translate(${i * 235}, 0)`);

    item.append('circle')
      .attr('r', 7)
      .attr('fill', d => color(d.group));

    item.append('text')
      .attr('x', 14)
      .attr('y', 5)
      .attr('class', 'legend-label')
      .text(d => d.label);
  }
}
