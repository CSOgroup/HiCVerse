import { Component, OnInit, signal, computed, effect, inject } from '@angular/core';
import { Subscription } from 'rxjs';
import { MetadataService } from '../../services/metadata.service';
import { HttpClient, HttpParams } from '@angular/common/http';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { GenomeBrowserComponent, BrowserTrack, RegionChangeEvent, AnnBar } from '../../components/genome-browser/genome-browser';

const ANN_CATEGORIES: {
  id: string; label: string; color: string;
  resolutionRequired?: '10kbp' | '50kbp';
  tracks: { column: string; label: string; color: string; style?: 'bar' | 'line' }[];
}[] = [
  // One category. Repeats, gene-associated and methylation used to be three separate
  // pickers, which framed them as different kinds of thing — they are not. Every column
  // here is the same measurement: a per-bin density (or mean, for methylation) over the
  // browser's current bin grid. Presenting them as one "feature density" selector says
  // what is actually being plotted, rather than implying these are annotation tracks.
  //
  // ATAC/regulatory and the ABC enhancer columns are deliberately absent, not deleted:
  // the backend still serves them (see ANN_TRACK_COLUMNS in routers/bin_tables.py), so
  // re-adding an entry here is all that is needed to bring them back.
  { id: 'density', label: 'Feature density', color: '#60a5fa',
    tracks: [
      { column: 'Gene-Density',      label: 'Gene density',    color: '#60a5fa' },
      { column: 'Promoter-Density',  label: 'Promoters',       color: '#34d399' },
      { column: 'HouseKeep-Density', label: 'Housekeeping',    color: '#67e8f9' },
      { column: 'Exons-Density',     label: 'Exons',           color: '#a3e635' },
      { column: 'lncRNA-Density',    label: 'lncRNA',          color: '#c084fc' },
      { column: 'miRNA-Density',     label: 'miRNA',           color: '#e879f9' },
      { column: 'met_score',         label: 'Methylation',     color: '#f472b6', style: 'line' as const },
      { column: 'LINE-Density',      label: 'LINE',            color: '#94a3b8' },
      { column: 'SINE-Density',      label: 'SINE',            color: '#7dd3fc' },
      { column: 'LTR-Density',       label: 'LTR',             color: '#86efac' },
      { column: 'DNA-Density',       label: 'DNA transposons', color: '#fda4af' },
      { column: 'LINE_L1-Density',   label: 'L1',              color: '#a8a29e' },
      { column: 'SINE_Alu-Density',  label: 'Alu',             color: '#93c5fd' },
    ]},
];

type MetadataRow = {
  [key: string]: any;
  AtlasID: string;
  AtlasEntry: string;
  AtlasCellLineage: string;
  AtlasCellType: string;
  DiseaseType: string;
  CancerType: string;
  AtlasSampleType: string;
};

@Component({
  selector: 'app-igv-view',
  standalone: true,
  imports: [CommonModule, FormsModule, RouterLink, GenomeBrowserComponent],
  templateUrl: './igv-view.html',
  styleUrl: './igv-view.css',
})
export class IgvView implements OnInit {
    private metadataService = inject(MetadataService);
  readonly MAX_TRACKS = 10;

  // ── metadata ──────────────────────────────────────────────────────────────
  metadata      = signal<MetadataRow[]>([]);
  cellTypes     = signal<string[]>([]);
  cellLineages  = signal<string[]>([]);
  diseaseTypes  = signal<string[]>([]);
  cancerTypes   = signal<string[]>([]);
  sampleTypes   = signal<string[]>([]);
  metadataLoading = signal(false);
  metadataError   = signal('');

  // ── filters ───────────────────────────────────────────────────────────────
  atlasCellType = signal('');
  atlasCellLineage = signal('');
  diseaseType   = signal('');
  cancerType    = signal('');
  atlasSampleType = signal('');

  // ── track selection ───────────────────────────────────────────────────────
  selectedAtlasIds = signal<Set<string>>(new Set());
  loadedTracks     = signal<BrowserTrack[]>([]);

  // ── browser region ────────────────────────────────────────────────────────
  browserChrom = signal('chr6');
  browserStart = signal(0);
  browserEnd   = signal(171_115_067);

  readonly browserResolution = computed<'10kbp' | '50kbp'>(() =>
    (this.browserEnd() - this.browserStart()) <= 2_000_000 ? '10kbp' : '50kbp'
  );

  // ── browser data ──────────────────────────────────────────────────────────
  browserData    = signal<any[]>([]);
  browserLoading = signal(false);
  browserError   = signal('');

  // ── annotation bars ───────────────────────────────────────────────────────
  readonly annCategories   = ANN_CATEGORIES;
  selectedAnnColumns       = signal<Record<string, string>>({ density: '' });
  private _annBarMap       = signal<Partial<Record<string, AnnBar>>>({});
  annBars                  = computed<AnnBar[]>(() =>
    ANN_CATEGORIES.map(cat => this._annBarMap()[cat.id]).filter((b): b is AnnBar => !!b)
  );
  annLoadingCats           = signal<Set<string>>(new Set());
  annError                 = signal('');
  showPromoters            = signal(false);
  promoterBins             = signal<{ start: number; end: number; count: number; ids: string[] }[] | null>(null);
  promoterLoading          = signal(false);

  // ── computed ──────────────────────────────────────────────────────────────
  sampleSearch = signal('');
  matchingRows = computed(() => {
    const q = this.sampleSearch().trim().toLowerCase();
    return this.metadata().filter(row =>
      (!this.atlasCellType()    || row.AtlasCellType    === this.atlasCellType()) &&
      (!this.atlasCellLineage() || row.AtlasCellLineage === this.atlasCellLineage()) &&
      (!this.diseaseType()      || row.DiseaseType      === this.diseaseType()) &&
      (!this.cancerType()       || row.CancerType       === this.cancerType()) &&
      (!this.atlasSampleType()  || row.AtlasSampleType  === this.atlasSampleType()) &&
      (!q || row.AtlasID.toLowerCase().includes(q) || row.AtlasEntry.toLowerCase().includes(q))
    );
  });

  // The table showed all 1,040 rows at once, every one re-checked on each change; one page
  // of PAGE_SIZE is plenty to pick at most MAX_TRACKS samples from.
  readonly PAGE_SIZE = 25;
  page = signal(0);
  pageCount = computed(() => Math.max(1, Math.ceil(this.matchingRows().length / this.PAGE_SIZE)));
  pageRows = computed(() => {
    const p = Math.min(this.page(), this.pageCount() - 1);
    return this.matchingRows().slice(p * this.PAGE_SIZE, (p + 1) * this.PAGE_SIZE);
  });
  private resetPageOnFilter = effect(() => {
    this.matchingRows();
    this.page.set(0);
  }, { allowSignalWrites: true });
  trackByAtlasId = (_: number, row: MetadataRow) => row.AtlasID;

  // One request of each kind in flight: a newer region replaces an older request rather
  // than racing it (a late answer for the previous view used to overwrite the current one).
  private regionSub?: Subscription;
  private promoterSub?: Subscription;
  private annSubs = new Map<string, Subscription>();

  constructor(private http: HttpClient) {}

  ngOnInit(): void {
    this.loadMetadata();
  }

  // ── metadata ──────────────────────────────────────────────────────────────
  loadMetadata(): void {
    this.metadataLoading.set(true);
    this.metadataError.set('');

    this.metadataService.metadata$.subscribe({
      next: data => {
        const rows: MetadataRow[] = data.map(row => ({
          AtlasID:          row.AtlasID          ?? '',
          AtlasEntry:       row.AtlasEntry        ?? '',
          AtlasCellLineage: row.AtlasCellLineage  ?? '',
          AtlasCellType:    row.AtlasCellType     ?? '',
          DiseaseType:      row.DiseaseType       ?? '',
          CancerType:       row.CancerType        ?? '',
          AtlasSampleType:  row.AtlasSampleType   ?? '',
        }));
        this.metadata.set(rows);
        this.cellTypes.set(this.uniqueVals('AtlasCellType'));
        this.cellLineages.set(this.uniqueVals('AtlasCellLineage'));
        this.diseaseTypes.set(this.uniqueVals('DiseaseType'));
        this.cancerTypes.set(this.uniqueVals('CancerType'));
        this.sampleTypes.set(this.uniqueVals('AtlasSampleType'));
        this.metadataLoading.set(false);
      },
      error: err => {
        console.error(err);
        this.metadataError.set('Failed to load metadata.');
        this.metadataLoading.set(false);
      },
    });
  }

  private uniqueVals(field: keyof MetadataRow): string[] {
    return [...new Set(
      this.metadata().map(r => r[field])
        .filter((v): v is string => typeof v === 'string' && v.trim().length > 0)
    )].sort();
  }

  // ── sample selection ──────────────────────────────────────────────────────
  isSampleSelected(row: MetadataRow): boolean {
    return this.selectedAtlasIds().has(row.AtlasID);
  }

  toggleSample(row: MetadataRow, checked: boolean): void {
    this.selectedAtlasIds.update(ids => {
      const next = new Set(ids);
      if (checked) {
        if (next.size < this.MAX_TRACKS) next.add(row.AtlasID);
      } else {
        next.delete(row.AtlasID);
      }
      return next;
    });
  }

  loadSelectedSamples(): void {
    this.browserError.set('');
    const existingIds = new Set(this.loadedTracks().map(t => t.atlasId));
    const toAdd = this.metadata()
      .filter(row => this.selectedAtlasIds().has(row.AtlasID) && !existingIds.has(row.AtlasID))
      .map(row => ({
        atlasId: row.AtlasID,
        label: this.buildLabel(row),
        meta: {
          atlasEntry:  row.AtlasEntry       ?? '',
          cellType:    row.AtlasCellType     ?? '',
          lineage:     row.AtlasCellLineage  ?? '',
          disease:     row.DiseaseType       ?? '',
          cancer:      row.CancerType        ?? '',
          sampleType:  row.AtlasSampleType   ?? '',
        },
      }));

    if (!toAdd.length) {
      this.browserError.set('All selected samples are already loaded.');
      return;
    }

    this.loadedTracks.update(tracks => [...tracks, ...toAdd]);
    this.queryRegion();
  }

  private buildLabel(row: MetadataRow): string {
    const parts = (row.AtlasEntry ?? '').split('_');
    return parts.slice(0, 2).join('_');
  }

  removeTrackByAtlasId(atlasId: string): void {
    const index = this.loadedTracks().findIndex(t => t.atlasId === atlasId);
    if (index >= 0) this.removeTrack(index);
  }

  removeTrack(index: number): void {
    const track = this.loadedTracks()[index];
    this.loadedTracks.update(items => items.filter((_, i) => i !== index));
    this.selectedAtlasIds.update(ids => {
      const next = new Set(ids);
      next.delete(track.atlasId);
      return next;
    });
    this.browserData.update(rows => rows.filter(r => r.AtlasID !== track.atlasId));
  }

  clearTracks(): void {
    this.loadedTracks.set([]);
    this.selectedAtlasIds.set(new Set());
    this.browserData.set([]);
    this.browserError.set('');
    this.promoterBins.set(null);
    this.showPromoters.set(false);
  }

  resetFilters(): void {
    this.atlasCellType.set('');
    this.atlasCellLineage.set('');
    this.diseaseType.set('');
    this.cancerType.set('');
    this.atlasSampleType.set('');
  }

  // ── region query ──────────────────────────────────────────────────────────
  onRegionChange(evt: RegionChangeEvent): void {
    this.browserChrom.set(evt.chrom);
    this.browserStart.set(evt.start);
    this.browserEnd.set(evt.end);
    this.queryRegion();
    this.loadAllAnnTracks();
    if (this.showPromoters()) this.loadPromoterBins();
  }

  togglePromoters(): void {
    this.showPromoters.update(v => !v);
    if (this.showPromoters()) this.loadPromoterBins();
    else this.promoterBins.set(null);
  }

  loadPromoterBins(): void {
    const res = this.browserResolution();
    this.promoterLoading.set(true);
    this.promoterSub?.unsubscribe();
    const params = new HttpParams()
      .set('chrom', this.browserChrom())
      .set('start', String(this.browserStart()))
      .set('end',   String(this.browserEnd()));
    this.promoterSub = this.http.get<{ start: number; end: number; count: number; ids: string[] }[]>(
      `/api/v1/bins/annotations/${res}/promoters`, { params }
    ).subscribe({
      next: bins => { this.promoterBins.set(bins); this.promoterLoading.set(false); },
      error: () => { this.promoterBins.set(null); this.promoterLoading.set(false); },
    });
  }

  onCategoryChange(catId: string, column: string): void {
    this.selectedAnnColumns.update(m => ({ ...m, [catId]: column }));
    this.annError.set('');
    if (!column) {
      this._annBarMap.update(m => { const n = { ...m }; delete n[catId]; return n; });
    } else {
      this.loadCategoryTrack(catId, column);
    }
  }

  private loadCategoryTrack(catId: string, column: string): void {
    if (!column) return;
    const cat = ANN_CATEGORIES.find(c => c.id === catId);
    const trackMeta = cat?.tracks.find(t => t.column === column);
    if (!trackMeta) return;

    const res = this.browserResolution();
    this.annLoadingCats.update(s => { const n = new Set(s); n.add(catId); return n; });
    this.annError.set('');

    const params = new HttpParams()
      .set('chrom',  this.browserChrom())
      .set('start',  String(this.browserStart()))
      .set('end',    String(this.browserEnd()))
      .set('column', column);

    this.annSubs.get(catId)?.unsubscribe();
    this.annSubs.set(catId, this.http.get<{ start: number; end: number; value: number }[]>(
      `/api/v1/bins/annotations/${res}/region`, { params }
    ).subscribe({
      next: values => {
        this.annLoadingCats.update(s => { const n = new Set(s); n.delete(catId); return n; });
        this._annBarMap.update(m => ({
          ...m,
          [catId]: { label: trackMeta.label, color: trackMeta.color, style: trackMeta.style, values },
        }));
      },
      error: err => {
        this.annLoadingCats.update(s => { const n = new Set(s); n.delete(catId); return n; });
        const status = err?.status;
        if (status === 404) {
          this.annError.set(`Annotation table not found for resolution ${res}. Check that ann_bins_${res}.parquet exists.`);
        } else if (status === 0) {
          this.annError.set('Cannot reach backend (is it running?)');
        } else {
          this.annError.set(err?.error?.detail ?? `Annotation load failed (HTTP ${status})`);
        }
      },
    }));
  }

  loadAllAnnTracks(): void {
    const res = this.browserResolution();
    for (const cat of ANN_CATEGORIES) {
      if (cat.resolutionRequired && cat.resolutionRequired !== res) {
        // clear bars for resolution-incompatible categories silently
        this._annBarMap.update(m => { const n = { ...m }; delete n[cat.id]; return n; });
        continue;
      }
      const col = this.selectedAnnColumns()[cat.id];
      if (col) this.loadCategoryTrack(cat.id, col);
    }
  }

  queryRegion(): void {
    const tracks = this.loadedTracks();
    if (!tracks.length) return;

    this.browserLoading.set(true);
    this.browserError.set('');

    let params = new HttpParams()
      .set('chrom',      this.browserChrom())
      .set('start',      String(this.browserStart()))
      .set('end',        String(this.browserEnd()))
      .set('resolution', this.browserResolution())
      .set('format',     'long');

    for (const t of tracks) {
      params = params.append('samples', t.atlasId);
    }

    this.regionSub?.unsubscribe();
    this.regionSub = this.http.get<any[]>('/api/v1/compartments/region', { params }).subscribe({
      next: data => {
        this.browserData.set(data);
        this.browserLoading.set(false);
      },
      error: err => {
        this.browserError.set(err?.error?.detail ?? 'Failed to load subcompartment data.');
        this.browserLoading.set(false);
      },
    });
  }
}
