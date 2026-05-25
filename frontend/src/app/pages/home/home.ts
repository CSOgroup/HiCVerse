import { Component, OnInit, signal } from '@angular/core';
import { NgIf, NgFor } from '@angular/common';
import { RouterLink } from '@angular/router';
import { HttpClient } from '@angular/common/http';
import * as d3 from 'd3';

type UniverseRow = {
    AtlasID: string;
    AtlasEntry: string;
    AtlasCellType: string;
    clusters: number;
};

type Feature = {
    title: string;
    text: string;
    icon: string;
    logos?: string[];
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
    imports: [NgIf, NgFor, RouterLink],
    templateUrl: './home.html',
    styleUrl: './home.css'
})
export class Home implements OnInit {
    stats = signal<{ label: string; value: string; icon?: string }[]>([]);

    loadingUniverse = false;
    universeError = '';

    features: Feature[] = [
	{
	    title: 'ChromAPI',
	    text: 'FastAPI for cohort queries acorss 800 contact maps. Modern data engineering for Hi-C data, powered by:',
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
	    title: 'Visualization [Next release]',
	    text: 'Sample-level integration with HiGlass for easy visualization of contacts maps.',
	    icon: '📊',
	    logos: ['assets/logos/higlass.png']
	}
    ];

    firstReleaseBlocks = [
	{ label: 'Hi-C Collection browser',              color: '#9333ea' },
	{ label: 'Fully integrated curation',            color: '#d946ef' },
	{ label: 'Subcompartment visualization with IGV', color: '#ff8f6b' },
	{ label: 'Downloadable mcool files',             color: '#38bdf8' },
    ];
    nextReleaseBlocks = [
	{ label: 'HiGlass integration', color: '#9333ea' },
	{ label: 'chromAPI: fastAPI for programmatic access', color: '#d946ef' },
	{ label: 'chromAPI: visualization', color: '#38bdf8' },
	{ label: 'Downloadable .hic files', color: '#ff8f6b' },
	{ label: 'NextFlow pipeline', color: '#9333ea' },
    ];

    constructor(private http: HttpClient) {}

    ngOnInit(): void {
	this.loadUniverse();
    }

    loadUniverse(): void {
	this.loadingUniverse = true;
	this.universeError = '';

	this.http.get<any[]>('/api/v1/metadata').subscribe({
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

		setTimeout(() => {
		    this.drawUniverse(rows);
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

	const uniqueCellTypes = new Set(
	    data
		.map(row => row.AtlasCellType ?? '')
		.filter((ct: unknown): ct is string => typeof ct === 'string' && ct.trim() !== '')
		.map(ct => ct.trim())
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
	    d3.select('#atlas-universe').selectAll('*').remove();

	    const container = document.getElementById('atlas-universe');
	    const width = container?.clientWidth || 1100;
	    const height = 820;
	    const cx = width / 2;
	    const cy = height / 2;
	    const clusterOrbitRadius = Math.min(width, height) * 0.39;

	    const svg = d3
		.select('#atlas-universe')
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

	    const backgroundStars = d3.range(180).map(() => ({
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

	    const grouped = Array.from(d3.group(data, d => d.clusters).entries())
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

	    const color = d3.scaleOrdinal<number, string>()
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
		.attr('filter', 'url(#glow)')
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
		    const parent = d3.select(this.parentNode as SVGGElement);
		    parent.raise();

		    parent.select<SVGCircleElement>('.star-core')
			.attr('r', 5);

		    parent.select<SVGCircleElement>('.star-glow')
			.attr('r', 10)
			.attr('opacity', 0.36);

		    setCenterSample(d);
		})
		.on('mouseout', function () {
		    const parent = d3.select(this.parentNode as SVGGElement);

		    parent.select<SVGCircleElement>('.star-core')
			.attr('r', 3.4);

		    parent.select<SVGCircleElement>('.star-glow')
			.attr('r', 7)
			.attr('opacity', 0.2);

		    setCenterDefault();
		});

	    d3.timer((elapsed) => {
		const dx = (d: UniversePoint) => Math.sin(elapsed / 1800 + d.baseY / 40) * 0.9;
		const dy = (d: UniversePoint) => Math.cos(elapsed / 2100 + d.baseX / 45) * 0.9;

		stars.selectAll<SVGCircleElement, UniversePoint>('.star-glow')
		    .attr('cx', d => d.baseX + dx(d))
		    .attr('cy', d => d.baseY + dy(d))
		    .attr('opacity', d => 0.14 + 0.07 * (1 + Math.sin(elapsed / 1300 + d.baseX / 55)) / 2);

		stars.selectAll<SVGCircleElement, UniversePoint>('.star-core')
		    .attr('cx', d => d.baseX + dx(d))
		    .attr('cy', d => d.baseY + dy(d));

		stars.selectAll<SVGCircleElement, UniversePoint>('.star-hitbox')
		    .attr('cx', d => d.baseX + dx(d))
		    .attr('cy', d => d.baseY + dy(d));
	    });
	}
}
