import {
  Component, Input, Output, EventEmitter,
  OnChanges, OnDestroy, AfterViewInit, SimpleChanges,
  ElementRef, ViewChild, inject,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { HttpClient } from '@angular/common/http';
import * as d3 from 'd3';

export interface RegionChangeEvent {
  chrom: string;
  start: number;
  end: number;
}

export interface BrowserTrack {
  atlasId: string;
  label: string;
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

// Giemsa stain palette: lighter bands = gray/white for visibility; darker = purple.
function stainColor(gieStain: string): string {
  switch (gieStain) {
    case 'gneg':    return 'rgba(255,255,255,0.06)';   // no band — nearly invisible
    case 'gpos25':  return 'rgba(210,210,215,0.32)';   // light gray
    case 'gpos50':  return 'rgba(170,165,185,0.55)';   // gray with slight purple tint
    case 'gpos75':  return 'rgba(139,92,246,0.70)';    // medium violet
    case 'gpos100': return 'rgba(109,40,217,0.88)';    // deep purple
    case 'acen':    return '#db2777';                  // centromere — dark pink
    case 'gvar':    return 'rgba(139,92,246,0.52)';
    case 'stalk':   return 'rgba(195,190,210,0.38)';   // light gray-purple
    default:        return 'rgba(255,255,255,0.06)';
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

  @Output() regionChange  = new EventEmitter<RegionChangeEvent>();
  @Output() clearRequest  = new EventEmitter<void>();

  @ViewChild('chart', { static: false }) chartRef!: ElementRef<HTMLDivElement>;

  readonly CHROMOSOMES = CHROMOSOMES;
  readonly CALDER_ORDER = CALDER_ORDER;
  readonly CALDER_COLORS = CALDER_COLORS;

  locusText  = '';
  chromLocal = 'chr6';
  showGenes  = true;

  private hasAutoFit = false;

  private http = inject(HttpClient);
  private cytobandCache  = new Map<string, any[]>();
  private genesData:      any[]  = [];
  private genesLoadingKey = '';   // key of in-flight request (stale guard)
  private genesCovChrom   = '';   // chrom of cached genesData
  private genesCovStart   = 0;    // fetched window start (wider than view)
  private genesCovEnd     = 0;    // fetched window end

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
    d3.select(document).on('mousemove.gb', null).on('mouseup.gb', null);
  }

  // ── Reference data (UCSC REST) ────────────────────────────────────────────

  private loadCytobands(chrom: string): void {
    if (this.cytobandCache.has(chrom)) {
      if (this.ready) {
        if (!this.hasAutoFit) { this.hasAutoFit = true; this.fitToChrom(); }
        else this.draw();
      }
      return;
    }
    const url = `https://api.genome.ucsc.edu/getData/track?genome=hg38&track=cytoBandIdeo&chrom=${chrom}`;
    this.http.get<any>(url).subscribe({
      next: res => {
        const bands: any[] = res['cytoBandIdeo'] ?? res['cytoBand'] ?? [];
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
    // Don't try to load genes at whole-chromosome scale — UCSC returns them in
    // genomic order so only the p-arm would ever appear. Show a hint instead.
    if (viewEnd - viewStart > 50_000_000) {
      this.genesData       = [];
      this.genesLoadingKey = '';
      this.genesCovChrom   = '';
      if (this.ready) this.draw();
      return;
    }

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

    const fetchSpan = fetchE - fetchS;
    const maxItems  = fetchSpan > 50_000_000 ? 25
                    : fetchSpan > 20_000_000 ? 50
                    : fetchSpan > 10_000_000 ? 100
                    : 200;
    const url = `https://api.genome.ucsc.edu/getData/track?genome=hg38&track=ncbiRefSeqCurated&chrom=${chrom}&start=${fetchS}&end=${fetchE}&maxItemsOutput=${maxItems}`;
    this.http.get<any>(url).subscribe({
      next: res => {
        if (this.genesLoadingKey !== key) return; // superseded by newer request
        const genes = (res['ncbiRefSeqCurated'] ?? res['ncbiRefSeq'] ?? []) as any[];
        this.genesData = genes;
        this.genesCovChrom = chrom;
        // Determine actual coverage:
        // - if UCSC truncated the result (returned == limit), genes only cover up to the
        //   last returned gene's end — beyond that there may be more genes we didn't get
        // - if result was NOT truncated, the entire fetch window is covered (rest is gene desert)
        const wasTruncated = genes.length >= maxItems;
        if (wasTruncated && genes.length > 0) {
          const lastEnd = genes.reduce((m: number, g: any) =>
            Math.max(m, g.txEnd ?? g.chromEnd ?? fetchE), 0);
          this.genesCovStart = fetchS;
          this.genesCovEnd   = lastEnd;
        } else {
          this.genesCovStart = fetchS;
          this.genesCovEnd   = fetchE;
        }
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
      this.viewStart  = parsed.start;
      this.viewEnd    = parsed.end;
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
    const bands = this.cytobandCache.get(this.chromLocal);
    if (!bands?.length) return;
    const chrLen = bands.reduce((m: number, b: any) => Math.max(m, b.chromEnd ?? b.end ?? 0), 0);
    if (!chrLen) return;
    this.viewStart = 0;
    this.viewEnd   = chrLen;
    this.syncLocus();
    this.lastInteractionMs = Date.now();
    this.emitImmediate();
  }

  toggleGenes(): void {
    this.showGenes = !this.showGenes;
    if (this.showGenes) {
      this.loadGenes(this.chromLocal, Math.round(this.viewStart), Math.round(this.viewEnd));
    } else {
      this.genesData       = [];
      this.genesLoadingKey = '';
      this.genesCovChrom   = '';
      this.draw();
    }
  }

  zoomIn(): void {
    const mid  = (this.viewStart + this.viewEnd) / 2;
    const half = (this.viewEnd - this.viewStart) / 4;
    this.viewStart = Math.max(0, mid - half);
    this.viewEnd   = mid + half;
    this.syncLocus();
    this.lastInteractionMs = Date.now();
    this.emitImmediate();
  }

  zoomOut(): void {
    const mid  = (this.viewStart + this.viewEnd) / 2;
    const half = this.viewEnd - this.viewStart;
    this.viewStart = Math.max(0, mid - half);
    this.viewEnd   = mid + half;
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
    if (this.showGenes) {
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
      if (this.showGenes) {
        this.loadGenes(this.chromLocal, Math.round(this.viewStart), Math.round(this.viewEnd));
      }
    }, 100);
  }

  // ── Draw ──────────────────────────────────────────────────────────────────

  private draw(): void {
    const el = this.chartRef?.nativeElement;
    if (!el) return;

    el.innerHTML = '';
    d3.select(document).on('mousemove.gb', null).on('mouseup.gb', null);

    const cytobands = this.cytobandCache.get(this.chromLocal) ?? [];
    const hasCyto   = cytobands.length > 0;

    const trackH  = 36;
    const labelW  = 160;
    const cytOff  = hasCyto ? CYT_H + 4 : 0;  // vertical offset for annotation tracks
    const nTracks = this.tracks.length;
    const innerH  = cytOff + Math.max(1, nTracks) * trackH;

    const margin = {
      top:    IDEO_H + 10,
      right:  8,
      bottom: 36 + (this.showGenes ? GENE_H + 12 : 0),
      left:   labelW,
    };

    const containerW = el.clientWidth || 900;
    this.innerW  = containerW - margin.left - margin.right;
    const totalH = innerH + margin.top + margin.bottom;

    const xScale = d3.scaleLinear()
      .domain([this.viewStart, this.viewEnd])
      .range([0, this.innerW]);

    const svg = d3.select(el)
      .append('svg')
      .attr('width', containerW)
      .attr('height', totalH)
      .style('display', 'block')
      .style('cursor', 'grab')
      .style('user-select', 'none');

    // Single clip path for the inner annotation area (tracks + cytoband row)
    const defs = svg.append('defs');
    defs.append('clipPath').attr('id', 'gb-clip')
      .append('rect').attr('width', this.innerW).attr('height', innerH);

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
      if (this.showGenes) {
        if (this.genesData.length) this.drawGenes(g, svg, xScale, innerH, margin);
        else this.drawGenesPlaceholder(g, svg, xScale, innerH, margin);
      }
      return;
    }

    // ── Tooltip ──────────────────────────────────────────────────────────────
    const tooltip = d3.select(el)
      .append('div').attr('class', 'gb-tooltip')
      .style('display', 'none');

    // ── Annotation tracks ────────────────────────────────────────────────────
    this.tracks.forEach((track, ti) => {
      const y = cytOff + ti * trackH;
      const trackData = this.data.filter(d => d.AtlasID === track.atlasId);

      g.append('rect')
        .attr('x', 0).attr('y', y)
        .attr('width', this.innerW).attr('height', trackH)
        .attr('fill', ti % 2 === 0 ? 'rgba(255,255,255,0.018)' : 'transparent');

      svg.append('text')
        .attr('x', margin.left - 6)
        .attr('y', margin.top + y + trackH / 2 + 4)
        .attr('text-anchor', 'end')
        .attr('fill', '#94a3b8')
        .attr('font-size', 10)
        .attr('font-family', 'Inter, system-ui, sans-serif')
        .text(track.label.length > 22 ? track.label.slice(0, 20) + '…' : track.label);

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
          const rect = el.getBoundingClientRect();
          tooltip.style('left', `${event.clientX - rect.left + 14}px`)
                 .style('top',  `${event.clientY - rect.top - 10}px`);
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

    this.drawAxis(g, xScale, innerH);

    // ── Gene track ───────────────────────────────────────────────────────────
    if (this.showGenes) {
      if (this.genesData.length) {
        this.drawGenes(g, svg, xScale, innerH, margin);
      } else {
        this.drawGenesPlaceholder(g, svg, xScale, innerH, margin);
      }
    }

    this.attachWheelDrag(svg, g, xScale);
  }

  // ── Pill ideogram ─────────────────────────────────────────────────────────

  private drawIdeogram(
    svg:    d3.Selection<SVGSVGElement, unknown, null, undefined>,
    defs:   d3.Selection<SVGDefsElement, unknown, null, undefined>,
    margin: { top: number; left: number },
    innerW: number,
    cytobands: any[],
  ): void {
    const chrLen = cytobands.reduce((m: number, b: any) => Math.max(m, b.chromEnd ?? b.end ?? 0), 0);
    if (!chrLen) return;

    const ideoScale = d3.scaleLinear().domain([0, chrLen]).range([0, innerW]);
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
    g:         d3.Selection<SVGGElement, unknown, null, undefined>,
    svg:       d3.Selection<SVGSVGElement, unknown, null, undefined>,
    xScale:    d3.ScaleLinear<number, number>,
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
    g:      d3.Selection<SVGGElement, unknown, null, undefined>,
    svg:    d3.Selection<SVGSVGElement, unknown, null, undefined>,
    xScale: d3.ScaleLinear<number, number>,
    innerH: number,
    margin: { top: number; left: number },
  ): void {
    const yOff = innerH + 36 + 6;
    const span = this.viewEnd - this.viewStart;
    const msg  = span > 50_000_000 ? 'Zoom in < 50 Mb to load gene annotations' : 'Loading genes…';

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
    g:      d3.Selection<SVGGElement, unknown, null, undefined>,
    svg:    d3.Selection<SVGSVGElement, unknown, null, undefined>,
    xScale: d3.ScaleLinear<number, number>,
    innerH: number,
    margin: { top: number; left: number },
  ): void {
    const yOff  = innerH + 36 + 6;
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

    const visible = this.genesData
      .filter((gene: any) => {
        const s = gene.txStart ?? gene.chromStart ?? 0;
        const e = gene.txEnd   ?? gene.chromEnd   ?? 0;
        return e >= this.viewStart && s <= this.viewEnd;
      })
      .slice(0, 80);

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

      // Gene name above/below the lane
      const name = gene.name2 ?? gene.geneName ?? gene.name ?? '';
      if (w > 20 && name) {
        const lx = Math.max(2, Math.min((x1 + x2) / 2, this.innerW - 2));
        const ly = isPlus ? ymid - Math.floor(barH / 2) - 3 : ymid + Math.floor(barH / 2) + 9;
        geneG.append('text')
          .attr('x', lx).attr('y', ly)
          .attr('text-anchor', 'middle')
          .attr('fill', '#94a3b8').attr('font-size', 8)
          .attr('font-family', 'Inter, system-ui, sans-serif')
          .text(name.length > 14 ? name.slice(0, 13) + '…' : name);
      }
    });
  }

  // ── Axis ──────────────────────────────────────────────────────────────────

  private drawAxis(
    g:      d3.Selection<SVGGElement, unknown, null, undefined>,
    xScale: d3.ScaleLinear<number, number>,
    innerH: number,
  ): void {
    const xAxis = d3.axisBottom(xScale)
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
    svg:    d3.Selection<SVGSVGElement, unknown, null, undefined>,
    g:      d3.Selection<SVGGElement, unknown, null, undefined>,
    xScale: d3.ScaleLinear<number, number>,
  ): void {
    const innerW = this.innerW;

    svg.on('wheel', (event: WheelEvent) => {
      event.preventDefault();
      const span    = this.viewEnd - this.viewStart;
      const factor  = event.deltaY > 0 ? 1.25 : 0.8;
      const [mx]    = d3.pointer(event, g.node());
      const ratio   = Math.max(0, Math.min(1, mx / innerW));
      const pivot   = this.viewStart + ratio * span;
      const newSpan = span * factor;
      this.viewStart = Math.max(0, pivot - ratio * newSpan);
      this.viewEnd   = this.viewStart + newSpan;
      this.syncLocus();
      this.scheduleEmit();
      this.draw();
    }, { passive: false });

    svg.on('mousedown', (event: MouseEvent) => {
      this.isDragging = true;
      this.dragStartX = event.clientX;
      this.dragStartS = this.viewStart;
      this.dragStartE = this.viewEnd;
      svg.style('cursor', 'grabbing');
    });

    d3.select(document)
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
        this.viewStart = Math.max(0, this.dragStartS - shift);
        this.viewEnd   = Math.max(this.viewStart + 1, this.dragStartE - shift);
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
              const scale  = d3.scaleLinear().domain([0, chrLen]).range([0, innerW]);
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
          this.emitImmediate();
        }
      });
  }
}
