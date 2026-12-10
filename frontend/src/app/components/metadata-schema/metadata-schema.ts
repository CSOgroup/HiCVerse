import {
  Component, Input, ElementRef, ViewChild, OnChanges, AfterViewInit,
  ChangeDetectionStrategy, computed, effect, inject, signal,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { select } from 'd3';

import { ThemeService } from '../../services/theme.service';
import { SiteConfigService } from '../../services/site-config.service';
import { chartColors, ChartColors, categoricalColor } from '../shared/theme-colors';
import { countPureCategories, isMixedCategory } from '../shared/taxonomy';
import {
  FIELD_GROUPS, FieldSummary, classifyField, summarisePublication,
} from './schema-fields';

export type SchemaRow = Record<string, unknown>;

type TreeGroup = 'root' | 'bio' | 'tech' | 'disease';
type TreeNode = { id: string; label: string; subtitle?: string; group: TreeGroup; x: number; y: number };
type TreeLink = { source: string; target: string };

/** Flow stages. Germ layer, tissue and lineage are where the value-level relationships
 *  are interesting; below lineage the node count (72 cell types) stops being a picture. */
const FLOW_FIELDS = ['AtlasGermline', 'AtlasTissue', 'AtlasCellLineage'];

type FlowNode = { key: string; label: string; stage: number; value: number; y: number; h: number; color: string };
type FlowEdge = { from: string; to: string; value: number };

/**
 * What the atlas records, and why it records it that way.
 *
 * Three things stacked, because they answer three different questions:
 *
 *  1. Which fields exist and in what order curation fills them. A tree, correctly - the
 *     curation chain really is linear per branch.
 *  2. How the *values* relate. NOT a tree: "Epithelial" sits under 22 tissues and all
 *     three germ layers, because epithelium derives from all three. A tree would have to
 *     duplicate those nodes or pick a parent, and both misrepresent the biology. A flow
 *     shows the nesting where it holds and the crossings where it does not.
 *  3. The decisions behind the labels - mixtures, and the tissue-sample judgement call.
 *
 * Every number is computed from the rows passed in, never written down. A page that
 * states "22 lineages" in prose is wrong the first time curation adds one, and this
 * repository has been bitten twice by exactly that class of drift.
 */
@Component({
  selector: 'app-metadata-schema',
  standalone: true,
  imports: [CommonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './metadata-schema.html',
  styleUrl: './metadata-schema.css',
})
export class MetadataSchemaComponent implements OnChanges, AfterViewInit {
  @Input() data: SchemaRow[] = [];

  @ViewChild('treeChart') treeChart!: ElementRef<HTMLDivElement>;
  @ViewChild('flowChart') flowChart!: ElementRef<HTMLDivElement>;

  private readonly themeSvc = inject(ThemeService);
  /** Under the download embargo the companion paper's clusters are withheld (not served, not listed). */
  private readonly site = inject(SiteConfigService);
  // A field, not a getter: chartColors() calls getComputedStyle, which must not run once
  // per datum. Same convention as every other D3 component here.
  private TC: ChartColors = chartColors();

  private ready = false;
  readonly openField = signal<string | null>(null);

  /** Repaint on theme toggle - the palette lives in CSS tokens the SVG cannot inherit. */
  private readonly themeRepaint = effect(() => {
    this.themeSvc.theme();
    this.TC = chartColors();
    if (this.ready) this.draw();
  });

  private readonly rows = signal<SchemaRow[]>([]);

  readonly summaries = computed(() => {
    const rows = this.rows();
    const out = new Map<string, FieldSummary>();
    for (const g of FIELD_GROUPS) {
      for (const f of g.fields) {
        out.set(f, classifyField(f, rows.map(r => r[f])));
      }
    }
    return out;
  });

  readonly groups = computed(() =>
    FIELD_GROUPS.filter(g => !(this.site.downloadsEmbargo() && g.fields.includes('clusters'))).map(g => ({
      name: g.name,
      blurb: g.blurb,
      summaries: g.fields
        .map(f => this.summaries().get(f))
        .filter((s): s is FieldSummary => !!s && s.klass !== 'retired'),
    }))
  );

  readonly totalSamples = computed(() => this.rows().length);

  /** Mixtures: values curation refused to collapse into one category. */
  readonly mixtures = computed(() => {
    const rows = this.rows();
    return ['AtlasCellLineage', 'AtlasCellType'].map(field => {
      const s = this.summaries().get(field);
      return {
        field,
        values: s?.mixed ?? [],
        rows: s?.mixedRows ?? 0,
        distinct: s?.distinct ?? 0,
        pure: countPureCategories(rows as Record<string, unknown>[], field),
      };
    });
  });

  /** The tissue-sample judgement call, stated in numbers rather than asserted. */
  readonly heterogeneous = computed(() => {
    const rows = this.rows();
    const het = rows.filter(r => String(r['AtlasCellSubtype'] ?? '') === 'Heterogeneous');
    const tissue = het.filter(r => String(r['AtlasSampleType'] ?? '') === 'Tissue');
    const lineages = new Map<string, number>();
    for (const r of het) {
      const l = String(r['AtlasCellLineage'] ?? '').trim();
      if (l) lineages.set(l, (lineages.get(l) ?? 0) + 1);
    }
    return {
      count: het.length,
      allTissue: het.length > 0 && tissue.length === het.length,
      pct: rows.length ? Math.round((het.length / rows.length) * 100) : 0,
      topLineages: [...lineages.entries()]
        .map(([label, count]) => ({ label, count }))
        .sort((a, b) => b.count - a.count)
        .slice(0, 5),
    };
  });

  /** Perturbed samples: kept in the collection and flagged, with what was done to them. */
  readonly perturbed = computed(() => {
    const rows = this.rows();
    const yes = rows.filter(r => String(r['Perturbed'] ?? '').toLowerCase() === 'yes');
    const what = new Map<string, number>();
    for (const r of yes) {
      for (const f of ['GeneticMod', 'Treatment']) {
        const v = String(r[f] ?? '').trim();
        if (v) what.set(v, (what.get(v) ?? 0) + 1);
      }
    }
    return {
      count: yes.length,
      pct: rows.length ? Math.round((yes.length / rows.length) * 1000) / 10 : 0,
      examples: [...what.entries()].map(([label, count]) => ({ label, count }))
        .sort((a, b) => b.count - a.count).slice(0, 6),
    };
  });

  /** Publication status, since PaperDOI holds a status word for some samples. */
  readonly publication = computed(() =>
    summarisePublication(this.rows().map(r => r['PaperDOI']))
  );

  /** How far the value graph departs from a tree - measured, not claimed. */
  readonly crossings = computed(() => {
    const rows = this.rows();
    const parents = new Map<string, Set<string>>();
    for (const r of rows) {
      const t = String(r['AtlasTissue'] ?? '').trim();
      const l = String(r['AtlasCellLineage'] ?? '').trim();
      if (!t || !l) continue;
      if (!parents.has(l)) parents.set(l, new Set<string>());
      parents.get(l)!.add(t);
    }
    let pairs = 0;
    for (const ts of parents.values()) pairs += ts.size;
    const tissues = new Set(rows.map(r => String(r['AtlasTissue'] ?? '').trim()).filter(Boolean));
    const multi = [...parents.entries()].filter(([, ts]) => ts.size > 1);
    return {
      pairs,
      possible: tissues.size * parents.size,
      multiParent: multi.length,
      lineages: parents.size,
      worst: multi
        .sort((a, b) => b[1].size - a[1].size)
        .slice(0, 3)
        .map(([label, ts]) => ({ label, n: ts.size })),
    };
  });

  isMixed = isMixedCategory;

  toggleField(name: string): void {
    this.openField.set(this.openField() === name ? null : name);
  }

  ngOnChanges(): void {
    this.rows.set(this.data ?? []);
    if (this.ready) this.draw();
  }

  ngAfterViewInit(): void {
    this.ready = true;
    this.draw();
  }

  private draw(): void {
    this.drawTree();
    this.drawFlow();
  }

  // The field tree, lifted from the About page - where it was hardcoded light (pastel
  // fills, "#111827 !important" labels) and the one D3 chart here with no ThemeService.
  // Shape unchanged; the colours now come from the same tokens as everything else.
  // Five columns of 200-wide nodes in the 1200-wide viewBox: biology, sample design, assay,
  // perturbation (Perturbed yes/no, then what was done), disease.
  private readonly nodes: TreeNode[] = [
    { id: 'Samples', label: 'Samples', subtitle: 'Atlas entries', group: 'root', x: 590, y: 40 },

    { id: 'Bio',     label: 'Biological', subtitle: 'sample identity',   group: 'bio',     x: 120,  y: 150 },
    { id: 'Tech',    label: 'Technical',  subtitle: 'experiment design', group: 'tech',    x: 590,  y: 150 },
    { id: 'Disease', label: 'Disease',    subtitle: 'clinical context',  group: 'disease', x: 1065, y: 150 },

    { id: 'AtlasGermline',    label: 'AtlasGermline',    subtitle: 'Step 1', group: 'bio', x: 120, y: 270 },
    { id: 'AtlasTissue',      label: 'AtlasTissue',      subtitle: 'Step 2', group: 'bio', x: 120, y: 390 },
    { id: 'AtlasCellLineage', label: 'AtlasCellLineage', subtitle: 'Step 3', group: 'bio', x: 120, y: 510 },
    { id: 'AtlasCellType',    label: 'AtlasCellType',    subtitle: 'Step 4', group: 'bio', x: 120, y: 630 },
    { id: 'AtlasCellSubtype', label: 'AtlasCellSubtype', subtitle: 'Step 5', group: 'bio', x: 120, y: 750 },

    { id: 'AtlasSampleGroup',   label: 'AtlasSampleGroup',   subtitle: 'Step 1', group: 'tech', x: 355, y: 270 },
    { id: 'AtlasSampleType',    label: 'AtlasSampleType',    subtitle: 'Step 2', group: 'tech', x: 355, y: 390 },
    { id: 'AtlasSampleSubtype', label: 'AtlasSampleSubtype', subtitle: 'Step 3', group: 'tech', x: 355, y: 510 },

    { id: 'Assay',   label: 'Assay',   subtitle: 'Step 1', group: 'tech', x: 590, y: 270 },
    { id: 'RE_type', label: 'RE_type', subtitle: 'Step 2', group: 'tech', x: 590, y: 390 },

    { id: 'Perturbed',  label: 'Perturbed',  subtitle: 'Step 1 · yes / no',      group: 'tech', x: 825, y: 270 },
    { id: 'GeneticMod', label: 'GeneticMod', subtitle: 'Step 2 · if perturbed',  group: 'tech', x: 825, y: 390 },
    { id: 'Treatment',  label: 'Treatment',  subtitle: 'Step 2 · if perturbed',  group: 'tech', x: 825, y: 510 },

    { id: 'DiseaseType', label: 'DiseaseType', subtitle: 'Step 1', group: 'disease', x: 1065, y: 270 },
    { id: 'CancerType',  label: 'CancerType',  subtitle: 'Step 2', group: 'disease', x: 1065, y: 390 },
  ];

  private readonly links: TreeLink[] = [
    { source: 'Samples', target: 'Bio' },
    { source: 'Samples', target: 'Tech' },
    { source: 'Samples', target: 'Disease' },
    { source: 'Bio', target: 'AtlasGermline' },
    { source: 'AtlasGermline', target: 'AtlasTissue' },
    { source: 'AtlasTissue', target: 'AtlasCellLineage' },
    { source: 'AtlasCellLineage', target: 'AtlasCellType' },
    { source: 'AtlasCellType', target: 'AtlasCellSubtype' },
    { source: 'Tech', target: 'AtlasSampleGroup' },
    { source: 'AtlasSampleGroup', target: 'AtlasSampleType' },
    { source: 'AtlasSampleType', target: 'AtlasSampleSubtype' },
    { source: 'Tech', target: 'Assay' },
    { source: 'Assay', target: 'RE_type' },
    { source: 'Tech', target: 'Perturbed' },
    { source: 'Perturbed', target: 'GeneticMod' },
    { source: 'GeneticMod', target: 'Treatment' },
    { source: 'Disease', target: 'DiseaseType' },
    { source: 'DiseaseType', target: 'CancerType' },
  ];

  private groupColor(g: TreeGroup): string {
    if (g === 'root') return this.TC.accent;
    if (g === 'bio') return categoricalColor(0);
    if (g === 'tech') return categoricalColor(1);
    return categoricalColor(2);
  }

  private drawTree(): void {
    const host = this.treeChart?.nativeElement;
    if (!host) return;
    host.innerHTML = '';

    const width = host.clientWidth || 1000;
    const svg = select(host).append('svg')
      .attr('viewBox', '0 0 1200 800')
      .attr('width', width)
      .attr('height', Math.max(480, width * 0.62))
      .attr('role', 'img')
      .attr('aria-label', 'Which metadata fields exist and the order curation fills them');

    svg.append('defs').append('marker')
      .attr('id', 'schema-arrow').attr('viewBox', '0 -5 10 10')
      .attr('refX', 10).attr('refY', 0)
      .attr('markerWidth', 7).attr('markerHeight', 7).attr('orient', 'auto')
      .append('path').attr('d', 'M0,-5L10,0L0,5').attr('fill', this.TC.textMuted);

    const byId = new Map(this.nodes.map(n => [n.id, n]));

    svg.append('g').selectAll('path').data(this.links).join('path')
      .attr('fill', 'none')
      .attr('stroke', this.TC.axis)
      .attr('stroke-width', 1.6)
      .attr('marker-end', 'url(#schema-arrow)')
      .attr('d', d => {
        const s = byId.get(d.source)!;
        const t = byId.get(d.target)!;
        const sy = s.y + 34;
        const ty = t.y - 34;
        if (s.x === t.x) return `M${s.x},${sy} L${t.x},${ty}`;
        const mid = (sy + ty) / 2;
        return `M${s.x},${sy} L${s.x},${mid} L${t.x},${mid} L${t.x},${ty}`;
      });

    const node = svg.append('g').selectAll('g').data(this.nodes).join('g')
      .attr('transform', d => `translate(${d.x}, ${d.y})`);

    node.append('rect')
      .attr('x', -100).attr('y', -34).attr('width', 200).attr('height', 68).attr('rx', 14)
      .attr('fill', this.TC.surface)
      .attr('stroke', d => this.groupColor(d.group))
      .attr('stroke-width', 2);

    node.append('text').attr('text-anchor', 'middle').attr('y', -4)
      .attr('fill', this.TC.text)
      .style('font-size', '15px').style('font-weight', '600')
      .text(d => d.label);

    // The live value count, so the picture cannot drift from the data beside it.
    node.append('text').attr('text-anchor', 'middle').attr('y', 17)
      .attr('fill', this.TC.textMuted).style('font-size', '12px')
      .text(d => {
        const s = this.summaries().get(d.id);
        return s && s.klass === 'categorical'
          ? `${d.subtitle} - ${s.distinct} values`
          : (d.subtitle ?? '');
      });

    node.append('title').text(d => {
      const s = this.summaries().get(d.id);
      return s && s.klass === 'categorical'
        ? `${d.label}: ${s.distinct} distinct values across ${s.filled} samples`
        : d.label;
    });
  }

  private drawFlow(): void {
    const host = this.flowChart?.nativeElement;
    if (!host) return;
    host.innerHTML = '';
    const rows = this.rows();
    if (!rows.length) return;

    const W = 1200;
    const H = 760;
    const PAD = 28;
    const COL = 190;
    const stageX = [PAD + COL / 2, W / 2, W - PAD - COL / 2];

    const totals = FLOW_FIELDS.map(f => {
      const m = new Map<string, number>();
      for (const r of rows) {
        const v = String(r[f] ?? '').trim();
        if (v) m.set(v, (m.get(v) ?? 0) + 1);
      }
      return m;
    });

    // Keys join two values with a separator no value can contain. It has to be
    // something a category name cannot hold — tissues like "Adipose tissue" and
    // lineages like "Neural crest" contain spaces — and it has to be visible in the
    // source: this was a raw NUL byte, which worked but made grep treat the file as
    // binary and two reviewers read it as a space.
    const SEP = '\u0000';
    const edges: FlowEdge[][] = [];
    for (let i = 0; i < FLOW_FIELDS.length - 1; i++) {
      const m = new Map<string, FlowEdge>();
      for (const r of rows) {
        const from = String(r[FLOW_FIELDS[i]] ?? '').trim();
        const to = String(r[FLOW_FIELDS[i + 1]] ?? '').trim();
        if (!from || !to) continue;
        const k = from + SEP + to;
        const e = m.get(k);
        if (e) e.value++;
        else m.set(k, { from, to, value: 1 });
      }
      edges.push([...m.values()]);
    }

    // Lay each stage out proportionally, largest first, with a fixed gap.
    const nodes: FlowNode[] = [];
    const pos = new Map<string, FlowNode>();
    totals.forEach((m, stage) => {
      const entries = [...m.entries()].sort((a, b) => b[1] - a[1]);
      const sum = entries.reduce((n, e) => n + e[1], 0) || 1;
      const gap = 3;
      const usable = H - 2 * PAD - gap * Math.max(0, entries.length - 1);
      let y = PAD;
      entries.forEach((e, i) => {
        const h = Math.max(2, (e[1] / sum) * usable);
        const n: FlowNode = {
          key: stage + SEP + e[0], label: e[0], stage, value: e[1], y, h,
          color: categoricalColor(stage === 0 ? i : i + stage),
        };
        nodes.push(n);
        pos.set(n.key, n);
        y += h + gap;
      });
    });

    const svg = select(host).append('svg')
      .attr('viewBox', `0 0 ${W} ${H}`)
      .attr('width', host.clientWidth || 1000)
      .attr('height', Math.max(520, (host.clientWidth || 1000) * 0.62))
      .attr('role', 'img')
      .attr('aria-label', 'How germ layer, tissue and cell lineage co-occur across samples');

    // Ribbons first so labels sit on top; widest first so a thin edge is never hidden.
    const offs = new Map<string, number>();
    edges.forEach((list, stage) => {
      const sorted = [...list].sort((a, b) => b.value - a.value);
      const g = svg.append('g');
      for (const e of sorted) {
        const a = pos.get(stage + SEP + e.from);
        const b = pos.get((stage + 1) + SEP + e.to);
        if (!a || !b) continue;
        const ka = `a:${a.key}`;
        const kb = `b:${b.key}`;
        const oa = offs.get(ka) ?? 0;
        const ob = offs.get(kb) ?? 0;
        const ha = (e.value / a.value) * a.h;
        const hb = (e.value / b.value) * b.h;
        const x0 = stageX[stage] + COL / 2;
        const x1 = stageX[stage + 1] - COL / 2;
        const y0 = a.y + oa;
        const y1 = b.y + ob;
        const mx = (x0 + x1) / 2;
        g.append('path')
          .attr('d',
            `M${x0},${y0} C${mx},${y0} ${mx},${y1} ${x1},${y1} ` +
            `L${x1},${y1 + hb} C${mx},${y1 + hb} ${mx},${y0 + ha} ${x0},${y0 + ha} Z`)
          .attr('fill', a.color)
          .attr('opacity', 0.28)
          .append('title')
          .text(`${e.from} to ${e.to}: ${e.value} sample${e.value === 1 ? '' : 's'}`);
        offs.set(ka, oa + ha);
        offs.set(kb, ob + hb);
      }
    });

    const n = svg.append('g').selectAll('g').data(nodes).join('g');
    n.append('rect')
      .attr('x', d => stageX[d.stage] - COL / 2)
      .attr('y', d => d.y).attr('width', COL).attr('height', d => d.h)
      .attr('fill', d => d.color).attr('rx', 2)
      .append('title').text(d => `${d.label}: ${d.value} samples`);

    // Only label bars with room; the rest are reachable by hover.
    n.filter(d => d.h >= 13)
      .append('text')
      .attr('x', d => stageX[d.stage])
      .attr('y', d => d.y + d.h / 2 + 4)
      .attr('text-anchor', 'middle')
      .attr('fill', this.TC.text)
      .style('font-size', '11px')
      .style('pointer-events', 'none')
      .text(d => d.label.length > 24 ? d.label.slice(0, 23) + '...' : d.label);

    svg.append('g').selectAll('text').data(FLOW_FIELDS).join('text')
      .attr('x', (_, i) => stageX[i]).attr('y', 14)
      .attr('text-anchor', 'middle')
      .attr('fill', this.TC.textMuted)
      .style('font-size', '12px').style('font-weight', '600')
      .text(d => d);
  }
}
