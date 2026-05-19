import { HttpClient } from '@angular/common/http';
import { Component, OnInit, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';

import { PromoterProfileChartComponent } from '../../components/promoter-profile-chart/promoter-profile-chart';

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
  imports: [CommonModule, FormsModule, PromoterProfileChartComponent],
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

  metadata = signal<MetadataRow[]>([]);

  cellTypes = signal<string[]>([]);
  cellLineages = signal<string[]>([]);
  diseaseTypes = signal<string[]>([]);
  cancerTypes = signal<string[]>([]);
  sampleTypes = signal<string[]>([]);

  constructor(private http: HttpClient) {}

  ngOnInit() {
    this.loadMetadataOptions();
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
}

    
