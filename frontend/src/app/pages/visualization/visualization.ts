import { HttpClient } from '@angular/common/http';
import { Component, OnInit, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { computed } from '@angular/core';

import { PromoterProfileChartComponent } from '../../components/promoter-profile-chart/promoter-profile-chart';

import { ConstellationChartComponent, ConstellationPoint } from '../../components/constellation-chart/constellation-chart';

type MetadataRow = {
  [key: string]: any;
  AtlasID: string;
  AtlasCellLineage: string;
  AtlasCellType: string;
  DiseaseType: string;
  CancerType: string;
  AtlasSampleType: string;
};

@Component({
  selector: 'app-promoter-profile',
  standalone: true,
    imports: [CommonModule,
	      FormsModule,
	      PromoterProfileChartComponent,
	      ConstellationChartComponent,
	     ],
  templateUrl: './visualization.html',
  styleUrl: './visualization.css'
})
export class PromoterProfileComponent implements OnInit {
    geneId = signal('BRCA1');
    maxBinDistance = signal(100);

    atlasCellType = signal('');
    atlasCellLineage = signal('');
    diseaseType = signal('');
    cancerType = signal('');
    atlasSampleType = signal('');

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

    l1Uid = signal('UID-107');
    l1Profiles = signal<any[]>([]);
    l1Loading = signal(false);

    promoterOpen = signal(true);
    l1Open = signal(true);
    geneSuggestions = signal<string[]>([]);
    geneSuggestLoading = signal(false);

    metadata = signal<MetadataRow[]>([]);
    selectedSampleCount = computed(() => {
	return this.metadata().filter(row => {
	    if (this.atlasSampleType() && row.AtlasSampleType !== this.atlasSampleType()) return false;
	    if (this.atlasCellLineage() && row.AtlasCellLineage !== this.atlasCellLineage()) return false;
	    if (this.atlasCellType() && row.AtlasCellType !== this.atlasCellType()) return false;
	    if (this.diseaseType() && row.DiseaseType !== this.diseaseType()) return false;
	    if (this.cancerType() && row.CancerType !== this.cancerType()) return false;
	    return true;
	}).length;
    });

    selectedBins: ConstellationPoint[] = [];
    
    onSelectedBins(bins: ConstellationPoint[]): void {
	this.selectedBins = bins;
    }

  constructor(private http: HttpClient) {}

  ngOnInit() {
    this.loadMetadataOptions();
  }
    loadL1Profile() {
	if (this.l1Profiles().length >= this.MAX_PROFILES) {
	    this.error.set(`Maximum ${this.MAX_PROFILES} L1 profiles reached.`);
	    return;
	}

	this.l1Loading.set(true);
	this.error.set('');

	const params: any = {
	    uid: this.l1Uid(),
	    max_bin_distance: String(this.maxBinDistance()),
	};

	if (this.atlasCellType()) params.AtlasCellType = this.atlasCellType();
	if (this.atlasCellLineage()) params.AtlasCellLineage = this.atlasCellLineage();
	if (this.diseaseType()) params.DiseaseType = this.diseaseType();
	if (this.cancerType()) params.CancerType = this.cancerType();
	if (this.atlasSampleType()) params.AtlasSampleType = this.atlasSampleType();

	this.http.get('/api/v1/transposable/query_l1intact_profile', { params })
	    .subscribe({
		next: (result: any) => {
		    const nSamples = this.getProfileSampleCount(result);

		    this.l1Profiles.update(items => [
			...items,
			{
			    label: this.buildL1ProfileLabel(params),
			    result,
			    nSamples,
			}
		    ]);

		    this.l1Loading.set(false);
		},
		error: err => {
		    this.error.set(err?.error?.detail ?? 'Failed to load L1 profile');
		    this.l1Loading.set(false);
		},
	    });
    }
    resetL1Profiles() {
	this.l1Profiles.set([]);
	this.error.set('');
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
	]
	    .filter(Boolean)
	    .join(' · ');
    }

  loadMetadataOptions() {
    this.metadataLoading.set(true);

    this.http.get<any[]>('/api/v1/metadata').subscribe({
      next: data => {
        const rows: MetadataRow[] = data.map(row => ({
          AtlasID: row.AtlasID ?? '',
          AtlasCellLineage: row.AtlasCellLineage ?? '',
          AtlasCellType: row.AtlasCellType ?? '',
          DiseaseType: row.DiseaseType ?? '',
          CancerType: row.CancerType ?? '',
          AtlasSampleType: row.AtlasSampleType ?? '',
        }));

        this.metadata.set(rows);

        this.cellTypes.set(this.uniqueValues('AtlasCellType'));
        this.cellLineages.set(this.uniqueValues('AtlasCellLineage'));
        this.diseaseTypes.set(this.uniqueValues('DiseaseType'));
        this.cancerTypes.set(this.uniqueValues('CancerType'));
        this.sampleTypes.set(this.uniqueValues('AtlasSampleType'));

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

	if (!Array.isArray(rows) || rows.length === 0) {
	    return 0;
	}

	return Math.max(
	    ...rows
      .map(row => Number(row.n_samples ?? 0))
      .filter(Number.isFinite)
	);
    }
    
  uniqueValues(field: keyof MetadataRow): string[] {
    return [...new Set(
      this.metadata()
        .map(row => row[field])
        .filter((v): v is string => typeof v === 'string' && v.trim().length > 0)
    )].sort();
  }
    loadProfile() {

      if (this.profiles().length >= this.MAX_PROFILES) {
	  this.error.set(
	      `Maximum ${this.MAX_PROFILES} profiles reached.`
	  );
	  return;
      }

      this.loading.set(true);
      this.error.set('');

      const params: any = {
	  gene_id: this.geneId(),
	  max_bin_distance: String(this.maxBinDistance()),
      };

      if (this.atlasCellType()) {
	  params.AtlasCellType = this.atlasCellType();
      }

      if (this.atlasCellLineage()) {
	  params.AtlasCellLineage = this.atlasCellLineage();
      }

      if (this.diseaseType()) {
	  params.DiseaseType = this.diseaseType();
      }

      if (this.cancerType()) {
	  params.CancerType = this.cancerType();
      }

      if (this.atlasSampleType()) {
	  params.AtlasSampleType = this.atlasSampleType();
      }

      this.http.get('/api/v1/promoters/query_promoter_profile', { params })
	  .subscribe({

	      next: (result: any) => {
		  const nSamples =  this.getProfileSampleCount(result);
		  
		  this.profiles.update(items => [
		      ...items,
		      {
			  label: this.buildProfileLabel(params),
			  result,
			  nSamples,
		      }
		  ]);

		  this.loading.set(false);
	      },

	      error: (err) => {

		  this.error.set(
		      err?.error?.detail ?? 'Failed to load profile'
		  );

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
	]
	    .filter(Boolean)
	    .join(' · ');
    }
    loadGeneSuggestions() {
	const q = this.geneId().trim();

	if (q.length < 1) {
	    this.geneSuggestions.set([]);
	    return;
	}

	this.geneSuggestLoading.set(true);

	this.http.get<any>('/api/v1/promoters/gene_names/autocomplete', {
	    params: {
		q,
		limit: 20,
	    }
	}).subscribe({
	    next: res => {
		this.geneSuggestions.set(res.genes ?? []);
		this.geneSuggestLoading.set(false);
	    },
	    error: () => {
		this.geneSuggestions.set([]);
		this.geneSuggestLoading.set(false);
	    }
	});
    }

    selectGene(gene: string) {
	this.geneId.set(gene);
	this.geneSuggestions.set([]);
    }

    // selectedSampleCount = computed(() => {
    // 	return this.metadata().filter(row => {
    // 	    if (this.atlasSampleType() && row.AtlasSampleType !== this.atlasSampleType()) return false;
    // 	    if (this.atlasCellLineage() && row.AtlasCellLineage !== this.atlasCellLineage()) return false;
    // 	    if (this.atlasCellType() && row.AtlasCellType !== this.atlasCellType()) return false;
    // 	    if (this.diseaseType() && row.DiseaseType !== this.diseaseType()) return false;
    // 	    if (this.cancerType() && row.CancerType !== this.cancerType()) return false;
    // 	    return true;
    // 	}).length;
    // });
    
}

    
