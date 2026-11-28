<script>
	// Players over the last 24 h for one server: one series, so no legend; a crosshair
	// tooltip shows the exact value. Gaps (server offline) break the line.
	let { points, label = 'players' } = $props(); // [{t, v}] with v null when offline

	const W = 240;
	const H = 44;
	const PAD = 3;
	let hover = $state(null);

	const range = $derived.by(() => {
		if (!points.length) return null;
		const t0 = points[0].t;
		const t1 = points[points.length - 1].t;
		const max = Math.max(1, ...points.map((p) => p.v ?? 0));
		return { t0, t1: Math.max(t1, t0 + 60), max };
	});
	const x = (t) => PAD + ((t - range.t0) / (range.t1 - range.t0)) * (W - 2 * PAD);
	const y = (v) => H - PAD - (v / range.max) * (H - 2 * PAD);

	const segments = $derived.by(() => {
		if (!range) return [];
		const out = [];
		let current = [];
		for (const p of points) {
			if (p.v == null) {
				if (current.length) out.push(current);
				current = [];
			} else current.push(`${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`);
		}
		if (current.length) out.push(current);
		return out;
	});
	const peak = $derived(range ? Math.max(...points.map((p) => p.v ?? 0)) : 0);

	function move(e) {
		if (!range) return;
		const rect = e.currentTarget.getBoundingClientRect();
		const t = range.t0 + ((e.clientX - rect.left) / rect.width) * (range.t1 - range.t0);
		hover = points.reduce((best, p) => (Math.abs(p.t - t) < Math.abs(best.t - t) ? p : best), points[0]);
	}
	const time = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
</script>

{#if range}
	<div class="spark">
		<svg viewBox="0 0 {W} {H}" role="img" aria-label="{label} over the last 24 hours, peak {peak}"
			onmousemove={move} onmouseleave={() => (hover = null)}>
			<line class="base" x1={PAD} x2={W - PAD} y1={H - PAD} y2={H - PAD} />
			{#each segments as seg}
				{#if seg.length === 1}
					<circle cx={seg[0].split(',')[0]} cy={seg[0].split(',')[1]} r="1.5" class="dot" />
				{:else}
					<polyline points={seg.join(' ')} />
				{/if}
			{/each}
			{#if hover}
				<line class="cross" x1={x(hover.t)} x2={x(hover.t)} y1={PAD} y2={H - PAD} />
				{#if hover.v != null}<circle cx={x(hover.t)} cy={y(hover.v)} r="3" class="marker" />{/if}
			{/if}
		</svg>
		<div class="caption muted">
			{#if hover}
				{time(hover.t)}: {hover.v == null ? 'offline' : `${hover.v} ${label}`}
			{:else}
				24 h · peak {peak}
			{/if}
		</div>
	</div>
{/if}

<style>
	.spark {
		margin-top: 6px;
	}
	svg {
		width: 100%;
		height: 44px;
		display: block;
		cursor: crosshair;
	}
	polyline {
		fill: none;
		stroke: var(--accent);
		stroke-width: 2;
		stroke-linejoin: round;
		stroke-linecap: round;
		vector-effect: non-scaling-stroke;
	}
	.dot {
		fill: var(--accent);
	}
	.base {
		stroke: var(--line);
		stroke-width: 1;
		vector-effect: non-scaling-stroke;
	}
	.cross {
		stroke: var(--muted);
		stroke-width: 1;
		stroke-dasharray: 2 2;
		vector-effect: non-scaling-stroke;
	}
	.marker {
		fill: var(--accent);
		stroke: var(--card);
		stroke-width: 2;
	}
	.caption {
		font-size: 11.5px;
	}
</style>
