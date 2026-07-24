import { Component, OnInit, computed, signal, inject } from '@angular/core';
import { MetadataService } from '../../services/metadata.service';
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
import { SampleRequestComponent } from '../../components/sample-request/sample-request';

type BrowseRow = {
  [key: string]: any;

  AtlasID: string;
  AtlasEntry: string;
  AtlasSampleGroup: string;
  AtlasSampleType: string;
  AtlasSampleSubtype: string;
  AtlasOrgan: string;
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
  cis_qc: string;
  trans_total: number | null;
  Resolutions_MCOOL: string;
  Normalizations_MCOOL: string;
  HiGlassUID: string;
  mcool_UUID?: string;
  subcomp_UUID?: string;
};

type ColumnDef = {
  key: keyof BrowseRow;
  label: string;
  visible: boolean;
  always: boolean;
  numeric?: boolean;
  link?: boolean;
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
    SampleRequestComponent
  ],
  templateUrl: './browse.html',
  styleUrl: './browse.css',
})
export class Browse implements OnInit {
    private metadataService = inject(MetadataService);
  allData = signal<BrowseRow[]>([]);
  filteredData = signal<BrowseRow[]>([]);

  searchText = '';

  selectedOrgan = '';
  selectedCellLineage = '';
  selectedCellType = '';
  selectedDiseaseType = '';
  selectedCancerType = '';

  organs = signal<string[]>([]);
  cellLineages = signal<string[]>([]);
  cellTypes = signal<string[]>([]);
  diseaseTypes = signal<string[]>([]);
  cancerTypes = signal<string[]>([]);

  loading = signal(false);
  error = signal('');
  showColumnPanel = signal(false);

  // Which section of the Collection page is open. null = show the gallery.
  activeTab = signal<'numbers' | 'explore' | 'request' | null>(null);

  readonly SECTIONS: { key: 'numbers' | 'explore' | 'request'; title: string; description: string }[] = [
    { key: 'numbers', title: 'Collection in numbers',
      description: 'Sample counts across biological, disease and technical metadata.' },
    { key: 'explore', title: 'Explore & download',
      description: 'Filter and sort the full metadata table; download maps and the metadata CSV.' },
    { key: 'request', title: 'Request addition',
      description: 'Submit a sample sheet to propose new datasets for the atlas.' },
  ];

  currentPage = signal(1);
  pageSize = signal(50);
  pageSizeOptions = [10, 25, 50, 100, 250];

  sortField = signal<keyof BrowseRow>('AtlasID');
  sortDirection = signal<'asc' | 'desc'>('asc');

  columns = signal<ColumnDef[]>([
    { key: 'AtlasID', label: 'AtlasID', visible: true, always: true },
    { key: 'AtlasEntry', label: 'AtlasEntry', visible: false, always: false },
    { key: 'AtlasCellLineage', label: 'Cell line', visible: true, always: false },
    { key: 'DiseaseType', label: 'Disease type', visible: true, always: false },

    { key: 'AtlasOrgan', label: 'Organ', visible: false, always: false },
    { key: 'AtlasCellType', label: 'Cell type', visible: false, always: false },
    { key: 'total_cis_contacts', label: 'Total cis contacts', visible: false, numeric: true, always: false },

    { key: 'AtlasSampleGroup', label: 'Sample group', visible: false, always: false },
    { key: 'AtlasSampleType', label: 'Sample type', visible: false, always: false },
    { key: 'AtlasSampleSubtype', label: 'Sample subtype', visible: false, always: false },
    { key: 'AtlasGermline', label: 'Germline', visible: false, always: false },
    { key: 'AtlasCellSubtype', label: 'Cell subtype', visible: false, always: false },
    { key: 'CancerType', label: 'Cancer type', visible: false, always: false },
    { key: 'TCGAcode', label: 'TCGA code', visible: false, always: false },
    { key: 'LabOfOrigin', label: 'Lab of origin', visible: false, always: false },
    { key: 'GeneticMod', label: 'Genetic mod.', visible: false, always: false },
    { key: 'Source', label: 'Source', visible: false, always: false },
    { key: 'Included_Trans_Contacts', label: 'Trans contacts included', visible: false, always: false },
    { key: 'Assay', label: 'Assay', visible: false, always: false },
    { key: 'RE_type', label: 'RE type', visible: false, always: false },
    { key: 'total_long_range_gt20kb', label: 'Long range >20kb', visible: false, numeric: true, always: false },
    { key: 'short_long_ratio', label: 'Short/long ratio', visible: false, numeric: true, always: false },
    { key: 'cis_qc', label: 'cis QC', visible: false, always: false },
    { key: 'trans_total', label: 'Total trans contacts', visible: false, numeric: true, always: false },
    { key: 'Resolutions_MCOOL', label: 'MCOOL resolutions', visible: false, always: false },
    { key: 'Normalizations_MCOOL', label: 'MCOOL normalizations', visible: false, always: false },
  ]);

  visibleColumns = computed(() => {
    return this.columns().filter(c => c.visible);
  });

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
          AtlasOrgan: row.AtlasOrgan ?? '',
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
          cis_qc: row.cis_qc ?? '',
          trans_total: this.toNumber(row.trans_total),
          Resolutions_MCOOL: row.Resolutions_MCOOL ?? '',
          Normalizations_MCOOL: row.Normalizations_MCOOL ?? '',
          HiGlassUID: row.HiGlassUID ?? '',
          mcool_UUID: row.mcool_UUID || undefined,
          subcomp_UUID: row.subcomp_UUID || undefined,
        }));

        this.allData.set(mappedData);
        this.filteredData.set([...mappedData]);

        this.organs.set(this.uniqueValues('AtlasOrgan'));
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
        row.AtlasOrgan.toLowerCase().includes(q) ||
        row.AtlasCellLineage.toLowerCase().includes(q) ||
        row.AtlasCellType.toLowerCase().includes(q) ||
        row.LabOfOrigin.toLowerCase().includes(q) ||
        row.Source.toLowerCase().includes(q) ||
        row.DiseaseType.toLowerCase().includes(q) ||
        row.CancerType.toLowerCase().includes(q);

      return (
        matchesSearch &&
        (!this.selectedOrgan || row.AtlasOrgan === this.selectedOrgan) &&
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
    this.selectedOrgan = '';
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

  sortBy(field: keyof BrowseRow) {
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

  dummyHicLink(row: BrowseRow): string {
    return `/api/download/${row.AtlasID}/hic`;
  }
  downloadMetadataTable(): void {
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
