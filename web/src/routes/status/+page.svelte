<script>
	import { onMount } from 'svelte';
	import { api, bytes } from '$lib/api.js';

	let data = $state(null);
	let error = $state('');
	let loading = $state(false);
	let updated = $state(null);

	async function refresh() {
		if (loading) return;
		loading = true;
		try {
			data = await api('/status');
			error = '';
			updated = new Date();
		} catch (e) {
			error = e.message;
		} finally {
			loading = false;
		}
	}

	onMount(() => {
		refresh();
		const timer = setInterval(refresh, 5000);
		return () => clearInterval(timer);
	});

	const memUsed = (m) => (m ? 1 - m.mem_available / m.mem_total : 0);
</script>

<div class="row">
	<div>
		<h1>Status</h1>
		<p class="sub">
			Refreshes every 5 s{updated ? ` · last update ${updated.toLocaleTimeString()}` : ''}
		</p>
	</div>
	<span class="spacer"></span>
	<button onclick={refresh} disabled={loading}>{loading ? 'Refreshing…' : 'Refresh'}</button>
</div>

{#if error}<p class="error">{error}</p>{/if}

{#if data && data.hosts.length === 0}
	<div class="card">No hosts yet. Add a VPS in <a href="/hosts">Hosts</a>.</div>
{/if}

{#each data?.hosts ?? [] as host (host.host_id)}
	<section class="card host">
		<header class="row">
			<strong>{host.host}</strong>
			<span class="muted">{host.address}</span>
			{#if host.ok}
				<span class="badge ok">agent OK</span>
			{:else}
				<span class="badge bad">unreachable</span>
			{/if}
			<span class="spacer"></span>
			{#if host.metrics}
				<span class="muted">
					load {host.metrics.load[0].toFixed(2)} / {host.metrics.cpus} CPU · RAM {Math.round(
						memUsed(host.metrics) * 100
					)}% of {bytes(host.metrics.mem_total)} · disk free {bytes(host.metrics.disk_free)}
				</span>
			{/if}
		</header>
		{#if !host.ok}<p class="error">{host.error}</p>{/if}

		<div class="grid">
			{#each host.servers as s (s.container)}
				<article class="server" class:offline={!s.online}>
					<div class="row">
						<strong>{s.name}</strong>
						<span class="muted">:{s.port ?? '–'}</span>
						<span class="spacer"></span>
						{#if s.online}
							<span class="badge ok">online</span>
						{:else if s.state === 'running'}
							<span class="badge warn">not responding</span>
						{:else}
							<span class="badge bad">{s.state}</span>
						{/if}
					</div>
					{#if s.game}
						<div class="map">{s.game.mapname}</div>
						<div class="muted hostname">{s.game.hostname}</div>
						<div class="muted">
							Players: {s.game.players.length}{s.game.maxclients ? ` / ${s.game.maxclients}` : ''}
						</div>
						{#if s.game.players.length}
							<table>
								<thead><tr><th>Player</th><th>Frags</th><th>Ping</th></tr></thead>
								<tbody>
									{#each [...s.game.players].sort((a, b) => b.frags - a.frags) as p}
										<tr><td>{p.name}</td><td>{p.frags}</td><td>{p.ping}</td></tr>
									{/each}
								</tbody>
							</table>
						{/if}
					{:else}
						<div class="muted">{s.error ?? s.status}</div>
					{/if}
					<div class="muted small">
						{s.status} · {s.managed ? 'managed by the panel' : 'legacy deployment'}
					</div>
				</article>
			{:else}
				{#if host.ok}<p class="muted">No game servers on this host.</p>{/if}
			{/each}
		</div>
	</section>
{/each}

<style>
	.host {
		margin-bottom: 18px;
	}
	.grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
		gap: 12px;
		margin-top: 14px;
	}
	.server {
		border: 1px solid var(--line);
		border-radius: 10px;
		padding: 12px;
		display: flex;
		flex-direction: column;
		gap: 4px;
	}
	.server.offline {
		opacity: 0.75;
	}
	.map {
		font-size: 18px;
		font-weight: 700;
		color: var(--accent);
	}
	.hostname {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.small {
		font-size: 12px;
		margin-top: 6px;
	}
	table td,
	table th {
		padding: 3px 4px;
	}
</style>
