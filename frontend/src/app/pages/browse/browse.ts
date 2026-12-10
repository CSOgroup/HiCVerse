import { Component, OnInit, computed, signal, inject } from '@angular/core';
import { MetadataService } from '../../services/metadata.service';
import { HttpClient, HttpParams } from '@angular/common/http';
import {
  NgFor,
  NgIf,
  DecimalPipe,
  NgSwitch,
  NgSwitchCase,
  NgSwitchDefault
} from '@angular/common';

import { FormsModule } from '@angular/forms';

import { CollectionOverviewComponent } from '../../components/collection-overview/collection-overview';
import { MetadataSchemaComponent } from '../../components/metadata-schema/metadata-schema';
import { SampleRequestComponent } from '../../components/sample-request/sample-request';
import { EmbargoBannerComponent } from '../../components/shared/embargo-banner';
import { SiteConfigService } from '../../services/site-config.service';

type BrowseRow = {
  [key: string]: any;

  AtlasID: string;
  AtlasEntry: string;
  AtlasSampleGroup: string;
  AtlasSampleType: string;
  AtlasSampleSubtype: string;
  // Release 2 renamed AtlasOrgan to AtlasTissue. The old name survives in the master as
  // an alias — identical in all 1040 rows — but nothing reads it: an alias that is still
  // used is an alias that never gets dropped.
  AtlasTissue: string;
  AtlasCellLineName: string;
  AtlasGermline: string;
  AtlasCellLineage: string;
  AtlasCellType: string;
  AtlasCellSubtype: string;
  DiseaseType: string;
  CancerType: string;
  TCGAcode: string;
  LabOfOrigin: string;
  GeneticMod: string;
  Source: string;
  Included_Trans_Contacts: string;
  Hyperlink: string;
  Assay: string;
  RE_type: string;
  total_cis_contacts: number | null;
  total_long_range_gt20kb: number | null;
  short_long_ratio: number | null;
  trans_total: number | null;
  PaperDOI: string;
  InputHicData: string;
  Perturbed: string;
  // From the mcool file-attribute table, joined onto the master by chromapi. NOT the
  // master's own Resolutions_MCOOL / Normalizations_MCOOL, which were generated before
  // the 73 reharmonised samples were rebuilt and still describe their .hic inputs.
  AvailableResolutions: string;
  Normalizations: string;
  NormalizationsAllRes: string;
  weight_points_to: string;
  ChromNaming: string;
  nChromosomes: number | null;
  HiGlassUID: string;
  // Not metadata — column keys for the Downloads group, so a download can be toggled
  // and ordered through the same panel as everything else. Never read as a value; the
  // template switches on the key and renders a link.
  subcompDownload?: never;
  tadDownload?: never;
  hicDownload?: never;
  sourceLink?: never;
  mcool_UUID?: string;
  subcomp_UUID?: string;
};

/** Sections of the "Select metadata to show" panel.
 *
 * The table has 30-odd columns and a flat checkbox grid gives no hint which are
 * curation, which are QC and which describe the file — so people scan the whole list
 * every time. The order here is the order they appear.
 */
// Contact measurements only: the platform shows measurements and leaves pass/fail to the user
// (QC verdicts and compartment QC live in the analysis-paper table, not in the served metadata).
const COLUMN_GROUPS = ['Main curation', 'Contact measurements', 'File attributes', 'Downloads'] as const;
type ColumnGroup = (typeof COLUMN_GROUPS)[number];

type ColumnDef = {
  key: keyof BrowseRow;
  label: string;
  visible: boolean;
  always: boolean;
  group: ColumnGroup;
  numeric?: boolean;
  link?: boolean;
  /** Rendered greyed out with `hint` as its tooltip, instead of as data. */
  pending?: boolean;
  hint?: string;
};

@Component({
  selector: 'app-browse',
  standalone: true,
  imports: [
    NgFor,
    NgIf,
    FormsModule,
    DecimalPipe,
    NgSwitch,
    NgSwitchCase,
    NgSwitchDefault,
    CollectionOverviewComponent,
    MetadataSchemaComponent,
    SampleRequestComponent,
    EmbargoBannerComponent
  ],
  templateUrl: './browse.html',
  styleUrl: './browse.css',
})
export class Browse implements OnInit {
    private metadataService = inject(MetadataService);
    private http = inject(HttpClient);
    /** Download embargo: download controls render greyed with this reason as the tooltip. */
    readonly site = inject(SiteConfigService);
  allData = signal<BrowseRow[]>([]);
  /** The rows exactly as the API returned them, every field.
   *
   * `allData` is the table's shape - the subset of fields Browse shows as columns. The
   * schema section describes the whole master, and handing it the table's subset made 9
   * of its 29 fields (all of Processing, most of QC) read as "0 values, 1040 blank".
   * Widening BrowseRow instead would put columns on the table type that are not table
   * columns. */
  rawData = signal<Record<string, unknown>[]>([]);
  filteredData = signal<BrowseRow[]>([]);

  searchText = '';

  selectedTissue = '';
  selectedCellLineage = '';
  selectedCellType = '';
  selectedDiseaseType = '';
  selectedCancerType = '';

  tissues = signal<string[]>([]);
  cellLineages = signal<string[]>([]);
  cellTypes = signal<string[]>([]);
  diseaseTypes = signal<string[]>([]);
  cancerTypes = signal<string[]>([]);

  loading = signal(false);
  error = signal('');
  showColumnPanel = signal(false);

  // Which section of the Collection page is open. null = show the gallery.
  activeTab = signal<'numbers' | 'schema' | 'explore' | 'request' | null>(null);

  readonly SECTIONS: { key: 'numbers' | 'schema' | 'explore' | 'request'; title: string; description: string }[] = [
    { key: 'numbers', title: 'Collection in numbers',
      description: 'Sample counts across biological, disease and technical metadata.' },
    { key: 'schema', title: 'Metadata schema',
      description: 'What we record, how the categories relate, and the curation decisions behind them.' },
    { key: 'explore', title: 'Explore & download',
      description: 'Filter and sort the full metadata table; download maps and the metadata CSV.' },
    { key: 'request', title: 'Request addition',
      description: 'Submit a sample sheet to propose new datasets for the atlas.' },
  ];

  /** Under the download embargo the Explore card must not promise downloads. */
  sectionTitle(s: { key: string; title: string }): string {
    return s.key === 'explore' && this.site.downloadsEmbargo() ? 'Explore & filter' : s.title;
  }

  sectionDescription(s: { key: string; description: string }): string {
    return s.key === 'explore' && this.site.downloadsEmbargo()
      ? 'Filter and sort the full metadata table; downloads open at publication.'
      : s.description;
  }

  currentPage = signal(1);
  pageSize = signal(20);
  pageSizeOptions = [10, 20, 25, 50, 100, 250];

  /** Columns that render a link rather than a value; clicking their header sorts
   *  nothing, so sortBy() ignores them. */
  private readonly UNSORTABLE = new Set<string>([
    'hicDownload', 'sourceLink', 'subcompDownload', 'tadDownload',
  ]);

  sortField = signal<keyof BrowseRow>('AtlasID');
  sortDirection = signal<'asc' | 'desc'>('asc');

  columns = signal<ColumnDef[]>([
    // ---- Main curation ----------------------------------------------------------
    { key: 'AtlasID', label: 'AtlasID', visible: true, always: true, group: 'Main curation' },
    { key: 'AtlasEntry', label: 'AtlasEntry', visible: false, always: false, group: 'Main curation' },
    { key: 'AtlasCellLineage', label: 'Cell lineage', visible: true, always: false, group: 'Main curation' },
    { key: 'DiseaseType', label: 'Disease type', visible: true, always: false, group: 'Main curation' },
    { key: 'AtlasTissue', label: 'Tissue', visible: false, always: false, group: 'Main curation' },
    { key: 'AtlasCellType', label: 'Cell type', visible: true, always: false, group: 'Main curation' },
    { key: 'AtlasSampleGroup', label: 'Sample group', visible: false, always: false, group: 'Main curation' },
    { key: 'AtlasSampleType', label: 'Sample type', visible: false, always: false, group: 'Main curation' },
    { key: 'AtlasSampleSubtype', label: 'Sample subtype', visible: false, always: false, group: 'Main curation' },
    { key: 'AtlasGermline', label: 'Germline', visible: false, always: false, group: 'Main curation' },
    { key: 'AtlasCellSubtype', label: 'Cell subtype', visible: false, always: false, group: 'Main curation' },
    { key: 'AtlasCellLineName', label: 'Cell line name', visible: false, always: false, group: 'Main curation' },
    { key: 'CancerType', label: 'Cancer type', visible: false, always: false, group: 'Main curation' },
    { key: 'TCGAcode', label: 'TCGA code', visible: false, always: false, group: 'Main curation' },
    { key: 'LabOfOrigin', label: 'Lab of origin', visible: false, always: false, group: 'Main curation' },
    { key: 'GeneticMod', label: 'Genetic mod.', visible: false, always: false, group: 'Main curation' },
    { key: 'Perturbed', label: 'Perturbed', visible: false, always: false, group: 'Main curation' },
    { key: 'Source', label: 'Source', visible: false, always: false, group: 'Main curation' },
    { key: 'PaperDOI', label: 'Paper DOI', visible: false, link: true, always: false, group: 'Main curation' },
    { key: 'Assay', label: 'Assay', visible: false, always: false, group: 'Main curation' },
    { key: 'RE_type', label: 'RE type', visible: false, always: false, group: 'Main curation' },

    // ---- QC ---------------------------------------------------------------------
    { key: 'total_cis_contacts', label: 'Total cis contacts', visible: false, numeric: true, always: false, group: 'Contact measurements' },
    { key: 'total_long_range_gt20kb', label: 'Long range >20kb', visible: false, numeric: true, always: false, group: 'Contact measurements' },
    { key: 'short_long_ratio', label: 'Short/long ratio', visible: false, numeric: true, always: false, group: 'Contact measurements' },
    { key: 'trans_total', label: 'Total trans contacts', visible: false, numeric: true, always: false, group: 'Contact measurements' },
    { key: 'Included_Trans_Contacts', label: 'Trans contacts included', visible: false, always: false, group: 'Contact measurements' },

    // ---- File attributes --------------------------------------------------------
    // Read from the mcool file table, which is rebuilt from the files themselves
    // (scripts/utils/build_mcool_fileattr.py) — not the master's Resolutions_MCOOL /
    // Normalizations_MCOOL, which are stale for the 73 reharmonised samples.
    { key: 'AvailableResolutions', label: 'MCOOL resolutions', visible: false, always: false, group: 'File attributes' },
    { key: 'Normalizations', label: 'MCOOL normalizations', visible: false, always: false, group: 'File attributes' },
    { key: 'NormalizationsAllRes', label: 'Normalizations (every resolution)', visible: false, always: false, group: 'File attributes' },
    { key: 'weight_points_to', label: 'weight → (default balancing)', visible: false, always: false, group: 'File attributes' },
    { key: 'ChromNaming', label: 'Chrom. naming', visible: false, always: false, group: 'File attributes' },
    { key: 'nChromosomes', label: 'Chromosomes', visible: false, numeric: true, always: false, group: 'File attributes' },

    // ---- Downloads --------------------------------------------------------------
    // Rendered as links rather than values; `pending` ones are announced, not offered.
    // The Hi-C download and the source link used to be fixed trailing columns outside
    // the column system, which made them the only two the panel could not turn off —
    // and put them beyond reach of reordering. Visible by default, so the table looks
    // the same until someone changes it.
    { key: 'hicDownload', label: 'Hi-C file download', visible: true, always: false, group: 'Downloads' },
    { key: 'sourceLink', label: 'Source link', visible: true, always: false, group: 'Downloads' },
    { key: 'subcompDownload', label: 'Subcompartments [Calder]', visible: false, always: false, group: 'Downloads' },
    { key: 'tadDownload', label: 'Consensus TADs', visible: false, always: false, group: 'Downloads',
      pending: true, hint: 'Work in progress' },
  ]);

  visibleColumns = computed(() => {
    return this.columns().filter(c => c.visible);
  });

  readonly COLUMN_GROUPS = COLUMN_GROUPS;

  /** The column list split into panel sections, empty groups dropped. */
  groupedColumns = computed(() =>
    COLUMN_GROUPS
      .map(name => ({ name, columns: this.columns().filter(c => c.group === name) }))
      .filter(g => g.columns.length > 0)
  );

  totalPages = computed(() => {
    return Math.max(1, Math.ceil(this.filteredData().length / this.pageSize()));
  });

  paginatedData = computed(() => {
    const start = (this.currentPage() - 1) * this.pageSize();
    return this.filteredData().slice(start, start + this.pageSize());
  });

  pageStart = computed(() => {
    if (this.filteredData().length === 0) return 0;
    return (this.currentPage() - 1) * this.pageSize() + 1;
  });

  pageEnd = computed(() => {
    return Math.min(this.currentPage() * this.pageSize(), this.filteredData().length);
  });


  ngOnInit() {
    this.loading.set(true);
    this.error.set('');

    this.metadataService.metadata$.subscribe({
      next: (data) => {
        console.log('Metadata loaded successfully:', data);

        if (!Array.isArray(data)) {
          this.error.set('Metadata API returned unexpected format.');
          this.loading.set(false);
          return;
        }

        const mappedData = data.map((row): BrowseRow => ({
          AtlasID: row.AtlasID ?? '',
          AtlasEntry: row.AtlasEntry ?? '',
          AtlasSampleGroup: row.AtlasSampleGroup ?? '',
          AtlasSampleType: row.AtlasSampleType ?? '',
          AtlasSampleSubtype: row.AtlasSampleSubtype ?? '',
          AtlasTissue: row.AtlasTissue ?? '',
          AtlasCellLineName: row.AtlasCellLineName ?? '',
          AtlasGermline: row.AtlasGermline ?? '',
          AtlasCellLineage: row.AtlasCellLineage ?? '',
          AtlasCellType: row.AtlasCellType ?? '',
          AtlasCellSubtype: row.AtlasCellSubtype ?? '',
          DiseaseType: row.DiseaseType ?? '',
          CancerType: row.CancerType ?? '',
          TCGAcode: row.TCGAcode ?? '',
          LabOfOrigin: row.LabOfOrigin ?? '',
          GeneticMod: row.GeneticMod ?? '',
          Source: row.Source ?? '',
          Included_Trans_Contacts: row.Included_Trans_Contacts ?? '',
          Hyperlink: row.Hyperlink ?? '',
          Assay: row.Assay ?? '',
          RE_type: row.RE_type ?? '',
          total_cis_contacts: this.toNumber(row.total_cis_contacts),
          total_long_range_gt20kb: this.toNumber(row.total_long_range_gt20kb),
          short_long_ratio: this.toNumber(row.short_long_ratio),
          trans_total: this.toNumber(row.trans_total ?? row.total_trans_contacts),
          PaperDOI: row.PaperDOI ?? '',
          InputHicData: row.InputHicData ?? '',
          Perturbed: row.Perturbed ?? '',
          AvailableResolutions: row.AvailableResolutions ?? row.Resolutions_MCOOL ?? '',
          Normalizations: row.Normalizations ?? row.Normalizations_MCOOL ?? '',
          NormalizationsAllRes: row.NormalizationsAllRes ?? '',
          weight_points_to: row.weight_points_to ?? '',
          ChromNaming: row.ChromNaming ?? '',
          nChromosomes: this.toNumber(row.nChromosomes),
          HiGlassUID: row.HiGlassUID ?? '',
          mcool_UUID: row.mcool_UUID || undefined,
          subcomp_UUID: row.subcomp_UUID || undefined,
        }));

        this.rawData.set(data as unknown as Record<string, unknown>[]);
        this.allData.set(mappedData);
        this.filteredData.set([...mappedData]);

        this.tissues.set(this.uniqueValues('AtlasTissue'));
        this.cellLineages.set(this.uniqueValues('AtlasCellLineage'));
        this.cellTypes.set(this.uniqueValues('AtlasCellType'));
        this.diseaseTypes.set(this.uniqueValues('DiseaseType'));
        this.cancerTypes.set(this.uniqueValues('CancerType'));

        this.sortData();
        this.currentPage.set(1);
        this.loading.set(false);
      },

      error: (err) => {
        console.error(err);
        this.error.set('Failed to load metadata from API.');
        this.loading.set(false);
      }
    });
  }

  toggleColumnPanel(): void {
    this.showColumnPanel.update(value => !value);
  }
    updateColumnVisibility(col: ColumnDef, checked: boolean): void {
	this.columns.update(cols =>
	    cols.map(c =>
		c.key === col.key ? { ...c, visible: checked } : c
		    )
			   );
    }
    
  toNumber(value: any): number | null {
    if (value === null || value === undefined || value === '') return null;
    const n = Number(value);
    return Number.isFinite(n) ? n : null;
  }

  uniqueValues(field: keyof BrowseRow): string[] {
    return [...new Set(
      this.allData()
        .map(row => row[field])
        .filter((v): v is string => typeof v === 'string' && v.trim().length > 0)
    )].sort();
  }

  applyFilters() {
    const q = this.searchText.toLowerCase().trim();

    const filtered = this.allData().filter((row) => {
      const matchesSearch =
        !q ||
        row.AtlasID.toLowerCase().includes(q) ||
        row.AtlasEntry.toLowerCase().includes(q) ||
        row.AtlasTissue.toLowerCase().includes(q) ||
        // Searchable so a reader can paste a DOI straight from a paper and get every
        // sample it published.
        // Only real DOIs are searchable here; otherwise "Reviewed" behaves like a DOI
        // shared by 194 samples.
        this.doiOf(row).toLowerCase().includes(q) ||
        row.AtlasCellLineName.toLowerCase().includes(q) ||
        row.AtlasCellLineage.toLowerCase().includes(q) ||
        row.AtlasCellType.toLowerCase().includes(q) ||
        row.LabOfOrigin.toLowerCase().includes(q) ||
        row.Source.toLowerCase().includes(q) ||
        row.DiseaseType.toLowerCase().includes(q) ||
        row.CancerType.toLowerCase().includes(q);

      return (
        matchesSearch &&
        (!this.selectedTissue || row.AtlasTissue === this.selectedTissue) &&
        (!this.selectedCellLineage || row.AtlasCellLineage === this.selectedCellLineage) &&
        (!this.selectedCellType || row.AtlasCellType === this.selectedCellType) &&
        (!this.selectedDiseaseType || row.DiseaseType === this.selectedDiseaseType) &&
        (!this.selectedCancerType || row.CancerType === this.selectedCancerType)
      );
    });

    this.filteredData.set(filtered);
    this.sortData();
    this.currentPage.set(1);
  }

  resetFilters() {
    this.searchText = '';
    this.selectedTissue = '';
    this.selectedCellLineage = '';
    this.selectedCellType = '';
    this.selectedDiseaseType = '';
    this.selectedCancerType = '';

    this.sortField.set('AtlasID');
    this.sortDirection.set('asc');
    this.filteredData.set([...this.allData()]);

    this.sortData();
    this.currentPage.set(1);
  }

  /** Template guard: link columns get no sort affordance in the header. */
  isUnsortable(field: keyof BrowseRow): boolean {
    return this.UNSORTABLE.has(field as string);
  }

  sortBy(field: keyof BrowseRow) {
    // Link columns hold no value to order by; sorting on one silently shuffled the
    // table into an arbitrary order, since every cell compared as undefined.
    if (this.UNSORTABLE.has(field as string)) return;

    if (this.sortField() === field) {
      this.sortDirection.set(this.sortDirection() === 'asc' ? 'desc' : 'asc');
    } else {
      this.sortField.set(field);
      this.sortDirection.set('asc');
    }

    this.sortData();
    this.currentPage.set(1);
  }

  onSortChange() {
    this.sortData();
    this.currentPage.set(1);
  }

  sortData() {
    const field = this.sortField();
    const dir = this.sortDirection() === 'asc' ? 1 : -1;

    const sorted = [...this.filteredData()].sort((a, b) => {
      const av = a[field];
      const bv = b[field];

      if (av === null || av === undefined || av === '') return 1;
      if (bv === null || bv === undefined || bv === '') return -1;

      if (typeof av === 'number' && typeof bv === 'number') {
        return (av - bv) * dir;
      }

      return String(av).localeCompare(String(bv)) * dir;
    });

    this.filteredData.set(sorted);
  }

  onPageSizeChange(value: number) {
    this.pageSize.set(Number(value));
    this.currentPage.set(1);
  }

  goToPreviousPage() {
    if (this.currentPage() > 1) {
      this.currentPage.update(page => page - 1);
    }
  }

  goToNextPage() {
    if (this.currentPage() < this.totalPages()) {
      this.currentPage.update(page => page + 1);
    }
  }
  mcoolDownloadLink(row: BrowseRow): string {
    return `/api/v1/files/${encodeURIComponent(row.AtlasID)}/mcool`;
  }

  /** A DOI, or '' when the column holds something else.
   *
   * PaperDOI is not only DOIs: 224 of the 1040 samples carry a curation status in it
   * instead — "Reviewed" for the 194 ENCODE and 4DN samples where the repository is the
   * citable record, plus "Unpublished" and "Review_pending". Building
   * `https://doi.org/<value>` from those produced 194 links that resolve to nothing, and
   * a search for "Reviewed" matched all 194 as if it were a DOI.
   *
   * So the value is treated as a DOI only when it looks like one, and the source link
   * stands in otherwise — for an ENCODE or 4DN sample that repository page *is* the
   * reference a reader wants.
   */
  private readonly DOI_RE = /^10\.\d{4,9}\/\S+$/;

  doiOf(row: BrowseRow): string {
    const v = (row.PaperDOI || '').trim();
    return this.DOI_RE.test(v) ? v : '';
  }

  subcompDownloadLink(row: BrowseRow): string {
    return `/api/v1/files/${encodeURIComponent(row.AtlasID)}/subcomp`;
  }

  /** Repositories that host their own .hic, so we can point at theirs.
   *
   * hicVerse does not serve .hic: every map is republished as .mcool, and hosting a
   * second copy in a second format doubles the storage for a file the depositor already
   * publishes. For 4DN and ENCODE that is a link away; for the NCBI and Custom samples
   * there is no equivalent landing page, so .hic is simply not offered.
   */
  private readonly HIC_SOURCES = new Set(['4DN', 'ENCODE']);

  /** The repository page for a sample's .hic, or '' when there is none to link to. */
  hicSourceLink(row: BrowseRow): string {
    return this.HIC_SOURCES.has(row.Source) && row.Hyperlink ? row.Hyperlink : '';
  }

  /** Server-side cap (MAX_MANIFEST_FILES in chromapi/config.py). Mirrored so the button
   *  can refuse before the request rather than after a 400. */
  readonly MAX_MANIFEST_FILES = 300;

  manifestLoading = signal(false);

  /** Download a presigned URL list for the rows currently filtered.
   *
   * Not a server-side archive on purpose. .mcool is HDF5 and already compressed, so an
   * archive would cost full CPU for a few percent, and every byte would have to pass
   * through the API host — which the single-file download deliberately avoids by
   * redirecting straight to object storage. A URL list keeps that property and fetches
   * in parallel, resumably, with a failed file retrying on its own rather than
   * invalidating the whole download.
   */
  downloadManifest(): void {
    if (this.site.downloadsEmbargo()) return;
    const ids = this.filteredData().map(r => r.AtlasID).filter(Boolean);

    if (!ids.length) {
      this.error.set('No samples in the current filter to build a manifest from.');
      return;
    }
    if (ids.length > this.MAX_MANIFEST_FILES) {
      this.error.set(
        `${ids.length} samples selected; the manifest is capped at ${this.MAX_MANIFEST_FILES}. ` +
        'Narrow the filters, or take it in batches.');
      return;
    }

    this.manifestLoading.set(true);
    this.error.set('');

    let params = new HttpParams();
    for (const id of ids) params = params.append('samples', id);

    // responseType text: the manifest is a plain URL list, not JSON.
    this.http.get('/api/v1/files/manifest', { params, responseType: 'text' }).subscribe({
      next: (text: string) => {
        const blob = new Blob([text], { type: 'text/plain;charset=utf-8;' });
        const url = window.URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        // Same-origin, so `download` is honoured here — unlike the per-row .mcool link,
        // which is a cross-origin redirect and has the attribute ignored.
        link.download = 'hicverse_files.txt';
        link.click();
        window.URL.revokeObjectURL(url);
        this.manifestLoading.set(false);
      },
      error: (err) => {
        this.error.set(err?.error?.detail ?? 'Failed to build the download manifest.');
        this.manifestLoading.set(false);
      },
    });
  }

  downloadMetadataTable(): void {
  if (this.site.downloadsEmbargo()) return;
  const rows = this.allData();

  if (!rows.length) {
    this.error.set('No metadata loaded to download.');
    return;
  }

  const columns = Object.keys(rows[0]);

  const escapeCsv = (value: any): string => {
    if (value === null || value === undefined) return '';

    const text = String(value);

    if (text.includes(',') || text.includes('"') || text.includes('\n')) {
      return `"${text.replace(/"/g, '""')}"`;
    }

    return text;
  };

  const csv = [
    columns.join(','),
    ...rows.map(row =>
      columns.map(col => escapeCsv(row[col])).join(',')
    ),
  ].join('\n');

  const blob = new Blob([csv], {
    type: 'text/csv;charset=utf-8;',
  });

  const url = window.URL.createObjectURL(blob);

  const link = document.createElement('a');
  link.href = url;
  link.download = 'hicverse_metadata.csv';
  link.click();

  window.URL.revokeObjectURL(url);
  }
}
