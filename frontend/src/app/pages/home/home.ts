import { Component, OnInit, OnDestroy, signal, inject } from '@angular/core';
import { MetadataService } from '../../services/metadata.service';
import { NgIf } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { RouterLink } from '@angular/router';
import { Timer, group, range, scaleOrdinal, select, timer } from 'd3';
import { ThemeService } from '../../services/theme.service';
import { isMixedCategory } from '../../components/shared/taxonomy';

type UpdateEntry = { date: string; title: string; text: string };

type UniverseRow = {
    AtlasID: string;
    AtlasEntry: string;
    AtlasCellType: string;
    clusters: number;
};

type FeatureLink = {
    label: string;
    href?: string;        // external link (opens in new tab)
    routerLink?: string;  // internal route
    fragment?: string;    // optional in-page anchor for internal routes
    disabled?: boolean;   // rendered as a greyed, non-clickable button (coming soon)
};

type Feature = {
    title: string;
    text?: string;
    icon?: string;
    /** Renders an inline diagram in place of the icon. Only 'calder' so far. */
    diagram?: 'calder';
    logos?: string[];
    links?: FeatureLink[];
};

type UniversePoint = UniverseRow & {
    x: number;
    y: number;
    baseX: number;
    baseY: number;
};

@Component({
    selector: 'app-home',
    standalone: true,
    imports: [NgIf, RouterLink],
    templateUrl: './home.html',
    styleUrl: './home.css'
})
export class Home implements OnInit, OnDestroy {
    private themeSvc = inject(ThemeService);

    /**
     * Partner logos are white-on-transparent artwork drawn for a dark page and
     * they vanish on a light one. Where the repo already ships a dark variant,
     * swap to it in day mode rather than tinting the original.
     *
     * hicverse.png is the same picture with a white wordmark baked in; the day
     * cut recolours only that wordmark and leaves the galaxy identical, so the
     * hero card can keep a light backdrop instead of needing a black plate.
     *
     * aiden_juicer, higlass and parquet-logo are fully opaque with their own
     * light backgrounds, so they read on white already.
     */
    logoFor(path: string): string {
	if (!this.themeSvc.isDay()) return path;
	if (path.endsWith('TADshop-white.png')) return 'assets/logos/TADshop.png';
	if (path.endsWith('nextflow-lgo.png'))  return 'assets/logos/nextflow.svg';
	if (path.endsWith('hicverse.png'))      return 'assets/logos/hicverse-day.png';
	return path;
    }

    private metadataService = inject(MetadataService);
    private http = inject(HttpClient);
    stats = signal<{ label: string; value: string; icon?: string }[]>([]);
    updates = signal<UpdateEntry[]>([]);

    loadingUniverse = false;
    universeError = '';

    // Star plot is expensive to animate, so it can be switched off.
    universeOpen = true;
    private universeData: UniverseRow[] = [];
    private universeTimer: Timer | null = null;

    toggleUniverse(): void {
	this.universeOpen = !this.universeOpen;

	if (!this.universeOpen) {
	    // Stop the animation loop — hiding the DOM alone would keep burning CPU.
	    this.universeTimer?.stop();
	    this.universeTimer = null;
	    select('#atlas-universe').selectAll('*').remove();
	    return;
	}

	// Redraw once the container is back in the DOM.
	setTimeout(() => this.drawUniverse(this.universeData), 0);
    }

    ngOnDestroy(): void {
	// Don't leave the animation running after navigating away.
	this.universeTimer?.stop();
	this.universeTimer = null;
    }

    /** The CALDER sub-compartment tree, one level below A/B.
     *
     * Colours are the ones CALDER itself writes into column 9 of its BED output, read
     * back from data (subcomp_8RGB): the eight leaves run 255,0,0 at A.1.1 to 0,0,255 at
     * B.2.2, a red-to-blue ramp with activity. Each node here is the midpoint of the two
     * leaves beneath it, so the four keep that ordering rather than being four colours
     * that merely look distinct.
     *
     * Matching the tracks exactly is the point — someone reading this card and then
     * opening a subcompartment track should not have to learn a second colour language.
     */
    readonly calderTree = [
	{ label: 'A.1', color: 'rgb(255, 36, 36)',   arm: 'A', note: 'most active' },
	{ label: 'A.2', color: 'rgb(255, 181, 181)', arm: 'A', note: '' },
	{ label: 'B.1', color: 'rgb(181, 181, 255)', arm: 'B', note: '' },
	{ label: 'B.2', color: 'rgb(36, 36, 255)',   arm: 'B', note: 'most repressed' },
    ];

    features: Feature[] = [
	{
	    title: 'ChromAPI',
	    text: 'FastAPI for cohort queries across 800 contact maps. Modern data engineering for Hi-C data, powered by:',
	    icon: '⚙️',
	    logos: ['assets/logos/polars.svg', 'assets/logos/parquet-logo.png']
	},
	{
	    title: 'Dual ecosystem support',
	    text: 'Support for both: cooler and juicer, bridging the two major Hi-C data ecosystems.',
	    icon: '🔀',
	    logos: ['assets/logos/cooler.png', 'assets/logos/aiden_juicer.png']
	},
	{
	    title: 'Visualization',
	    text: 'Sample-level integration with HiGlass and cohort-scale contact plots in the browser.',
	    icon: '📊',
	    logos: ['assets/logos/higlass.png']
	}
    ];

    // Highlight cards shown on the home page — the science + engineering behind hicVerse,
    // each linking outward for context.
    highlights: Feature[] = [
	{
	    title: 'Compartment features',
	    text: 'CALDER resolves the A/B split one level further, into four '
		+ 'sub-compartments ordered from most to least active.',
	    diagram: 'calder',
	    links: [
		{ label: 'CALDER paper ↗', href: 'https://www.nature.com/articles/s41467-021-22666-3' },
		{ label: 'View in hicVerse', routerLink: '/visualize' },
	    ],
	},
	{
	    title: 'Unified metadata',
	    text: 'One annotation schema across every sample - and the curation decisions '
		+ 'behind it written down, including the ones that were judgement calls.',
	    icon: '🗂️',
	    links: [
		{ label: 'See the schema', routerLink: '/collection' },
	    ],
	},
	{
	    title: 'Standardization pipeline',
	    text: 'Pipeline stack for standardization and database management.',
	    logos: ['assets/logos/nextflow-lgo.png'],
	    // Switched off until the pipeline repo/publication is out — then set
	    // disabled:false and add href: '<repo URL>'.
	    links: [
		{ label: 'Go to pipeline', disabled: true },
	    ],
	},
	{
	    title: 'ChromAPI',
	    text: 'Query anywhere you are, query everywhere you want. '
		+ 'A FastAPI over the whole cohort — filter by metadata, pull contacts '
		+ 'for a locus or a chromosome, straight into your own analysis.',
	    icon: '⚡',
	    links: [
		{ label: 'API docs ↗', href: '/api/docs' },
		{ label: 'Query & export', routerLink: '/query-export' },
	    ],
	},
    ];

    /** Sibling tools from the same lab, not hicVerse features.
     *
     * TADshop used to sit in the highlights grid, which read as a hicVerse capability
     * — "Consensus TADs" beside "Unified metadata" and "Standardization pipeline".
     * It is a separate tool from the same group, and saying so is both more honest and
     * more useful: it points people at work they would otherwise not know exists.
     */
    labWork: Feature[] = [
	{
	    title: 'TADshop',
	    text: 'Get topologically-associating domain annotations for your own maps, '
		+ 'and a consensus across callers rather than one caller\'s opinion.',
	    logos: ['assets/logos/TADshop-white.png'],
	    links: [
		{ label: 'See TADshop ↗', href: 'https://tadshop.unil.ch' },
	    ],
	},
    ];

    ngOnInit(): void {
	this.loadUniverse();
	this.loadUpdates();
    }

    /** Load the "Updates from hicVerse" feed. Fed from /api/v1/updates (a server-side
        JSON file), so news can be posted without rebuilding the frontend. */
    private loadUpdates(): void {
	this.http.get<UpdateEntry[]>('/api/v1/updates').subscribe({
	    next: (data) => this.updates.set(Array.isArray(data) ? data : []),
	    error: () => this.updates.set([]),
	});
    }

    loadUniverse(): void {
	this.loadingUniverse = true;
	this.universeError = '';

	this.metadataService.metadata$.subscribe({
	    next: (data) => {
		this.buildStats(data);

		const rows: UniverseRow[] = data
		    .filter(row => row.clusters !== null && row.clusters !== undefined && row.clusters !== '')
		    .map(row => ({
			AtlasID: row.AtlasID ?? '',
			AtlasEntry: row.AtlasEntry ?? row.AtlasID ?? '',
			AtlasCellType: row.AtlasCellType ?? '',
			clusters: Number(row.clusters)
		    }))
		    .filter(row => Number.isFinite(row.clusters));

		this.loadingUniverse = false;
		this.universeData = rows;

		setTimeout(() => {
		    if (this.universeOpen) this.drawUniverse(rows);
		}, 0);
	    },
	    error: (err) => {
		console.error(err);
		this.universeError = 'Failed to load cluster overview.';
		this.loadingUniverse = false;
	    }
	});
    }

    private buildStats(data: any[]): void {
	const totalSamples = data.length;

	const uniqueSources = new Set(
	    data
		.map(row => row.Source ?? '')
		.filter((s: unknown): s is string => typeof s === 'string' && s.trim() !== '')
		.map(s => s.trim())
	);

	// Mixtures — "Glia+Neurons", "Spermatogenic+Sertoli" — are real labels for samples
	// whose material is genuinely mixed, but they are not cell types of their own, and
	// counting them overstates the figure by 7. See components/shared/taxonomy.ts.
	const uniqueCellTypes = new Set(
	    data
		.map(row => row.AtlasCellType ?? '')
		.filter((ct: unknown): ct is string => typeof ct === 'string' && ct.trim() !== '')
		.map(ct => ct.trim())
		.filter(ct => !isMixedCategory(ct))
	);

	let cancerCount = 0;
	let healthyCount = 0;

	data.forEach(row => {
	    const d = (row.DiseaseType ?? '').toString().trim().toLowerCase();
	    if (d === 'cancer') cancerCount++;
	    if (d === 'healthy') healthyCount++;
	});

	this.stats.set([
	    { label: 'Hi-C maps integrated', value: totalSamples.toLocaleString() },
	    { label: 'Data sources unified', value: uniqueSources.size.toString() },
	    { label: 'Cell types represented', value: uniqueCellTypes.size.toString() },
	    { label: 'Healthy / cancer samples', value: `${healthyCount} / ${cancerCount}` }
	]);
    }

	private drawUniverse(data: UniverseRow[]): void {
	    select('#atlas-universe').selectAll('*').remove();

	    const container = document.getElementById('atlas-universe');
	    const width = container?.clientWidth || 1100;
	    const height = 820;
	    const cx = width / 2;
	    const cy = height / 2;
	    const clusterOrbitRadius = Math.min(width, height) * 0.39;

	    const svg = select('#atlas-universe')
		.append('svg')
		.attr('viewBox', `0 0 ${width} ${height}`)
		.attr('width', '100%')
		.attr('height', '100%');

	    const defs = svg.append('defs');

	    const glow = defs.append('filter').attr('id', 'glow');
	    glow.append('feGaussianBlur')
		.attr('stdDeviation', '3')
		.attr('result', 'coloredBlur');

	    svg.append('rect')
		.attr('x', 0)
		.attr('y', 0)
		.attr('width', width)
		.attr('height', height)
		.attr('rx', 24)
		.attr('ry', 24)
		.attr('fill', '#081120');

	    const plot = svg.append('g');

	    const backgroundStars = range(180).map(() => ({
		x: Math.random() * width,
		y: Math.random() * height,
		r: Math.random() * 1.8 + 0.15,
		opacity: Math.random() * 0.9 + 0.1
	    }));

	    plot.selectAll('.bg-star')
		.data(backgroundStars)
		.enter()
		.append('circle')
		.attr('class', 'bg-star')
		.attr('cx', d => d.x)
		.attr('cy', d => d.y)
		.attr('r', d => d.r)
		.attr('fill', '#dbeafe')
		.attr('opacity', d => d.opacity);

	    plot.append('circle')
		.attr('cx', cx)
		.attr('cy', cy)
		.attr('r', 145)
		.attr('fill', '#3b82f6')
		.attr('opacity', 0.055);

	    plot.append('circle')
		.attr('cx', cx)
		.attr('cy', cy)
		.attr('r', 86)
		.attr('fill', '#0f172a')
		.attr('opacity', 0.88)
		.attr('stroke', '#334155')
		.attr('stroke-width', 1.2);

	    const centerInfo = plot.append('text')
		.attr('x', cx)
		.attr('y', cy - 38)
		.attr('text-anchor', 'middle');

	    const wrapByUnderscore = (text: string, maxChars = 24): string[] => {
		if (!text) return ['No atlas entry'];

		const parts = text.split('_');
		const lines: string[] = [];
		let current = '';

		for (const part of parts) {
		    const candidate = current ? `${current}_${part}` : part;

		    if (candidate.length > maxChars && current) {
			lines.push(current);
			current = part;
		    } else {
			current = candidate;
		    }
		}

		if (current) lines.push(current);

		return lines.slice(0, 7);
	    };

	    const setCenterDefault = () => {
		centerInfo.selectAll('*').remove();

		centerInfo.append('tspan')
		    .attr('x', cx)
		    .attr('dy', '0')
		    .attr('fill', '#e2e8f0')
		    .style('font-size', '22px')
		    .style('font-weight', '800')
		    .text('Hi-C Verse');

		centerInfo.append('tspan')
		    .attr('x', cx)
		    .attr('dy', '1.5em')
		    .attr('fill', '#9ca3af')
		    .style('font-size', '14px')
		    .text('Hover over a sample for details');
	    };

	    const setCenterSample = (d: UniversePoint) => {
		centerInfo.selectAll('*').remove();

		// 1. Cell type (TOP, bigger, prominent)
		centerInfo.append('tspan')
		    .attr('x', cx)
		    .attr('dy', '0')
		    .attr('fill', '#ffffff')
		    .style('font-size', '22px')
		    .style('font-weight', '800')
		    .text(d.AtlasCellType || 'Unknown cell type');

		// 2. Atlas entry (wrapped by "_")
		const lines = wrapByUnderscore(d.AtlasEntry || d.AtlasID, 26);

		lines.forEach((line, i) => {
		    centerInfo.append('tspan')
			.attr('x', cx)
			.attr('dy', '1.3em')
			.attr('fill', '#cbd5e1')
			.style('font-size', '14.5px')
			.style('font-weight', '600')
			.text(line);
		});

		// 3. Cluster (small, subtle)
		centerInfo.append('tspan')
		    .attr('x', cx)
		    .attr('dy', '1.4em')
		    .attr('fill', '#9ca3af')
		    .style('font-size', '10px')
		    .style('font-weight', '600')
		    .text(`Cluster ${d.clusters}`);
	    };
	    setCenterDefault();

	    const grouped = Array.from(group(data, d => d.clusters).entries())
		.sort((a, b) => a[0] - b[0]);

	    const clusterCenters = new Map<number, { x: number; y: number; size: number }>();

	    grouped.forEach(([cluster, items], index) => {
		const angle = (2 * Math.PI * index) / grouped.length - Math.PI / 2;
		const x = cx + clusterOrbitRadius * Math.cos(angle);
		const y = cy + clusterOrbitRadius * Math.sin(angle);

		clusterCenters.set(cluster, { x, y, size: items.length });
	    });

	    const palette = [
		'#60a5fa',
		'#34d399',
		'#f59e0b',
		'#f472b6',
		'#a78bfa',
		'#22d3ee',
		'#fb7185',
		'#84cc16',
		'#f97316',
		'#c084fc'
	    ];

	    const color = scaleOrdinal<number, string>()
		.domain(grouped.map(d => d[0]))
		.range(palette);

	    const points: UniversePoint[] = data.map(d => {
		const center = clusterCenters.get(d.clusters)!;
		const angle = Math.random() * 2 * Math.PI;

		const maxSpread = Math.max(32, Math.min(90, 16 + Math.sqrt(center.size) * 6));
		const radius = Math.sqrt(Math.random()) * maxSpread;

		const jitterX = radius * Math.cos(angle) * 1.05;
		const jitterY = radius * Math.sin(angle) * 0.85;

		return {
		    ...d,
		    x: center.x + jitterX,
		    y: center.y + jitterY,
		    baseX: center.x + jitterX,
		    baseY: center.y + jitterY
		};
	    });

	    plot.selectAll('.cluster-halo')
		.data(grouped)
		.enter()
		.append('circle')
		.attr('class', 'cluster-halo')
		.attr('cx', d => clusterCenters.get(d[0])!.x)
		.attr('cy', d => clusterCenters.get(d[0])!.y)
		.attr('r', d => Math.max(42, Math.min(92, 22 + Math.sqrt(d[1].length) * 6)))
		.attr('fill', d => color(d[0]))
		.attr('opacity', 0.1);

	    plot.selectAll('.cluster-label')
		.data(grouped)
		.enter()
		.append('text')
		.attr('class', 'cluster-label')
		.attr('x', d => clusterCenters.get(d[0])!.x)
		.attr('y', d => clusterCenters.get(d[0])!.y - Math.max(52, Math.min(108, 28 + Math.sqrt(d[1].length) * 6)))
		.attr('text-anchor', 'middle')
		.attr('fill', '#9ca3af')
		.style('font-size', '12px')
		.style('font-weight', '700')
		.text(d => `Cluster ${d[0]} · ${d[1].length}`);

	    const stars = plot.selectAll('.star')
		.data(points)
		.enter()
		.append('g')
		.attr('class', 'star')
		.style('cursor', 'pointer');

	    stars.append('circle')
		.attr('class', 'star-glow')
		.attr('cx', d => d.x)
		.attr('cy', d => d.y)
		.attr('r', 12.5)
		.attr('fill', d => color(d.clusters))
		.attr('opacity', 0.2)
		// No SVG blur filter here: re-rendering a Gaussian blur on ~1000 moving
		// elements every frame is the single most expensive part of this plot.
		.style('pointer-events', 'none');

	    stars.append('circle')
		.attr('class', 'star-core')
		.attr('cx', d => d.x)
		.attr('cy', d => d.y)
		.attr('r', 4.2)
		.attr('fill', d => color(d.clusters))
		.attr('opacity', 0.98)
		.style('pointer-events', 'none');

	    stars.append('circle')
		.attr('class', 'star-hitbox')
		.attr('cx', d => d.x)
		.attr('cy', d => d.y)
		.attr('r', 12)
		.attr('fill', 'transparent');

	    stars.select<SVGCircleElement>('.star-hitbox')
		.on('mouseover', function (event, d) {
		    const parent = select(this.parentNode as SVGGElement);
		    parent.raise();

		    parent.select<SVGCircleElement>('.star-core')
			.attr('r', 5);

		    parent.select<SVGCircleElement>('.star-glow')
			.attr('r', 10)
			.attr('opacity', 0.36);

		    setCenterSample(d);
		})
		.on('mouseout', function () {
		    const parent = select(this.parentNode as SVGGElement);

		    parent.select<SVGCircleElement>('.star-core')
			.attr('r', 3.4);

		    parent.select<SVGCircleElement>('.star-glow')
			.attr('r', 7)
			.attr('opacity', 0.2);

		    setCenterDefault();
		});

	    // Animate the star <g> with a single transform instead of rewriting cx/cy on
	    // three child circles: ~1 DOM write per star per frame instead of ~7.
	    // The selection is hoisted out of the timer so we don't re-query the DOM at 60fps.
	    this.universeTimer?.stop();
	    this.universeTimer = timer((elapsed) => {
		stars.attr('transform', d => {
		    const dx = Math.sin(elapsed / 1800 + d.baseY / 40) * 0.9;
		    const dy = Math.cos(elapsed / 2100 + d.baseX / 45) * 0.9;
		    return `translate(${dx},${dy})`;
		});
	    });
	}
}
