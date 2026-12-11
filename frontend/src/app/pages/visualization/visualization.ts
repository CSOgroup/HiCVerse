import { HttpClient } from '@angular/common/http';
import { Component, OnInit, OnDestroy, signal, computed, effect, inject, untracked } from '@angular/core';
import { MetadataService } from '../../services/metadata.service';
import { QueryJobService, QueryJobStatus } from '../../services/query-job.service';
import { forkJoin, of, Subject, Subscription } from 'rxjs';
import { catchError, debounceTime, distinctUntilChanged, map, switchMap } from 'rxjs/operators';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { CoordUnit, COORD_UNITS, DEFAULT_COORD_UNIT, toBp, fromBp, stepFor }
  from '../../components/shared/coord-units';
import { QUERY_CHROMOSOMES } from '../../components/shared/genome';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { PromoterProfileChartComponent } from '../../components/promoter-profile-chart/promoter-profile-chart';
import { PromoterHeatmapComponent } from '../../components/promoter-heatmap/promoter-heatmap';
import { RegionCompareComponent } from '../../components/region-compare/region-compare';
import { RankProfileComponent } from '../../components/rank-profile/rank-profile';
import { LoadingSpiralComponent } from '../../components/loading-spiral/loading-spiral';


type MetadataRow = {
  [key: string]: any;
  AtlasID: string;
  AtlasCellLineage: string;
  AtlasCellType: string;
  DiseaseType: string;
  CancerType: string;
  AtlasSampleType: string;
  AtlasTissue: string;
  total_cis_contacts: number | null;
  short_long_ratio: number | null;
};

@Component({
  selector: 'app-promoter-profile',
  standalone: true,
    imports: [CommonModule,
	      FormsModule,
	      RouterLink,
	      PromoterProfileChartComponent,
	      PromoterHeatmapComponent,
	      RegionCompareComponent,
	      RankProfileComponent,
	      LoadingSpiralComponent,
	     ],
  templateUrl: './visualization.html',
  styleUrl: './visualization.css'
})
export class VisualizationComponent implements OnInit, OnDestroy {
    private metadataService = inject(MetadataService);
    // Which visualization tool is currently open. null = show the gallery.
    activeTool = signal<'promoter' | 'region' | 'rank' | null>(null);

    // Cards without a `route` open a tool in-page; cards with a `route` navigate to a
    // genome browser (those are full-page components, so they stay on their own routes).
    readonly TOOLS: {
      key: 'promoter' | 'region' | 'rank' | 'igv' | 'higlass';
      title: string; description: string; icon: string; route?: string;
      level: 'sample' | 'cohort';
    }[] = [
      { key: 'promoter', title: 'Promoter Contact Profiles', description: 'Aggregate promoter contact profiles and per-sample heatmaps for a gene.', icon: '🧬', level: 'cohort' },
      { key: 'region',   title: 'Compare Regions',           description: 'Split contact matrix comparing two sample groups over a genomic region.', icon: '🔲', level: 'cohort' },
      { key: 'rank',     title: 'Compartment Rank Profile',  description: 'Calder subcompartment rank profiles across biological groups.', icon: '📈', level: 'cohort' },
      { key: 'higlass',  title: 'Hi-C Map Viewer',           description: 'Browse full contact maps interactively with HiGlass.', icon: '🗺️', route: '/hic-viewer', level: 'sample' },
      { key: 'igv',      title: 'Genome Browser',            description: 'Genomic tracks, annotations and subcompartments in an IGV-style browser.', icon: '🧭', route: '/igv-view', level: 'sample' },
    ];

    /** Tool tiles split by exploration level, for the two-column gallery. */
    get sampleTools() { return this.TOOLS.filter(t => t.level === 'sample'); }
    get cohortTools() { return this.TOOLS.filter(t => t.level === 'cohort'); }

    // ── Card miniatures (small preview art on the gallery cards) ──
    // Two Hi-C-like contact matrices for the region-compare card's two maps:
    // hot diagonal, distance decay, TAD-like domains, and a loop hotspot.
    readonly miniHicA = this.buildHic(8, [[0, 2], [3, 5], [6, 7]], [[0, 4]]);
    readonly miniHicB = this.buildHic(8, [[0, 3], [4, 7]], [[1, 6]]);

    /** Build an n×n Hi-C-like matrix (values 0–1) with domains and loop hotspots. */
    private buildHic(n: number, domains: number[][], loops: number[][]): number[][] {
      const m: number[][] = [];
      for (let r = 0; r < n; r++) {
        const row: number[] = [];
        for (let c = 0; c < n; c++) {
          const d = Math.abs(c - r);
          let v = Math.exp(-d / 2.2);                                   // diagonal decay
          for (const [s, e] of domains) {
            if (r >= s && r <= e && c >= s && c <= e) v += 0.3 * Math.exp(-d / 3.5); // TAD block
          }
          for (const [lr, lc] of loops) {
            if (r === lr && c === lc) v += 0.55;                        // loop hotspot
          }
          row.push(Math.max(0, Math.min(1, v)));
        }
        m.push(row);
      }
      return m;
    }

    /** hicVerse palette ramp: violet → white → orange for a value in [0,1]. */
    heatColor(v: number): string {
      const t = Math.max(0, Math.min(1, v));
      return t < 0.5
        ? this.mixHex('#5b21b6', '#ffffff', t / 0.5)
        : this.mixHex('#ffffff', '#ff4500', (t - 0.5) / 0.5);
    }

    private mixHex(a: string, b: string, t: number): string {
      const pa = [1, 3, 5].map(i => parseInt(a.slice(i, i + 2), 16));
      const pb = [1, 3, 5].map(i => parseInt(b.slice(i, i + 2), 16));
      const c = pa.map((v, i) => Math.round(v + (pb[i] - v) * t));
      return `rgb(${c[0]},${c[1]},${c[2]})`;
    }

    openTool(tool: 'promoter' | 'region' | 'rank' | 'igv' | 'higlass') {
      if (tool === 'igv' || tool === 'higlass') return;  // handled by routerLink
      this.activeTool.set(tool);
    }

    closeTool() {
      this.activeTool.set(null);
    }

    geneId = signal('BRCA1');
    maxBinDistance = signal(100);

    atlasCellType = signal('');
    atlasCellLineage = signal('');
    diseaseType = signal('');
    cancerType = signal('');
    atlasSampleType = signal('');
    atlasTissue = signal('');

    result = signal<any | null>(null);
    MAX_PROFILES = 5;
    profiles = signal<any[]>([]);
    loading = signal(false);
    metadataLoading = signal(false);

    error = signal('');

    cellTypes = signal<string[]>([]);
    cellLineages = signal<string[]>([]);
    diseaseTypes = signal<string[]>([]);
    cancerTypes = signal<string[]>([]);
    sampleTypes = signal<string[]>([]);
    tissueTypes = signal<string[]>([]);

    l1Uid = signal('UID-107');
    l1Profiles = signal<any[]>([]);
    l1Loading = signal(false);
    l1Suggestions = signal<string[]>([]);
    l1Error = signal('');

    promoterOpen = signal(true);
    promoterControlsOpen = signal(true);
    l1Open = signal(true);

    // Which promoter plot is on screen. Switching hides the other view but keeps its
    // data in its signal, so switching back is instant and costs no request.
    promoterView = signal<'aggregate' | 'heatmap'>('aggregate');

    heatmapData = signal<any | null>(null);
    heatmapLoading = signal(false);
    heatmapError = signal('');
    heatmapOpen = signal(true);
    heatmapSortBy = signal<'lineage' | 'cellType' | 'disease' | 'tissue'>('lineage');
    geneSuggestions = signal<string[]>([]);
    geneSuggestLoading = signal(false);

    /** Gene autocomplete: one request per pause in typing (200 ms), and a newer prefix cancels the
     *  older request, so a late answer can no longer replace suggestions for what is typed now.
     *  It used to send one request per keystroke and show whichever answer arrived last. */
    private readonly geneQuery$ = new Subject<string>();
    private readonly geneQuerySub = this.geneQuery$.pipe(
	debounceTime(200),
	distinctUntilChanged(),
	switchMap(q => !q ? of([] as string[]) :
	    this.http.get<any>('/api/v1/promoters/gene_names/autocomplete', { params: { q, limit: 20 } }).pipe(
		map(res => (res?.genes ?? []) as string[]),
		catchError(() => of([] as string[])))),
	takeUntilDestroyed(),
    ).subscribe(genes => {
	this.geneSuggestions.set(genes);
	this.geneSuggestLoading.set(false);
    });

    // ── Heatmap QC filter ──
    // Which measurement to filter on: cis-contact depth or short/long ratio. The served metadata carries
    // measurements only (no pass/fail verdicts), so thresholds are the user's choice.
    heatmapQcMetric = signal<'cis' | 'ratio'>('cis');
    heatmapMinCis = signal<number | null>(null);            // pending cis threshold
    heatmapMinCisApplied = signal<number | null>(null);     // committed cis threshold
    heatmapMinRatio = signal<number | null>(null);          // pending short/long ratio threshold
    heatmapMinRatioApplied = signal<number | null>(null);   // committed ratio threshold
    cisFormat = signal<'compact' | 'absolute'>('compact');

    // Classic cis-contact cutoffs shown as clickable markers on the slider.
    readonly CIS_PRESETS = [1e6, 5e6, 1e7, 2.5e7, 5e7, 1e8, 2.5e8, 5e8, 1e9];

    metadata = signal<MetadataRow[]>([]);

    /** Global cis-depth floor, in total cis contacts. 0 = off.
     *
     * Applied in two places that must agree: the counts below, so the effect on group
     * size is visible before running anything, and as `min_cis_contacts` on every group
     * query, so the aggregate the backend computes is over the same set. Filtering only
     * client-side would be cosmetic for the aggregate views — the median and mean are
     * computed server-side and the browser never sees per-sample values.
     */
    minCisContacts = signal(0);

    /** Does this sample clear the floor?
     *
     * A missing depth is treated as failing rather than passing. The backend reads the
     * same column with nulls already filled to 0, so both sides exclude it and the
     * count shown here matches the group actually queried.
     */
    passesCis(row: MetadataRow): boolean {
      const floor = this.minCisContacts();
      if (floor <= 0) return true;
      const v = row.total_cis_contacts;
      return typeof v === 'number' && Number.isFinite(v) && v >= floor;
    }

    /** Hidden until asked for.
     *
     * Most queries do not need a depth floor, so the control opens on request rather
     * than occupying the space between every filter panel and its result. The toggle
     * keeps showing the current state, so a threshold left on from an earlier query
     * cannot go unnoticed while the panel is shut.
     */
    cisOpen = signal(false);

    /** Is the strip relevant at all?
     *
     * Only the cohort tools resolve a sample group server-side, so the floor has nothing
     * to act on anywhere else. On the tool gallery (activeTool null) and on the
     * sample-level tools — the HiGlass viewer and genome browser, which are routes over a
     * single sample — it would be a control with no effect, so it is not rendered.
     */
    showCisRail = computed(() => this.activeTool() !== null);

    /** Per-group effect of the current floor, limited to the groups the open tool
     *  actually queries.
     *
     * Showing every group everywhere meant reading past two irrelevant rows to find the
     * one that mattered — Region compare A and B are meaningless while the rank profile
     * is open, and vice versa. Each tool now shows only what it will actually send.
     */
    cisImpact = computed(() => {
      const tool = this.activeTool();
      if (tool === 'promoter') {
        return [{ label: 'Selected samples', kept: this.selectedSampleCount(), total: this.selectedSampleCountAll() }];
      }
      if (tool === 'region') {
        return [
          { label: 'Group A', kept: this.groupACount(), total: this.groupACountAll() },
          { label: 'Group B', kept: this.groupBCount(), total: this.groupBCountAll() },
        ];
      }
      if (tool === 'rank') {
        return [{ label: 'Rank profile group', kept: this.rpSampleCount(), total: this.rpSampleCountAll() }];
      }
      return [];
    });

    /** One-line state for the folded header, so the panel still reports itself shut. */
    cisSummary = computed(() => {
      const floor = this.minCisContacts();
      if (floor <= 0) return 'off';
      const rows = this.cisImpact();
      const kept = rows.reduce((a, r) => a + r.kept, 0);
      const total = rows.reduce((a, r) => a + r.total, 0);
      return `≥ ${this.fmtCis(floor)} · ${kept}/${total}`;
    });

    /** Adds the floor to an outgoing query, omitting it entirely when off. */
    private withCis<T extends Record<string, any>>(params: T): T {
      const floor = this.minCisContacts();
      if (floor > 0) (params as any).min_cis_contacts = String(floor);
      return params;
    }

    // AtlasID → numeric metric value (finite only).
    cisLookup = computed<Map<string, number>>(() => this.numericLookup('total_cis_contacts'));
    ratioLookup = computed<Map<string, number>>(() => this.numericLookup('short_long_ratio'));

    private numericLookup(field: 'total_cis_contacts' | 'short_long_ratio'): Map<string, number> {
      const m = new Map<string, number>();
      for (const row of this.metadata()) {
        const v = row[field];
        if (v !== null && Number.isFinite(v)) m.set(row.AtlasID, v as number);
      }
      return m;
    }

    // Min/max of a lookup over the samples currently in the loaded heatmap.
    private rangeOver(look: Map<string, number>): { min: number; max: number } {
      const rows: any[] = this.heatmapData()?.data ?? [];
      const seen = new Set<string>();
      const vals: number[] = [];
      for (const r of rows) {
        if (seen.has(r.AtlasID)) continue;
        seen.add(r.AtlasID);
        const v = look.get(r.AtlasID);
        if (v !== undefined) vals.push(v);
      }
      if (vals.length === 0) return { min: 0, max: 0 };
      return { min: Math.min(...vals), max: Math.max(...vals) };
    }

    cisRange = computed(() => this.rangeOver(this.cisLookup()));
    ratioRange = computed(() => this.rangeOver(this.ratioLookup()));

    // Preset cutoffs that fall within the current cis range.
    cisPresets = computed<number[]>(() => {
      const { min, max } = this.cisRange();
      return this.CIS_PRESETS.filter(p => p >= min && p <= max);
    });

    // Heatmap rows after applying the active QC filter (unknown values kept).
    filteredHeatmapData = computed<any[]>(() => {
      const rows: any[] = this.heatmapData()?.data ?? [];
      const metric = this.heatmapQcMetric();

      const thr = metric === 'ratio' ? this.heatmapMinRatioApplied() : this.heatmapMinCisApplied();
      if (thr === null) return rows;
      const look = metric === 'ratio' ? this.ratioLookup() : this.cisLookup();
      return rows.filter(r => {
        const v = look.get(r.AtlasID);
        return v === undefined || v >= thr;
      });
    });

    // Distinct-sample pass/total counts for the readout label.
    heatmapSamplePass = computed<{ pass: number; total: number }>(() => {
      const rows: any[] = this.heatmapData()?.data ?? [];
      const total = new Set(rows.map(r => r.AtlasID)).size;
      const pass = new Set(this.filteredHeatmapData().map((r: any) => r.AtlasID)).size;
      return { pass, total };
    });
    private matchesMain(row: MetadataRow): boolean {
	if (this.atlasSampleType() && row.AtlasSampleType !== this.atlasSampleType()) return false;
	if (this.atlasCellLineage() && row.AtlasCellLineage !== this.atlasCellLineage()) return false;
	if (this.atlasCellType() && row.AtlasCellType !== this.atlasCellType()) return false;
	if (this.diseaseType() && row.DiseaseType !== this.diseaseType()) return false;
	if (this.cancerType() && row.CancerType !== this.cancerType()) return false;
	if (this.atlasTissue() && row.AtlasTissue !== this.atlasTissue()) return false;
	return true;
    }

    /** Group size before the cis floor — the "of N" the rail compares against. */
    selectedSampleCountAll = computed(() =>
	this.metadata().filter(row => this.matchesMain(row)).length);

    selectedSampleCount = computed(() =>
	this.metadata().filter(row => this.matchesMain(row) && this.passesCis(row)).length);

  // Backend cap on samples per query / group (MAX_PIXEL_QUERY_SIZE, the whole atlas by
  // default), read from /exports/limits; 600 only until that answers. Querying past it is a
  // guaranteed error, so the action buttons are disabled instead.
  readonly pixelQueryLimit = signal(600);

  // The sample heatmap's own, tighter cap: samples x (2 * bin distance + 1) cells
  // (MAX_HEATMAP_CELLS), also from /exports/limits. At the default distance of 100 it
  // allows 298 samples, so gating the button on pixelQueryLimit alone left it enabled for
  // selections the backend always rejects with 400.
  readonly heatmapMaxCells = signal(60_000);
  readonly heatmapMaxSamples = computed(() =>
    Math.floor(this.heatmapMaxCells() / (2 * Number(this.maxBinDistance()) + 1)));
  readonly heatmapTooLarge = computed(() => this.selectedSampleCount() > this.heatmapMaxSamples());

  // The metadata filter dropdowns are deliberately NOT watched. They parameterise the
  // *next* plot added, so changing one leaves the loaded profiles alone — otherwise
  // building a second comparison group would wipe the first. This matches how the
  // rank-profile and region-compare tools already behave.
  constructor(private http: HttpClient) {
    this.http.get<{ query?: { max_samples?: number }; heatmap?: { max_cells?: number } }>(
      '/api/v1/exports/limits').subscribe({
      next: (l) => {
        if (l?.query?.max_samples) this.pixelQueryLimit.set(l.query.max_samples);
        if (l?.heatmap?.max_cells) this.heatmapMaxCells.set(l.heatmap.max_cells);
      },
      error: () => { /* keep the fallbacks */ },
    });
    effect(() => {
      const o = this.mainOpts();
      if (this.atlasSampleType() && !o.sampleTypes.includes(this.atlasSampleType())) this.atlasSampleType.set('');
      if (this.atlasCellLineage() && !o.lineages.includes(this.atlasCellLineage()))  this.atlasCellLineage.set('');
      if (this.atlasCellType()    && !o.cellTypes.includes(this.atlasCellType()))    this.atlasCellType.set('');
      if (this.diseaseType()      && !o.diseases.includes(this.diseaseType()))       this.diseaseType.set('');
      if (this.cancerType()       && !o.cancers.includes(this.cancerType()))         this.cancerType.set('');
      if (this.atlasTissue()       && !o.tissues.includes(this.atlasTissue()))          this.atlasTissue.set('');
    }, { allowSignalWrites: true });

    effect(() => {
      const o = this.groupAOpts();
      if (this.groupASampleType() && !o.sampleTypes.includes(this.groupASampleType())) this.groupASampleType.set('');
      if (this.groupALineage()    && !o.lineages.includes(this.groupALineage()))        this.groupALineage.set('');
      if (this.groupACellType()   && !o.cellTypes.includes(this.groupACellType()))      this.groupACellType.set('');
      if (this.groupADisease()    && !o.diseases.includes(this.groupADisease()))        this.groupADisease.set('');
      if (this.groupACancer()     && !o.cancers.includes(this.groupACancer()))          this.groupACancer.set('');
      if (this.groupATissue()      && !o.tissues.includes(this.groupATissue()))            this.groupATissue.set('');
    }, { allowSignalWrites: true });

    effect(() => {
      const o = this.groupBOpts();
      if (this.groupBSampleType() && !o.sampleTypes.includes(this.groupBSampleType())) this.groupBSampleType.set('');
      if (this.groupBLineage()    && !o.lineages.includes(this.groupBLineage()))        this.groupBLineage.set('');
      if (this.groupBCellType()   && !o.cellTypes.includes(this.groupBCellType()))      this.groupBCellType.set('');
      if (this.groupBDisease()    && !o.diseases.includes(this.groupBDisease()))        this.groupBDisease.set('');
      if (this.groupBCancer()     && !o.cancers.includes(this.groupBCancer()))          this.groupBCancer.set('');
      if (this.groupBTissue()      && !o.tissues.includes(this.groupBTissue()))            this.groupBTissue.set('');
    }, { allowSignalWrites: true });

    effect(() => {
      const o = this.rpOpts();
      if (this.rpSampleType() && !o.sampleTypes.includes(this.rpSampleType())) this.rpSampleType.set('');
      if (this.rpLineage()    && !o.lineages.includes(this.rpLineage()))        this.rpLineage.set('');
      if (this.rpCellType()   && !o.cellTypes.includes(this.rpCellType()))      this.rpCellType.set('');
      if (this.rpDisease()    && !o.diseases.includes(this.rpDisease()))        this.rpDisease.set('');
      if (this.rpCancer()     && !o.cancers.includes(this.rpCancer()))          this.rpCancer.set('');
      if (this.rpTissue()      && !o.tissues.includes(this.rpTissue()))            this.rpTissue.set('');
    }, { allowSignalWrites: true });
  }

  ngOnInit() {
    this.loadMetadataOptions();
  }
    loadL1Profile() {
	if (this.l1Profiles().length >= this.MAX_PROFILES) {
	    this.l1Error.set(`Maximum ${this.MAX_PROFILES} L1 profiles reached.`);
	    return;
	}
	this.l1Loading.set(true);
	this.l1Error.set('');
	this.doLoadL1Profile(this.l1Uid());
    }

    private doLoadL1Profile(uid: string) {
	const params: any = {
	    uid,
	    max_bin_distance: String(this.maxBinDistance()),
	};
	if (this.atlasCellType()) params.AtlasCellType = this.atlasCellType();
	if (this.atlasCellLineage()) params.AtlasCellLineage = this.atlasCellLineage();
	if (this.diseaseType()) params.DiseaseType = this.diseaseType();
	if (this.cancerType()) params.CancerType = this.cancerType();
	if (this.atlasSampleType()) params.AtlasSampleType = this.atlasSampleType();
	if (this.atlasTissue()) params.AtlasTissue = this.atlasTissue();

	this.http.get('/api/v1/transposable/query_l1intact_profile', { params: this.withCis(params) })
	    .subscribe({
		next: (result: any) => {
		    const nSamples = this.getProfileSampleCount(result);
		    this.l1Profiles.update(items => [
			...items,
			{ label: this.buildL1ProfileLabel(params), result, nSamples, uid },
		    ]);
		    this.l1Loading.set(false);
		},
		error: err => {
		    this.l1Error.set(err?.error?.detail ?? 'Failed to load L1 profile');
		    this.l1Loading.set(false);
		},
	    });
    }
    resetL1Profiles() {
	this.l1Profiles.set([]);
	this.l1Error.set('');
    }

    removeL1Profile(index: number) {
	this.l1Profiles.update(items =>
	    items.filter((_, i) => i !== index)
			      );
    }

    buildL1ProfileLabel(params: any): string {
	return [
	    params.uid,
	    params.AtlasCellType,
	    params.AtlasCellLineage,
	    params.DiseaseType,
	    params.CancerType,
	    params.AtlasSampleType,
	    params.AtlasTissue,
	].filter(Boolean).join(' · ');
    }

  loadMetadataOptions() {
    this.metadataLoading.set(true);

    this.metadataService.metadata$.subscribe({
      next: data => {
        const rows: MetadataRow[] = data.map(row => ({
          AtlasID: row.AtlasID ?? '',
          AtlasCellLineage: row.AtlasCellLineage ?? '',
          AtlasCellType: row.AtlasCellType ?? '',
          DiseaseType: row.DiseaseType ?? '',
          CancerType: row.CancerType ?? '',
          AtlasSampleType: row.AtlasSampleType ?? '',
          AtlasTissue: row.AtlasTissue ?? '',
          total_cis_contacts: this.toNumber(row.total_cis_contacts),
          short_long_ratio: this.toNumber(row.short_long_ratio),
        }));

        this.metadata.set(rows);

        this.cellTypes.set(this.uniqueValues('AtlasCellType'));
        this.cellLineages.set(this.uniqueValues('AtlasCellLineage'));
        this.diseaseTypes.set(this.uniqueValues('DiseaseType'));
        this.cancerTypes.set(this.uniqueValues('CancerType'));
        this.sampleTypes.set(this.uniqueValues('AtlasSampleType'));
        this.tissueTypes.set(this.uniqueValues('AtlasTissue'));

        this.metadataLoading.set(false);
      },
      error: err => {
        console.error(err);
        this.error.set('Failed to load metadata options.');
        this.metadataLoading.set(false);
      }
    });
  }

    getProfileSampleCount(result: any): number {
	const rows = Array.isArray(result) ? result : result?.data;
	if (!Array.isArray(rows) || rows.length === 0) return 0;
	return Math.max(0, ...rows.map(row => Number(row.n_samples ?? 0)).filter(Number.isFinite));
    }
    
  /** trackBy for <option> lists.
    
   *
    
   * Without it, *ngFor destroys and recreates every option whenever the array identity
    
   * changes — and the option arrays come from computeds (mainOpts, groupAOpts, rpOpts…)
    
   * that build a fresh array on each evaluation. A native <select> collapses when its
    
   * options are replaced while open, committing whatever sits under the pointer, which
    
   * is what made the filter dropdowns unusable. The constructor effects that clear
    
   * out-of-range filters write those same signals, so the invalidation fires exactly
    
   * while a menu is being used.
    
   *
    
   * Tracking by value means an unchanged entry keeps its DOM node and the menu stays open.
    
   */
    
  trackByValue = (_: number, v: string) => v;

    
  trackByLabel = (_: number, v: { label: string }) => v.label;

    
  uniqueValues(field: keyof MetadataRow): string[] {
    return [...new Set(
      this.metadata()
        .map(row => row[field])
        .filter((v): v is string => typeof v === 'string' && v.trim().length > 0)
    )].sort();
  }
    /** One-click demonstrations of the aggregate view.
     *
     * Each contrasts the same five healthy lineages at a locus where one of them is
     * expected to stand apart, so the view has something to show before any filters are
     * chosen:
     *
     *   PTPRC  — CD45, the pan-leukocyte phosphatase. Lymphoid against the rest.
     *   IKZF1  — Ikaros, the lymphoid lineage transcription factor.
     *   GATA4  — a cardiac transcription factor, so here Cardiac is the outlier.
     *
     * Windows differ per locus because the neighbourhoods do. At 10 kbp bins the distances
     * are 500 kb, 250 kb and 220 kb either side of the promoter.
     *
     * Group sizes are uneven and not hidden. Contributing samples, measured against the
     * running stack rather than assumed:
     *
     *   PTPRC  73 / 52 / 16 /  8 / 3
     *   IKZF1  66 / 57 / 20 /  8 / 7
     *   GATA4  68 / 57 / 17 /  9 / 7   (Lymphoid, Cardiac, Neural, Embryonic, Endothelial)
     *
     * These are below each lineage's healthy count (86/58/23/9/7) because not every sample
     * has data at a given promoter. The thin groups are kept with their counts visible
     * rather than dropped — a trace over 3 samples is indicative, and saying so is better
     * than quietly showing four lineages where five were offered.
     *
     * Five profiles per demo, which is exactly MAX_PROFILES.
     */
    /** The five healthy lineages the lineage demos contrast. */
    readonly DEMO_LINEAGES = ['Lymphoid', 'Cardiac', 'Neural', 'Embryonic', 'Endothelial'];

    private lineageGroups(): { label: string; filters: Record<string, string> }[] {
      return this.DEMO_LINEAGES.map(lineage => ({
        label: lineage,
        filters: { AtlasCellLineage: lineage, DiseaseType: 'Healthy' },
      }));
    }

    /** Demos are lists of groups, not lists of lineages.
     *
     * The first three contrast five healthy lineages at a locus where one stands apart.
     * The fourth contrasts two *disease states* within one tissue, which the earlier
     * lineage-shaped structure could not express — hence groups carrying their own filter
     * sets rather than a shared lineage list.
     */
    readonly PROMOTER_DEMOS: {
      gene: string;
      binDistance: number;
      note: string;
      groups: { label: string; filters: Record<string, string> }[];
    }[] = [
      { gene: 'PTPRC', binDistance: 50, note: 'pan-leukocyte', groups: this.lineageGroups() },
      { gene: 'IKZF1', binDistance: 25, note: 'lymphoid TF',   groups: this.lineageGroups() },
      { gene: 'GATA4', binDistance: 22, note: 'cardiac TF',    groups: this.lineageGroups() },
      // MYH6 is alpha-myosin heavy chain — a cardiac structural gene, where GATA4 is the
      // transcription factor upstream of that programme, so the pair shows the same
      // lineage from two directions.
      //
      // Window 40 rather than the 22-25 used elsewhere, because the separation here is
      // distance-dependent: measured against the other four lineages the mean gap is
      // -0.18 at window 15, -0.36 at 25 and -0.48 at 40, consistent in direction at every
      // width. The cardiac difference is a domain-scale property rather than a
      // promoter-local one, and a narrow window understates it.
      { gene: 'MYH6',  binDistance: 40, note: 'cardiac structural', groups: this.lineageGroups() },
      {
        // The only demo showing an *invariance* rather than a difference. The HOXA1
        // promoter has two contact peaks well outside the cluster — around -410 kb and
        // -230 kb, downstream in gene orientation since HOXA1 is minus-strand — and they
        // sit at the same height in every lineage measured: log2 OE +1.88 lymphoid,
        // +1.64 cardiac, +1.89 neural, +1.90 epithelial at -410 kb. A regulatory contact
        // would vary between lineages; one that does not is architectural. (The -230 kb
        // peak varies more: in the healthy compare_groups medians, 11 Dec 2026, it is about
        // 1.6x higher in epithelial than in lymphoid maps.)
        //
        // Because the values are observed/expected, distance decay is already divided
        // out, so a peak here is contact above what separation alone predicts rather
        // than merely contact.
        //
        // binDistance 60 = +/-600 kb. It has to clear 41 bins to include the -410 kb
        // peak at all, and 60 leaves enough flank that both read as peaks rather than as
        // the edge of the window.
        //
        // Four lineages, not the usual five: Embryonic (8 samples) and Endothelial (3)
        // would be noise beside these four, and the whole point is that four
        // well-populated, independent lineages agree.
        gene: 'HOXA1',
        binDistance: 60,
        note: 'constitutive loops',
        groups: [
          { label: 'Lymphoid',   filters: { AtlasCellLineage: 'Lymphoid',   DiseaseType: 'Healthy' } },
          { label: 'Cardiac',    filters: { AtlasCellLineage: 'Cardiac',    DiseaseType: 'Healthy' } },
          { label: 'Neural',     filters: { AtlasCellLineage: 'Neural',     DiseaseType: 'Healthy' } },
          { label: 'Epithelial', filters: { AtlasCellLineage: 'Epithelial', DiseaseType: 'Healthy' } },
        ],
      },
      {
        // Both sides are colon epithelium, so the contrast is disease state and not
        // tissue. Screened rather than assumed: against all healthy epithelium the mean
        // log2 difference is 1.24, and narrowing the healthy side to colon only holds it
        // at 1.07 with the promoter-proximal part strengthening to 0.90. It is also flat
        // under cis floors of 50M/100M/250M contacts, so it is not a depth artefact.
        //
        // Caveat worth carrying: 8q24 is frequently amplified in this cancer, and copy
        // number inflates contact density on its own.
        gene: 'MYC',
        binDistance: 25,
        note: 'colon cancer',
        groups: [
          { label: 'Colon adenocarcinoma', filters: {
              AtlasCellLineage: 'Epithelial', DiseaseType: 'Cancer',
              AtlasTissue: 'Colon', CancerType: 'Colon adenocarcinoma' } },
          { label: 'Healthy colon', filters: {
              AtlasCellLineage: 'Epithelial', DiseaseType: 'Healthy',
              AtlasTissue: 'Colon' } },
        ],
      },
    ];

    demoLoading = signal(false);

    /** Loads the demo set.
     *
     * Requests are built explicitly rather than by writing the filter signals and calling
     * loadProfile() five times: those calls are async and all read the same signals, so
     * whichever resolved last would decide what every profile claimed to be. forkJoin also
     * keeps the profiles in the declared lineage order rather than in whatever order the
     * server answers.
     */
    loadPromoterDemo(demo: {
      gene: string;
      binDistance: number;
      groups: { label: string; filters: Record<string, string> }[];
    }): void {
      // Start from nothing. A demo is meant to be the whole picture on screen, so anything
      // already plotted — profiles from a previous demo, or a heatmap from the other view —
      // is cleared rather than left to be read alongside it as if it belonged.
      this.resetProfiles();
      this.resetHeatmap();
      this.error.set('');
      this.heatmapError.set('');
      this.demoLoading.set(true);

      // Mirror the demo into the form so the controls describe what is on screen. Only the
      // parts every group shares are written; the per-group filters differ by definition,
      // so writing one group's would misdescribe the others.
      this.geneId.set(demo.gene);
      this.maxBinDistance.set(demo.binDistance);
      this.promoterView.set('aggregate');
      this.atlasCellLineage.set('');
      this.diseaseType.set('');
      this.atlasTissue.set('');
      this.cancerType.set('');

      const paramsFor = (g: { filters: Record<string, string> }) => ({
        gene_id: demo.gene,
        max_bin_distance: String(demo.binDistance),
        ...g.filters,
      });

      // Requests are built explicitly rather than by writing the filter signals and
      // calling loadProfile() per group: those calls are async and all read the same
      // signals, so whichever resolved last would decide what every profile claimed to
      // be. forkJoin also keeps the profiles in the declared group order rather than in
      // whatever order the server answers.
      const calls = demo.groups.map(g =>
        this.http
          .get('/api/v1/promoters/query_promoter_profile',
               { params: this.withCis(paramsFor(g)) })
          .pipe(catchError(() => of(null))));

      forkJoin(calls).subscribe({
        next: (results: any[]) => {
          const loaded = results
            .map((result, i) => ({ result, group: demo.groups[i] }))
            .filter(r => r.result !== null)
            .map(r => ({
              label: `${demo.gene} · ${r.group.label}`,
              result: r.result,
              nSamples: this.getProfileSampleCount(r.result),
              geneId: demo.gene,
              params: paramsFor(r.group),
            }));

          this.profiles.set(loaded);
          this.demoLoading.set(false);
          // A group that returns nothing is reported rather than silently missing from
          // the legend, since a fixed number of traces was promised.
          if (loaded.length < demo.groups.length) {
            const missing = demo.groups
              .filter(g => !loaded.some(p => p.label.endsWith(g.label)))
              .map(g => g.label);
            this.error.set(`No data returned for: ${missing.join(', ')}.`);
          }
        },
        error: () => {
          this.demoLoading.set(false);
          this.error.set('Demo failed to load.');
        },
      });
    }

    /** Move the heatmap's query back to an aggregated profile.
     *
     * Appends rather than replacing, so crossing over from several heatmaps builds a
     * comparison instead of overwriting one. Refuses past MAX_PROFILES with the same
     * message the normal path gives, rather than failing silently.
     */
    showHeatmapAsProfile(): void {
      if (this.profiles().length >= this.MAX_PROFILES) {
        this.promoterView.set('aggregate');
        this.error.set(`Maximum ${this.MAX_PROFILES} profiles reached.`);
        return;
      }
      this.promoterView.set('aggregate');
      this.loading.set(true);
      this.error.set('');
      this.doLoadProfile(this.geneId());
    }

    loadProfile() {
	if (this.profiles().length >= this.MAX_PROFILES) {
	    this.error.set(`Maximum ${this.MAX_PROFILES} profiles reached.`);
	    return;
	}
	// Profiles overlay groups for one gene and window; a new gene or distance starts a new plot.
	const first = this.profiles()[0];
	if (first && (first.geneId !== this.geneId() || first.params?.max_bin_distance !== String(this.maxBinDistance()))) {
	    this.profiles.set([]);
	}
	this.loading.set(true);
	this.error.set('');
	this.doLoadProfile(this.geneId());
    }

    private doLoadProfile(geneId: string) {
	const params: any = {
	    gene_id: geneId,
	    max_bin_distance: String(this.maxBinDistance()),
	};
	if (this.atlasCellType()) params.AtlasCellType = this.atlasCellType();
	if (this.atlasCellLineage()) params.AtlasCellLineage = this.atlasCellLineage();
	if (this.diseaseType()) params.DiseaseType = this.diseaseType();
	if (this.cancerType()) params.CancerType = this.cancerType();
	if (this.atlasSampleType()) params.AtlasSampleType = this.atlasSampleType();
	if (this.atlasTissue()) params.AtlasTissue = this.atlasTissue();

	this.http.get('/api/v1/promoters/query_promoter_profile', { params: this.withCis(params) })
	    .subscribe({
		next: (result: any) => {
		    const nSamples = this.getProfileSampleCount(result);
		    this.profiles.update(items => [
			...items,
			// params is kept so the view switch can reproduce *this* profile's
			// query rather than whatever the form happens to hold later.
			{ label: this.buildProfileLabel(params), result, nSamples, geneId, params },
		    ]);
		    this.loading.set(false);
		},
		error: (err) => {
		    this.error.set(err?.error?.detail ?? 'Failed to load profile');
		    this.loading.set(false);
		},
	    });
    }
    resetProfiles() {
      this.profiles.set([]);
      this.error.set('');
  }

    removeProfile(index: number) {
      this.profiles.update(items =>
	  items.filter((_, i) => i !== index)
			  );
  }

    buildProfileLabel(params: any): string {
	return [
	    params.gene_id,
	    params.AtlasCellType,
	    params.AtlasCellLineage,
	    params.DiseaseType,
	    params.CancerType,
	    params.AtlasSampleType,
	    params.AtlasTissue,
	].filter(Boolean).join(' · ');
    }
    /** Autocomplete for the region-from-gene box.
     *
     * Separate entry point rather than reusing loadGeneSuggestions(), which reads the
     * promoter tool's own geneId signal — driving it from here would overwrite whatever
     * gene that tool has loaded. Both write the same suggestion list, which is fine:
     * only one of the two boxes can be focused at a time.
     */
    loadGeneSuggestionsFor(q: string) {
      this.fetchGeneSuggestions((q ?? '').trim());
    }

    loadGeneSuggestions() {
	this.fetchGeneSuggestions(this.geneId().trim());
    }

    private fetchGeneSuggestions(q: string) {
	if (q.length < 1) {
	    this.geneSuggestions.set([]);
	    this.geneSuggestLoading.set(false);
	}  else {
	    this.geneSuggestLoading.set(true);
	}
	this.geneQuery$.next(q);                 // '' also cancels a pending request
    }

    selectGene(gene: string) {
	this.geneId.set(gene);
	this.geneQuery$.next('');            // drop a request still in flight
	this.geneSuggestLoading.set(false);
	this.geneSuggestions.set([]);
    }

    loadL1Suggestions() {
	const q = this.l1Uid().trim();
	if (q.length < 1) {
	    this.l1Suggestions.set([]);
	    return;
	}
	this.http.get<any>('/api/v1/transposable/l1_ids/autocomplete', {
	    params: { q, limit: 20 }
	}).subscribe({
	    next: res => this.l1Suggestions.set(res.uids ?? []),
	    error: () => this.l1Suggestions.set([]),
	});
    }

    selectL1(uid: string) {
	this.l1Uid.set(uid);
	this.l1Suggestions.set([]);
    }

    loadHeatmap() {
	this.heatmapData.set(null);   // the old heatmap leaves the view while the new one loads
	this.heatmapLoading.set(true);
	this.heatmapError.set('');

	const params: any = {
	    gene_id: this.geneId(),
	    max_bin_distance: String(this.maxBinDistance()),
	};
	if (this.atlasCellType()) params.AtlasCellType = this.atlasCellType();
	if (this.atlasCellLineage()) params.AtlasCellLineage = this.atlasCellLineage();
	if (this.diseaseType()) params.DiseaseType = this.diseaseType();
	if (this.cancerType()) params.CancerType = this.cancerType();
	if (this.atlasSampleType()) params.AtlasSampleType = this.atlasSampleType();
	if (this.atlasTissue()) params.AtlasTissue = this.atlasTissue();

	this.heatmapSub?.unsubscribe();
	this.heatmapJobStatus.set('queued');
	// A server-side job: Stop (or a new heatmap) cancels the query on the server too.
	this.heatmapSub = this.queryJobs.run<any>('/api/v1/promoters/query_promoter_heatmap', this.withCis(params),
		s => this.heatmapJobStatus.set(s))
	    .subscribe({
		next: (result: any) => {
		    this.heatmapData.set(result);
		    this.heatmapLoading.set(false);
		},
		error: (err) => {
		    this.heatmapError.set(err?.error?.detail ?? 'Failed to load heatmap');
		    this.heatmapLoading.set(false);
		},
	    });
    }

    // Stop: drop the request (the browser aborts it) and give the page back. The server
    // finishes the query it already started; a repeat of the same query is then cached.
    private heatmapSub?: Subscription;

    /** QueryJobService cancels a job on the server when its subscription ends, but only if something
     *  unsubscribes: leaving the page used to leave heatmap / comparison jobs running and polled. */
    ngOnDestroy(): void {
	this.heatmapSub?.unsubscribe();
	this.compareSub?.unsubscribe();
	this.compareTrackSubs.unsubscribe();
	this.rankGenesSub?.unsubscribe();
    }
    private queryJobs = inject(QueryJobService);
    heatmapJobStatus = signal<QueryJobStatus>('queued');
    compareJobStatus = signal<QueryJobStatus>('queued');
    /** Spinner text for a query job: waiting for a free worker, or computing. */
    jobLabel(s: QueryJobStatus, running: string): string {
      return s === 'queued' ? 'Queued — waiting for a free worker…' : running;
    }
    stopHeatmap() {
	this.heatmapSub?.unsubscribe();
	this.heatmapSub = undefined;
	this.heatmapLoading.set(false);
	this.heatmapError.set('Stopped.');
    }

    resetHeatmap() {
	this.heatmapData.set(null);
	this.heatmapError.set('');
	this.resetHeatmapQc();
    }

    private toNumber(value: any): number | null {
	if (value === null || value === undefined || value === '') return null;
	const n = Number(value);
	return Number.isFinite(n) ? n : null;
    }

    applyHeatmapQc() {
	if (this.heatmapQcMetric() === 'ratio') {
	    this.heatmapMinRatioApplied.set(this.heatmapMinRatio());
	} else {
	    this.heatmapMinCisApplied.set(this.heatmapMinCis());
	}
    }

    resetHeatmapQc() {
	this.heatmapMinCis.set(null);
	this.heatmapMinCisApplied.set(null);
	this.heatmapMinRatio.set(null);
	this.heatmapMinRatioApplied.set(null);
    }

    setQcMetric(metric: 'cis' | 'ratio') {
	// Clear any pending/applied filter so switching metrics doesn't carry a stale cutoff.
	this.resetHeatmapQc();
	this.heatmapQcMetric.set(metric);
    }

    toggleCisFormat() {
	this.cisFormat.set(this.cisFormat() === 'compact' ? 'absolute' : 'compact');
    }

    /** Format a cis-contact count as compact (1.5M / 2B) or absolute (1,500,000). */
    fmtCis(n: number): string {
	if (!Number.isFinite(n)) return '—';
	if (this.cisFormat() === 'absolute') return Math.round(n).toLocaleString('en-US');
	const strip = (x: number) => x.toFixed(2).replace(/\.?0+$/, '');
	if (n >= 1e9) return strip(n / 1e9) + 'B';
	if (n >= 1e6) return strip(n / 1e6) + 'M';
	if (n >= 1e3) return strip(n / 1e3) + 'k';
	return String(Math.round(n));
    }

    // ── Log-scale slider mapping ──
    // The native range input runs 0–1000 linearly; we map that to cis values on a
    // log scale so the classic cutoffs (1M…1B) spread out evenly.
    private lnBounds(): { lnMin: number; lnMax: number } {
	const { min, max } = this.cisRange();
	const lnMin = Math.log(Math.max(min, 1));
	let lnMax = Math.log(Math.max(max, Math.max(min, 1) * Math.E));
	if (lnMax <= lnMin) lnMax = lnMin + 1;
	return { lnMin, lnMax };
    }

    /** cis value → slider position (0–1000). */
    cisToPos(value: number): number {
	const { lnMin, lnMax } = this.lnBounds();
	const p = ((Math.log(Math.max(value, 1)) - lnMin) / (lnMax - lnMin)) * 1000;
	return Math.max(0, Math.min(1000, p));
    }

    /** slider position (0–1000) → cis value. */
    posToCis(pos: number): number {
	const { lnMin, lnMax } = this.lnBounds();
	return Math.round(Math.exp(lnMin + (pos / 1000) * (lnMax - lnMin)));
    }

    /** Horizontal position (0–100%) of a value along the log slider range. */
    tickPct(value: number): number {
	const { lnMin, lnMax } = this.lnBounds();
	if (lnMax <= lnMin) return 0;
	return Math.max(0, Math.min(100, ((Math.log(Math.max(value, 1)) - lnMin) / (lnMax - lnMin)) * 100));
    }

    // ── Region comparison ──────────────────────────────────────────────────
    compareResult = signal<any | null>(null);
    compareLoading = signal(false);
    compareError = signal('');
    compareOpen = signal(true);
    compareDiff = signal(false);
    compareControlsOpen = signal(true);

    readonly CHROMOSOMES = QUERY_CHROMOSOMES;

    compareChrom = signal('chr7');
    compareStart = signal(1000000);
    compareEnd = signal(6000000);

    // Entry unit for the region-compare coordinates. The signals above stay in bp;
    // only the number in the box changes.
    readonly COORD_UNITS = COORD_UNITS;
    compareUnit = signal<CoordUnit>(DEFAULT_COORD_UNIT);

    compareStartDisplay = computed(() => fromBp(this.compareStart(), this.compareUnit()));
    compareEndDisplay   = computed(() => fromBp(this.compareEnd(),   this.compareUnit()));

    setCompareStart(v: string | number | null): void {
      const bp = toBp(v === null || v === '' ? null : +v, this.compareUnit());
      if (bp !== null) this.compareStart.set(bp);
    }
    setCompareEnd(v: string | number | null): void {
      const bp = toBp(v === null || v === '' ? null : +v, this.compareUnit());
      if (bp !== null) this.compareEnd.set(bp);
    }
    compareResolution = signal<'10kbp' | '50kbp' | '100kbp'>('50kbp');

    /** Well-known loci, as *viewing windows* rather than gene extents.
     *
     * Coordinates were derived from the annotation shipped at
     * chromapi/assets/hg38/ncbiRefSeqCurated.tsv.gz, then padded: the raw features are far
     * too small to read as Hi-C. The PCDHA/B/G cluster spans 727 kb, HOXD1-13 is 98 kb,
     * IGF2+H19 is 154 kb, and MYC itself is 7.5 kb — a single bin at 50 kbp.
     *
     * Windows are sized per locus rather than to one number — they were briefly uniform
     * at 1.8 Mb, and tuning each to its own neighbourhood turned out to matter more than
     * making them comparable to each other. They currently run 0.6 to 1.8 Mb.
     *
     * All stay under COMPARE_LIMITS['10kbp'] = 2 Mb, so applying a preset can never leave
     * the form unsubmittable. Keep some headroom when adding one: the limit is checked
     * with a strict `>`, so a window sitting exactly on it passes today and is one
     * rounding change away from failing.
     * MYC is given the wider window deliberately, to include the 8q24 enhancer landscape
     * rather than the gene body.
     */
    readonly REGION_PRESETS: {
      label: string; chrom: string; start: number; end: number;
      resolution: '10kbp' | '50kbp' | '100kbp';
    }[] = [
      { label: 'PCDH cluster (chr5)', chrom: 'chr5',  start: 140_300_000, end: 141_800_000, resolution: '10kbp' },
      { label: 'HOXD cluster (chr2)', chrom: 'chr2',  start: 175_250_000, end: 177_050_000, resolution: '10kbp' },
      { label: 'MYC / 8q24 (chr8)',   chrom: 'chr8',  start: 127_200_000, end: 128_000_000, resolution: '10kbp' },
      { label: 'IGF2/H19 (chr11)',    chrom: 'chr11', start:   1_200_000, end:   3_000_000, resolution: '10kbp' },
      // TP53 is chr17:7,668,420-7,687,490 in the shipped annotation — 19 kb, two bins at
      // 10 kbp. Widened to 1.2 Mb so the surrounding 17p13.1 neighbourhood is visible
      // rather than the gene body alone.
      { label: 'TP53 / 17p13 (chr17)', chrom: 'chr17', start: 6_800_000, end: 8_600_000, resolution: '10kbp' },
      // IKZF1 is chr7:50,304,063-50,405,101 (101 kb); MYH6 is chr14:23,381,986-23,408,273
      // (26 kb). Both centred in the same 1.8 Mb as every other entry.
      { label: 'IKZF1 (chr7)',         chrom: 'chr7',  start: 49_450_000, end: 51_250_000, resolution: '10kbp' },
      { label: 'MYH6 / MYH7 (chr14)',  chrom: 'chr14', start: 22_500_000, end: 24_300_000, resolution: '10kbp' },
      { label: 'MMP9 (chr20)',         chrom: 'chr20', start: 45_800_000, end: 46_400_000, resolution: '10kbp' },
      { label: 'MMP cluster (chr11)',  chrom: 'chr11', start: 102_040_000, end: 103_000_000, resolution: '10kbp' },
      // Spans both HOXA1 distal anchors (26.686 and 26.866 Mb) and the whole cluster
      // (27.09-27.24 Mb), so the off-diagonal contacts and their source are in one view.
      { label: 'HOXA cluster (chr7)',  chrom: 'chr7',  start: 26_500_000, end: 27_500_000, resolution: '10kbp' },
    ];

    selectedPreset = signal('');

    /** Whole comparisons: a locus *and* both groups, as one click.
     *
     * A locus preset still leaves the two group panels empty, and picking a defensible
     * pair of groups is the part that needs knowing the cohort — which lineage labels
     * exist, which of them have enough healthy samples to be worth contrasting. These
     * encode that so the tool has a working example to open with instead of a blank form.
     *
     * Group values are the literal metadata strings and are capitalised accordingly
     * ('Lymphoid', not 'lymphoid'); a mismatch matches nothing and fails silently, so
     * they were taken from the live values rather than written from memory. Sizes on
     * 11 Dec 2026: Lymphoid+Healthy 99, Epithelial+Healthy 103 (86 and 89 with >= 1e8 cis
     * contacts) — both comfortably inside the group cap.
     */
    readonly COMPARISON_PRESETS: {
      label: string;
      note: string;
      chrom: string; start: number; end: number; resolution: '10kbp' | '50kbp' | '100kbp';
      a: { lineage?: string; cellType?: string; disease?: string; tissue?: string; cancerType?: string; label: string };
      b: { lineage?: string; cellType?: string; disease?: string; tissue?: string; cancerType?: string; label: string };
    }[] = [
      {
        label: 'MYC — colon adenocarcinoma vs healthy colon',
        note: 'Both sides are colon epithelium, so the contrast is disease state rather '
            + 'than tissue. MYC is the principal Wnt/beta-catenin target in colorectal '
            + 'cancer and the 8q24 enhancer that loops to its promoter is the textbook 3D '
            + 'example. Note that 8q24 is also commonly amplified, and copy-number gain '
            + 'inflates contact density on its own — the difference is robust, its cause '
            + 'is not settled by this view.',
        // MYC is chr8:127,735,434-127,742,951; the window is the 8q24 neighbourhood
        // rather than the gene body, matching the existing MYC locus preset.
        chrom: 'chr8', start: 127_200_000, end: 128_000_000, resolution: '10kbp',
        a: { lineage: 'Epithelial', disease: 'Cancer', tissue: 'Colon',
             cancerType: 'Colon adenocarcinoma', label: 'Colon adenocarcinoma' },
        b: { lineage: 'Epithelial', disease: 'Healthy', tissue: 'Colon',
             label: 'Healthy colon' },
      },
      {
        label: 'PCDH cluster — lymphoid vs epithelial (healthy)',
        note: 'The clustered protocadherins at 5q31 are among the most lineage-specific '
            + 'regulatory neighbourhoods in the genome, controlled by long-range contacts '
            + 'to the HS5-1 enhancer rather than by promoter-local signals — so a '
            + 'difference here should be visible as a change in contact structure.',
        chrom: 'chr5', start: 140_300_000, end: 141_800_000, resolution: '10kbp',
        a: { lineage: 'Lymphoid',   disease: 'Healthy', label: 'Lymphoid / healthy' },
        b: { lineage: 'Epithelial', disease: 'Healthy', label: 'Epithelial / healthy' },
      },
      {
        label: 'MMP9 — lymphoid vs myeloid (healthy)',
        note: 'MMP9 is a neutrophil/macrophage gene, so myeloid is the side expected to '
            + 'differ. Healthy myeloid is a small group (14 samples, mostly blood monocytes and '
            + 'macrophages) — read it as indicative. Restricted to healthy so that both sides are '
            + 'normal cells; without it the lymphoid side grows to 293 samples, most of them '
            + 'leukaemia and lymphoma.',
        chrom: 'chr20', start: 45_800_000, end: 46_400_000, resolution: '10kbp',
        a: { lineage: 'Myeloid',  disease: 'Healthy', label: 'Myeloid / healthy' },
        b: { lineage: 'Lymphoid', disease: 'Healthy', label: 'Lymphoid / healthy' },
      },
      {
        label: 'MMP cluster — cardiomyocyte vs fibroblast',
        note: 'The first preset to split on cell type rather than lineage. The cardiomyocytes '
            + 'come from heart and the fibroblasts from lung, skin and placenta, so the contrast '
            + 'is cell identity across tissues, not within one. The MMP cluster at 11q22 is '
            + 'fibroblast-associated: it sits in the active compartment in fibroblasts and the '
            + 'inactive one in cardiomyocytes. 52 cardiomyocyte against 20 fibroblast samples '
            + '(2 of them progeria); a minimum of 1e8 cis contacts leaves 51 against 15, all healthy.',
        chrom: 'chr11', start: 102_040_000, end: 103_000_000, resolution: '10kbp',
        a: { cellType: 'Cardiomyocyte', label: 'Cardiomyocyte' },
        b: { cellType: 'Fibroblast',    label: 'Fibroblast' },
      },
      {
        label: 'DCDC2 — neural vs lymphoid (healthy)',
        note: 'DCDC2 is a neuronal-migration gene at 6p22, so the neural lineage is the '
            + 'side expected to differ. Neural/healthy has 28 samples, mostly brain neurons, '
            + 'against 99 lymphoid — read the difference with that asymmetry in mind.',
        // DCDC2 is chr6:24,171,754-24,383,292 in the shipped annotation — 211 kb, the
        // largest of the preset genes, so the window is 1.4 Mb rather than 1.2 to keep a
        // comparable flank on either side. Still inside the 2 Mb cap at 10 kbp.
        chrom: 'chr6', start: 23_400_000, end: 25_200_000, resolution: '10kbp',
        a: { lineage: 'Neural',   disease: 'Healthy', label: 'Neural / healthy' },
        b: { lineage: 'Lymphoid', disease: 'Healthy', label: 'Lymphoid / healthy' },
      },
      // A reciprocal pair over the same two healthy lineages. Each names the lineage
      // expected to stand apart as group A, so the two read as mirror images rather than
      // as two unrelated comparisons — and if both showed the same side winning, that
      // would be a sign the contrast is tracking something other than the locus.
      {
        label: 'IKZF1 — lymphoid vs cardiac (healthy)',
        note: 'IKZF1 is Ikaros, the lymphoid lineage transcription factor, so lymphoid is '
            + 'the side expected to differ.',
        chrom: 'chr7', start: 49_450_000, end: 51_250_000, resolution: '10kbp',
        a: { lineage: 'Lymphoid', disease: 'Healthy', label: 'Lymphoid / healthy' },
        b: { lineage: 'Cardiac',  disease: 'Healthy', label: 'Cardiac / healthy' },
      },
      {
        label: 'HOXA1 loops — lymphoid vs epithelial (healthy)',
        note: 'Expect the same contacts on both sides: the HOXA1 promoter contacts around '
            + '26.69 and 26.87 Mb, far outside the cluster, are present in every healthy '
            + 'lineage at two to seven times the expected level. Their height is not fixed: '
            + 'the 26.69 Mb contact is similar in lymphoid and epithelial maps, while the '
            + '26.87 Mb one is about 1.6 times stronger in epithelial maps. Shared presence '
            + 'with a quantitative difference, not a contact that one lineage lacks.',
        chrom: 'chr7', start: 26_500_000, end: 27_500_000, resolution: '10kbp',
        a: { lineage: 'Lymphoid',   disease: 'Healthy', label: 'Lymphoid / healthy' },
        b: { lineage: 'Epithelial', disease: 'Healthy', label: 'Epithelial / healthy' },
      },
      {
        label: 'TP53 — epithelial cancer vs healthy',
        note: 'Same lineage on both sides, but not the same tissues: the cancer side is mostly '
            + 'prostate (96 of 232) and breast, while healthy epithelium has only 2 prostate '
            + 'samples. Tissue therefore differs along with disease state; for a like-for-like '
            + 'contrast, set a tissue on both sides (colon, breast and lung have both).',
        chrom: 'chr17', start: 6_800_000, end: 8_600_000, resolution: '10kbp',
        a: { lineage: 'Epithelial', disease: 'Cancer',  label: 'Epithelial / cancer' },
        b: { lineage: 'Epithelial', disease: 'Healthy', label: 'Epithelial / healthy' },
      },
    ];

    // ── set the region from a gene ────────────────────────────────────────────
    //
    // Looking a locus up elsewhere and typing coordinates back in was the main friction
    // in this form, and it is the step most likely to introduce an error nothing checks:
    // a digit dropped from a coordinate still produces a valid query, just of the wrong
    // place.
    regionGene = signal('');
    regionGeneFlank = signal(500_000);   // 1 Mb window by default
    regionGeneLoading = signal(false);
    regionGeneInfo = signal<string>('');

    setRegionFromGene(): void {
      const name = this.regionGene().trim();
      if (!name) return;

      this.regionGeneLoading.set(true);
      this.regionGeneInfo.set('');

      this.http.get<any>('/api/v1/annotations/gene', {
        params: { name, flank: String(this.regionGeneFlank()) },
      }).subscribe({
        next: g => {
          this.compareChrom.set(g.chrom);
          this.compareStart.set(g.window_start);
          this.compareEnd.set(g.window_end);
          // A preset no longer describes what is in the fields, so stop claiming it does.
          this.selectedPreset.set('');
          this.selectedComparison.set('');

          const mb = (v: number) => (v / 1e6).toFixed(2);
          // Says which TSS was used and on which strand, because for a minus-strand gene
          // the window sits on the other side of the annotation than most people picture.
          let msg = `${g.name} ${g.strand} · TSS ${g.chrom}:${g.tss.toLocaleString()}`
                  + ` · window ${mb(g.window_start)}–${mb(g.window_end)} Mb`;
          if (g.n_transcripts > 1) msg += ` · span over ${g.n_transcripts} transcripts`;
          if (g.other_chroms?.length) msg += ` · also on ${g.other_chroms.join(", ")} (not used)`;
          this.regionGeneInfo.set(msg);
          this.regionGeneLoading.set(false);
        },
        error: err => {
          this.regionGeneInfo.set(err?.error?.detail ?? `Could not locate ${name}.`);
          this.regionGeneLoading.set(false);
        },
      });
    }

    selectedComparison = signal('');

    /** Apply a whole comparison: locus and both groups.
     *
     * Clears every group field it does not set, rather than layering onto whatever was
     * there — a leftover cell type or tissue from a previous query would silently narrow
     * the preset into something that is no longer the comparison named on the label.
     */
    applyComparisonPreset(label: string): void {
      this.selectedComparison.set(label);
      const c = this.COMPARISON_PRESETS.find(x => x.label === label);
      if (!c) return;

      this.compareChrom.set(c.chrom);
      this.compareStart.set(c.start);
      this.compareEnd.set(c.end);
      this.compareResolution.set(c.resolution);
      this.selectedPreset.set('');

      this.groupALineage.set(c.a.lineage ?? '');
      this.groupADisease.set(c.a.disease ?? '');
      this.groupATissue.set(c.a.tissue ?? '');
      this.groupACancer.set(c.a.cancerType ?? '');
      this.groupACellType.set(c.a.cellType ?? '');
      this.groupASampleType.set('');

      this.groupBLineage.set(c.b.lineage ?? '');
      this.groupBDisease.set(c.b.disease ?? '');
      this.groupBTissue.set(c.b.tissue ?? '');
      this.groupBCancer.set(c.b.cancerType ?? '');
      this.groupBCellType.set(c.b.cellType ?? '');
      this.groupBSampleType.set('');
    }

    /** The note for the applied comparison, shown under the picker. */
    activeComparisonNote = computed(() =>
      this.COMPARISON_PRESETS.find(x => x.label === this.selectedComparison())?.note ?? '');

    /** Apply a preset to the region fields. A shortcut that writes the normal signals —
     * the manual inputs stay authoritative and editable afterwards. */
    applyRegionPreset(label: string): void {
      this.selectedPreset.set(label);
      const p = this.REGION_PRESETS.find(x => x.label === label);
      if (!p) return;
      this.compareChrom.set(p.chrom);
      this.compareStart.set(p.start);
      this.compareEnd.set(p.end);
      this.compareResolution.set(p.resolution);
    }

    private readonly COMPARE_LIMITS: Record<string, number> = {
      '10kbp':  2_000_000,
      '50kbp':  10_000_000,
      '100kbp': 20_000_000,
    };

    compareRegionSize = computed(() => this.compareEnd() - this.compareStart());
    compareRegionLimit = computed(() => this.COMPARE_LIMITS[this.compareResolution()] ?? 10_000_000);
    compareRegionTooLarge = computed(() => this.compareRegionSize() > this.compareRegionLimit());

    groupALineage = signal('');
    groupACellType = signal('');
    groupATissue = signal('');
    groupADisease = signal('');
    groupACancer = signal('');
    groupASampleType = signal('');

    groupBLineage = signal('');
    groupBCellType = signal('');
    groupBTissue = signal('');
    groupBDisease = signal('');
    groupBCancer = signal('');
    groupBSampleType = signal('');

    /** True when both groups resolve to the same sample set.
     *
     * Comparing a group with itself yields a matrix that is zero everywhere by
     * construction, which reads as "no difference between these biological groups" rather
     * than "you compared the same thing twice". Easy to hit by opening the tool and
     * pressing Compare before touching either filter set, since both then default to the
     * whole atlas.
     *
     * Compares the filter selections rather than the resolved AtlasID lists: two different
     * filter combinations that happen to select the same samples today are still a
     * meaningful thing to ask for, and would silently stop working as the atlas grows. */
    compareGroupsIdentical = computed(() =>
      this.groupASampleType() === this.groupBSampleType() &&
      this.groupALineage()    === this.groupBLineage() &&
      this.groupACellType()   === this.groupBCellType() &&
      this.groupADisease()    === this.groupBDisease() &&
      this.groupACancer()     === this.groupBCancer() &&
      this.groupATissue()      === this.groupBTissue()
    );

    /** True when neither group is filtered at all — the identical case that is easiest to
     *  hit by accident, worth its own wording. */
    compareGroupsUnfiltered = computed(() =>
      !this.groupASampleType() && !this.groupALineage() && !this.groupACellType() &&
      !this.groupADisease() && !this.groupACancer() && !this.groupATissue() &&
      !this.groupBSampleType() && !this.groupBLineage() && !this.groupBCellType() &&
      !this.groupBDisease() && !this.groupBCancer() && !this.groupBTissue()
    );

    private matchesGroupA(row: MetadataRow): boolean {
      if (this.groupASampleType() && row.AtlasSampleType !== this.groupASampleType()) return false;
      if (this.groupALineage() && row.AtlasCellLineage !== this.groupALineage()) return false;
      if (this.groupACellType() && row.AtlasCellType !== this.groupACellType()) return false;
      if (this.groupADisease() && row.DiseaseType !== this.groupADisease()) return false;
      if (this.groupACancer() && row.CancerType !== this.groupACancer()) return false;
      if (this.groupATissue() && row.AtlasTissue !== this.groupATissue()) return false;
      return true;
    }

    groupACountAll = computed(() =>
      this.metadata().filter(row => this.matchesGroupA(row)).length);

    groupACount = computed(() =>
      this.metadata().filter(row => this.matchesGroupA(row) && this.passesCis(row)).length);

    private matchesGroupB(row: MetadataRow): boolean {
      if (this.groupBSampleType() && row.AtlasSampleType !== this.groupBSampleType()) return false;
      if (this.groupBLineage() && row.AtlasCellLineage !== this.groupBLineage()) return false;
      if (this.groupBCellType() && row.AtlasCellType !== this.groupBCellType()) return false;
      if (this.groupBDisease() && row.DiseaseType !== this.groupBDisease()) return false;
      if (this.groupBCancer() && row.CancerType !== this.groupBCancer()) return false;
      if (this.groupBTissue() && row.AtlasTissue !== this.groupBTissue()) return false;
      return true;
    }

    groupBCountAll = computed(() =>
      this.metadata().filter(row => this.matchesGroupB(row)).length);

    groupBCount = computed(() =>
      this.metadata().filter(row => this.matchesGroupB(row) && this.passesCis(row)).length);

    private compareSub?: Subscription;
    stopCompare() {
      this.compareSub?.unsubscribe();
      this.compareSub = undefined;
      this.compareLoading.set(false);
      this.compareError.set('Stopped.');
    }

    loadCompare() {
      this.compareResult.set(null);   // the old comparison leaves the view while the new one loads
      this.compareLoading.set(true);
      this.compareError.set('');

      const params: any = {
        chrom: this.compareChrom(),
        start: String(this.compareStart()),
        end: String(this.compareEnd()),
        resolution: this.compareResolution(),
      };
      if (this.groupALineage()) params.AtlasCellLineage_A = this.groupALineage();
      if (this.groupACellType()) params.AtlasCellType_A = this.groupACellType();
      if (this.groupATissue()) params.AtlasTissue_A = this.groupATissue();
      if (this.groupADisease()) params.DiseaseType_A = this.groupADisease();
      if (this.groupACancer()) params.CancerType_A = this.groupACancer();
      if (this.groupASampleType()) params.AtlasSampleType_A = this.groupASampleType();
      if (this.groupBLineage()) params.AtlasCellLineage_B = this.groupBLineage();
      if (this.groupBCellType()) params.AtlasCellType_B = this.groupBCellType();
      if (this.groupBTissue()) params.AtlasTissue_B = this.groupBTissue();
      if (this.groupBDisease()) params.DiseaseType_B = this.groupBDisease();
      if (this.groupBCancer()) params.CancerType_B = this.groupBCancer();
      if (this.groupBSampleType()) params.AtlasSampleType_B = this.groupBSampleType();

      this.compareSub?.unsubscribe();
      this.compareJobStatus.set('queued');
      // A server-side job: Stop (or a new comparison) cancels the query on the server too.
      this.compareSub = this.queryJobs.run<any>('/api/v1/regions/compare_groups', this.withCis(params),
        s => this.compareJobStatus.set(s)).subscribe({
        next: (result: any) => {
          this.compareResult.set(result);
          this.compareOpen.set(true);
          this.compareLoading.set(false);
        },
        error: (err) => {
          this.compareError.set(err?.error?.detail ?? 'Failed to load comparison');
          this.compareLoading.set(false);
        },
      });

      this.loadCompareTracks();
    }

    // ── Annotation tracks for the compare matrix ──────────────────────────
    // Genes and a per-group compartment rank profile, drawn above the matrix so a
    // differential block can be read against something biological.
    compareGenes = signal<any[]>([]);
    compareRankA = signal<any | null>(null);
    compareRankB = signal<any | null>(null);

    /** Fetched alongside the comparison, never blocking it: each failure clears only its
     *  own track, so the matrix still renders if annotations are unavailable. */
    /** The previous comparison's track requests: cancelled when a new comparison starts, so an
     *  older region's genes or ranks arriving late can no longer be drawn over the new one. */
    private compareTrackSubs = new Subscription();

    private loadCompareTracks() {
      this.compareTrackSubs.unsubscribe();
      this.compareTrackSubs = new Subscription();
      this.compareGenes.set([]);
      this.compareRankA.set(null);
      this.compareRankB.set(null);
      const chrom = this.compareChrom();
      const start = this.compareStart();
      const end   = this.compareEnd();

      this.compareTrackSubs.add(this.http.get<any[]>('/api/v1/annotations/genes', {
        params: { chrom, start: String(start), end: String(end) },
      }).subscribe({
        next: rows => this.compareGenes.set(rows ?? []),
        error: () => this.compareGenes.set([]),
      }));

      // Always 50kbp, independent of the contact resolution.
      //
      // The rank panel is an annotation of the region, not a view of the contact matrix,
      // so there is no reason to tie its bin size to the matrix's. Compartments are
      // megabase-scale features: 10kbp bins resolve nothing extra about them and cost
      // five times the rows to aggregate across the group. It also removes the awkward
      // mapping this used to need — rank_profile accepts only 10kbp/50kbp while the
      // matrix also offers 100kbp, so coarse comparisons already fell back to 50kbp.
      const res = '50kbp';

      const rankParams = (g: 'A' | 'B') => {
        const p: any = { chrom, start: String(start), end: String(end), resolution: res };
        const pick = (v: string, key: string) => { if (v) p[key] = v; };
        if (g === 'A') {
          pick(this.groupALineage(),   'AtlasCellLineage');
          pick(this.groupACellType(),  'AtlasCellType');
          pick(this.groupATissue(),     'AtlasTissue');
          pick(this.groupADisease(),   'DiseaseType');
          pick(this.groupACancer(),    'CancerType');
          pick(this.groupASampleType(),'AtlasSampleType');
        } else {
          pick(this.groupBLineage(),   'AtlasCellLineage');
          pick(this.groupBCellType(),  'AtlasCellType');
          pick(this.groupBTissue(),     'AtlasTissue');
          pick(this.groupBDisease(),   'DiseaseType');
          pick(this.groupBCancer(),    'CancerType');
          pick(this.groupBSampleType(),'AtlasSampleType');
        }
        return p;
      };

      this.compareTrackSubs.add(this.http.get('/api/v1/compartments/rank_profile', { params: this.withCis(rankParams('A')) })
        .subscribe({ next: r => this.compareRankA.set(r), error: () => this.compareRankA.set(null) }));
      this.compareTrackSubs.add(this.http.get('/api/v1/compartments/rank_profile', { params: this.withCis(rankParams('B')) })
        .subscribe({ next: r => this.compareRankB.set(r), error: () => this.compareRankB.set(null) }));
    }

    resetCompare() {
      this.compareResult.set(null);
      this.compareError.set('');
      this.compareDiff.set(false);
      this.compareGenes.set([]);
      this.compareRankA.set(null);
      this.compareRankB.set(null);
    }

    // ── Rank profiles (standalone, up to 5) ───────────────────────────────
    readonly MAX_RANK_PROFILES = 5;
    rpProfiles = signal<any[]>([]);
    rpLoading = signal(false);
    rpError = signal('');
    rpOpen = signal(true);

    rpControlsOpen = signal(true);
    rpChrom = signal('chr7');
    rpResolution = signal<'10kbp' | '50kbp'>('50kbp');
    rpStart = signal<number | null>(null);
    rpEnd = signal<number | null>(null);

    // A rank profile describes one region. When the region changes, the profiles on screen
    // describe another one, and overlaying the next query on them mixed coordinates; they are
    // cleared as soon as chromosome, start, end or resolution change.
    private lastRpRegion = '';
    private rpRegionReset = effect(() => {
      const key = `${this.rpChrom()}|${this.rpStart()}|${this.rpEnd()}|${this.rpResolution()}`;
      if (this.lastRpRegion && key !== this.lastRpRegion) {
        untracked(() => { this.rpProfiles.set([]); this.rpError.set(''); });
      }
      this.lastRpRegion = key;
    }, { allowSignalWrites: true });

    // Entry unit for the rank-profile coordinates; these are optional (null = whole
    // chromosome), so null has to survive the round trip rather than becoming 0.
    rpUnit = signal<CoordUnit>(DEFAULT_COORD_UNIT);

    rpPreset = signal('');

    /** Apply a locus preset to the rank-profile fields.
     *
     * Shares REGION_PRESETS with Compare Regions so the two tools name the same places,
     * and writes the ordinary signals so the fields stay editable afterwards.
     *
     * Resolution needs clamping rather than copying. Compare Regions offers 100 kbp and
     * compartments do not — routers/compartments.py types the resolution as
     * Literal["10kbp","50kbp"] — so a 100 kbp preset would set a value the endpoint
     * rejects. None of the current presets is 100 kbp; this is here so adding one later
     * cannot quietly break this tool.
     */
    applyRankPreset(label: string): void {
      this.rpPreset.set(label);
      const p = this.REGION_PRESETS.find(x => x.label === label);
      if (!p) return;
      this.rpChrom.set(p.chrom);
      this.rpStart.set(p.start);
      this.rpEnd.set(p.end);
      this.rpResolution.set(p.resolution === '10kbp' ? '10kbp' : '50kbp');
    }

    /** Clearing the preset returns to the whole chromosome, which is the rank profile's
     *  natural view — the loci are ~1-1.8 Mb, a few hundred bins at 10 kbp. */
    clearRankPreset(): void {
      this.rpPreset.set('');
      this.rpStart.set(null);
      this.rpEnd.set(null);
    }

    rpStartDisplay = computed(() => fromBp(this.rpStart(), this.rpUnit()));
    rpEndDisplay   = computed(() => fromBp(this.rpEnd(),   this.rpUnit()));

    setRpStart(v: string | number | null): void {
      this.rpStart.set(v === null || v === '' ? null : toBp(+v, this.rpUnit()));
    }
    setRpEnd(v: string | number | null): void {
      this.rpEnd.set(v === null || v === '' ? null : toBp(+v, this.rpUnit()));
    }

    coordStep(unit: CoordUnit): number { return stepFor(unit); }

    rpSampleType = signal('');
    rpLineage = signal('');
    rpCellType = signal('');
    rpDisease = signal('');
    rpCancer = signal('');
    rpTissue = signal('');

    private matchesRp(row: MetadataRow): boolean {
      if (this.rpSampleType() && row.AtlasSampleType !== this.rpSampleType()) return false;
      if (this.rpLineage() && row.AtlasCellLineage !== this.rpLineage()) return false;
      if (this.rpCellType() && row.AtlasCellType !== this.rpCellType()) return false;
      if (this.rpDisease() && row.DiseaseType !== this.rpDisease()) return false;
      if (this.rpCancer() && row.CancerType !== this.rpCancer()) return false;
      if (this.rpTissue() && row.AtlasTissue !== this.rpTissue()) return false;
      return true;
    }

    rpSampleCountAll = computed(() =>
      this.metadata().filter(row => this.matchesRp(row)).length);

    rpSampleCount = computed(() =>
      this.metadata().filter(row => this.matchesRp(row) && this.passesCis(row)).length);

    mainOpts = computed(() => {
      const s = this.atlasSampleType(), ln = this.atlasCellLineage(),
            ct = this.atlasCellType(),   di = this.diseaseType(),
            ca = this.cancerType(),      or = this.atlasTissue();
      return {
        sampleTypes: this.availFor('sampleType', {lineage:ln, cellType:ct, disease:di, cancer:ca, tissue:or}),
        lineages:    this.availFor('lineage',     {sampleType:s, cellType:ct, disease:di, cancer:ca, tissue:or}),
        cellTypes:   this.availFor('cellType',    {sampleType:s, lineage:ln, disease:di, cancer:ca, tissue:or}),
        diseases:    this.availFor('disease',     {sampleType:s, lineage:ln, cellType:ct, cancer:ca, tissue:or}),
        cancers:     this.availFor('cancer',      {sampleType:s, lineage:ln, cellType:ct, disease:di, tissue:or}),
        tissues:      this.availFor('tissue',       {sampleType:s, lineage:ln, cellType:ct, disease:di, cancer:ca}),
      };
    });

    groupAOpts = computed(() => {
      const s = this.groupASampleType(), ln = this.groupALineage(),
            ct = this.groupACellType(),   di = this.groupADisease(),
            ca = this.groupACancer(),     or = this.groupATissue();
      return {
        sampleTypes: this.availFor('sampleType', {lineage:ln, cellType:ct, disease:di, cancer:ca, tissue:or}),
        lineages:    this.availFor('lineage',     {sampleType:s, cellType:ct, disease:di, cancer:ca, tissue:or}),
        cellTypes:   this.availFor('cellType',    {sampleType:s, lineage:ln, disease:di, cancer:ca, tissue:or}),
        diseases:    this.availFor('disease',     {sampleType:s, lineage:ln, cellType:ct, cancer:ca, tissue:or}),
        cancers:     this.availFor('cancer',      {sampleType:s, lineage:ln, cellType:ct, disease:di, tissue:or}),
        tissues:      this.availFor('tissue',       {sampleType:s, lineage:ln, cellType:ct, disease:di, cancer:ca}),
      };
    });

    groupBOpts = computed(() => {
      const s = this.groupBSampleType(), ln = this.groupBLineage(),
            ct = this.groupBCellType(),   di = this.groupBDisease(),
            ca = this.groupBCancer(),     or = this.groupBTissue();
      return {
        sampleTypes: this.availFor('sampleType', {lineage:ln, cellType:ct, disease:di, cancer:ca, tissue:or}),
        lineages:    this.availFor('lineage',     {sampleType:s, cellType:ct, disease:di, cancer:ca, tissue:or}),
        cellTypes:   this.availFor('cellType',    {sampleType:s, lineage:ln, disease:di, cancer:ca, tissue:or}),
        diseases:    this.availFor('disease',     {sampleType:s, lineage:ln, cellType:ct, cancer:ca, tissue:or}),
        cancers:     this.availFor('cancer',      {sampleType:s, lineage:ln, cellType:ct, disease:di, tissue:or}),
        tissues:      this.availFor('tissue',       {sampleType:s, lineage:ln, cellType:ct, disease:di, cancer:ca}),
      };
    });

    rpOpts = computed(() => {
      const s = this.rpSampleType(), ln = this.rpLineage(),
            ct = this.rpCellType(),   di = this.rpDisease(),
            ca = this.rpCancer(),     or = this.rpTissue();
      return {
        sampleTypes: this.availFor('sampleType', {lineage:ln, cellType:ct, disease:di, cancer:ca, tissue:or}),
        lineages:    this.availFor('lineage',     {sampleType:s, cellType:ct, disease:di, cancer:ca, tissue:or}),
        cellTypes:   this.availFor('cellType',    {sampleType:s, lineage:ln, disease:di, cancer:ca, tissue:or}),
        diseases:    this.availFor('disease',     {sampleType:s, lineage:ln, cellType:ct, cancer:ca, tissue:or}),
        cancers:     this.availFor('cancer',      {sampleType:s, lineage:ln, cellType:ct, disease:di, tissue:or}),
        tissues:      this.availFor('tissue',       {sampleType:s, lineage:ln, cellType:ct, disease:di, cancer:ca}),
      };
    });

    /** RefSeq features under the rank profile's window. */
    rpGenes = signal<any[]>([]);

    /** True when the profile covers a whole chromosome, so no gene track is drawn. */
    rpWholeChrom = computed(() => this.rpStart() === null || this.rpEnd() === null);

    /** Fetch the gene track for the rank profile's window.
     *
     * Only for a bounded region. Over a whole chromosome the annotation is ~1 MB — 8,739
     * features on chr1 — and every one of them renders sub-pixel, so drawGeneTrack falls
     * back to a density band: a megabyte spent to draw grey. The track appears once a
     * region is set, which is also when gene models are legible.
     *
     * Failure clears the track rather than surfacing an error: the annotation is context
     * for the rank trace, and losing it should not look like the rank query failed.
     */
    /** Latest gene-track request; a newer region cancels it so an older answer cannot win. */
    private rankGenesSub?: Subscription;

    private loadRankGenes(): void {
      this.rankGenesSub?.unsubscribe();
      const start = this.rpStart();
      const end = this.rpEnd();
      if (start === null || end === null) {
        this.rpGenes.set([]);
        return;
      }
      this.rankGenesSub = this.http.get<any[]>('/api/v1/annotations/genes', {
        params: { chrom: this.rpChrom(), start: String(start), end: String(end) },
      }).subscribe({
        next: rows => this.rpGenes.set(rows ?? []),
        error: () => this.rpGenes.set([]),
      });
    }

    addRankProfile() {
      if (this.rpProfiles().length >= this.MAX_RANK_PROFILES) {
        this.rpError.set(`Maximum ${this.MAX_RANK_PROFILES} rank profiles reached.`);
        return;
      }
      this.rpLoading.set(true);
      this.rpError.set('');
      this.loadRankGenes();

      const params: any = {
        chrom: this.rpChrom(),
        resolution: this.rpResolution(),
      };
      if (this.rpStart() !== null) params.start = this.rpStart();
      if (this.rpEnd() !== null) params.end = this.rpEnd();
      if (this.rpSampleType()) params.AtlasSampleType = this.rpSampleType();
      if (this.rpLineage()) params.AtlasCellLineage = this.rpLineage();
      if (this.rpCellType()) params.AtlasCellType = this.rpCellType();
      if (this.rpDisease()) params.DiseaseType = this.rpDisease();
      if (this.rpCancer()) params.CancerType = this.rpCancer();
      if (this.rpTissue()) params.AtlasTissue = this.rpTissue();

      this.http.get('/api/v1/compartments/rank_profile', { params: this.withCis(params) }).subscribe({
        next: (result: any) => {
          this.rpProfiles.update(items => [...items, result]);
          this.rpOpen.set(true);
          this.rpLoading.set(false);
        },
        error: (err) => {
          this.rpError.set(err?.error?.detail ?? 'Failed to load rank profile');
          this.rpLoading.set(false);
        },
      });
    }

    removeRankProfile(index: number) {
      this.rpProfiles.update(items => items.filter((_, i) => i !== index));
    }

    resetRankProfiles() {
      this.rpProfiles.set([]);
      this.rpError.set('');
    }

    resetCompareFilters() {
      this.groupALineage.set('');
      this.groupACellType.set('');
      this.groupATissue.set('');
      this.groupADisease.set('');
      this.groupACancer.set('');
      this.groupASampleType.set('');
      this.groupBLineage.set('');
      this.groupBCellType.set('');
      this.groupBTissue.set('');
      this.groupBDisease.set('');
      this.groupBCancer.set('');
      this.groupBSampleType.set('');
    }

    private availFor(
      field: string,
      f: { sampleType?: string; lineage?: string; cellType?: string;
           disease?: string; cancer?: string; tissue?: string }
    ): string[] {
      const COL: Record<string, string> = {
        sampleType: 'AtlasSampleType', lineage: 'AtlasCellLineage',
        cellType: 'AtlasCellType', disease: 'DiseaseType',
        cancer: 'CancerType', tissue: 'AtlasTissue',
      };
      const rows = this.metadata().filter(row =>
        Object.entries(f).every(([k, v]) => !v || row[COL[k]] === v)
      );
      const col = COL[field] ?? field;
      return [...new Set(rows.map((r: any) => r[col]).filter((v: any) => v?.trim()))]
        .sort() as string[];
    }

  onSelectedBins(_bins: any[]): void {}

}
