import {
  Component,
  Input,
  OnChanges,
  AfterViewInit,
  OnDestroy,
  ViewChild,
  ElementRef,
  inject,
  signal,
  effect,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import * as d3 from 'd3';
import { HiglassApiService, TilesetInfo, TileData } from '../../services/higlass-api.service';
import { ThemeService, ColorRamp } from '../../services/theme.service';

const BINS = 256;
const MAX_TILES_PER_AXIS = 8;

@Component({
  selector: 'app-hic-matrix',
  standalone: true,
  imports: [CommonModule],
  templateUrl: './hic-matrix.html',
  styleUrl: './hic-matrix.css',
})
export class HicMatrixComponent implements AfterViewInit, OnChanges, OnDestroy {
  @Input() uuid = '';

  @ViewChild('container') containerRef!: ElementRef<HTMLDivElement>;
  @ViewChild('canvas')    canvasRef!:    ElementRef<HTMLCanvasElement>;

  private api   = inject(HiglassApiService);
  private theme = inject(ThemeService);

  loading      = signal(true);
  error        = signal('');
  tilesLoading = signal(false);

  private info: TilesetInfo | null = null;
  private transform = d3.zoomIdentity;
  private zoom!: d3.ZoomBehavior<HTMLCanvasElement, unknown>;
  private resizeObs?: ResizeObserver;

  // tile bitmap cache keyed by "uuid.z.x.y"
  private bmpCache  = new Map<string, ImageBitmap>();
  private pending   = new Set<string>();
  private failed    = new Set<string>();

  // reusable offscreen canvas for pixel encoding
  private offscreen = document.createElement('canvas');
  private offCtx!: CanvasRenderingContext2D;

  // base linear scales (genome → canvas pixels at k=1)
  private scaleX = d3.scaleLinear();
  private scaleY = d3.scaleLinear();

  constructor() {
    // Re-render when theme changes — bitmaps encode color so must be rebuilt
    effect(() => {
      this.theme.theme();
      this.clearBitmaps();
      this.render();
    });
  }

  ngAfterViewInit() {
    this.offscreen.width  = BINS;
    this.offscreen.height = BINS;
    this.offCtx = this.offscreen.getContext('2d')!;

    this.resizeObs = new ResizeObserver(() => this.onResize());
    this.resizeObs.observe(this.containerRef.nativeElement);

    if (this.uuid) this.load();
  }

  ngOnChanges() {
    // uuid changed while already mounted
    if (this.offCtx && this.uuid) {
      this.clearBitmaps();
      this.info = null;
      this.transform = d3.zoomIdentity;
      this.load();
    }
  }

  ngOnDestroy() {
    this.resizeObs?.disconnect();
    this.clearBitmaps();
  }

  // ── loading ────────────────────────────────────────────────────────────────

  private load() {
    if (!this.uuid) return;
    this.loading.set(true);
    this.error.set('');

    this.api.getTilesetInfo(this.uuid).subscribe({
      next: info => {
        this.info = info;
        this.loading.set(false);
        const size = info.max_pos[0] ?? info.max_width;
        this.scaleX.domain([0, size]);
        this.scaleY.domain([0, size]);
        this.updateScaleRanges();
        this.setupZoom(size);
        this.render();
      },
      error: err => {
        this.error.set(`Cannot load tileset: ${err.message ?? err}`);
        this.loading.set(false);
      },
    });
  }

  private updateScaleRanges() {
    if (!this.canvasRef) return;
    const { width, height } = this.canvasRef.nativeElement;
    this.scaleX.range([0, width]);
    this.scaleY.range([0, height]);
  }

  private onResize() {
    const el  = this.containerRef.nativeElement;
    const cvs = this.canvasRef.nativeElement;
    cvs.width  = el.clientWidth;
    cvs.height = el.clientHeight;
    this.updateScaleRanges();
    this.render();
  }

  // ── zoom ───────────────────────────────────────────────────────────────────

  private setupZoom(genomeSize: number) {
    const cvs = this.canvasRef.nativeElement;
    const info = this.info!;
    const maxK = Math.pow(2, info.max_zoom ?? info.resolutions.length);

    this.zoom = d3.zoom<HTMLCanvasElement, unknown>()
      .scaleExtent([1, maxK])
      .translateExtent([[0, 0], [cvs.width, cvs.height]])
      .on('zoom', event => {
        this.transform = event.transform;
        this.render();
      });

    d3.select(cvs).call(this.zoom).on('dblclick.zoom', null);
  }

  // ── tile math ──────────────────────────────────────────────────────────────

  private visibleDomain() {
    const cvs = this.canvasRef.nativeElement;
    const t   = this.transform;
    return {
      x0: this.scaleX.invert((0         - t.x) / t.k),
      x1: this.scaleX.invert((cvs.width - t.x) / t.k),
      y0: this.scaleY.invert((0          - t.y) / t.k),
      y1: this.scaleY.invert((cvs.height - t.y) / t.k),
    };
  }

  private zoomLevel(domainWidth: number): number {
    if (!this.info) return 0;
    const cvs = this.canvasRef.nativeElement;
    const sorted = [...this.info.resolutions].sort((a, b) => b - a); // coarsest first
    const bpp = sorted.map(r => (domainWidth / r) / cvs.width);     // bins per pixel
    const ok  = bpp.filter(b => b < 1);
    if (!ok.length) return 0;
    return Math.min(bpp.indexOf(ok[ok.length - 1]), sorted.length - 1);
  }

  private tileWidth(z: number): number {
    const sorted = [...this.info!.resolutions].sort((a, b) => b - a);
    return sorted[z] * BINS;  // bp/bin × 256 bins = bp per tile
  }

  private visibleTileRange(z: number, start: number, end: number): number[] {
    const tw  = this.tileWidth(z);
    const t0  = Math.max(0, Math.floor(start / tw));
    const t1  = Math.min(Math.ceil(end / tw), t0 + MAX_TILES_PER_AXIS - 1);
    const out = [];
    for (let i = t0; i <= t1; i++) out.push(i);
    return out;
  }

  // ── render ─────────────────────────────────────────────────────────────────

  private render() {
    if (!this.info || !this.canvasRef) return;

    const cvs  = this.canvasRef.nativeElement;
    const ctx  = cvs.getContext('2d');
    if (!ctx) return;

    const ramp = this.theme.colorRamp();
    const bg   = ramp[0];
    ctx.fillStyle = `rgb(${bg[0]},${bg[1]},${bg[2]})`;
    ctx.fillRect(0, 0, cvs.width, cvs.height);

    const { x0, x1, y0, y1 } = this.visibleDomain();
    const z  = this.zoomLevel(Math.max(x1 - x0, y1 - y0));
    const tw = this.tileWidth(z);
    const t  = this.transform;

    // pixel size of one tile at current zoom
    const tpx = t.k * this.scaleX(tw);  // scaleX(0)=0, so scaleX(tw)=tw*width/genomeSize

    const xTiles = this.visibleTileRange(z, x0, x1);
    const yTiles = this.visibleTileRange(z, y0, y1);
    const missing: string[] = [];

    for (const tx of xTiles) {
      for (const ty of yTiles) {
        const key = `${this.uuid}.${z}.${tx}.${ty}`;
        const bmp = this.bmpCache.get(key);
        if (this.failed.has(key)) continue;
        if (bmp) {
          const px = t.x + t.k * this.scaleX(tx * tw);
          const py = t.y + t.k * this.scaleY(ty * tw);
          ctx.drawImage(bmp, px, py, tpx, tpx);
        } else if (!this.pending.has(key)) {
          missing.push(`${z}.${tx}.${ty}`);
        }
      }
    }

    if (missing.length === 0) return;

    missing.forEach(id => this.pending.add(`${this.uuid}.${id}`));
    this.tilesLoading.set(true);

    this.api.getTiles(this.uuid, missing).subscribe({
      next: tiles => {
        const rampNow = this.theme.colorRamp();
        const promises = Object.entries(tiles).map(([key, tile]) =>
          this.tileToImageBitmap(tile, rampNow).then(bmp => {
            this.pending.delete(key);
            this.bmpCache.set(key, bmp);
          }).catch(err => {
            this.pending.delete(key);
            this.failed.add(key);
            console.error('tile decode failed', key, err);
          })
        );
        Promise.all(promises).then(() => {
          this.tilesLoading.set(this.pending.size > 0);
          this.render();
        });
      },
      error: err => {
        this.tilesLoading.set(false);
        this.error.set(`Tile fetch failed: ${err.message ?? err}`);
      },
    });
  }

  private async tileToImageBitmap(tile: TileData, ramp: ColorRamp): Promise<ImageBitmap> {
    const img  = this.offCtx.createImageData(BINS, BINS);
    const data = img.data;
    const { dense, min_value, max_value } = tile;

    const logMin = Math.log1p(Math.max(0, min_value));
    const logMax = Math.log1p(Math.max(0, max_value));
    const range  = logMax - logMin || 1;

    for (let i = 0; i < dense.length; i++) {
      const v = Number.isFinite(dense[i]) ? Math.max(0, dense[i]) : 0;
      const t = Math.max(0, Math.min(1, (Math.log1p(v) - logMin) / range));
      const [r, g, b] = lerpRamp(ramp, t);
      const p = i * 4;
      data[p]     = r;
      data[p + 1] = g;
      data[p + 2] = b;
      data[p + 3] = 255;
    }

    return createImageBitmap(img);
  }

  private clearBitmaps() {
    for (const bmp of this.bmpCache.values()) bmp.close();
    this.bmpCache.clear();
    this.pending.clear();
    this.failed.clear();
  }
}

function lerpRamp(ramp: ColorRamp, t: number): [number, number, number] {
  const n = ramp.length - 1;
  const i = Math.min(Math.floor(t * n), n - 1);
  const f = t * n - i;
  const a = ramp[i], b = ramp[i + 1];
  return [
    Math.round(a[0] + (b[0] - a[0]) * f),
    Math.round(a[1] + (b[1] - a[1]) * f),
    Math.round(a[2] + (b[2] - a[2]) * f),
  ];
}
