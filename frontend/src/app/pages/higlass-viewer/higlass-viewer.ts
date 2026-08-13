import { Component, OnInit, ViewChild, signal, computed, inject } from '@angular/core';
import { MetadataService } from '../../services/metadata.service';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { FormsModule } from '@angular/forms';
import { NgFor, NgIf } from '@angular/common';
import { HiglassEmbedComponent } from '../../components/higlass-embed/higlass-embed';

interface SampleMeta {
  AtlasID: string;
  AtlasEntry: string;
  AtlasSampleType: string;
  AtlasOrgan: string;
  AtlasCellLineage: string;
  AtlasCellType: string;
  DiseaseType: string;
  CancerType: string;
  mcool_UUID?: string;
  subcomp_UUID?: string;
  [key: string]: any;
}

function shortUid(): string {
  return Math.random().toString(36).slice(2, 14).padEnd(12, '0');
}

// HiGlass works in cumulative genome coordinates, so a chromosome is addressed by
// its running offset. Both constants below were verified against the actual
// chromsizes tileset this viewconf loads (hg38chromsizes, NyITQvZsS_mOFNlz5C2LJg):
// it orders chr1..chr22,X,Y first, putting chr7 at 1,232,004,303 + 159,345,973.
const CHR7_DOMAIN: [number, number]   = [1_232_004_303, 1_391_350_276];

// End of chrY, NOT the tileset's full extent. That tileset carries 455 entries
// totalling 3,209,286,105 — chrM plus ~430 alt/patch contigs after chrY. Zooming
// to the full extent would squeeze the real chromosomes into 96% of the width and
// leave a dead tail of contigs that hold no contacts. Stopping at chrY is
// deliberate; do not "correct" this to the larger number.
const GENOME_DOMAIN: [number, number] = [0, 3_088_269_832];

// Why chr7 and not the whole genome, which is what this used to open on:
//
//   - Genome-wide is ~2.6 Mb/px at typical widths, so HiGlass serves the 2.5M-10M
//     zoom level and you see chromosome blocks — none of the compartment structure
//     the atlas is about. One chromosome is ~133 kb/px, which lands on the
//     100k-250k level where the A/B checkerboard is the dominant signal, and it is
//     the same scale at which the CALDER subcomp track annotates the map.
//   - It holds across the cohort: contact depth spans three orders of magnitude
//     (3.3M to 4.4B cis contacts), and compartments survive even the shallowest
//     sample. Anything finer — a TAD-scale window — is noise below ~100M.
//   - 11 of 794 samples carry no trans contacts, and those rendered as an almost
//     empty grid genome-wide. At chromosome scale every sample looks right.
//
// chr7 rather than any other: region-compare and rank-profile already default to
// it, so the tools now agree with each other.

@Component({
  selector: 'app-higlass-viewer',
  standalone: true,
  imports: [FormsModule, NgFor, NgIf, RouterLink, HiglassEmbedComponent],
  templateUrl: './higlass-viewer.html',
  styleUrl: './higlass-viewer.css',
})
export class HiglassViewer implements OnInit {
    private metadataService = inject(MetadataService);
  private route = inject(ActivatedRoute);

  // Manual UUID entry
  inputMcool = '';
  inputCalder = '';
  showManual = signal(false);

  // Viewer
  viewconf = signal<object | null>(null);
  activeSampleId = signal<string | null>(null);

  @ViewChild(HiglassEmbedComponent) private embed?: HiglassEmbedComponent;

  // Stable for the lifetime of the page. The viewconf is rebuilt on every sample
  // switch, but reusing one uid means the zoom controls keep working without
  // re-reading it, and HiGlass treats it as the same view rather than a new one.
  private readonly viewUid = shortUid();

  /** Zoom out to the whole genome — the trans / translocation overview. */
  showWholeGenome(): void {
    this.embed?.zoomTo(this.viewUid, GENOME_DOMAIN, GENOME_DOMAIN);
  }

  /** Back to the chr7 landing view. */
  showLandingView(): void {
    this.embed?.zoomTo(this.viewUid, CHR7_DOMAIN, CHR7_DOMAIN);
  }

  // Metadata
  allSamples = signal<SampleMeta[]>([]);
  metaLoading = signal(true);

  // Filters
  filterOrgan = signal('');
  filterLineage = signal('');
  filterCellType = signal('');
  filterDisease = signal('');
  filterSearch = signal('');

  organs = computed(() => this.uniqueVal('AtlasOrgan'));
  lineages = computed(() => this.uniqueVal('AtlasCellLineage'));
  cellTypes = computed(() => this.uniqueVal('AtlasCellType'));
  diseases = computed(() => this.uniqueVal('DiseaseType'));

  filteredSamples = computed(() => {
    const q = this.filterSearch().toLowerCase();
    const organ = this.filterOrgan();
    const lin = this.filterLineage();
    const ct = this.filterCellType();
    const dis = this.filterDisease();
    return this.allSamples()
      .filter(s => !!s['mcool_UUID'])
      .filter(s =>
        (!organ || s['AtlasOrgan'] === organ) &&
        (!lin   || s['AtlasCellLineage'] === lin) &&
        (!ct    || s['AtlasCellType'] === ct) &&
        (!dis   || s['DiseaseType'] === dis) &&
        (!q     || (s['AtlasEntry'] || '').toLowerCase().includes(q))
      );
  });

  private get hgServer(): string {
    return `${window.location.origin}/hg/api/v1`;
  }

  ngOnInit() {
    this.metadataService.metadata$.subscribe({
      next: (data) => {
        this.allSamples.set(data);
        this.metaLoading.set(false);
      },
      error: () => this.metaLoading.set(false),
    });

    this.route.queryParams.subscribe(p => {
      if (p['uuid'])   this.inputMcool  = p['uuid'];
      if (p['calder']) this.inputCalder = p['calder'];
      if (p['uuid'])   this.loadManual();
    });
  }

  selectSample(s: SampleMeta) {
    this.activeSampleId.set(s['AtlasID']);
    this.viewconf.set(this.buildViewconf(s['mcool_UUID']!, s['subcomp_UUID'] ?? ''));
  }

  loadManual() {
    const mcool = this.inputMcool.trim();
    if (!mcool) return;
    this.activeSampleId.set(null);
    this.viewconf.set(this.buildViewconf(mcool, this.inputCalder.trim()));
  }

  onKey(e: KeyboardEvent) {
    if (e.key === 'Enter') this.loadManual();
  }

  resetFilters() {
    this.filterOrgan.set('');
    this.filterLineage.set('');
    this.filterCellType.set('');
    this.filterDisease.set('');
    this.filterSearch.set('');
  }

  private uniqueVal(field: string): string[] {
    return [...new Set(
      this.allSamples()
        .map(s => s[field])
        .filter((v): v is string => typeof v === 'string' && v.trim().length > 0)
    )].sort();
  }

  private buildViewconf(mcoolUuid: string, calderUuid: string): object {
    const srv = this.hgServer;
    const chromServer = 'https://higlass.io/api/v1';
    const hg38chromsizes = 'NyITQvZsS_mOFNlz5C2LJg';
    const hg38genes = 'OHJakQICQD6gTD7skx4EWA';

    const chromTop = {
      type: 'chromosome-labels',
      server: chromServer,
      tilesetUid: hg38chromsizes,
      uid: shortUid(),
      options: { color: '#111827', stroke: '#ffffff', fontSize: 12, fontIsLeftAligned: false },
      height: 30,
    };
    const chromLeft = { ...chromTop, uid: shortUid(), width: 30 };

    const topTracks: any[] = [chromTop];
    const leftTracks: any[] = [chromLeft];

    // Gene annotations (top only — no rotated variant in HiGlass)
    topTracks.push({
      type: 'gene-annotations',
      server: chromServer,
      tilesetUid: hg38genes,
      uid: shortUid(),
      height: 60,
      options: {
        plusStrandColor: '#60a5fa',
        minusStrandColor: '#f472b6',
        fontSize: 10,
        geneAnnotationHeight: 12,
        geneLabelPosition: 'outside',
        geneStrandSpacing: 4,
        showTexts: false,
        fillOpacity: 0.85,
        backgroundColor: 'transparent',
        labelPosition: 'hidden',
        labelBackgroundOpacity: 0,
        name: '',
        trackBorderWidth: 0,
      },
    });

    if (calderUuid) {
      const calderOpts = {
        colorEncoding: 'itemRgb',
        annotationStyle: 'box',
        fillOpacity: 0.85,
        labelPosition: 'hidden',
        showTexts: false,
        annotationHeight: 14,
        trackBorderWidth: 0,
      };
      topTracks.push({
        type: 'bedlike', server: srv, tilesetUid: calderUuid,
        uid: shortUid(), options: calderOpts, height: 40,
      });
      leftTracks.push({
        type: 'bedlike', server: srv, tilesetUid: calderUuid,
        uid: shortUid(), options: { ...calderOpts }, width: 40,
      });
    }

    const heatmap = {
      type: 'heatmap',
      server: srv,
      tilesetUid: mcoolUuid,
      uid: shortUid(),
      options: {
        colorRange: ['white', 'rgba(245,166,35,1)', 'rgba(208,2,27,1)', '#111827'],
        heatmapValueScaling: 'log',
        showMousePosition: true,
        mousePositionColor: '#a78bfa',
        colorbarPosition: 'topRight',
        labelPosition: 'bottomRight',
        labelShowResolution: true,
        trackBorderWidth: 0,
        name: mcoolUuid,
      },
    };

    return {
      editable: true,
      trackSourceServers: [srv],
      views: [{
        // Kept so the zoom controls can address this view after mount.
        uid: this.viewUid,
        tracks: {
          top:     topTracks,
          left:    leftTracks,
          center:  [{ type: 'combined', uid: shortUid(), contents: [heatmap] }],
          right:   [],
          bottom:  [],
          whole:   [],
          gallery: [],
        },
        // Square: it is a symmetric contact map.
        initialXDomain: CHR7_DOMAIN,
        initialYDomain: CHR7_DOMAIN,
        layout: { w: 12, h: 12, x: 0, y: 0, moved: false, static: false },
      }],
      zoomLocks:       { locksByViewUid: {}, locksDict: {} },
      locationLocks:   { locksByViewUid: {}, locksDict: {} },
      valueScaleLocks: { locksByViewUid: {}, locksDict: {} },
    };
  }
}
