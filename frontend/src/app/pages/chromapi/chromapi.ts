import { CommonModule } from '@angular/common';
import { Component, OnInit, OnDestroy, ChangeDetectorRef, signal, computed, linkedSignal, inject } from '@angular/core';
import { MetadataService } from '../../services/metadata.service';
import { SiteConfigService } from '../../services/site-config.service';
import { EmbargoBannerComponent } from '../../components/shared/embargo-banner';
import { RegionAnnotationComponent } from '../../components/region-annotation/region-annotation';
import { CoordUnit, COORD_UNITS, DEFAULT_COORD_UNIT, toBp, fromBp, stepFor }
  from '../../components/shared/coord-units';
import { QUERY_CHROMOSOMES } from '../../components/shared/genome';
import { FormsModule } from '@angular/forms';
import { HttpClient, HttpClientModule } from '@angular/common/http';

type PixelExportResult = {
  job_id: string;
  mode: string;
  chrom: string;
  resolution: string;
  n_rows: number;
  n_samples: number;
  file: string;
  download_url: string;
};

type LoopStartResponse = {
  job_id: string;
  status: string;
  n_samples?: number;
};

type LoopStatusResponse = {
  job_id: string;
  status: string;
  result?: PixelExportResult;
  error?: string;
};

type ValueColumn = 'raw_count' | 'balanced' | 'oe';

type ChromosomeExportRequest = {
  chrom: string;
  resolution: string;
  atlas_ids: string[];
  values: ValueColumn[];
  resolve_loci?: boolean;
};


type ChromosomeExportResponse = {
  export_id: string;
  status: string;
  n_rows: number;
  n_samples: number;
  file_name: string;
  download_url: string;
};

type ChromosomeExportStartResponse = {
  task_id: string;
  status: string;
};

type ChromosomeExportStatusResponse = {
  task_id: string;
  status: string;
  result?: ChromosomeExportResponse;
  error?: string;
};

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

// Authoritative export sample caps, fetched from the backend (/exports/limits) so the
// UI never diverges from what the API enforces.
type ExportLimits = {
  chromosome: Record<string, number>;    // { "10kbp": 50, "50kbp": 250, "100kbp": 794 }
  pixel_export: Record<string, number>;  // per-resolution caps (100kbp lenient)
};

@Component({
  selector: 'app-chromapi',
  standalone: true,
  imports: [CommonModule, FormsModule, HttpClientModule, EmbargoBannerComponent, RegionAnnotationComponent],
  templateUrl: './chromapi.html',
    styleUrl: './chromapi.css',
})

export class ChromapiComponent implements OnDestroy {
    private metadataService = inject(MetadataService);
    /** Bulk exports can be held back until publication (EXPORTS_EMBARGO); off by default. */
    readonly site = inject(SiteConfigService);
    // Which tool is open. null = show the gallery.
    activeTool = signal<'export' | 'loops' | 'regions' | null>(null);

    readonly TOOLS: { key: 'export' | 'loops' | 'regions'; title: string; description: string }[] = [
      {
        key: 'export',
        title: 'Chromosome Export',
        description: 'Export contacts for a given chromosome.',
      },
      {
        key: 'loops',
        title: 'Pixel export',
        description: 'Extract contacts for given pixels (e.g. loop anchors).',
      },
      {
        key: 'regions',
        title: 'Your regions',
        description: 'Annotate a BED file against the compartments and TADs of every map.',
      },
    ];

    /** A tool that is announced but not live on this deployment (REGIONS_ENABLED off). */
    isSoon(key: 'export' | 'loops' | 'regions'): boolean {
      return key === 'regions' && !this.site.regionsEnabled();
    }

    openTool(tool: 'export' | 'loops' | 'regions') {
      if (this.isSoon(tool)) return;
      this.activeTool.set(tool);
    }

    closeTool() {
      this.activeTool.set(null);
    }

    // pixel-export state
  selectedFile: File | null = null;
  chrom = 'chr1';
  readonly CHROMOSOMES = QUERY_CHROMOSOMES;
  resolution = '100kbp';            // chromosome export resolution
  pixelResolution = '10kbp';        // pixel export resolution (independent of chromosome)
  // Pixel export input mode: a genomic region, or an uploaded BEDPE loop list.
  pixelMode: 'region' | 'loops' = 'region';
  regionStart: number | null = null;
  regionEnd: number | null = null;

  // Coordinate entry unit. regionStart/regionEnd stay in bp — this only changes what
  // the user types and sees, so the export request is unaffected.
  readonly COORD_UNITS = COORD_UNITS;
  coordUnit: CoordUnit = DEFAULT_COORD_UNIT;

  get coordStep(): number { return stepFor(this.coordUnit); }

  get regionStartDisplay(): number | null { return fromBp(this.regionStart, this.coordUnit); }
  set regionStartDisplay(v: number | null) { this.regionStart = toBp(v, this.coordUnit); }

  get regionEndDisplay(): number | null { return fromBp(this.regionEnd, this.coordUnit); }
  set regionEndDisplay(v: number | null) { this.regionEnd = toBp(v, this.coordUnit); }

  // chromosome export state
  isSubmitting = false;
  errorMessage = '';
  response: PixelExportResult | null = null;
  exportResponse: ChromosomeExportResponse | null = null;

  isExporting = false;
  exportError = '';

  exportTaskId = '';
  exportStatus = '';
  /** One timer per tool: they used to share one, so starting a chromosome export silently
   *  stopped polling a running pixel/loop export (its status then stayed 'queued' forever). */
  private loopTimer: ReturnType<typeof setInterval> | null = null;
  private exportTimer: ReturnType<typeof setInterval> | null = null;
  /** Give up polling after this long: Celery reports a lost task id as 'pending' forever. */
  private static readonly POLL_LIMIT_MS = 30 * 60 * 1000;

  // pixel-export (loop annotation) job state
  loopJobId = '';
  loopStatus = '';

  sampleText = '';
    selectedValues = 'oe';

    // Fallback until /exports/limits loads; the effective cap is currentSampleLimit().
    MAX_EXPORT_SAMPLES = 200;
    exportLimits = signal<ExportLimits | null>(null);

    metadata = signal<MetadataRow[]>([]);
    selectedAtlasIds = signal<Set<string>>(new Set());

    atlasId = signal('');
    atlasCellType = signal('');
    atlasCellLineage = signal('');
    diseaseType = signal('');
    cancerType = signal('');
    atlasSampleType = signal('');

    atlasIds = signal<string[]>([]);
    cellTypes = signal<string[]>([]);
    cellLineages = signal<string[]>([]);
    diseaseTypes = signal<string[]>([]);
    cancerTypes = signal<string[]>([]);
    sampleTypes = signal<string[]>([]);

    metadataLoading = signal(false);
    metadataError = signal('');

    constructor(private http: HttpClient,
		private cdr: ChangeDetectorRef) {}
    ngOnInit(): void {
	this.loadMetadataOptions();
	this.loadExportLimits();
    }

    loadExportLimits(): void {
	this.http.get<ExportLimits>('/api/v1/exports/limits').subscribe({
	    next: (l) => { this.exportLimits.set(l); this.cdr.detectChanges(); },
	    error: () => { /* keep the MAX_EXPORT_SAMPLES fallback */ },
	});
    }

    // Effective sample cap for the active tool + selected resolution, from the backend.
    currentSampleLimit(): number {
	const lim = this.exportLimits();
	if (!lim) return this.MAX_EXPORT_SAMPLES;
	if (this.activeTool() === 'loops') {
	    // loops-mode is 10kbp-only; region-mode uses the selected pixel resolution.
	    const res = this.pixelMode === 'loops' ? '10kbp' : this.pixelResolution;
	    return lim.pixel_export[res] ?? this.MAX_EXPORT_SAMPLES;
	}
	return lim.chromosome[this.resolution] ?? this.MAX_EXPORT_SAMPLES;
    }

    overSampleLimit(): boolean {
	return this.selectedAtlasIds().size > this.currentSampleLimit();
    }
    // Metadata loading and filtering logic 

    loadMetadataOptions(): void {
	this.metadataLoading.set(true);
	this.metadataError.set('');

	this.metadataService.metadata$.subscribe({
	    next: data => {
		const rows: MetadataRow[] = data.map(row => ({
		    AtlasID: row.AtlasID ?? '',
		    AtlasEntry: row.AtlasEntry ?? '',
		    AtlasCellLineage: row.AtlasCellLineage ?? '',
		    AtlasCellType: row.AtlasCellType ?? '',
		    DiseaseType: row.DiseaseType ?? '',
		    CancerType: row.CancerType ?? '',
		    AtlasSampleType: row.AtlasSampleType ?? '',
		}));

		this.metadata.set(rows);

		this.atlasIds.set(this.uniqueValues('AtlasID'));
		this.cellTypes.set(this.uniqueValues('AtlasCellType'));
		this.cellLineages.set(this.uniqueValues('AtlasCellLineage'));
		this.diseaseTypes.set(this.uniqueValues('DiseaseType'));
		this.cancerTypes.set(this.uniqueValues('CancerType'));
		this.sampleTypes.set(this.uniqueValues('AtlasSampleType'));

		this.metadataLoading.set(false);
	    },

	    error: err => {
		console.error(err);
		this.metadataError.set('Failed to load metadata options.');
		this.metadataLoading.set(false);
	    }
	});
    }

    uniqueValues(field: keyof MetadataRow): string[] {
	return [...new Set(
	    this.metadata()
		.map(row => row[field])
		.filter((v): v is string => typeof v === 'string' && v.trim().length > 0)
	)].sort();
    }

    /** Rows matching the filters. A computed signal: the template reads it several times per render,
     *  and as a method it re-filtered all ~1,040 rows on every read. */
    matchingRows = computed<MetadataRow[]>(() => this.metadata().filter(row =>
	(!this.atlasId() || row.AtlasID === this.atlasId()) &&
	(!this.atlasCellType() || row.AtlasCellType === this.atlasCellType()) &&
	(!this.atlasCellLineage() || row.AtlasCellLineage === this.atlasCellLineage()) &&
	(!this.diseaseType() || row.DiseaseType === this.diseaseType()) &&
	(!this.cancerType() || row.CancerType === this.cancerType()) &&
	(!this.atlasSampleType() || row.AtlasSampleType === this.atlasSampleType())));

    /** How many matching rows the list shows; back to 100 whenever the filters change. The list used
     *  to stop at 100 with no way to reach (and tick) the samples after row 100. */
    rowLimit = linkedSignal<MetadataRow[], number>({ source: this.matchingRows, computation: () => 100 });
    shownRows = computed(() => this.matchingRows().slice(0, this.rowLimit()));
    showMoreRows(): void { this.rowLimit.update(n => n + 100); }

    isSampleSelected(row: MetadataRow): boolean {
	return this.selectedAtlasIds().has(row.AtlasID);
    }

    toggleSample(row: MetadataRow, checked: boolean): void {
	this.selectedAtlasIds.update(ids => {
	    const next = new Set(ids);

	    if (checked) {
		if (next.size >= this.currentSampleLimit()) return next;
		next.add(row.AtlasID);
	    } else {
		next.delete(row.AtlasID);
	    }

	    return next;
	});
    }

    selectMatchingSamples(): void {
	const rows = this.matchingRows();

	this.selectedAtlasIds.update(ids => {
	    const next = new Set(ids);

	    for (const row of rows) {
		if (next.size >= this.currentSampleLimit()) break;
		next.add(row.AtlasID);
	    }

	    return next;
	});
    }

    clearSelectedSamples(): void {
	this.selectedAtlasIds.set(new Set());
    }

    resetSampleFilters(): void {
	this.atlasId.set('');
	this.atlasCellType.set('');
	this.atlasCellLineage.set('');
	this.diseaseType.set('');
	this.cancerType.set('');
	this.atlasSampleType.set('');
    }
    
  onFileSelected(event: Event): void {
    const input = event.target as HTMLInputElement;
    if (!input.files || input.files.length === 0) {
      this.selectedFile = null;
      return;
    }

    this.selectedFile = input.files[0];
    this.errorMessage = '';
    this.response = null;
  }

  submitPixelExport(): void {
    const atlas_ids = [...this.selectedAtlasIds()];
    if (atlas_ids.length === 0) {
      this.errorMessage = 'Select at least one sample for the group.';
      return;
    }

    this.stopLoopPolling();
    this.errorMessage = '';
    this.response = null;
    this.loopJobId = '';

    const onNext = (res: LoopStartResponse) => {
      this.loopJobId = res.job_id;
      this.loopStatus = res.status;
      this.pollLoopStatus(res.job_id);
      this.cdr.detectChanges();
    };
    const onError = (err: any) => {
      this.errorMessage = err?.error?.detail ?? 'Pixel export failed. Please try again.';
      this.isSubmitting = false;
      this.cdr.detectChanges();
    };

    if (this.pixelMode === 'region') {
      if (this.regionStart == null || this.regionEnd == null ||
          this.regionStart >= this.regionEnd) {
        this.errorMessage = 'Enter a valid region (start < end).';
        return;
      }
      this.isSubmitting = true;
      this.loopStatus = 'queued';
      this.http.post<LoopStartResponse>('/api/v1/exports/pixels/region', {
        atlas_ids,
        chrom: this.chrom,
        start: this.regionStart,
        end: this.regionEnd,
        resolution: this.pixelResolution,
      }).subscribe({ next: onNext, error: onError });
    } else {
      if (!this.selectedFile) {
        this.errorMessage = 'Select a BEDPE / TSV loop file.';
        return;
      }
      const formData = new FormData();
      formData.append('file', this.selectedFile);
      formData.append('chrom', this.chrom);
      formData.append('resolution', '10kbp');   // loop export is 10kbp only
      for (const id of atlas_ids) formData.append('atlas_ids', id);
      this.isSubmitting = true;
      this.loopStatus = 'queued';
      this.http.post<LoopStartResponse>('/api/v1/exports/pixels/loops', formData)
        .subscribe({ next: onNext, error: onError });
    }
  }

  pollLoopStatus(jobId: string): void {
    this.stopLoopPolling();
    const started = Date.now();

    this.loopTimer = setInterval(() => {
      if (Date.now() - started > ChromapiComponent.POLL_LIMIT_MS) {
        this.stopLoopPolling();
        this.isSubmitting = false;
        this.errorMessage = 'The export is taking longer than expected. It may still finish on the server; ' +
          `check back later with job ${jobId}.`;
        this.cdr.detectChanges();
        return;
      }
      this.http.get<LoopStatusResponse>(
        `/api/v1/exports/pixels/${jobId}/status`
      ).subscribe({
        next: (res) => {
          this.loopStatus = res.status;

          if (res.status === 'success' && res.result) {
            this.response = res.result;
            this.isSubmitting = false;
            this.stopLoopPolling();
          }

          if (res.status === 'failure') {
            this.errorMessage = res.error ?? 'Pixel export failed.';
            this.isSubmitting = false;
            this.stopLoopPolling();
          }

          this.cdr.detectChanges();
        },
        error: (err) => {
          this.errorMessage =
            err?.error?.detail ?? 'Could not check job status.';
          this.isSubmitting = false;
          this.stopLoopPolling();
          this.cdr.detectChanges();
        },
      });
    }, 2000);
  }
    stopLoopPolling(): void {
	if (this.loopTimer) { clearInterval(this.loopTimer); this.loopTimer = null; }
    }

    stopExportPolling(): void {
	if (this.exportTimer) { clearInterval(this.exportTimer); this.exportTimer = null; }
    }

    /** Leaving the page must not leave timers polling the server. */
    ngOnDestroy(): void {
	this.stopLoopPolling();
	this.stopExportPolling();
    }
    
    exportChromosome(): void {
	this.stopExportPolling();
	
	const atlas_ids = [...this.selectedAtlasIds()];

	const values: ValueColumn[] = [
	    this.selectedValues as ValueColumn
	];

	const payload: ChromosomeExportRequest = {
	    chrom: this.chrom,
	    resolution: this.resolution,
	    atlas_ids,
	    values,
	    resolve_loci: true,
	};

	this.isExporting = true;
	this.exportError = '';
	this.exportResponse = null;
	this.exportTaskId = '';
	this.exportStatus = 'queued';

	this.http.post<ChromosomeExportStartResponse>(
	    '/api/v1/exports/chromosome',
	    payload
	).subscribe({
	    next: (res) => {
		this.exportTaskId = res.task_id;
		this.exportStatus = res.status;
		this.pollChromosomeExport(res.task_id);
		this.cdr.detectChanges();
	    },
	    error: (err) => {
		this.exportError =
		    err?.error?.detail ?? 'Chromosome export failed.';
		this.isExporting = false;
		this.cdr.detectChanges();
	    },
	});
    }
    
    pollChromosomeExport(taskId: string): void {
	this.stopExportPolling();
	const started = Date.now();

	this.exportTimer = setInterval(() => {
	    if (Date.now() - started > ChromapiComponent.POLL_LIMIT_MS) {
		this.stopExportPolling();
		this.isExporting = false;
		this.exportError = 'The export is taking longer than expected. It may still finish on the server; ' +
		    `check back later with task ${taskId}.`;
		this.cdr.detectChanges();
		return;
	    }
	    this.http.get<ChromosomeExportStatusResponse>(
		`/api/v1/exports/chromosome/${taskId}`
	    ).subscribe({
		next: (res) => {
		    this.exportStatus = res.status;

		    if (res.status === 'success' && res.result) {
			this.exportResponse = res.result;
			this.isExporting = false;
			this.stopExportPolling();
		    }

		    if (res.status === 'failure') {
			this.exportError =
			    res.error ?? 'Chromosome export failed.';
			this.isExporting = false;
			this.stopExportPolling();
		    }

		    this.cdr.detectChanges();
		},
		error: (err) => {
		    this.exportError =
			err?.error?.detail ?? 'Could not check export status.';
		    this.isExporting = false;
		    this.stopExportPolling();
		    this.cdr.detectChanges();
		},
	    });
	}, 2000);
    }
    
    downloadChromosomeExport(): void {
	if (!this.exportResponse) return;
	// download_url from the backend already includes the /api/v1 prefix; do not add it again.
	window.open(this.exportResponse.download_url, '_blank');
    }
    
  reset(): void {
    this.stopLoopPolling();
    this.selectedFile = null;
    this.response = null;
    this.errorMessage = '';
    this.chrom = 'chr1';
    this.pixelResolution = '10kbp';
    this.regionStart = null;
    this.regionEnd = null;
    this.loopJobId = '';
    this.loopStatus = '';
    this.isSubmitting = false;
  }
    
    resetExport(): void {
	this.stopExportPolling();
	
	this.chrom = 'chr1';
	this.resolution = '100kbp';
	this.sampleText = '';
	this.selectedValues = 'oe';
	this.exportResponse = null;
	this.exportError = '';
	this.exportTaskId = '';
	this.exportStatus = '';
	this.isExporting = false;
    }
}
