import { Component, Input, Output, EventEmitter,
  OnChanges, OnDestroy, AfterViewInit, SimpleChanges,
  ElementRef, ViewChild, inject, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { HttpClient } from '@angular/common/http';
import { ScaleLinear, Selection, area as d3Area, axisBottom, curveMonotoneX, line as d3Line, pointer, scaleLinear, select } from 'd3';

export interface RegionChangeEvent {
  chrom: string;
  start: number;
  end: number;
}

export interface BrowserTrack {
  atlasId: string;
  label: string;
  meta?: {
    atlasEntry: string;
    cellType: string;
    lineage: string;
    disease: string;
    cancer: string;
    sampleType: string;
  };
}

export interface AnnBar {
  label: string;
  color: string;
  style?: 'bar' | 'line';
  values: { start: number; end: number; value: number; ids?: string[] }[];
}

const CALDER_COLORS: Record<string, string> = {
  'A.1.1': '#FF0000',
  'A.1.2': '#FF4848',
  'A.2.1': '#FF9191',
  'A.2.2': '#FFDADA',
  'B.1.1': '#DADAFF',
  'B.1.2': '#9191FF',
  'B.2.1': '#4848FF',
  'B.2.2': '#0000FF',
};

const CALDER_ORDER = ['A.1.1','A.1.2','A.2.1','A.2.2','B.1.1','B.1.2','B.2.1','B.2.2'];

const CHROMOSOMES = [
  'chr1','chr2','chr3','chr4','chr5','chr6','chr7','chr8','chr9','chr10',
  'chr11','chr12','chr13','chr14','chr15','chr16','chr17','chr18','chr19',
  'chr20','chr21','chr22','chrX','chrY',
];

const IDEO_H = 16;   // pill ideogram height
const CYT_H  = 14;  // view-scale cytoband annotation row
const GENE_H = 38;  // gene track height (two lanes: + upper, − lower)
const ANN_H  = 28;  // annotation bar track height

function subColor(d: any): string {
  // Named compartment label takes priority
  const name = d.subName ?? d.Sub_name ?? d.sub_name ?? d.compartment ?? '';
  if (name && CALDER_COLORS[name]) return CALDER_COLORS[name];

  // Rank (0–1, may arrive as string from JSON): bin into 8 equal Calder buckets.
  // Direct RGB interpolation goes through muddy purple at 0.5 — binning gives
  // the correct discrete palette (A.1.1…B.2.2) that matches the legend.
  if (d.Rank != null) {
    const rank = parseFloat(String(d.Rank));
    if (isFinite(rank)) {
      // rank 0 = B.2.2 (blue/heterochromatin), rank 1 = A.1.1 (red/open chromatin)
      const idx = Math.min(7, Math.floor((1 - rank) * 8));
      return CALDER_COLORS[CALDER_ORDER[idx]];
    }
  }
  return '#64748b';
}

function subLabel(d: any): string {
  return d.subName ?? d.Sub_name ?? d.sub_name ?? d.compartment ?? '–';
}

// Giemsa stain palette — gray bands kept as visible gray on dark background;
// dense (gpos75/100) kept as near-black dark purple per IGV convention.
function stainColor(gieStain: string): string {
  switch (gieStain) {
    case 'gneg':    return '#9ca3af';   // gray-400 — clearly visible on dark bg
    case 'gpos25':  return '#6b7280';   // gray-500
    case 'gpos50':  return '#52476b';   // muted gray-purple
    case 'gpos75':  return '#3b0764';   // violet-950
    case 'gpos100': return '#1a0030';   // near-black dark purple
    case 'acen':    return '#db2777';   // centromere — dark pink
    case 'gvar':    return '#6d28d9';   // violet-700
    case 'stalk':   return '#9ca3af';   // gray-400 (same as gneg)
    default:        return '#374151';   // gray-700 fallback
  }
}

function parseLocus(text: string): RegionChangeEvent | null {
  const m = text.trim().match(/^(chr\w+):([0-9,]+)-([0-9,]+)$/i);
  if (!m) return null;
  const start = parseInt(m[2].replace(/,/g, ''), 10);
  const end   = parseInt(m[3].replace(/,/g, ''), 10);
  if (!isFinite(start) || !isFinite(end) || start >= end) return null;
  return { chrom: m[1], start, end };
}

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  selector: 'app-genome-browser',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './genome-browser.html',
  styleUrl: './genome-browser.css',
})
export class GenomeBrowserComponent implements OnChanges, AfterViewInit, OnDestroy {
  @Input() tracks: BrowserTrack[] = [];
  @Input() data: any[] = [];
  @Input() chrom = 'chr8';
  @Input() start = 127_000_000;
  @Input() end   = 128_000_000;
  @Input() loading = false;
  // Annotation bars: ordered array of pre-fetched tracks, stacked below axis
  @Input() annBars: AnnBar[] = [];
  // Promoter bins: pre-fetched from /api/v1/bins/annotations/{res}/promoters
  @Input() promoterBins: { start: number; end: number; count: number; ids: string[] }[] | null = null;

  @Output() regionChange    = new EventEmitter<RegionChangeEvent>();
  @Output() clearRequest    = new EventEmitter<void>();
  @Output() trackRemoveRequest = new EventEmitter<string>(); // emits atlasId

  @ViewChild('chart', { static: false }) chartRef!: ElementRef<HTMLDivElement>;

  readonly CHROMOSOMES = CHROMOSOMES;
  readonly CALDER_ORDER = CALDER_ORDER;
  readonly CALDER_COLORS = CALDER_COLORS;

  locusText  = '';
  chromLocal = 'chr6';

  private hasAutoFit = false;

  private http = inject(HttpClient);
  private cytobandCache  = new Map<string, any[]>();
  private genesData:      any[]  = [];
  private genesLoadingKey = '';   // key of in-flight request (stale guard)
  private genesCovChrom   = '';   // chrom of cached genesData
  private genesCovStart   = 0;    // fetched window start (wider than view)
  private genesCovEnd     = 0;    // fetched window end

  bedIntervals: { chrom: string; start: number; end: number; name: string; strand: string }[] = [];
  bedLabel = '';
  ctxMenu: { x: number; y: number; track: BrowserTrack; index: number } | null = null;

  private ready           = false;
  private viewStart       = 0;
  private viewEnd         = 171_115_067;
  private isDragging      = false;
  private dragStartX      = 0;
  private dragStartS      = 0;
  private dragStartE      = 0;
  private isDraggingIdeo  = false;
  private ideoDidDrag     = false;
  private ideoDragStartX  = 0;
  private ideoDragStartVS = 0;
  private ideoDragStartVE = 0;
  private emitTimer: any  = null;
  private innerW          = 700;
  private lastInteractionMs = 0;

  ngAfterViewInit(): void {
    this.ready     = true;
    this.viewStart = this.start;
    this.viewEnd   = this.end;
    this.chromLocal = this.chrom;
    this.syncLocus();
    this.loadCytobands(this.chrom);
    this.loadGenes(this.chromLocal, Math.round(this.viewStart), Math.round(this.viewEnd));
    this.draw();
  }

  ngOnChanges(changes: SimpleChanges): void {
    const recentInteraction = Date.now() - this.lastInteractionMs < 600;

    if (changes['chrom']) {
      this.chromLocal      = this.chrom;
      this.viewStart       = this.start;
      this.viewEnd         = this.end;
      this.genesLoadingKey = '';
      this.genesCovChrom   = '';
      this.genesData       = [];
      this.syncLocus();
      this.loadCytobands(this.chrom);
    } else if ((changes['start'] || changes['end']) && !recentInteraction) {
      this.viewStart = this.start;
      this.viewEnd   = this.end;
      this.syncLocus();
    }

    if (this.ready) this.draw();
  }

  ngOnDestroy(): void {
    clearTimeout(this.emitTimer);
    select(document).on('mousemove.gb', null).on('mouseup.gb', null).on('click.gbctx', null);
  }

  removeCtxTrack(): void {
    if (this.ctxMenu) {
      this.trackRemoveRequest.emit(this.ctxMenu.track.atlasId);
      this.ctxMenu = null;
    }
  }

  dismissCtxMenu(): void {
    this.ctxMenu = null;
  }

  // ── Reference data (self-hosted, /api/v1/annotations) ─────────────────────

  private loadCytobands(chrom: string): void {
    if (this.cytobandCache.has(chrom)) {
      if (this.ready) {
        if (!this.hasAutoFit) { this.hasAutoFit = true; this.fitToChrom(); }
        else this.draw();
      }
      return;
    }
    this.http.get<any[]>('/api/v1/annotations/cytobands', { params: { chrom } }).subscribe({
      next: res => {
        const bands: any[] = res ?? [];
        this.cytobandCache.set(chrom, bands);
        if (this.chromLocal === chrom && this.ready) {
          if (!this.hasAutoFit) { this.hasAutoFit = true; this.fitToChrom(); }
          else this.draw();
        }
      },
      error: () => { this.cytobandCache.set(chrom, []); },
    });
  }

  private loadGenes(chrom: string, viewStart: number, viewEnd: number): void {
    // There is deliberately no span cutoff here any more. The old one refused to fetch
    // past 50 Mb because UCSC's REST API returned genes in genomic order under a
    // maxItemsOutput cap, so a whole-chromosome request only ever yielded the p-arm.
    // PR #9 replaced UCSC with /api/v1/annotations/genes, which returns every gene
    // overlapping the window — but the cutoff stayed, and since every chromosome except
    // 21 and 22 is longer than 50 Mb, the gene track was simply blank at whole-chromosome
    // view. Density is now handled at draw time (see drawGenes) rather than by refusing
    // to load.

    // If cached data already covers the current view, just redraw — no new fetch needed
    if (chrom === this.genesCovChrom &&
        viewStart >= this.genesCovStart &&
        viewEnd   <= this.genesCovEnd) {
      if (this.ready) this.draw();
      return;
    }

    // Pad fetch window by ±1 viewport so panning doesn't immediately invalidate the cache
    const span   = viewEnd - viewStart;
    const pad    = Math.min(span, 10_000_000);
    const fetchS = Math.max(0, Math.round(viewStart - pad));
    const fetchE = Math.round(viewEnd + pad);
    const key    = `${chrom}:${fetchS}-${fetchE}`;

    if (this.genesLoadingKey === key) return; // identical request already in flight
    this.genesLoadingKey = key;
    this.genesData       = [];
    this.genesCovChrom   = '';
    if (this.ready) this.draw();

    this.http.get<any[]>('/api/v1/annotations/genes', {
      params: { chrom, start: fetchS, end: fetchE },
    }).subscribe({
      next: res => {
        if (this.genesLoadingKey !== key) return; // superseded by newer request
        this.genesData = res ?? [];
        this.genesCovChrom = chrom;
        // The local endpoint returns every gene overlapping the window, so the
        // fetch window *is* the covered range. UCSC's REST API capped results at
        // maxItemsOutput, which meant a truncated response only covered up to the
        // last gene returned — that partial-coverage bookkeeping is gone with it.
        this.genesCovStart = fetchS;
        this.genesCovEnd   = fetchE;
        if (this.chromLocal === chrom && this.ready) this.draw();
      },
      error: () => {
        if (this.genesLoadingKey === key) { this.genesLoadingKey = ''; this.genesCovChrom = ''; }
        this.genesData = [];
        if (this.ready) this.draw();
      },
    });
  }

  // ── Locus / navigation ────────────────────────────────────────────────────

  private syncLocus(): void {
    const s = Math.round(this.viewStart).toLocaleString('en-US');
    const e = Math.round(this.viewEnd).toLocaleString('en-US');
    this.locusText = `${this.chromLocal}:${s}-${e}`;
  }

  onLocusEnter(): void {
    const parsed = parseLocus(this.locusText);
    if (parsed) {
      this.chromLocal = parsed.chrom;
      // Clamped like every other mutator: a typed locus running past the chromosome end
      // should snap to it, not scroll into empty space. When the chromosome changes here
      // its cytobands may not be cached yet, in which case clampView passes the request
      // through and the subsequent fitToChrom/draw corrects it.
      [this.viewStart, this.viewEnd] = this.clampView(parsed.start, parsed.end);
      this.lastInteractionMs = Date.now();
      this.emitImmediate();
    } else {
      this.syncLocus();
    }
  }

  onChromChange(): void {
    this.hasAutoFit      = false;
    this.genesLoadingKey = '';
    this.genesCovChrom   = '';
    this.genesData       = [];
    this.syncLocus();
    this.lastInteractionMs = Date.now();
    this.loadCytobands(this.chromLocal);  // will auto-fit → emits regionChange + loads genes
  }

  fitToChrom(): void {
    const chrLen = this.chromLength;
    if (!chrLen) return;
    this.viewStart = 0;
    this.viewEnd   = chrLen;
    this.syncLocus();
    this.lastInteractionMs = Date.now();
    this.emitImmediate();
  }


  // ── BED track ─────────────────────────────────────────────────────────────

  onBedFile(event: Event): void {
    const file = (event.target as HTMLInputElement).files?.[0];
    if (!file) return;
    this.bedLabel = file.name.replace(/\.(bed|txt)$/i, '');
    const reader = new FileReader();
    reader.onload = e => {
      this.parseBed((e.target as FileReader).result as string);
    };
    reader.readAsText(file);
    (event.target as HTMLInputElement).value = ''; // allow re-uploading same file
  }

  clearBed(): void {
    this.bedIntervals = [];
    this.bedLabel     = '';
    if (this.ready) this.draw();
  }

  private parseBed(text: string): void {
    const rows: typeof this.bedIntervals = [];
    for (const line of text.split('\n')) {
      const l = line.trim();
      if (!l || l.startsWith('#') || l.startsWith('track ') || l.startsWith('browser ')) continue;
      const f = l.split('\t');
      if (f.length < 3) continue;
      const start = parseInt(f[1]);
      const end   = parseInt(f[2]);
      if (isNaN(start) || isNaN(end) || end <= start) continue;
      rows.push({ chrom: f[0].trim(), start, end,
                  name: f[3]?.trim() ?? '', strand: f[5]?.trim() ?? '.' });
    }
    this.bedIntervals = rows;
    if (this.ready) this.draw();
  }

  /** Length of the current chromosome, from its cytobands. 0 until they load. */
  private get chromLength(): number {
    const bands = this.cytobandCache.get(this.chromLocal);
    if (!bands?.length) return 0;
    return bands.reduce((m: number, b: any) => Math.max(m, b.chromEnd ?? b.end ?? 0), 0);
  }

  /** Confine a window to [0, chromLength], keeping its span where possible.
   *
   * Every view mutator has to go through this. zoomOut() and the drag-pan used to clamp
   * only the left edge (`Math.max(0, …)`) and leave viewEnd free, so repeated zoom-out
   * ran off the end of the chromosome, and panning left against position 0 silently
   * shrank the span — viewStart stopped at 0 while viewEnd kept moving. The ideogram
   * drag already did this correctly; this is that logic, shared.
   *
   * With cytobands not yet loaded (chromLength 0) the request passes through unclamped,
   * since there is nothing to clamp against.
   */
  private clampView(start: number, end: number): [number, number] {
    const limit = this.chromLength;
    const span  = Math.max(1, end - start);
    if (!limit) return [Math.max(0, start), Math.max(1, end)];
    if (span >= limit) return [0, limit];          // asked for more than the chromosome
    const s = Math.max(0, Math.min(limit - span, start));
    return [s, s + span];
  }

  zoomIn(): void {
    const mid  = (this.viewStart + this.viewEnd) / 2;
    const half = (this.viewEnd - this.viewStart) / 4;
    [this.viewStart, this.viewEnd] = this.clampView(mid - half, mid + half);
    this.syncLocus();
    this.lastInteractionMs = Date.now();
    this.emitImmediate();
  }

  zoomOut(): void {
    const mid  = (this.viewStart + this.viewEnd) / 2;
    const half = this.viewEnd - this.viewStart;
    [this.viewStart, this.viewEnd] = this.clampView(mid - half, mid + half);
    this.syncLocus();
    this.lastInteractionMs = Date.now();
    this.emitImmediate();
  }

  private emitImmediate(): void {
    clearTimeout(this.emitTimer);
    this.regionChange.emit({
      chrom: this.chromLocal,
      start: Math.round(this.viewStart),
      end:   Math.round(this.viewEnd),
    });
    if (true) {
      this.loadGenes(this.chromLocal, Math.round(this.viewStart), Math.round(this.viewEnd));
    }
    this.draw();
  }

  private scheduleEmit(): void {
    this.lastInteractionMs = Date.now();
    clearTimeout(this.emitTimer);
    this.emitTimer = setTimeout(() => {
      this.regionChange.emit({
        chrom: this.chromLocal,
        start: Math.round(this.viewStart),
        end:   Math.round(this.viewEnd),
      });
      if (true) {
        this.loadGenes(this.chromLocal, Math.round(this.viewStart), Math.round(this.viewEnd));
      }
    }, 100);
  }

  // ── Draw ──────────────────────────────────────────────────────────────────

  private draw(): void {
    const el = this.chartRef?.nativeElement;
    if (!el) return;

    el.innerHTML = '';
    select(document).on('mousemove.gb', null).on('mouseup.gb', null);

    const cytobands = this.cytobandCache.get(this.chromLocal) ?? [];
    const hasCyto   = cytobands.length > 0;

    const trackH  = 36;
    const labelW  = 160;
    const cytOff  = hasCyto ? CYT_H + 4 : 0;
    const nTracks = this.tracks.length;
    const hasBed  = this.bedIntervals.length > 0;
    const innerH  = cytOff + Math.max(1, nTracks) * trackH + (hasBed ? trackH : 0);

    const activeAnns = this.annBars.filter(b => b.values.length > 0);
    const annCount   = activeAnns.length;
    const hasAnn     = annCount > 0;
    const hasProm = !!(this.promoterBins && this.promoterBins.length > 0);
    const margin = {
      top:    IDEO_H + 10,
      right:  8,
      bottom: 36 + GENE_H + 12 + annCount * (ANN_H + 10) + (hasProm ? ANN_H + 10 : 0),
      left:   labelW,
    };

    const containerW = el.clientWidth || 900;
    this.innerW  = containerW - margin.left - margin.right;
    const totalH = innerH + margin.top + margin.bottom;

    const xScale = scaleLinear()
      .domain([this.viewStart, this.viewEnd])
      .range([0, this.innerW]);

    const svg = select(el)
      .append('svg')
      .attr('width', containerW)
      .attr('height', totalH)
      .style('display', 'block')
      .style('cursor', 'grab')
      .style('user-select', 'none');

    // Clip paths: one for the main track area, one for the ann bar row
    const defs = svg.append('defs');
    defs.append('clipPath').attr('id', 'gb-clip')
      .append('rect').attr('width', this.innerW).attr('height', innerH);
    activeAnns.forEach((_, i) => {
      defs.append('clipPath').attr('id', `gb-clip-ann-${i}`)
        .append('rect')
          .attr('y', innerH + 36 + 4 + i * (ANN_H + 10))
          .attr('width', this.innerW).attr('height', ANN_H + 2);
    });
    defs.append('clipPath').attr('id', 'gb-clip-prom')
      .append('rect')
        .attr('y', innerH + 36 + 4 + annCount * (ANN_H + 10))
        .attr('width', this.innerW).attr('height', ANN_H + 2);

    const g = svg.append('g').attr('transform', `translate(${margin.left},${margin.top})`);

    // ── Pill ideogram (chromosome scale overview) ────────────────────────────
    if (hasCyto) {
      this.drawIdeogram(svg, defs, margin, this.innerW, cytobands);
    }

    // ── Cytoband annotation row (view scale) ─────────────────────────────────
    if (hasCyto) {
      this.drawCytobandRow(g, svg, xScale, cytobands, margin, CYT_H);
    }

    // ── Placeholder ──────────────────────────────────────────────────────────
    if (!nTracks) {
      g.append('text')
        .attr('x', this.innerW / 2)
        .attr('y', cytOff + 18)
        .attr('text-anchor', 'middle')
        .attr('fill', '#475569')
        .attr('font-size', 13)
        .attr('font-family', 'Inter, system-ui, sans-serif')
        .text('Select samples and click Load tracks');
      this.attachWheelDrag(svg, g, xScale);
      this.drawAxis(g, xScale, innerH);
      activeAnns.forEach((bar, i) => this.drawAnnBar(g, svg, xScale, innerH, margin, bar, i));
      if (hasProm) this.drawPromoterTrack(g, svg, xScale, innerH, margin, annCount * (ANN_H + 10));
      if (true) {
        const viewSpan = this.viewEnd - this.viewStart;
        const annOff   = annCount * (ANN_H + 10) + (hasProm ? ANN_H + 10 : 0);
        const covered  = this.genesCovChrom === this.chromLocal &&
                         this.viewStart >= this.genesCovStart &&
                         this.viewEnd   <= this.genesCovEnd;
        if (covered) this.drawGenes(g, svg, xScale, innerH, margin, annOff);
        else this.drawGenesPlaceholder(g, svg, xScale, innerH, margin, annOff);
      }
      return;
    }

    // ── Tooltip ──────────────────────────────────────────────────────────────
    const tooltip = select(el)
      .append('div').attr('class', 'gb-tooltip')
      .style('display', 'none');

    // ── Annotation tracks ────────────────────────────────────────────────────
    this.tracks.forEach((track, ti) => {
      const y = cytOff + ti * trackH;
      const trackData = this.data.filter(d => d.AtlasID === track.atlasId);

      const onCtx = (event: MouseEvent) => {
        event.preventDefault();
        // Viewport coordinates: .gb-ctx-menu is position:fixed so it escapes the
        // overflow:hidden ancestors that used to clip it near a panel edge.
        this.ctxMenu = {
          x: event.clientX,
          y: event.clientY,
          track,
          index: ti,
        };
      };

      g.append('rect')
        .attr('x', 0).attr('y', y)
        .attr('width', this.innerW).attr('height', trackH)
        .attr('fill', ti % 2 === 0 ? 'rgba(255,255,255,0.018)' : 'transparent')
        .on('contextmenu', onCtx);

      svg.append('text')
        .attr('x', margin.left - 6)
        .attr('y', margin.top + y + trackH / 2 + 4)
        .attr('text-anchor', 'end')
        .attr('fill', '#94a3b8')
        .attr('font-size', 10)
        .attr('font-family', 'Inter, system-ui, sans-serif')
        .style('cursor', 'context-menu')
        .text(track.label.length > 22 ? track.label.slice(0, 20) + '…' : track.label)
        .on('contextmenu', onCtx);

      if (!trackData.length) {
        g.append('text')
          .attr('x', 6).attr('y', y + trackH / 2 + 4)
          .attr('fill', '#334155').attr('font-size', 9)
          .attr('font-family', 'Inter, system-ui, sans-serif')
          .text('no data in region');
        return;
      }

      const rectsG = g.append('g').attr('clip-path', 'url(#gb-clip)');
      rectsG.selectAll<SVGRectElement, any>('rect')
        .data(trackData)
        .join('rect')
        .attr('x', d => xScale(d.start))
        .attr('y', y + 2)
        .attr('width', d => Math.max(1, xScale(d.end) - xScale(d.start)))
        .attr('height', trackH - 4)
        .attr('fill', d => subColor(d))
        .attr('shape-rendering', 'crispEdges')
        .on('mousemove', (event: MouseEvent, d: any) => {
          const lbl   = subLabel(d);
          const color = subColor(d);
          tooltip.style('display', 'block')
            .html(
              `<span style="color:#f97316;font-weight:700">${track.atlasId}</span><br>` +
              `${this.chromLocal}:${d.start.toLocaleString()}–${d.end.toLocaleString()}<br>` +
              `<span style="color:${color};font-weight:700">${lbl}</span>` +
              (d.Rank != null ? `&nbsp;&nbsp;rank: ${(+d.Rank).toFixed(4)}` : '')
            );
          // .gb-tooltip is position:fixed — viewport coordinates, no rect offset.
          tooltip.style('left', `${event.clientX + 14}px`)
                 .style('top',  `${event.clientY - 10}px`);
        })
        .on('mouseleave', () => tooltip.style('display', 'none'));
    });

    // Track dividers
    for (let i = 1; i < nTracks; i++) {
      g.append('line')
        .attr('x1', 0).attr('x2', this.innerW)
        .attr('y1', cytOff + i * trackH).attr('y2', cytOff + i * trackH)
        .attr('stroke', 'rgba(255,255,255,0.06)');
    }

    // ── BED track ────────────────────────────────────────────────────────────
    if (hasBed) {
      const bedY = cytOff + Math.max(1, nTracks) * trackH;
      g.append('rect')
        .attr('x', 0).attr('y', bedY)
        .attr('width', this.innerW).attr('height', trackH)
        .attr('fill', 'rgba(20,184,166,0.05)');
      g.append('line')
        .attr('x1', 0).attr('x2', this.innerW)
        .attr('y1', bedY).attr('y2', bedY)
        .attr('stroke', 'rgba(20,184,166,0.18)');

      svg.append('text')
        .attr('x', margin.left - 6)
        .attr('y', margin.top + bedY + trackH / 2 + 3)
        .attr('text-anchor', 'end').attr('fill', '#14b8a6')
        .attr('font-size', 9).attr('font-weight', '700')
        .attr('font-family', 'Inter, system-ui, sans-serif')
        .text((this.bedLabel.length > 18 ? this.bedLabel.slice(0, 17) + '…' : this.bedLabel) || 'BED');

      const bedG = g.append('g').attr('clip-path', 'url(#gb-clip)');
      const visibleBed = this.bedIntervals
        .filter(d => d.chrom === this.chromLocal && d.end >= this.viewStart && d.start <= this.viewEnd)
        .slice(0, 2000);

      visibleBed.forEach(d => {
        const bx = xScale(d.start);
        const bw = Math.max(1, xScale(d.end) - bx);
        const bc = d.strand === '+' ? '#14b8a6' : d.strand === '-' ? '#fb7185' : '#a78bfa';
        bedG.append('rect')
          .attr('x', bx).attr('y', bedY + 5)
          .attr('width', bw).attr('height', trackH - 10)
          .attr('fill', bc).attr('opacity', 0.80).attr('rx', 1.5);
        if (bw > 24 && d.name) {
          bedG.append('text')
            .attr('x', bx + bw / 2).attr('y', bedY + trackH / 2 + 4)
            .attr('text-anchor', 'middle').attr('fill', '#fff').attr('font-size', 8)
            .attr('font-family', 'Inter, system-ui, sans-serif')
            .text(d.name.length > 12 ? d.name.slice(0, 11) + '…' : d.name);
        }
      });
    }

    this.drawAxis(g, xScale, innerH);

    // ── Annotation bars ──────────────────────────────────────────────────────
    activeAnns.forEach((bar, i) => this.drawAnnBar(g, svg, xScale, innerH, margin, bar, i));
    if (hasProm) this.drawPromoterTrack(g, svg, xScale, innerH, margin, annCount * (ANN_H + 10));

    // ── Gene track ───────────────────────────────────────────────────────────
    if (true) {
      const viewSpan = this.viewEnd - this.viewStart;
      const annOff   = annCount * (ANN_H + 10) + (hasProm ? ANN_H + 10 : 0);
      const covered  = this.genesCovChrom === this.chromLocal &&
                       this.viewStart >= this.genesCovStart &&
                       this.viewEnd   <= this.genesCovEnd;
      if (covered) {
        this.drawGenes(g, svg, xScale, innerH, margin, annOff);
      } else {
        this.drawGenesPlaceholder(g, svg, xScale, innerH, margin, annOff);
      }
    }

    this.attachWheelDrag(svg, g, xScale);
  }

  // ── Pill ideogram ─────────────────────────────────────────────────────────

  private drawIdeogram(
    svg:    Selection<SVGSVGElement, unknown, null, undefined>,
    defs:   Selection<SVGDefsElement, unknown, null, undefined>,
    margin: { top: number; left: number },
    innerW: number,
    cytobands: any[],
  ): void {
    const chrLen = cytobands.reduce((m: number, b: any) => Math.max(m, b.chromEnd ?? b.end ?? 0), 0);
    if (!chrLen) return;

    const ideoScale = scaleLinear().domain([0, chrLen]).range([0, innerW]);
    const ideoG = svg.append('g').attr('transform', `translate(${margin.left}, 4)`);
    ideoG.style('cursor', 'crosshair');
    ideoG.on('mousedown', (event: MouseEvent) => {
      event.stopPropagation();
      this.isDraggingIdeo  = true;
      this.ideoDidDrag     = false;
      this.ideoDragStartX  = event.clientX;
      this.ideoDragStartVS = this.viewStart;
      this.ideoDragStartVE = this.viewEnd;
    });

    // Pill outline
    ideoG.append('rect')
      .attr('width', innerW).attr('height', IDEO_H)
      .attr('fill', 'rgba(255,255,255,0.03)')
      .attr('rx', IDEO_H / 2)
      .attr('stroke', 'rgba(255,255,255,0.10)')
      .attr('stroke-width', 1);

    // Pill clip
    defs.append('clipPath').attr('id', 'gb-ideo-clip')
      .append('rect').attr('width', innerW).attr('height', IDEO_H).attr('rx', IDEO_H / 2);

    const bandG = ideoG.append('g').attr('clip-path', 'url(#gb-ideo-clip)');

    const acenSortedI = cytobands
      .filter((b: any) => (b.gieStain ?? '') === 'acen')
      .sort((a: any, b: any) => ((a.chromStart ?? a.start ?? 0) - (b.chromStart ?? b.start ?? 0)));
    const leftAcenStartI = acenSortedI[0] ? (acenSortedI[0].chromStart ?? acenSortedI[0].start ?? -1) : -1;

    cytobands.forEach((band: any) => {
      const xs    = band.chromStart ?? band.start ?? 0;
      const xe    = band.chromEnd   ?? band.end   ?? 0;
      const x     = ideoScale(xs);
      const w     = Math.max(1, ideoScale(xe) - x);
      const stain = band.gieStain ?? '';

      if (stain === 'acen') {
        const isLeft = xs === leftAcenStartI;
        const h = IDEO_H;
        const pts = isLeft
          ? `${x},0 ${x+w},${h/2} ${x},${h}`
          : `${x},${h/2} ${x+w},0 ${x+w},${h}`;
        bandG.append('polygon').attr('points', pts).attr('fill', '#db2777');
      } else {
        bandG.append('rect')
          .attr('x', x).attr('y', 0)
          .attr('width', w).attr('height', IDEO_H)
          .attr('fill', stainColor(stain));
      }
    });

    // Current view highlight
    const vx = Math.max(0, ideoScale(this.viewStart));
    const vw = Math.max(2, Math.min(ideoScale(this.viewEnd), innerW) - vx);
    ideoG.append('rect')
      .attr('x', vx).attr('y', 0)
      .attr('width', vw).attr('height', IDEO_H)
      .attr('fill', 'rgba(249,115,22,0.22)')
      .attr('stroke', '#f97316')
      .attr('stroke-width', 1.5)
      .attr('rx', 2);
  }

  // ── View-scale cytoband row ───────────────────────────────────────────────

  private drawCytobandRow(
    g:         Selection<SVGGElement, unknown, null, undefined>,
    svg:       Selection<SVGSVGElement, unknown, null, undefined>,
    xScale:    ScaleLinear<number, number>,
    cytobands: any[],
    margin:    { top: number; left: number },
    cytH:      number,
  ): void {
    // Row background
    g.append('rect')
      .attr('x', 0).attr('y', 0)
      .attr('width', this.innerW).attr('height', cytH)
      .attr('fill', 'rgba(167,139,250,0.04)');

    // Label
    svg.append('text')
      .attr('x', margin.left - 6)
      .attr('y', margin.top + cytH / 2 + 3)
      .attr('text-anchor', 'end')
      .attr('fill', '#a78bfa')
      .attr('font-size', 9)
      .attr('font-weight', '700')
      .attr('font-family', 'Inter, system-ui, sans-serif')
      .text('Cytoband');

    // Filter to visible bands and draw — use gb-clip so nothing bleeds into label area
    const bandG = g.append('g').attr('clip-path', 'url(#gb-clip)');

    // Pre-sort acen bands so we can tell left (▶) from right (◀)
    const acenSorted = cytobands
      .filter((b: any) => (b.gieStain ?? '') === 'acen')
      .sort((a: any, b: any) => ((a.chromStart ?? a.start ?? 0) - (b.chromStart ?? b.start ?? 0)));
    const leftAcenStart = acenSorted[0] ? (acenSorted[0].chromStart ?? acenSorted[0].start ?? -1) : -1;

    cytobands
      .filter((b: any) => {
        const xs = b.chromStart ?? b.start ?? 0;
        const xe = b.chromEnd   ?? b.end   ?? 0;
        return xe >= this.viewStart && xs <= this.viewEnd;
      })
      .forEach((band: any) => {
        const xs   = band.chromStart ?? band.start ?? 0;
        const xe   = band.chromEnd   ?? band.end   ?? 0;
        const x    = xScale(xs);
        const w    = Math.max(1, xScale(xe) - x);
        const h    = cytH;
        const stain = band.gieStain ?? '';

        if (stain === 'acen') {
          // Two triangles facing each other: left band ▶, right band ◀
          const isLeft = xs === leftAcenStart;
          const pts = isLeft
            ? `${x},0 ${x+w},${h/2} ${x},${h}`          // ▶
            : `${x},${h/2} ${x+w},0 ${x+w},${h}`;        // ◀
          bandG.append('polygon').attr('points', pts).attr('fill', '#db2777');
        } else {
          bandG.append('rect')
            .attr('x', x).attr('y', 0)
            .attr('width', w).attr('height', h)
            .attr('fill', stainColor(stain));

          if (w > 30) {
            bandG.append('text')
              .attr('x', x + w / 2).attr('y', h / 2 + 3)
              .attr('text-anchor', 'middle')
              .attr('fill', 'rgba(255,255,255,0.80)')
              .attr('font-size', 8)
              .attr('font-family', 'Inter, system-ui, sans-serif')
              .text(band.name ?? '');
          }
        }
      });

    // Separator line
    g.append('line')
      .attr('x1', 0).attr('x2', this.innerW)
      .attr('y1', cytH).attr('y2', cytH)
      .attr('stroke', 'rgba(255,255,255,0.06)');
  }

  // ── RefSeq gene track ─────────────────────────────────────────────────────

  private drawGenesPlaceholder(
    g:      Selection<SVGGElement, unknown, null, undefined>,
    svg:    Selection<SVGSVGElement, unknown, null, undefined>,
    xScale: ScaleLinear<number, number>,
    innerH: number,
    margin: { top: number; left: number },
    annOff: number = 0,
  ): void {
    const yOff = innerH + 36 + 6 + annOff;
    const span = this.viewEnd - this.viewStart;
    // Only ever a loading state now. There is no span at which genes are refused —
    // wide views render in dense mode instead (see drawGenes).
    const msg  = 'Loading genes…';

    svg.append('text')
      .attr('x', margin.left - 6)
      .attr('y', margin.top + yOff + GENE_H / 2 + 3)
      .attr('text-anchor', 'end')
      .attr('fill', '#60a5fa').attr('font-size', 9).attr('font-weight', '700')
      .attr('font-family', 'Inter, system-ui, sans-serif')
      .text('RefSeq');

    g.append('text')
      .attr('x', this.innerW / 2).attr('y', yOff + GENE_H / 2 + 3)
      .attr('text-anchor', 'middle')
      .attr('fill', '#334155').attr('font-size', 10)
      .attr('font-family', 'Inter, system-ui, sans-serif')
      .text(msg);
  }

  private drawGenes(
    g:      Selection<SVGGElement, unknown, null, undefined>,
    svg:    Selection<SVGSVGElement, unknown, null, undefined>,
    xScale: ScaleLinear<number, number>,
    innerH: number,
    margin: { top: number; left: number },
    annOff: number = 0,
  ): void {
    const yOff  = innerH + 36 + 6 + annOff;
    const geneG = g.append('g').attr('transform', `translate(0, ${yOff})`);

    // Label
    svg.append('text')
      .attr('x', margin.left - 6)
      .attr('y', margin.top + yOff + GENE_H / 2 + 3)
      .attr('text-anchor', 'end')
      .attr('fill', '#60a5fa')
      .attr('font-size', 9)
      .attr('font-weight', '700')
      .attr('font-family', 'Inter, system-ui, sans-serif')
      .text('RefSeq');

    // Plus strand: upper lane; minus strand: lower lane — offset prevents overlap
    const laneH   = Math.floor(GENE_H / 2) - 2;  // ≈ 12px per lane
    const barH    = 6;
    const plusMid  = Math.floor(GENE_H * 0.26);   // ≈ 7
    const minusMid = Math.floor(GENE_H * 0.74);   // ≈ 21

    // Centre-line between lanes
    geneG.append('line')
      .attr('x1', 0).attr('x2', this.innerW)
      .attr('y1', GENE_H / 2).attr('y2', GENE_H / 2)
      .attr('stroke', 'rgba(255,255,255,0.04)');

    // Strand labels
    geneG.append('text').attr('x', -4).attr('y', plusMid + 3)
      .attr('text-anchor', 'end').attr('fill', '#60a5fa').attr('font-size', 7)
      .attr('font-family', 'Inter, system-ui, sans-serif').text('+');
    geneG.append('text').attr('x', -4).attr('y', minusMid + 3)
      .attr('text-anchor', 'end').attr('fill', '#f472b6').attr('font-size', 7)
      .attr('font-family', 'Inter, system-ui, sans-serif').text('−');

    // Sorted, and no longer capped at an arbitrary 80. The old cap was applied after
    // filtering but before any ordering, so which genes survived depended on the order
    // rows happened to come back in — features appeared and vanished while panning, with
    // nothing to indicate any had been dropped.
    const visible = this.genesData
      .filter((gene: any) => {
        const s = gene.txStart ?? gene.chromStart ?? 0;
        const e = gene.txEnd   ?? gene.chromEnd   ?? 0;
        return e >= this.viewStart && s <= this.viewEnd;
      })
      .sort((a: any, b: any) =>
        (a.txStart ?? a.chromStart ?? 0) - (b.txStart ?? b.chromStart ?? 0));

    // Past this many features the detailed representation is unreadable and slow —
    // chr1 alone holds 8,739 transcripts, which at four SVG nodes each would be ~35k
    // elements repainted on every pan. IGV switches to a dense representation at this
    // point; so do we.
    const DENSE_LIMIT = 250;
    if (visible.length > DENSE_LIMIT) {
      this.drawGenesDense(geneG, visible, xScale, plusMid, minusMid, barH);
      return;
    }

    // Track drawn gene symbols per lane to avoid duplicate labels for multi-transcript genes
    const drawnNamesPlus  = new Set<string>();
    const drawnNamesMinus = new Set<string>();
    // Right-hand edge of the last label placed in each lane, so labels stop overprinting
    // each other when many genes are wide enough to qualify for one.
    const labelRight = { plus: -Infinity, minus: -Infinity };

    visible.forEach((gene: any) => {
      const txS  = gene.txStart  ?? gene.chromStart ?? 0;
      const txE  = gene.txEnd    ?? gene.chromEnd   ?? 0;
      const cdsS = gene.cdsStart ?? txS;
      const cdsE = gene.cdsEnd   ?? txE;
      const isPlus = (gene.strand ?? '+') === '+';
      const color  = isPlus ? '#60a5fa' : '#f472b6';
      const ymid   = isPlus ? plusMid : minusMid;

      const x1 = Math.max(0, Math.min(xScale(txS), this.innerW));
      const x2 = Math.max(0, Math.min(xScale(txE), this.innerW));
      const w  = x2 - x1;
      if (w <= 0) return;

      // Transcript spine
      geneG.append('line')
        .attr('x1', x1).attr('x2', x2)
        .attr('y1', ymid).attr('y2', ymid)
        .attr('stroke', color).attr('stroke-width', 1).attr('opacity', 0.45);

      // CDS block
      const cx1 = Math.max(0, Math.min(xScale(cdsS), this.innerW));
      const cx2 = Math.max(0, Math.min(xScale(cdsE), this.innerW));
      const cw  = cx2 - cx1;
      if (cw > 0) {
        geneG.append('rect')
          .attr('x', cx1).attr('y', ymid - Math.floor(barH / 2))
          .attr('width', cw).attr('height', barH)
          .attr('fill', color).attr('opacity', 0.65)
          .attr('rx', 1.5);
      }

      // Strand arrow at the 3′ end of the transcript
      const aw = isPlus ? Math.min(x2 + 5, this.innerW) : Math.max(x1 - 5, 0);
      geneG.append('polygon')
        .attr('points', isPlus
          ? `${aw - 6},${ymid - 3} ${aw},${ymid} ${aw - 6},${ymid + 3}`
          : `${aw + 6},${ymid - 3} ${aw},${ymid} ${aw + 6},${ymid + 3}`)
        .attr('fill', color).attr('opacity', 0.80);

      // Gene name — once per symbol per strand (one row per transcript in the source),
      // and only where it will not collide with the previous label in the same lane.
      // Width is estimated from the character count rather than measured: getBBox forces
      // a synchronous layout per label, which is exactly what this path cannot afford.
      const name       = gene.name2 ?? gene.geneName ?? gene.name ?? '';
      const drawnNames = isPlus ? drawnNamesPlus : drawnNamesMinus;
      const shown      = name.length > 14 ? name.slice(0, 13) + '…' : name;
      const halfLabel  = (shown.length * 4.6) / 2;   // ~4.6 px per char at font-size 8
      const lxWanted   = Math.max(2, Math.min((x1 + x2) / 2, this.innerW - 2));
      const lane       = isPlus ? 'plus' : 'minus';
      const fits       = lxWanted - halfLabel > labelRight[lane] + 4;

      if (w > 20 && name && !drawnNames.has(name) && fits) {
        drawnNames.add(name);
        labelRight[lane] = lxWanted + halfLabel;
        const lx = lxWanted;
        const ly = isPlus ? ymid - Math.floor(barH / 2) - 3 : ymid + Math.floor(barH / 2) + 9;
        geneG.append('text')
          .attr('x', lx).attr('y', ly)
          .attr('text-anchor', 'middle')
          .attr('fill', '#94a3b8').attr('font-size', 8)
          .attr('font-family', 'Inter, system-ui, sans-serif')
          .text(shown);
      }
    });
  }

  /** Dense gene rendering for wide views — IGV's behaviour past its expanded threshold.
   *
   * Element count is bounded by the pixel width rather than the gene count: every
   * transcript is rasterised into a per-strand column mask, then contiguous runs are
   * emitted as single rects. Whole-chromosome chr1 therefore costs a handful of rects
   * instead of ~35k nodes, and the result reads as gene *density* — which is all that is
   * legible at this scale anyway. No exon structure, arrows or labels: none of them
   * survive being drawn sub-pixel.
   */
  private drawGenesDense(
    geneG:    Selection<SVGGElement, unknown, null, undefined>,
    genes:    any[],
    xScale:   ScaleLinear<number, number>,
    plusMid:  number,
    minusMid: number,
    barH:     number,
  ): void {
    const w = Math.max(1, Math.round(this.innerW));
    const mask = { plus: new Uint8Array(w + 1), minus: new Uint8Array(w + 1) };

    for (const gene of genes) {
      const txS = gene.txStart ?? gene.chromStart ?? 0;
      const txE = gene.txEnd   ?? gene.chromEnd   ?? 0;
      const a   = Math.max(0, Math.min(w, Math.floor(xScale(txS))));
      const b   = Math.max(0, Math.min(w, Math.ceil(xScale(txE))));
      const m   = (gene.strand ?? '+') === '+' ? mask.plus : mask.minus;
      for (let x = a; x <= b; x++) m[x] = 1;
    }

    ([['plus', plusMid, '#60a5fa'], ['minus', minusMid, '#f472b6']] as const)
      .forEach(([lane, ymid, color]) => {
        const m = mask[lane];
        let runStart = -1;
        for (let x = 0; x <= w + 1; x++) {
          const on = x <= w && m[x] === 1;
          if (on && runStart < 0) runStart = x;
          if (!on && runStart >= 0) {
            geneG.append('rect')
              .attr('x', runStart)
              .attr('y', ymid - Math.floor(barH / 2))
              .attr('width', Math.max(1, x - runStart))
              .attr('height', barH)
              .attr('fill', color).attr('opacity', 0.55)
              .attr('rx', 1);
            runStart = -1;
          }
        }
      });

    // Say so, rather than letting a dense smear read as the real gene structure.
    geneG.append('text')
      .attr('x', this.innerW - 2).attr('y', Math.floor(barH / 2))
      .attr('text-anchor', 'end')
      .attr('fill', '#64748b').attr('font-size', 7).attr('font-style', 'italic')
      .attr('font-family', 'Inter, system-ui, sans-serif')
      .text(`${genes.length.toLocaleString()} transcripts — zoom in for detail`);
  }

  // ── Annotation bar ────────────────────────────────────────────────────────

  private drawAnnBar(
    g:      Selection<SVGGElement, unknown, null, undefined>,
    svg:    Selection<SVGSVGElement, unknown, null, undefined>,
    xScale: ScaleLinear<number, number>,
    innerH: number,
    margin: { top: number; left: number },
    bar:    AnnBar,
    index:  number,
  ): void {
    const { label, color, style, values } = bar;
    const yOff = innerH + 36 + 4 + index * (ANN_H + 10);
    const h    = ANN_H;

    // Normalize values to [0, 1] for bar height
    const nums   = values.map(d => d.value).filter(v => isFinite(v));
    const maxVal = Math.max(...nums);
    if (maxVal <= 0) return;

    // Row background
    g.append('rect')
      .attr('x', 0).attr('y', yOff)
      .attr('width', this.innerW).attr('height', h)
      .attr('fill', 'rgba(255,255,255,0.02)');

    // Label
    svg.append('text')
      .attr('x', margin.left - 6)
      .attr('y', margin.top + yOff + h / 2 + 3)
      .attr('text-anchor', 'end')
      .attr('fill', color)
      .attr('font-size', 9)
      .attr('font-weight', '700')
      .attr('font-family', 'Inter, system-ui, sans-serif')
      .text(label.length > 16 ? label.slice(0, 15) + '…' : label);

    // Baseline
    g.append('line')
      .attr('x1', 0).attr('x2', this.innerW)
      .attr('y1', yOff + h).attr('y2', yOff + h)
      .attr('stroke', 'rgba(255,255,255,0.06)');

    const trackG = g.append('g').attr('clip-path', `url(#gb-clip-ann-${index})`);

    const visible = values.filter(d =>
      d.end >= this.viewStart && d.start <= this.viewEnd
    );

    // Reuse the existing .gb-tooltip if present, otherwise create one
    const el  = this.chartRef.nativeElement;
    const tip = (() => {
      const existing = select<HTMLDivElement, unknown>(el).select<HTMLDivElement>('.gb-tooltip');
      return existing.empty()
        ? select(el).append('div').attr('class', 'gb-tooltip').style('display', 'none')
        : existing;
    })();

    if (style === 'line') {
      // Area/line chart for 0-1 range tracks (e.g. methylation score)
      const pts = visible.map(d => {
        const cx = (xScale(d.start) + xScale(d.end)) / 2;
        const cy = yOff + h - Math.max(1, (d.value / maxVal) * (h - 2));
        return [cx, cy] as [number, number];
      });
      if (pts.length > 1) {
        // Fill area
        const area = d3Area<[number, number]>()
          .x(d => d[0])
          .y0(yOff + h)
          .y1(d => d[1])
          .curve(curveMonotoneX);
        trackG.append('path')
          .datum(pts)
          .attr('d', area)
          .attr('fill', color)
          .attr('opacity', 0.30);
        // Line on top
        const line = d3Line<[number, number]>()
          .x(d => d[0])
          .y(d => d[1])
          .curve(curveMonotoneX);
        trackG.append('path')
          .datum(pts)
          .attr('d', line)
          .attr('fill', 'none')
          .attr('stroke', color)
          .attr('stroke-width', 1.2)
          .attr('opacity', 0.85);
      }
    } else {
      visible.forEach(d => {
        const x  = Math.max(0, xScale(d.start));
        const x2 = Math.min(this.innerW, xScale(d.end));
        const w  = Math.max(1, x2 - x);
        const bh = Math.max(1, Math.round((d.value / maxVal) * (h - 2)));
        const rect = trackG.append('rect')
          .attr('x', x).attr('y', yOff + h - bh)
          .attr('width', w).attr('height', bh)
          .attr('fill', color).attr('opacity', 0.75)
          .attr('shape-rendering', 'crispEdges');

        if (d.ids?.length) {
          rect
            .style('cursor', 'pointer')
            .on('mousemove', (event: MouseEvent) => {
              const names = d.ids!.slice(0, 12).join(', ') +
                (d.ids!.length > 12 ? ` …+${d.ids!.length - 12} more` : '');
              tip.style('display', 'block')
                .html(`<span style="color:${color};font-weight:700">${label}</span><br>${names}`);
              tip.style('left', `${event.clientX + 14}px`)
                 .style('top',  `${event.clientY - 10}px`);
            })
            .on('mouseleave', () => tip.style('display', 'none'));
        }
      });
    }
  }

  // ── Promoter track ────────────────────────────────────────────────────────

  private drawPromoterTrack(
    g:      Selection<SVGGElement, unknown, null, undefined>,
    svg:    Selection<SVGSVGElement, unknown, null, undefined>,
    xScale: ScaleLinear<number, number>,
    innerH: number,
    margin: { top: number; left: number },
    yExtra: number = 0,
  ): void {
    if (!this.promoterBins?.length) return;
    const color = '#34d399';
    const yOff  = innerH + 36 + 4 + yExtra;
    const h     = ANN_H;

    g.append('rect')
      .attr('x', 0).attr('y', yOff)
      .attr('width', this.innerW).attr('height', h)
      .attr('fill', 'rgba(52,211,153,0.03)');

    svg.append('text')
      .attr('x', margin.left - 6)
      .attr('y', margin.top + yOff + h / 2 + 3)
      .attr('text-anchor', 'end')
      .attr('fill', color).attr('font-size', 9).attr('font-weight', '700')
      .attr('font-family', 'Inter, system-ui, sans-serif')
      .text('Promoters');

    g.append('line')
      .attr('x1', 0).attr('x2', this.innerW)
      .attr('y1', yOff + h).attr('y2', yOff + h)
      .attr('stroke', 'rgba(255,255,255,0.06)');

    const el      = this.chartRef.nativeElement;
    const tooltip = select(el).select<HTMLDivElement>('.gb-tooltip');
    const hasOwnTooltip = tooltip.empty();
    const tip = hasOwnTooltip
      ? select(el).append('div').attr('class', 'gb-tooltip').style('display', 'none')
      : tooltip;

    const promG = g.append('g').attr('clip-path', 'url(#gb-clip-prom)');

    const maxCount = Math.max(...this.promoterBins.map(d => d.count));
    const visible = this.promoterBins.filter(d =>
      d.end >= this.viewStart && d.start <= this.viewEnd
    );

    visible.forEach(d => {
      const x  = Math.max(0, xScale(d.start));
      const x2 = Math.min(this.innerW, xScale(d.end));
      const w  = Math.max(1, x2 - x);
      const bh = Math.max(3, Math.round((d.count / maxCount) * (h - 4)));

      promG.append('rect')
        .attr('x', x).attr('y', yOff + h - bh)
        .attr('width', w).attr('height', bh)
        .attr('fill', color).attr('opacity', 0.70)
        .attr('rx', 1)
        .attr('shape-rendering', 'crispEdges')
        .on('mousemove', (event: MouseEvent) => {
          const idList = d.ids.slice(0, 10).join('<br>') + (d.ids.length > 10 ? `<br>…+${d.ids.length - 10} more` : '');
          tip.style('display', 'block')
            .html(`<span style="color:${color};font-weight:700">${d.count} promoter${d.count !== 1 ? 's' : ''}</span><br>${idList}`);
          tip.style('left', `${event.clientX + 14}px`)
             .style('top',  `${event.clientY - 10}px`);
        })
        .on('mouseleave', () => tip.style('display', 'none'));

      if (w > 30 && d.count > 0) {
        promG.append('text')
          .attr('x', x + w / 2).attr('y', yOff + h - bh - 2)
          .attr('text-anchor', 'middle').attr('fill', color)
          .attr('font-size', 7).attr('font-family', 'Inter, system-ui, sans-serif')
          .text(String(d.count));
      }
    });
  }

  // ── Axis ──────────────────────────────────────────────────────────────────

  private drawAxis(
    g:      Selection<SVGGElement, unknown, null, undefined>,
    xScale: ScaleLinear<number, number>,
    innerH: number,
  ): void {
    const xAxis = axisBottom(xScale)
      .ticks(6)
      .tickFormat(v => `${(+v / 1e6).toFixed(2)} Mb`);

    const xAxisG = g.append('g')
      .attr('transform', `translate(0,${innerH})`)
      .call(xAxis);
    xAxisG.selectAll('text').attr('fill', '#64748b').attr('font-size', 10);
    xAxisG.selectAll('line,path').attr('stroke', 'rgba(255,255,255,0.12)');
  }

  // ── Wheel / drag ──────────────────────────────────────────────────────────

  private attachWheelDrag(
    svg:    Selection<SVGSVGElement, unknown, null, undefined>,
    g:      Selection<SVGGElement, unknown, null, undefined>,
    xScale: ScaleLinear<number, number>,
  ): void {
    const innerW = this.innerW;

    svg.on('wheel', (event: WheelEvent) => {
      event.preventDefault();
      const span    = this.viewEnd - this.viewStart;
      const factor  = event.deltaY > 0 ? 1.25 : 0.8;
      const [mx]    = pointer(event, g.node());
      const ratio   = Math.max(0, Math.min(1, mx / innerW));
      const pivot   = this.viewStart + ratio * span;
      const newSpan = span * factor;
      const rawStart = pivot - ratio * newSpan;
      [this.viewStart, this.viewEnd] = this.clampView(rawStart, rawStart + newSpan);
      this.syncLocus();
      this.scheduleEmit();
      this.draw();
    }, { passive: false });

    svg.on('click.gbctx', () => { this.ctxMenu = null; });

    svg.on('mousedown', (event: MouseEvent) => {
      this.isDragging = true;
      this.dragStartX = event.clientX;
      this.dragStartS = this.viewStart;
      this.dragStartE = this.viewEnd;
      svg.style('cursor', 'grabbing');
    });

    select(document)
      .on('mousemove.gb', (event: MouseEvent) => {
        if (this.isDraggingIdeo) {
          const dx = event.clientX - this.ideoDragStartX;
          if (Math.abs(dx) > 3) this.ideoDidDrag = true;
          const bands  = this.cytobandCache.get(this.chromLocal) ?? [];
          const chrLen = bands.reduce((m: number, b: any) => Math.max(m, b.chromEnd ?? b.end ?? 0), 0);
          if (!chrLen) return;
          const span    = this.ideoDragStartVE - this.ideoDragStartVS;
          const bpPerPx = chrLen / innerW;
          const shift   = dx * bpPerPx;
          this.viewStart = Math.max(0, Math.min(chrLen - span, this.ideoDragStartVS + shift));
          this.viewEnd   = this.viewStart + span;
          this.syncLocus();
          this.lastInteractionMs = Date.now();
          this.draw();
          return;
        }
        if (!this.isDragging) return;
        const dx      = event.clientX - this.dragStartX;
        const bpPerPx = (this.dragStartE - this.dragStartS) / innerW;
        const shift   = dx * bpPerPx;  // positive dx → earlier genomic coords
        [this.viewStart, this.viewEnd] =
          this.clampView(this.dragStartS - shift, this.dragStartE - shift);
        this.syncLocus();
        this.draw();
      })
      .on('mouseup.gb', () => {
        if (this.isDraggingIdeo) {
          this.isDraggingIdeo = false;
          if (!this.ideoDidDrag) {
            // pure click — center view on clicked position
            const el     = this.chartRef.nativeElement;
            const rect   = el.getBoundingClientRect();
            const relX   = this.ideoDragStartX - rect.left - 160; // 160 = labelW
            const bands  = this.cytobandCache.get(this.chromLocal) ?? [];
            const chrLen = bands.reduce((m: number, b: any) => Math.max(m, b.chromEnd ?? b.end ?? 0), 0);
            if (chrLen && relX >= 0 && relX <= innerW) {
              const scale  = scaleLinear().domain([0, chrLen]).range([0, innerW]);
              const center = scale.invert(relX);
              const span   = this.ideoDragStartVE - this.ideoDragStartVS;
              this.viewStart = Math.max(0, Math.min(chrLen - span, center - span / 2));
              this.viewEnd   = this.viewStart + span;
              this.syncLocus();
            }
          }
          this.lastInteractionMs = Date.now();
          this.emitImmediate();
          return;
        }
        if (this.isDragging) {
          this.isDragging = false;
          this.lastInteractionMs = Date.now();
          this.emitImmediate();
        }
      });
  }
}
