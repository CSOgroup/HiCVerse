import {
  Component,
  ElementRef,
  ViewChild,
  AfterViewInit,
  signal
} from '@angular/core';

import { HttpClient } from '@angular/common/http';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import igv from 'igv/dist/igv.esm.min.js';
// TODO
// stack tracks
// Annoucment bar for home
// shading -/+ 1Mb for SD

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

type SelectedTrack = {
  AtlasID: string;
  AtlasEntry: string;
  label: string;
  url: string;
};

@Component({
  selector: 'app-igv-view',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './igv-view.html',
  styleUrl: './igv-view.css'
})
export class IgvView implements AfterViewInit {
  @ViewChild('igvContainer', { static: true })
  igvContainer!: ElementRef<HTMLDivElement>;

  browser: any = null;

  MAX_TRACKS = 10;

  metadata = signal<MetadataRow[]>([]);
  selectedTracks = signal<SelectedTrack[]>([]);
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
  igvLoading = signal(false);
  igvReady = signal(false);

  metadataError = signal('');
  igvError = signal('');

  constructor(private http: HttpClient) {}

  ngAfterViewInit(): void {
    this.loadMetadataOptions();
    this.startIgv();
  }

  async startIgv(): Promise<void> {
    this.igvLoading.set(true);
    this.igvReady.set(false);
    this.igvError.set('');

    try {
      await this.initIgv();
    } catch (err) {
      console.warn('IGV init warning:', err);
    } finally {
      this.igvLoading.set(false);

      if (this.browser) {
        this.igvReady.set(true);
        this.igvError.set('');
      }
    }
  }

  async initIgv(): Promise<void> {
    const igvAny: any = igv;

    this.browser = await igvAny.createBrowser(
      this.igvContainer.nativeElement,
      {
        genome: 'hg38',
        locus: 'chr8:127,000,000-128,000,000',
        tracks: []
      }
    );
  }

  loadMetadataOptions(): void {
    this.metadataLoading.set(true);
    this.metadataError.set('');

    this.http.get<any[]>('/api/v1/metadata').subscribe({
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

  matchingRows(): MetadataRow[] {
    return this.metadata().filter(row =>
      (!this.atlasId() || row.AtlasID === this.atlasId()) &&
      (!this.atlasCellType() || row.AtlasCellType === this.atlasCellType()) &&
      (!this.atlasCellLineage() || row.AtlasCellLineage === this.atlasCellLineage()) &&
      (!this.diseaseType() || row.DiseaseType === this.diseaseType()) &&
      (!this.cancerType() || row.CancerType === this.cancerType()) &&
      (!this.atlasSampleType() || row.AtlasSampleType === this.atlasSampleType())
    );
  }

  isSampleSelected(row: MetadataRow): boolean {
    return this.selectedAtlasIds().has(row.AtlasID);
  }

  toggleSample(row: MetadataRow, checked: boolean): void {
    this.selectedAtlasIds.update(ids => {
      const next = new Set(ids);

      if (checked) {
        if (next.size >= this.MAX_TRACKS) return next;
        next.add(row.AtlasID);
      } else {
        next.delete(row.AtlasID);
      }

      return next;
    });
  }

  async loadSelectedSamples(): Promise<void> {
    this.igvError.set('');

    if (this.igvLoading()) {
      this.igvError.set('IGV is still loading. Try again in a moment.');
      return;
    }

    if (!this.browser || !this.igvReady()) {
      this.igvError.set('IGV is not ready yet.');
      return;
    }

    const selectedIds = this.selectedAtlasIds();

    const rows = this.metadata().filter(row =>
      selectedIds.has(row.AtlasID)
    );

    if (rows.length === 0) {
      this.igvError.set('No samples selected.');
      return;
    }

    const existingIds = new Set(this.selectedTracks().map(t => t.AtlasID));

    const tracksToAdd = rows
      .filter(row => !existingIds.has(row.AtlasID))
      .map(row => this.buildTrack(row));

    if (tracksToAdd.length === 0) {
      this.igvError.set('Selected samples are already loaded.');
      return;
    }

    for (const track of tracksToAdd) {
      await this.loadBigBedTrack(track);
    }

    this.selectedTracks.update(items => [...items, ...tracksToAdd]);
  }

  buildTrack(row: MetadataRow): SelectedTrack {
    return {
      AtlasID: row.AtlasID,
      AtlasEntry: row.AtlasEntry,
      label: this.buildTrackLabel(row),
      url: `/api/v1/files/${encodeURIComponent(row.AtlasID)}/subcompartments.bb`
    };
  }

  buildTrackLabel(row: MetadataRow): string {
    return [
      row.AtlasID,
      row.AtlasEntry,
      row.AtlasCellType,
      row.AtlasCellLineage,
      row.DiseaseType,
      row.CancerType,
      row.AtlasSampleType
    ]
      .filter(Boolean)
      .join(' · ');
  }

  async loadBigBedTrack(track: SelectedTrack): Promise<void> {
    try {
      await this.browser.loadTrack({
        name: track.AtlasID,
        type: 'annotation',
        format: 'bigbed',
        url: track.url,
        displayMode: 'EXPANDED',
        height: 90
      });
    } catch (err) {
      console.error('Failed to load BigBed track:', track, err);
      this.igvError.set(`Failed to load track for ${track.AtlasID}.`);
      throw err;
    }
  }

  async removeTrack(index: number): Promise<void> {
    const track = this.selectedTracks()[index];

    if (!track || !this.browser) return;

    const trackView = (this.browser.trackViews ?? [])
      .find((tv: any) => tv.track?.name === track.AtlasID);

    if (trackView?.track) {
      this.browser.removeTrack(trackView.track);
    }

    this.selectedTracks.update(items =>
      items.filter((_, i) => i !== index)
    );

    this.selectedAtlasIds.update(ids => {
      const next = new Set(ids);
      next.delete(track.AtlasID);
      return next;
    });
  }

  async clearTracks(): Promise<void> {
    if (!this.browser) return;

    const loadedIds = new Set(this.selectedTracks().map(t => t.AtlasID));

    const tracksToRemove = (this.browser.trackViews ?? [])
      .map((tv: any) => tv.track)
      .filter((track: any) => loadedIds.has(track.name));

    for (const track of tracksToRemove) {
      this.browser.removeTrack(track);
    }

    this.selectedTracks.set([]);
    this.selectedAtlasIds.set(new Set());
    this.igvError.set('');
  }

  resetFilters(): void {
    this.atlasId.set('');
    this.atlasCellType.set('');
    this.atlasCellLineage.set('');
    this.diseaseType.set('');
    this.cancerType.set('');
    this.atlasSampleType.set('');
    this.igvError.set('');
  }
}
// import {
//   Component,
//   ElementRef,
//   ViewChild,
//   AfterViewInit,
//   signal
// } from '@angular/core';

// import { HttpClient } from '@angular/common/http';
// import { CommonModule } from '@angular/common';
// import { FormsModule } from '@angular/forms';
// import igv from 'igv/dist/igv.esm.min.js';

// type MetadataRow = {
//   [key: string]: any;
//   AtlasID: string;
//   AtlasEntry: string;
//   AtlasCellLineage: string;
//   AtlasCellType: string;
//   DiseaseType: string;
//   CancerType: string;
//   AtlasSampleType: string;
// };

// type SelectedTrack = {
//   AtlasID: string;
//   label: string;
//   url: string;
// };

// @Component({
//   selector: 'app-igv-view',
//   standalone: true,
//   imports: [CommonModule, FormsModule],
//   templateUrl: './igv-view.html',
//   styleUrl: './igv-view.css'
// })
// export class IgvView implements AfterViewInit {
//   @ViewChild('igvContainer', { static: true })
//   igvContainer!: ElementRef<HTMLDivElement>;

//   browser: any = null;

//   MAX_TRACKS = 10;

//   metadata = signal<MetadataRow[]>([]);
//   selectedTracks = signal<SelectedTrack[]>([]);

//   atlasId = signal('');
//   atlasCellType = signal('');
//   atlasCellLineage = signal('');
//   diseaseType = signal('');
//   cancerType = signal('');
//   atlasSampleType = signal('');

//   atlasIds = signal<string[]>([]);
//   cellTypes = signal<string[]>([]);
//   cellLineages = signal<string[]>([]);
//   diseaseTypes = signal<string[]>([]);
//     cancerTypes = signal<string[]>([]);
    
//     sampleTypes = signal<string[]>([]);

//     loading = signal(false);
//     metadataLoading = signal(false);
    
//     metadataError = signal('');
//     igvError = signal('');

//     igvLoading = signal(false);
//      igvReady = signal(false);


//     constructor(private http: HttpClient) {}
    

//     ngAfterViewInit(): void {
// 	this.loadMetadataOptions();
// 	this.startIgv();
//     }

//     async startIgv(): Promise<void> {
// 	this.igvLoading.set(true);
// 	this.igvReady.set(false);
// 	this.igvError.set('');

// 	try {
// 	    await this.initIgv();
// 	} catch (err) {
// 	    console.warn('IGV init warning:', err);
// 	} finally {
// 	    this.igvLoading.set(false);

// 	    if (this.browser) {
// 		this.igvReady.set(true);
// 		this.igvError.set('');
// 	    }
// 	}
//     }
//     async initIgv(): Promise<void> {
// 	const igvAny: any = igv;

// 	this.browser = await igvAny.createBrowser(
// 	    this.igvContainer.nativeElement,
// 	    {
// 		genome: 'hg38',
// 		locus: 'chr8:127,000,000-128,000,000',
// 		tracks: []
// 	    }
// 	);
//     }

//   loadMetadataOptions(): void {
//     this.metadataLoading.set(true);
//     this.metadataError.set('');

//     this.http.get<any[]>('/api/v1/metadata').subscribe({
//       next: data => {
//         const rows: MetadataRow[] = data.map(row => ({
//           AtlasID: row.AtlasID ?? '',
//           AtlasEntry: row.AtlasEntry ?? '',
//           AtlasCellLineage: row.AtlasCellLineage ?? '',
//           AtlasCellType: row.AtlasCellType ?? '',
//           DiseaseType: row.DiseaseType ?? '',
//           CancerType: row.CancerType ?? '',
//           AtlasSampleType: row.AtlasSampleType ?? '',
//         }));

//         this.metadata.set(rows);

//         this.atlasIds.set(this.uniqueValues('AtlasID'));
//         this.cellTypes.set(this.uniqueValues('AtlasCellType'));
//         this.cellLineages.set(this.uniqueValues('AtlasCellLineage'));
//         this.diseaseTypes.set(this.uniqueValues('DiseaseType'));
//         this.cancerTypes.set(this.uniqueValues('CancerType'));
//         this.sampleTypes.set(this.uniqueValues('AtlasSampleType'));

//         this.metadataLoading.set(false);
//       },

//       error: err => {
//           console.error(err);
// 	  this.metadataError.set('Failed to load metadata options.');
//         this.metadataLoading.set(false);
//       }
//     });
//   }

//   uniqueValues(field: keyof MetadataRow): string[] {
//     return [...new Set(
//       this.metadata()
//         .map(row => row[field])
//         .filter((v): v is string => typeof v === 'string' && v.trim().length > 0)
//     )].sort();
//   }

//   matchingRows(): MetadataRow[] {
//     return this.metadata().filter(row => {
//       return (
//         (!this.atlasId() || row.AtlasID === this.atlasId()) &&
//         (!this.atlasCellType() || row.AtlasCellType === this.atlasCellType()) &&
//         (!this.atlasCellLineage() || row.AtlasCellLineage === this.atlasCellLineage()) &&
//         (!this.diseaseType() || row.DiseaseType === this.diseaseType()) &&
//         (!this.cancerType() || row.CancerType === this.cancerType()) &&
//         (!this.atlasSampleType() || row.AtlasSampleType === this.atlasSampleType())
//       );
//     });
//   }

//     async addTracks(): Promise<void> {
// 	this.igvError.set('');

// 	if (this.igvLoading()) {
// 	    this.igvError.set('IGV is still loading. Try again in a moment.');
// 	    return;
// 	}

// 	if (!this.browser || !this.igvReady()) {
// 	    this.igvError.set('IGV is not ready yet.');
// 	    return;
// 	}

// 	const rows = this.matchingRows();

// 	if (rows.length === 0) {
// 	    this.igvError.set('No samples match selected filters.');
// 	    return;
// 	}

// 	const remainingSlots = this.MAX_TRACKS - this.selectedTracks().length;

// 	if (remainingSlots <= 0) {
// 	    this.igvError.set(`Maximum ${this.MAX_TRACKS} tracks reached.`);
// 	    return;
// 	}

// 	const existingIds = new Set(this.selectedTracks().map(t => t.AtlasID));

// 	const tracksToAdd = rows
// 	    .filter(row => !existingIds.has(row.AtlasID))
// 	    .slice(0, remainingSlots)
// 	    .map(row => this.buildTrack(row));

// 	if (tracksToAdd.length === 0) {
// 	    this.igvError.set('Selected samples are already loaded.');
// 	    return;
// 	}

// 	for (const track of tracksToAdd) {
// 	    await this.loadBigBedTrack(track);
// 	}

// 	this.selectedTracks.update(items => [...items, ...tracksToAdd]);
//     }

//   buildTrack(row: MetadataRow): SelectedTrack {
//     return {
//       AtlasID: row.AtlasID,
//       label: this.buildTrackLabel(row),
//       url: `/api/v1/files/${encodeURIComponent(row.AtlasID)}/subcompartments.bb`
//     };
//   }

//   buildTrackLabel(row: MetadataRow): string {
//     return [
//       row.AtlasID,
//       row.AtlasCellType,
//       row.AtlasCellLineage,
//       row.DiseaseType,
//       row.CancerType,
//       row.AtlasSampleType
//     ]
//       .filter(Boolean)
//       .join(' · ');
//   }
   
//     async loadBigBedTrack(track: SelectedTrack): Promise<void> {
// 	console.log('Loading track:', track);

// 	try {
// 	    await this.browser.loadTrack({
// 		name: track.AtlasID,
// 		type: 'annotation',
// 		format: 'bigbed',
// 		url: track.url,
// 		displayMode: 'EXPANDED',
// 		height: 90,
// 	    });

// 	    console.log('Loaded track:', track.AtlasID);
// 	} catch (err) {
// 	    console.error('Failed to load BigBed track:', track, err);
// 	    this.igvError.set(`Failed to load track for ${track.AtlasID}.`);
// 	    throw err;
// 	}
//     }
//   async removeTrack(index: number): Promise<void> {
//     const track = this.selectedTracks()[index];

//     if (!track || !this.browser) return;

//     const trackView = (this.browser.trackViews ?? [])
//       .find((tv: any) => tv.track?.name === track.AtlasID);

//     if (trackView?.track) {
//       this.browser.removeTrack(trackView.track);
//     }

//     // this.selectedTracks.update(items =>
//     //   items.filter((_, i) => i !== index)
//     // );
//   }

//   async clearTracks(): Promise<void> {
//     if (!this.browser) return;

//     const tracksToRemove = (this.browser.trackViews ?? [])
//       .map((tv: any) => tv.track)
//       .filter((track: any) => track.name?.startsWith('hicVse:'));

//     for (const track of tracksToRemove) {
//       this.browser.removeTrack(track);
//     }

//     this.selectedTracks.set([]);
//   }

//   resetFilters(): void {
//     this.atlasId.set('');
//     this.atlasCellType.set('');
//     this.atlasCellLineage.set('');
//     this.diseaseType.set('');
//     this.cancerType.set('');
//     this.atlasSampleType.set('');
//     this.igvError.set('');
//   }
// }
