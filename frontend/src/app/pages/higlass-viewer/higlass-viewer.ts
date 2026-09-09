import { Component, OnInit, ViewChild, signal, computed, effect, inject } from '@angular/core';
import { MetadataService } from '../../services/metadata.service';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { FormsModule } from '@angular/forms';
import { NgFor, NgIf } from '@angular/common';
import { HiglassEmbedComponent } from '../../components/higlass-embed/higlass-embed';
import { ThemeService } from '../../services/theme.service';

interface SampleMeta {
  AtlasID: string;
  AtlasEntry: string;
  AtlasSampleType: string;
  AtlasTissue: string;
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
// Same set as visualization.ts and genome-browser.ts, so all three tools offer the
// same chromosomes. chrY is included and simply renders empty for female samples.
const CHROM_DOMAINS: Record<string, [number, number]> = {
  chr1:  [           0,  248_956_422],
  chr2:  [ 248_956_422,  491_149_951],
  chr3:  [ 491_149_951,  689_445_510],
  chr4:  [ 689_445_510,  879_660_065],
  chr5:  [ 879_660_065, 1_061_198_324],
  chr6:  [1_061_198_324, 1_232_004_303],
  chr7:  [1_232_004_303, 1_391_350_276],
  chr8:  [1_391_350_276, 1_536_488_912],
  chr9:  [1_536_488_912, 1_674_883_629],
  chr10: [1_674_883_629, 1_808_681_051],
  chr11: [1_808_681_051, 1_943_767_673],
  chr12: [1_943_767_673, 2_077_042_982],
  chr13: [2_077_042_982, 2_191_407_310],
  chr14: [2_191_407_310, 2_298_451_028],
  chr15: [2_298_451_028, 2_400_442_217],
  chr16: [2_400_442_217, 2_490_780_562],
  chr17: [2_490_780_562, 2_574_038_003],
  chr18: [2_574_038_003, 2_654_411_288],
  chr19: [2_654_411_288, 2_713_028_904],
  chr20: [2_713_028_904, 2_777_473_071],
  chr21: [2_777_473_071, 2_824_183_054],
  chr22: [2_824_183_054, 2_875_001_522],
  chrX:  [2_875_001_522, 3_031_042_417],
  chrY:  [3_031_042_417, 3_088_269_832],
};

const DEFAULT_CHROM = 'chr7';

// Derived, not a second copy — the landing view and the selector cannot drift apart.
const CHR7_DOMAIN: [number, number] = CHROM_DOMAINS[DEFAULT_CHROM];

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
  private readonly themeSvc = inject(ThemeService);
  private route = inject(ActivatedRoute);

  // Manual UUID entry
  inputMcool = '';
  inputCalder = '';
  showManual = signal(false);

  // Viewer
  viewconf = signal<object | null>(null);
  activeSampleId = signal<string | null>(null);

  /** The tileset pair the current viewconf was built from, so a theme change can
   *  rebuild it without re-selecting the sample. */
  private shown: { mcool: string; calder: string } | null = null;

  constructor() {
    // HiGlass paints into a canvas from a viewconf, so the CSS token swap that
    // re-themes the rest of the site does not reach it: every colour it uses was
    // baked into the object at build time. Rebuilding on toggle is what carries
    // day/night into the viewer.
    //
    // setViewConfig regenerates track uids and drops any colour-scale or track
    // tweak the user made, which is the price of a theme change and not of a pan
    // or zoom — those go through zoomTo() and leave the viewconf alone.
    effect(() => {
      this.themeSvc.theme();
      const shown = this.shown;
      if (shown) {
        this.viewconf.set(this.buildViewconf(shown.mcool, shown.calder));
      }
    });
  }

  @ViewChild(HiglassEmbedComponent) private embed?: HiglassEmbedComponent;

  // Stable for the lifetime of the page. The viewconf is rebuilt on every sample
  // switch, but reusing one uid means the zoom controls keep working without
  // re-reading it, and HiGlass treats it as the same view rather than a new one.
  private readonly viewUid = shortUid();

  readonly CHROMOSOMES = Object.keys(CHROM_DOMAINS);

  /** Which chromosome the view is on. '' while showing the whole genome, so the
   *  selector never claims a chromosome that is not what you are looking at. */
  selectedChrom = signal<string>(DEFAULT_CHROM);

  /** Sample panel open/closed — collapsing it hands its width to the map. */
  panelOpen = signal(true);

  showChrom(chrom: string): void {
    const domain = CHROM_DOMAINS[chrom];
    if (!domain) return;
    this.selectedChrom.set(chrom);
    this.embed?.zoomTo(this.viewUid, domain, domain);
  }

  /** Zoom out to the whole genome — the trans / translocation overview. */
  showWholeGenome(): void {
    this.selectedChrom.set('');
    this.embed?.zoomTo(this.viewUid, GENOME_DOMAIN, GENOME_DOMAIN);
  }

  togglePanel(): void {
    this.panelOpen.update(v => !v);
    // HiGlass measures its container and will not re-fit on its own, so the map
    // would keep its old width until the next real resize. Fire after the CSS
    // width transition (200ms) so it measures the settled size, not a mid-animation one.
    setTimeout(() => window.dispatchEvent(new Event('resize')), 250);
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

  tissues = computed(() => this.uniqueVal('AtlasTissue'));
  lineages = computed(() => this.uniqueVal('AtlasCellLineage'));
  cellTypes = computed(() => this.uniqueVal('AtlasCellType'));
  diseases = computed(() => this.uniqueVal('DiseaseType'));

  filteredSamples = computed(() => {
    const q = this.filterSearch().toLowerCase();
    const tissue = this.filterOrgan();
    const lin = this.filterLineage();
    const ct = this.filterCellType();
    const dis = this.filterDisease();
    return this.allSamples()
      .filter(s => !!s['mcool_UUID'])
      .filter(s =>
        (!tissue || s['AtlasTissue'] === tissue) &&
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
    // A rebuilt viewconf re-lands on initialXDomain, so the selector has to follow
    // it back or it would show whatever chromosome the previous sample was left on.
    this.selectedChrom.set(DEFAULT_CHROM);
    this.shown = { mcool: s['mcool_UUID']!, calder: s['subcomp_UUID'] ?? '' };
    this.viewconf.set(this.buildViewconf(this.shown.mcool, this.shown.calder));
  }

  loadManual() {
    const mcool = this.inputMcool.trim();
    if (!mcool) return;
    this.activeSampleId.set(null);
    this.selectedChrom.set(DEFAULT_CHROM);
    this.shown = { mcool, calder: this.inputCalder.trim() };
    this.viewconf.set(this.buildViewconf(this.shown.mcool, this.shown.calder));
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
    const day = this.themeSvc.isDay();
    // One background for the whole viewer, reused by every track that needs to sit
    // invisibly on top of it — see labelBackgroundColor below.
    const bg = this.themeSvc.bgColor();
    const ink = day ? '#111827' : '#e5e7eb';
    const chromServer = 'https://higlass.io/api/v1';
    const hg38chromsizes = 'NyITQvZsS_mOFNlz5C2LJg';
    const hg38genes = 'OHJakQICQD6gTD7skx4EWA';

    const chromTop = {
      type: 'chromosome-labels',
      server: chromServer,
      tilesetUid: hg38chromsizes,
      uid: shortUid(),
      // stroke is the halo drawn around the glyphs; it has to be the background, not
      // white, or the labels wear a white outline on a black page.
      options: { color: ink, stroke: bg, fontSize: 12, fontIsLeftAligned: false },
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
        fillOpacity: 0.85,
        backgroundColor: 'transparent',
        labelPosition: 'hidden',
        name: '',
        trackBorderWidth: 0,
        // The white boxes behind gene names.
        //
        // HorizontalGeneAnnotationsTrack fills a rectangle behind every label with
        //   beginFill(options.labelBackgroundColor ?? WHITE_HEX)
        // so leaving it unset paints white on a black page. `labelBackgroundOpacity`
        // does not help — that option belongs to the track's own name label, and the
        // gene-label code never reads it. `showTexts: false` does not help either: it
        // is a bedlike-track option, not one this track declares, so the names draw
        // regardless.
        //
        // The offset is HiGlass's own bug, not ours: renderTextBg draws at
        //   drawRect(minX - width / 2, minY - height / 2, width, height)
        // which shifts the box half its own size up and left of the text it backs.
        // Unfixable from options — but a box the colour of the background is invisible,
        // which is what makes it stop mattering.
        labelBackgroundColor: bg,
        labelColor: ink,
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
        // themeSvc.colorRamp() is the counterpart of the CSS tokens; HiGlass wants
        // colour strings, so the [r,g,b] stops become rgb().
        colorRange: this.themeSvc.colorRamp().map(([r, g, b]) => `rgb(${r}, ${g}, ${b})`),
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
        // Paints the area around and between tracks, which is otherwise HiGlass's
        // own white regardless of the page.
        backgroundColor: bg,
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
