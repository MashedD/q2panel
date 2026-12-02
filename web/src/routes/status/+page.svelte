<script>
	import { onMount } from 'svelte';
	import { api, bytes } from '$lib/api.js';
	import Sparkline from '$lib/Sparkline.svelte';

	let data = $state(null);
	let error = $state('');
	let loading = $state(false);
	let updated = $state(null);
	let history = $state({});
	let serverIds = $state({});

	async function loadHistory() {
		try {
			const data = await api('/history');
			history = Object.fromEntries(data.hosts.map((h) => [h.host_id, h.points]));
			serverIds = Object.fromEntries((await api('/servers')).map((s) => [`${s.host_id}/${s.name}`, s.id]));
		} catch {
			/* history is optional */
		}
	}
	const series = (hostId, name) => (history[hostId] ?? []).map((p) => ({ t: p.t, v: p.players?.[name] ?? null }));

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
		loadHistory();
		const timer = setInterval(refresh, 5000);
		const slow = setInterval(loadHistory, 60000);
		return () => {
			clearInterval(timer);
			clearInterval(slow);
		};
	});

	const memUsed = (m) => (m ? 1 - m.mem_available / m.mem_total : 0);
	let copied = $state('');
	async function copy(text, key) {
		try {
			await navigator.clipboard.writeText(text);
			copied = key;
			setTimeout(() => (copied = ''), 1500);
		} catch {
			/* clipboard not available */
		}
	}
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
		{#if host.servers.some((s) => !s.managed && s.state !== 'running')}
			<p class="muted small">
				{host.servers.filter((s) => !s.managed && s.state !== 'running').length} stopped containers from the old deployment are hidden
				(kept for Give back in <a href="/deploy">Deploy</a>).
			</p>
		{/if}

		<div class="grid">
			{#each host.servers.filter((s) => s.managed || s.state === 'running') as s (s.container)}
				<article class="server" class:offline={!s.online}>
					<div class="row">
						<strong>{s.name}</strong>
						<button class="copy" title="Copy the connect command" onclick={() => copy(`connect ${host.address}:${s.port}`, s.container)}>
							{copied === s.container ? 'copied' : `:${s.port ?? '–'}`}
						</button>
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
					{#if s.cpu != null || s.mem != null}
						<div class="muted small">CPU {s.cpu ?? '–'}% · RAM {bytes(s.mem)}</div>
					{/if}
					<Sparkline points={series(host.host_id, s.name)} />
					<div class="row small">
						<span class="muted">{s.status} · {s.managed ? 'managed' : 'legacy'}</span>
						<span class="spacer"></span>
						{#if serverIds[`${host.host_id}/${s.name}`] && s.managed}
							<a href="/servers/{serverIds[`${host.host_id}/${s.name}`]}">Configure</a>
						{/if}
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
		border-radius: var(--radius);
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
		margin-top: 4px;
	}
	a {
		color: var(--accent);
	}
	.copy {
		border: none;
		background: none;
		padding: 0 2px;
		color: var(--muted);
		font-size: 13px;
	}
	.copy:hover {
		color: var(--accent);
	}
	table td,
	table th {
		padding: 3px 4px;
	}
</style>
