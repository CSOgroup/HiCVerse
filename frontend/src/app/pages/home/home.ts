import { Component, OnInit, OnDestroy, signal, inject } from '@angular/core';
import { MetadataService } from '../../services/metadata.service';
import { NgIf } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { RouterLink } from '@angular/router';
import { group, quadtree, range, scaleOrdinal, select } from 'd3';
import { ThemeService } from '../../services/theme.service';
import { isMixedCategory } from '../../components/shared/taxonomy';
import { SiteConfigService } from '../../services/site-config.service';
import { orderGroups, universeGrouping, universeRows, UniverseGrouping, UniverseRow } from './universe-rows';

type UpdateEntry = { date: string; title: string; text: string };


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
    /** Download embargo: subtitle wording, and the star plot groups by lineage (no clusters). */
    readonly site = inject(SiteConfigService);
    private universeGroupingMode: UniverseGrouping = 'clusters';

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

    // Signals, not plain fields: this app is zoneless, so a plain field changed inside an HTTP
    // callback does not re-render, and a metadata error left the placeholders up indefinitely.
    loadingUniverse = signal(false);
    universeError = signal('');
    /** The metadata request failed: show that instead of loading placeholders. */
    metadataError = signal(false);

    // Star plot is expensive to animate, so it can be switched off.
    universeOpen = signal(true);
    private universeData: UniverseRow[] = [];
    /** Stops the star animation and removes its listeners (set while the plot is drawn). */
    private universeStop: (() => void) | null = null;

    toggleUniverse(): void {
	this.universeOpen.update(v => !v);

	if (!this.universeOpen()) {
	    // Stop the animation loop — hiding the DOM alone would keep burning CPU.
	    this.stopUniverse();
	    select('#atlas-universe').selectAll('*').remove();
	    return;
	}

	// Redraw once the container is back in the DOM.
	setTimeout(() => this.drawUniverse(this.universeData), 0);
    }

    ngOnDestroy(): void {
	// Don't leave the animation running after navigating away.
	this.stopUniverse();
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
	    text: 'FastAPI for cohort queries across every contact map in the atlas. Modern data engineering for Hi-C data, powered by:',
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
	this.loadingUniverse.set(true);
	this.universeError.set('');
	this.metadataError.set(false);

	this.metadataService.metadata$.subscribe({
	    next: (data) => {
		this.buildStats(data);

		// Grouped by compartment cluster, or by lineage while the clusters are embargoed
		// (the API then omits the column) — see universe-rows.ts.
		this.universeGroupingMode = universeGrouping(data, this.site.downloadsEmbargo());
		const rows: UniverseRow[] = universeRows(data, this.universeGroupingMode);

		this.loadingUniverse.set(false);
		this.universeData = rows;

		setTimeout(() => {
		    if (this.universeOpen()) this.drawUniverse(rows);
		}, 0);
	    },
	    error: (err) => {
		console.error(err);
		this.universeError.set('Failed to load cluster overview.');
		this.loadingUniverse.set(false);
		this.metadataError.set(true);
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
	    this.stopUniverse();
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
		    .text(d.groupLabel);
	    };
	    setCenterDefault();

	    const grouped = orderGroups(Array.from(group(data, d => d.group).entries()), this.universeGroupingMode);

	    const clusterCenters = new Map<string, { x: number; y: number; size: number }>();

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

	    const color = scaleOrdinal<string, string>()
		.domain(grouped.map(d => d[0]))
		.range(palette);

	    const points: UniversePoint[] = data.map(d => {
		const center = clusterCenters.get(d.group)!;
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
		.text(d => `${d[1][0]?.groupLabel ?? d[0]} · ${d[1].length}`);

	    this.startStarCanvas(container!, points, color, width, height, setCenterSample, setCenterDefault);
	}

	/**
	 * The ~1,000 sample stars are drawn on canvases laid over the static SVG.
	 *
	 * They used to be ~3,000 SVG circles whose transforms were rewritten every
	 * frame, which made the browser re-lay out and repaint the whole SVG at 60 fps
	 * for a ±0.9 px twinkle, and kept doing so while the plot was off-screen.
	 * Now the stars are painted once into LAYERS stacked canvases (star i in layer
	 * i % LAYERS) and each layer drifts by a fraction of a pixel with a compositor
	 * animation (transform only): no script, layout or repaint per frame.
	 * Neighbouring stars already moved almost together, so the twinkle looks the
	 * same. Animations pause off-screen and are not started for users who ask for
	 * reduced motion. Hover uses a quadtree and a small overlay canvas that is
	 * redrawn only when the hovered star changes.
	 */
	private startStarCanvas(container: HTMLElement, points: UniversePoint[], color: (c: string) => string,
				width: number, height: number,
				onHover: (d: UniversePoint) => void, onLeave: () => void): void {
	    this.stopUniverse();
	    // Inline styles, not home.css: elements created here do not carry the
	    // component's style-scoping attribute, so scoped CSS rules would not reach them.
	    const svgEl = container.querySelector('svg');
	    if (svgEl) svgEl.style.cssText += 'position:absolute;left:0;top:0;';
	    const LAYERS = 4;
	    const mk = (cls: string) => {
		const c = document.createElement('canvas');
		c.className = cls;
		c.style.cssText = 'position:absolute;left:0;top:0;pointer-events:none;will-change:transform;';
		container.appendChild(c);
		return c;
	    };
	    const layers = Array.from({ length: LAYERS }, () => mk('universe-stars'));
	    const overlay = mk('universe-hover');
	    overlay.style.pointerEvents = 'auto';
	    overlay.style.willChange = 'auto';
	    const octx = overlay.getContext('2d');
	    if (!octx) return;

	    // One sprite per cluster colour: soft glow disc + bright core, in viewBox units.
	    const GLOW_R = 12.5, CORE_R = 4.2, SPRITE = 2 * 14;
	    const dpr = Math.min(window.devicePixelRatio || 1, 2);
	    const sprites = new Map<string, { base: HTMLCanvasElement; hover: HTMLCanvasElement }>();
	    const makeSprite = (fill: string, glowR: number, glowA: number, coreR: number): HTMLCanvasElement => {
		const c = document.createElement('canvas');
		c.width = c.height = Math.ceil(SPRITE * dpr * 2);       // 2x: crisp after the viewBox scale
		const g = c.getContext('2d')!;
		g.scale(dpr * 2, dpr * 2);
		g.fillStyle = fill;
		g.globalAlpha = glowA; g.beginPath(); g.arc(SPRITE / 2, SPRITE / 2, glowR, 0, 2 * Math.PI); g.fill();
		g.globalAlpha = 0.98;  g.beginPath(); g.arc(SPRITE / 2, SPRITE / 2, coreR, 0, 2 * Math.PI); g.fill();
		return c;
	    };
	    const spriteFor = (fill: string) => {
		let s = sprites.get(fill);
		if (!s) {
		    s = { base: makeSprite(fill, GLOW_R, 0.2, CORE_R), hover: makeSprite(fill, 14, 0.36, 5) };
		    sprites.set(fill, s);
		}
		return s;
	    };
	    const fills = points.map(p => color(p.group));

	    const tree = quadtree<UniversePoint>().x(d => d.baseX).y(d => d.baseY).addAll(points);
	    let hovered: UniversePoint | null = null;

	    // Map viewBox coordinates to the canvases exactly as the SVG does (preserveAspectRatio xMidYMid meet).
	    let scale = 1, ox = 0, oy = 0;
	    const drawHover = () => {
		octx.setTransform(1, 0, 0, 1, 0, 0);
		octx.clearRect(0, 0, overlay.width, overlay.height);
		if (!hovered) return;
		octx.setTransform(dpr * scale, 0, 0, dpr * scale, dpr * ox, dpr * oy);
		octx.drawImage(spriteFor(color(hovered.group)).hover,
			       hovered.baseX - SPRITE / 2, hovered.baseY - SPRITE / 2, SPRITE, SPRITE);
	    };
	    const fitAndPaint = () => {
		const cw = container.clientWidth, ch = container.clientHeight;
		scale = Math.min(cw / width, ch / height);
		ox = (cw - width * scale) / 2; oy = (ch - height * scale) / 2;
		for (const c of [...layers, overlay]) {
		    c.width = Math.round(cw * dpr); c.height = Math.round(ch * dpr);
		    c.style.width = `${cw}px`; c.style.height = `${ch}px`;
		}
		const lctx = layers.map(c => c.getContext('2d')!);
		lctx.forEach(g => g.setTransform(dpr * scale, 0, 0, dpr * scale, dpr * ox, dpr * oy));
		points.forEach((d, i) => {
		    lctx[i % LAYERS].drawImage(spriteFor(fills[i]).base, d.baseX - SPRITE / 2, d.baseY - SPRITE / 2, SPRITE, SPRITE);
		});
		drawHover();
	    };

	    // Drift: one compositor animation per layer, each with its own period and phase.
	    const reduceMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
	    const anims: Animation[] = reduceMotion || typeof layers[0].animate !== 'function' ? [] :
		layers.map((c, k) => c.animate(
		    [{ transform: 'translate(-0.9px, 0.7px)' }, { transform: 'translate(0.9px, -0.7px)' }],
		    { duration: 3600 + k * 700, delay: -k * 900, iterations: Infinity, direction: 'alternate', easing: 'ease-in-out' }));
	    const io = new IntersectionObserver(entries => {
		const on = entries.some(e => e.isIntersecting);
		anims.forEach(a => on ? a.play() : a.pause());
	    });
	    io.observe(container);
	    const ro = new ResizeObserver(() => fitAndPaint());
	    ro.observe(container);

	    // Hover: nearest star within 12 viewBox units.
	    const onMove = (ev: MouseEvent) => {
		const r = overlay.getBoundingClientRect();
		const x = (ev.clientX - r.left - ox) / scale, y = (ev.clientY - r.top - oy) / scale;
		const hit = tree.find(x, y, 12) ?? null;
		if (hit === hovered) return;
		hovered = hit;
		overlay.style.cursor = hit ? 'pointer' : 'default';
		if (hit) onHover(hit); else onLeave();
		drawHover();
	    };
	    const onOut = () => { if (hovered) { hovered = null; onLeave(); drawHover(); } };
	    overlay.addEventListener('mousemove', onMove);
	    overlay.addEventListener('mouseleave', onOut);

	    fitAndPaint();
	    this.universeStop = () => {
		anims.forEach(a => a.cancel());
		io.disconnect(); ro.disconnect();
		overlay.removeEventListener('mousemove', onMove);
		overlay.removeEventListener('mouseleave', onOut);
	    };
	}

	private stopUniverse(): void {
	    this.universeStop?.();
	    this.universeStop = null;
	}
}
