import { Component, OnInit } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import {
  NgFor,
  NgIf,
  DecimalPipe,
  NgSwitch,
  NgSwitchCase,
  NgSwitchDefault
} from '@angular/common';
import { FormsModule } from '@angular/forms';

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
  NgSwitchDefault
],
  templateUrl: './browse.html',
  styleUrl: './browse.css',
})
export class Browse implements OnInit {
  allData: BrowseRow[] = [];
  filteredData: BrowseRow[] = [];

  searchText = '';

  selectedOrgan = '';
  selectedCellLineage = '';
  selectedCellType = '';
  selectedDiseaseType = '';
  selectedCancerType = '';

  organs: string[] = [];
  cellLineages: string[] = [];
  cellTypes: string[] = [];
  diseaseTypes: string[] = [];
  cancerTypes: string[] = [];

  loading = false;
  error = '';
  showColumnPanel = false;

  toggleColumnPanel(): void {
      this.showColumnPanel = !this.showColumnPanel;
  };
  currentPage = 1;
  pageSize = 50;
  pageSizeOptions = [10, 25, 50, 100, 250];

  sortField: keyof BrowseRow = 'AtlasID';
    sortDirection: 'asc' | 'desc' = 'asc';
    columns: ColumnDef[] = [
  { key: 'AtlasID', label: 'AtlasID', visible: true, always: true },
  { key: 'AtlasEntry', label: 'AtlasEntry', visible: false, always: false },

  { key: 'AtlasOrgan', label: 'Organ', visible: true, always: false },
  { key: 'AtlasCellLineage', label: 'Cell lineage', visible: true, always: false },
  { key: 'AtlasCellType', label: 'Cell type', visible: true, always: false },
  { key: 'DiseaseType', label: 'Disease type', visible: true, always: false },
  { key: 'total_cis_contacts', label: 'Total cis contacts', visible: true, numeric: true, always: false },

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
];

  constructor(private http: HttpClient) {}

  ngOnInit() {
    this.loading = true;
    this.error = '';

    this.http.get<any[]>('/api/v1/metadata').subscribe({
      next: (data) => {
        this.allData = data.map((row): BrowseRow => ({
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
        }));

        this.organs = this.uniqueValues('AtlasOrgan');
        this.cellLineages = this.uniqueValues('AtlasCellLineage');
        this.cellTypes = this.uniqueValues('AtlasCellType');
        this.diseaseTypes = this.uniqueValues('DiseaseType');
        this.cancerTypes = this.uniqueValues('CancerType');

        this.applyFilters();
        this.loading = false;
      },
      error: (err) => {
        console.error(err);
        this.error = 'Failed to load metadata from API.';
        this.loading = false;
      }
    });
  }

  get visibleColumns(): ColumnDef[] {
    return this.columns.filter(c => c.visible);
  }

  toNumber(value: any): number | null {
    if (value === null || value === undefined || value === '') return null;
    const n = Number(value);
    return Number.isFinite(n) ? n : null;
  }

  uniqueValues(field: keyof BrowseRow): string[] {
    return [...new Set(
      this.allData
        .map(row => row[field])
        .filter((v): v is string => typeof v === 'string' && v.trim().length > 0)
    )].sort();
  }

  applyFilters() {
    const q = this.searchText.toLowerCase().trim();

    this.filteredData = this.allData.filter((row) => {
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

    this.sortData();
    this.currentPage = 1;
  }

  resetFilters() {
    this.searchText = '';
    this.selectedOrgan = '';
    this.selectedCellLineage = '';
    this.selectedCellType = '';
    this.selectedDiseaseType = '';
    this.selectedCancerType = '';

    this.filteredData = [...this.allData];
    this.sortField = 'AtlasID';
    this.sortDirection = 'asc';

    this.sortData();
    this.currentPage = 1;
  }

  sortBy(field: keyof BrowseRow) {
    if (this.sortField === field) {
      this.sortDirection = this.sortDirection === 'asc' ? 'desc' : 'asc';
    } else {
      this.sortField = field;
      this.sortDirection = 'asc';
    }

    this.sortData();
    this.currentPage = 1;
  }
   onSortChange() {
      this.sortData();
      this.currentPage = 1;
  }
    sortData() {
    const field = this.sortField;
    const dir = this.sortDirection === 'asc' ? 1 : -1;

    this.filteredData.sort((a, b) => {
      const av = a[field];
      const bv = b[field];

      if (av === null || av === undefined || av === '') return 1;
      if (bv === null || bv === undefined || bv === '') return -1;

      if (typeof av === 'number' && typeof bv === 'number') {
        return (av - bv) * dir;
      }

      return String(av).localeCompare(String(bv)) * dir;
    });
  }

  get totalPages(): number {
    return Math.max(1, Math.ceil(this.filteredData.length / this.pageSize));
  }

  get paginatedData(): BrowseRow[] {
    const start = (this.currentPage - 1) * this.pageSize;
    return this.filteredData.slice(start, start + this.pageSize);
  }

  get pageStart(): number {
    if (this.filteredData.length === 0) return 0;
    return (this.currentPage - 1) * this.pageSize + 1;
  }

  get pageEnd(): number {
    return Math.min(this.currentPage * this.pageSize, this.filteredData.length);
  }

  onPageSizeChange() {
    this.currentPage = 1;
  }

  goToPreviousPage() {
    if (this.currentPage > 1) this.currentPage--;
  }

  goToNextPage() {
    if (this.currentPage < this.totalPages) this.currentPage++;
  }

  dummyMcoolLink(row: BrowseRow): string {
    return `/api/download/${row.AtlasID}/mcool`;
  }

  dummyHicLink(row: BrowseRow): string {
    return `/api/download/${row.AtlasID}/hic`;
  }
}
// import { Component, OnInit } from '@angular/core';
// import { HttpClient } from '@angular/common/http';
// import { NgFor, NgIf, DecimalPipe } from '@angular/common';
// import { FormsModule } from '@angular/forms';

// type BrowseRow = {
//   AtlasID: string;
//   AtlasOrgan: string;
//   AtlasCellLineage: string;
//   AtlasCellType: string;

//   LabOfOrigin: string;
//   Source: string;
//   DiseaseType: string;
//   CancerType: string;

//   total_cis_contacts: number | null;
//   total_long_range_gt20kb: number | null;
//   short_long_ratio: number | null;
// };

// type VisibleColumns = {
//   LabOfOrigin: boolean;
//   total_long_range_gt20kb: boolean;
//   short_long_ratio: boolean;
// };
// @Component({
//   selector: 'app-browse',
//   standalone: true,
//   imports: [NgFor, NgIf, FormsModule, DecimalPipe],
//   templateUrl: './browse.html',
//   styleUrl: './browse.css',
// })

// export class Browse implements OnInit {
//   visibleColumns: VisibleColumns = {
// 	LabOfOrigin: false,
// 	total_long_range_gt20kb: false,
// 	short_long_ratio: false
//     };

//   allData: BrowseRow[] = [];
//   filteredData: BrowseRow[] = [];

//   searchText = '';

//   selectedOrgan = '';
//   selectedCellLineage = '';
//   selectedCellType = '';
//   selectedDiseaseType = '';
//   selectedCancerType = '';

//   organs: string[] = [];
//   cellLineages: string[] = [];
//   cellTypes: string[] = [];
//   diseaseTypes: string[] = [];
//   cancerTypes: string[] = [];

//   loading = false;
//   error = '';

//   currentPage = 1;
//   pageSize = 50;
//   pageSizeOptions = [10, 25, 50, 100, 250];

//   sortField: keyof BrowseRow = 'AtlasID';
//   sortDirection: 'asc' | 'desc' = 'asc';

//   constructor(private http: HttpClient) {}

//   ngOnInit() {
//     this.loading = true;
//     this.error = '';

//     this.http.get<any[]>('/api/maps').subscribe({
//       next: (data) => {
//         this.allData = data.map((row): BrowseRow => ({
//           AtlasID: row.AtlasID ?? '',
//           AtlasOrgan: row.AtlasOrgan ?? '',
//           AtlasCellLineage: row.AtlasCellLineage ?? '',
//           AtlasCellType: row.AtlasCellType ?? '',

//           LabOfOrigin: row.LabOfOrigin ?? '',
//           Source: row.Source ?? '',
//           DiseaseType: row.DiseaseType ?? '',
//           CancerType: row.CancerType ?? '',

//           total_cis_contacts: this.toNumber(row.total_cis_contacts),
//           total_long_range_gt20kb: this.toNumber(row.total_long_range_gt20kb),
//           short_long_ratio: this.toNumber(row.short_long_ratio)
//         }));

//         this.organs = this.uniqueValues('AtlasOrgan');
//         this.cellLineages = this.uniqueValues('AtlasCellLineage');
//         this.cellTypes = this.uniqueValues('AtlasCellType');
//         this.diseaseTypes = this.uniqueValues('DiseaseType');
//         this.cancerTypes = this.uniqueValues('CancerType');

//         this.applyFilters();
//         this.loading = false;
//       },
//       error: (err) => {
//         console.error(err);
//         this.error = 'Failed to load metadata from API.';
//         this.loading = false;
//       }
//     });
//   }

//   toNumber(value: any): number | null {
//     if (value === null || value === undefined || value === '') return null;
//     const n = Number(value);
//     return Number.isFinite(n) ? n : null;
//   }

//   uniqueValues(field: keyof BrowseRow): string[] {
//     return [...new Set(
//       this.allData
//         .map(row => row[field])
//         .filter((v): v is string => typeof v === 'string' && v.length > 0)
//     )].sort();
//   }

//   applyFilters() {
//     const q = this.searchText.toLowerCase().trim();

//     this.filteredData = this.allData.filter((row) => {
//       const matchesSearch =
//         !q ||
//         row.AtlasID.toLowerCase().includes(q) ||
//         row.AtlasOrgan.toLowerCase().includes(q) ||
//         row.AtlasCellLineage.toLowerCase().includes(q) ||
//         row.AtlasCellType.toLowerCase().includes(q) ||
//         row.LabOfOrigin.toLowerCase().includes(q) ||
//         row.Source.toLowerCase().includes(q) ||
//         row.DiseaseType.toLowerCase().includes(q) ||
//         row.CancerType.toLowerCase().includes(q);

//       const matchesOrgan =
//         !this.selectedOrgan || row.AtlasOrgan === this.selectedOrgan;

//       const matchesCellLineage =
//         !this.selectedCellLineage || row.AtlasCellLineage === this.selectedCellLineage;

//       const matchesCellType =
//         !this.selectedCellType || row.AtlasCellType === this.selectedCellType;

//       const matchesDiseaseType =
//         !this.selectedDiseaseType || row.DiseaseType === this.selectedDiseaseType;

//       const matchesCancerType =
//         !this.selectedCancerType || row.CancerType === this.selectedCancerType;

//       return (
//         matchesSearch &&
//         matchesOrgan &&
//         matchesCellLineage &&
//         matchesCellType &&
//         matchesDiseaseType &&
//         matchesCancerType
//       );
//     });

//     this.sortData();
//     this.currentPage = 1;
//   }

//   resetFilters() {
//     this.searchText = '';

//     this.selectedOrgan = '';
//     this.selectedCellLineage = '';
//     this.selectedCellType = '';
//     this.selectedDiseaseType = '';
//     this.selectedCancerType = '';

//     this.filteredData = [...this.allData];

//     this.sortField = 'AtlasID';
//     this.sortDirection = 'asc';

//     this.sortData();
//     this.currentPage = 1;
//   }

//   onSortChange() {
//     this.sortData();
//     this.currentPage = 1;
//   }

//   onPageSizeChange() {
//     this.currentPage = 1;
//   }

//   sortData() {
//     const field = this.sortField;
//     const dir = this.sortDirection === 'asc' ? 1 : -1;

//     this.filteredData.sort((a, b) => {
//       const av = a[field];
//       const bv = b[field];

//       if (av === null || av === undefined || av === '') return 1;
//       if (bv === null || bv === undefined || bv === '') return -1;

//       if (typeof av === 'number' && typeof bv === 'number') {
//         return (av - bv) * dir;
//       }

//       return String(av).localeCompare(String(bv)) * dir;
//     });
//   }

//   get totalPages(): number {
//     return Math.max(1, Math.ceil(this.filteredData.length / this.pageSize));
//   }

//   get paginatedData(): BrowseRow[] {
//     const start = (this.currentPage - 1) * this.pageSize;
//     return this.filteredData.slice(start, start + this.pageSize);
//   }

//   get pageStart(): number {
//     if (this.filteredData.length === 0) return 0;
//     return (this.currentPage - 1) * this.pageSize + 1;
//   }

//   get pageEnd(): number {
//     return Math.min(this.currentPage * this.pageSize, this.filteredData.length);
//   }

//   goToPreviousPage() {
//     if (this.currentPage > 1) this.currentPage--;
//   }

//   goToNextPage() {
//     if (this.currentPage < this.totalPages) this.currentPage++;
//   }
// }
