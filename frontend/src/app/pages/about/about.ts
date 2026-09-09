import {
  Component,
  ElementRef,
  ViewChild,
  AfterViewInit,
  HostListener,
  inject
} from '@angular/core';
import { ActivatedRoute } from '@angular/router';
import { select } from 'd3';
import { chartColors } from '../../components/shared/theme-colors';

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

const GROUP_COLOR: Record<RoadmapGroup, string> = {
  root:    '#16a34a',
  bio:     '#2563eb',
  tech:    '#ea580c',
  disease: '#7c3aed',
};

const GROUP_FILL: Record<RoadmapGroup, string> = {
  root:    '#dcfce7',
  bio:     '#dbeafe',
  tech:    '#ffedd5',
  disease: '#ede9fe',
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

  readonly currentYear = new Date().getFullYear();

  roadmapOpen = false;

  toggleRoadmap(): void {
    this.roadmapOpen = !this.roadmapOpen;
    if (this.roadmapOpen) {
      // Wait for CSS transition to open before drawing so clientWidth is correct
      setTimeout(() => this.drawMetadataRoadmap(), 320);
    }
  }

  // ── Data ────────────────────────────────────────────────────────────────────

  private readonly nodes: RoadmapNode[] = [
    { id: 'Samples', label: 'Samples', subtitle: 'Atlas entries', group: 'root', x: 560, y: 40 },

    { id: 'Bio',     label: 'Biological', subtitle: 'sample identity',    group: 'bio',     x: 210, y: 150 },
    { id: 'Tech',    label: 'Technical',  subtitle: 'experiment design',  group: 'tech',    x: 610, y: 150 },
    { id: 'Disease', label: 'Disease',    subtitle: 'clinical context',   group: 'disease', x: 940, y: 150 },

    // Biological curation path
    { id: 'AtlasGermline',     label: 'AtlasGermline',     subtitle: 'Step 1', group: 'bio', x: 210, y: 270 },
    { id: 'AtlasTissue',        label: 'AtlasTissue',        subtitle: 'Step 2', group: 'bio', x: 210, y: 390 },
    { id: 'AtlasCellLineage',  label: 'AtlasCellLineage',  subtitle: 'Step 3', group: 'bio', x: 210, y: 510 },
    { id: 'AtlasCellType',     label: 'AtlasCellType',     subtitle: 'Step 4', group: 'bio', x: 210, y: 630 },
    { id: 'AtlasCellSubtype',  label: 'AtlasCellSubtype',  subtitle: 'Step 5', group: 'bio', x: 210, y: 750 },

    // Technical — sample metadata
    { id: 'SampleGroup',        label: 'SampleGroup',        subtitle: 'Step 1', group: 'tech', x: 500, y: 270 },
    { id: 'AtlasSampleType',    label: 'AtlasSampleType',    subtitle: 'Step 2', group: 'tech', x: 500, y: 390 },
    { id: 'AtlasSampleSubtype', label: 'AtlasSampleSubtype', subtitle: 'Step 3', group: 'tech', x: 500, y: 510 },

    // Technical — assay metadata
    { id: 'AssayType',          label: 'AssayType',          subtitle: 'Step 1', group: 'tech', x: 730, y: 270 },
    { id: 'Restriction_Enzyme', label: 'Restriction Enzyme', subtitle: 'Step 2', group: 'tech', x: 730, y: 390 },

    // Disease metadata
    { id: 'DiseaseType', label: 'DiseaseType', subtitle: 'Step 1', group: 'disease', x: 940, y: 270 },
    { id: 'CancerType',  label: 'CancerType',  subtitle: 'Step 2', group: 'disease', x: 940, y: 390 },
  ];

  private readonly links: RoadmapLink[] = [
    { source: 'Samples', target: 'Bio' },
    { source: 'Samples', target: 'Tech' },
    { source: 'Samples', target: 'Disease' },

    { source: 'Bio',            target: 'AtlasGermline' },
    { source: 'AtlasGermline',  target: 'AtlasTissue' },
    { source: 'AtlasTissue',     target: 'AtlasCellLineage' },
    { source: 'AtlasCellLineage', target: 'AtlasCellType' },
    { source: 'AtlasCellType',  target: 'AtlasCellSubtype' },

    { source: 'Tech',           target: 'SampleGroup' },
    { source: 'SampleGroup',    target: 'AtlasSampleType' },
    { source: 'AtlasSampleType', target: 'AtlasSampleSubtype' },

    { source: 'Tech',           target: 'AssayType' },
    { source: 'AssayType',      target: 'Restriction_Enzyme' },

    { source: 'Disease',    target: 'DiseaseType' },
    { source: 'DiseaseType', target: 'CancerType' },
  ];

  // ── Lifecycle ────────────────────────────────────────────────────────────────

  private route = inject(ActivatedRoute);

  ngAfterViewInit(): void {
    // Deep-link support: /about#metadata-roadmap (e.g. from the home "Unified metadata
    // schema" card) opens the collapsed section, draws the chart, and scrolls to it.
    if (this.route.snapshot.fragment === 'metadata-roadmap') {
      this.roadmapOpen = true;
      setTimeout(() => {
        this.drawMetadataRoadmap();
        this.metadataRoadmap.nativeElement
          .closest('#metadata-roadmap')
          ?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }, 350);
    }
    // Otherwise don't draw on init — roadmap is collapsed by default.
  }

  @HostListener('window:resize')
  onResize(): void {
    if (this.roadmapOpen) {
      this.drawMetadataRoadmap();
    }
  }

  // ── D3 rendering ─────────────────────────────────────────────────────────────

  private drawMetadataRoadmap(): void {
    const container = this.metadataRoadmap.nativeElement;
    container.innerHTML = '';

    const width = container.clientWidth || 1000;
    const viewBoxWidth  = 1200;
    const viewBoxHeight = 820;

    const svg = select(container)
      .append('svg')
      .attr('viewBox', `0 0 ${viewBoxWidth} ${viewBoxHeight}`)
      .attr('width', width)
      .attr('height', Math.max(520, width * 0.72))
      .attr('role', 'img')
      .attr('aria-label', 'Hierarchical atlas metadata annotation roadmap');

    // Arrow marker
    svg.append('defs')
      .append('marker')
      .attr('id', 'arrow')
      .attr('viewBox', '0 -5 10 10')
      .attr('refX', 10)
      .attr('refY', 0)
      .attr('markerWidth', 7)
      .attr('markerHeight', 7)
      .attr('orient', 'auto')
      .append('path')
      .attr('d', 'M0,-5L10,0L0,5')
      .attr('fill', chartColors().textMuted);

    const nodeById = new Map(this.nodes.map(n => [n.id, n]));

    // Links
    svg.append('g')
      .selectAll('path')
      .data(this.links)
      .join('path')
      .attr('class', d => d.dashed ? 'roadmap-link dashed' : 'roadmap-link')
      .attr('d', d => {
        const src = nodeById.get(d.source)!;
        const tgt = nodeById.get(d.target)!;

        const sx = src.x, sy = src.y + 34;
        const tx = tgt.x, ty = tgt.y - 34;

        if (sx === tx) {
          return `M${sx},${sy} L${tx},${ty}`;
        }
        const midY = (sy + ty) / 2;
        return `M${sx},${sy} L${sx},${midY} L${tx},${midY} L${tx},${ty}`;
      })
      .attr('marker-end', 'url(#arrow)');

    // Nodes
    const node = svg.append('g')
      .selectAll('g')
      .data(this.nodes)
      .join('g')
      .attr('class', 'roadmap-node')
      .attr('transform', d => `translate(${d.x}, ${d.y})`);

    node.append('rect')
      .attr('x', -100).attr('y', -34)
      .attr('width', 200).attr('height', 68)
      .attr('rx', 14)
      .attr('fill',         d => GROUP_FILL[d.group])
      .attr('stroke',       d => GROUP_COLOR[d.group])
      .attr('stroke-width', 2);

    node.append('text')
      .attr('class', 'node-label')
      .attr('text-anchor', 'middle')
      .attr('y', -4)
      .text(d => d.label);

    node.append('text')
      .attr('class', 'node-subtitle')
      .attr('text-anchor', 'middle')
      .attr('y', 16)
      .text(d => d.subtitle ?? '');

    node.append('title')
      .text(d => `${d.label}${d.subtitle ? ` — ${d.subtitle}` : ''}`);

    // Legend
    const legendItems: { label: string; group: RoadmapGroup }[] = [
      { label: 'Biological annotation', group: 'bio' },
      { label: 'Technical annotation',  group: 'tech' },
      { label: 'Disease annotation',    group: 'disease' },
    ];

    const legend = svg.append('g')
      .attr('class', 'roadmap-legend')
      .attr('transform', 'translate(480, 790)');

    const item = legend
      .selectAll('g')
      .data(legendItems)
      .join('g')
      .attr('transform', (_, i) => `translate(${i * 235}, 0)`);

    item.append('circle')
      .attr('r', 7)
      .attr('fill', d => GROUP_COLOR[d.group]);

    item.append('text')
      .attr('x', 14).attr('y', 5)
      .attr('class', 'legend-label')
      .text(d => d.label);
  }
}
