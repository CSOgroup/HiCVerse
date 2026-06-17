import { Component, OnInit, signal, computed } from '@angular/core';
import { HttpClient, HttpParams } from '@angular/common/http';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';

import { GenomeBrowserComponent, BrowserTrack, RegionChangeEvent } from '../../components/genome-browser/genome-browser';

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
  imports: [CommonModule, FormsModule, GenomeBrowserComponent],
  templateUrl: './igv-view.html',
  styleUrl: './igv-view.css',
})
export class IgvView implements OnInit {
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

  private get browserResolution(): '10kbp' | '50kbp' {
    return (this.browserEnd() - this.browserStart()) <= 2_000_000 ? '10kbp' : '50kbp';
  }

  // ── browser data ──────────────────────────────────────────────────────────
  browserData    = signal<any[]>([]);
  browserLoading = signal(false);
  browserError   = signal('');

  // ── computed ──────────────────────────────────────────────────────────────
  matchingRows = computed(() =>
    this.metadata().filter(row =>
      (!this.atlasCellType()    || row.AtlasCellType    === this.atlasCellType()) &&
      (!this.atlasCellLineage() || row.AtlasCellLineage === this.atlasCellLineage()) &&
      (!this.diseaseType()      || row.DiseaseType      === this.diseaseType()) &&
      (!this.cancerType()       || row.CancerType       === this.cancerType()) &&
      (!this.atlasSampleType()  || row.AtlasSampleType  === this.atlasSampleType())
    )
  );

  constructor(private http: HttpClient) {}

  ngOnInit(): void {
    this.loadMetadata();
  }

  // ── metadata ──────────────────────────────────────────────────────────────
  loadMetadata(): void {
    this.metadataLoading.set(true);
    this.metadataError.set('');

    this.http.get<any[]>('/api/v1/metadata').subscribe({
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
      }));

    if (!toAdd.length) {
      this.browserError.set('All selected samples are already loaded.');
      return;
    }

    this.loadedTracks.update(tracks => [...tracks, ...toAdd]);
    this.queryRegion();
  }

  private buildLabel(row: MetadataRow): string {
    return [row.AtlasID, row.AtlasEntry, row.AtlasCellType, row.DiseaseType]
      .filter(Boolean).join(' · ');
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
      .set('resolution', this.browserResolution)
      .set('format',     'long');

    for (const t of tracks) {
      params = params.append('samples', t.atlasId);
    }

    this.http.get<any[]>('/api/v1/compartments/region', { params }).subscribe({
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
