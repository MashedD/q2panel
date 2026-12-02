<script>
	import { onMount } from 'svelte';
	import { api, bytes } from '$lib/api.js';

	let { host } = $props();

	let assets = $state(null);
	let report = $state(null);
	let error = $state('');
	let filter = $state('');
	let showAll = $state(false);
	let uploads = $state([]);
	let dragging = $state(false);
	let job = $state(null);
	let confirm = $state('');
	let openServer = $state({});

	async function refresh() {
		error = '';
		try {
			const [a, r] = await Promise.all([api(`/hosts/${host.id}/assets`), api(`/hosts/${host.id}/maps-report`)]);
			assets = a.assets;
			report = r;
		} catch (e) {
			error = e.message;
		}
	}
	onMount(refresh);

	function targetPath(file) {
		const name = file.name;
		return name.toLowerCase().endsWith('.bsp') ? `maps/${name}` : name;
	}

	function upload(files) {
		for (const file of files) {
			const item = { name: targetPath(file), size: file.size, progress: 0, status: 'uploading', error: '' };
			uploads = [item, ...uploads];
			const index = 0;
			const xhr = new XMLHttpRequest();
			xhr.open('PUT', `/api/hosts/${host.id}/assets/${encodeURIComponent(item.name).replace(/%2F/g, '/')}`);
			xhr.upload.onprogress = (e) => {
				item.progress = e.lengthComputable ? e.loaded / e.total : 0;
				uploads = [...uploads];
			};
			xhr.onload = () => {
				if (xhr.status === 200) item.status = 'done';
				else {
					item.status = 'failed';
					try {
						item.error = JSON.parse(xhr.responseText).detail;
					} catch {
						item.error = `HTTP ${xhr.status}`;
					}
				}
				uploads = [...uploads];
				if (uploads.every((u) => u.status !== 'uploading')) refresh();
			};
			xhr.onerror = () => {
				item.status = 'failed';
				item.error = 'network error';
				uploads = [...uploads];
			};
			xhr.send(file);
		}
	}

	async function remove(asset) {
		if (confirm !== asset.path) return (confirm = asset.path);
		confirm = '';
		try {
			await api(`/hosts/${host.id}/assets/${asset.path}`, { method: 'DELETE' });
			await refresh();
		} catch (e) {
			error = e.message;
		}
	}

	async function runJob(path) {
		error = '';
		try {
			job = await api(`/hosts/${host.id}/${path}`, { method: 'POST' });
			while (job.status === 'running') {
				await new Promise((r) => setTimeout(r, 2000));
				job = await api(`/hosts/${host.id}/jobs/${job.id}`);
			}
			await refresh();
		} catch (e) {
			error = e.message;
		}
	}

	const visible = $derived(
		(assets ?? []).filter((a) => a.path.toLowerCase().includes(filter.toLowerCase())).slice(0, showAll ? undefined : 50)
	);
	const total = $derived((assets ?? []).reduce((sum, a) => sum + a.size, 0));
	const missing = $derived(report?.servers.flatMap((s) => s.problems.filter((p) => p.issue === 'missing')) ?? []);
	const noDownload = $derived(report?.servers.flatMap((s) => s.problems.filter((p) => p.issue === 'no-download')) ?? []);
	const busy = $derived(job?.status === 'running');
	const when = (t) => (t ? new Date(t * 1000).toLocaleString() : 'never');
</script>

<section class="card host">
	<header class="row">
		<h3>{host.name}</h3>
		{#if report}
			<span class="badge muted">{report.game_maps} maps on the server</span>
			<span class="badge muted">{report.http_maps} downloadable over HTTP</span>
			{#if missing.length}<span class="badge bad">{missing.length} rotation maps missing</span>{/if}
			{#if noDownload.length}<span class="badge warn">{noDownload.length} without HTTP download</span>{/if}
		{/if}
		<span class="spacer"></span>
		<button onclick={refresh} disabled={busy}>Refresh</button>
	</header>
	{#if error}<p class="error">{error}</p>{/if}

	{#if report}
		<div class="box">
			<div class="row">
				<strong>HTTP downloads</strong>
				{#if report.downloads.nginx_site}
					<span class="muted">release {report.downloads.release ?? '–'} · {report.downloads.files} files · published {when(report.downloads.published_at)}</span>
				{:else}
					<span class="warn">nginx is not set up on this host</span>
				{/if}
				<span class="spacer"></span>
				{#if !report.downloads.nginx_site}
					<button onclick={() => runJob('downloads/setup')} disabled={busy}>Set up nginx</button>
				{/if}
				<button class="primary" onclick={() => runJob('downloads/publish')} disabled={busy || !report.downloads.nginx_site}
					title="Extract maps, textures and sounds from the custom packs for clients to download (stock paks are never published)">
					{busy && job?.kind === 'publish' ? 'Publishing…' : 'Publish'}
				</button>
			</div>
			<p class="muted small">
				Clients download from <code>sv_downloadserver</code> (set in Shared settings). Publish after uploading new packs.
			</p>
			{#if job}<pre class="log">{job.log.join('\n') || job.status}</pre>{/if}
		</div>

		<div class="box">
			<div class="row">
				<strong>Map rotations</strong>
				<span class="spacer"></span>
				<a class="btn" href="/files/maps?host={host.id}">Edit map lists →</a>
			</div>
			<table>
				<thead><tr><th>Server</th><th>Maps</th><th>Status</th></tr></thead>
				<tbody>
					{#each report.servers as s (s.server)}
						{@const miss = s.problems.filter((p) => p.issue === 'missing')}
						{@const nodl = s.problems.filter((p) => p.issue === 'no-download')}
						<tr>
							<td><strong>{s.server}</strong></td>
							<td>{s.maps}</td>
							<td>
								{#if !s.problems.length}<span class="ok">all maps present and downloadable</span>{/if}
								{#if miss.length}<span class="bad">{miss.length} missing on the server</span>{/if}
								{#if nodl.length}<span class="warn">{nodl.length} not downloadable</span>{/if}
								{#if s.problems.length}
									<button class="link" onclick={() => (openServer[s.server] = !openServer[s.server])}>{openServer[s.server] ? 'hide' : 'show'}</button>
								{/if}
								{#if openServer[s.server]}
									<div class="problems">
										{#each s.problems.slice(0, 300) as p}
											<code class:bad={p.issue === 'missing'} title={p.source}>{p.map}</code>
										{/each}
										{#if s.problems.length > 300}<span class="muted">…and {s.problems.length - 300} more</span>{/if}
									</div>
								{/if}
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}

	<div
		class="drop"
		class:dragging
		role="region"
		aria-label="Upload files"
		ondragover={(e) => { e.preventDefault(); dragging = true; }}
		ondragleave={() => (dragging = false)}
		ondrop={(e) => { e.preventDefault(); dragging = false; upload(e.dataTransfer.files); }}
	>
		<strong>Upload packs or maps</strong>
		<span class="muted">Drop <code>.pkz</code> / <code>.pk3</code> / <code>.pak</code> packs or single <code>.bsp</code> maps here, or</span>
		<label class="pick">choose files<input type="file" multiple accept=".pkz,.pk3,.zip,.pak,.bsp" onchange={(e) => upload(e.currentTarget.files)} /></label>
		<span class="muted small">Servers see new packs after their next restart (the next Deploy that changes them, or Deploy &amp; restart now).</span>
	</div>
	{#each uploads as u}
		<div class="row upload">
			<code>{u.name}</code>
			<span class="muted">{bytes(u.size)}</span>
			{#if u.status === 'uploading'}<progress max="1" value={u.progress}></progress>{/if}
			{#if u.status === 'done'}<span class="ok">uploaded</span>{/if}
			{#if u.status === 'failed'}<span class="error">{u.error}</span>{/if}
		</div>
	{/each}

	{#if assets}
		<div class="row">
			<strong>Game data</strong>
			<span class="muted">{assets.length} files · {bytes(total)}</span>
			<span class="spacer"></span>
			<input placeholder="Filter…" bind:value={filter} style="max-width: 260px" />
		</div>
		<table>
			<thead><tr><th>File</th><th>Type</th><th>Size</th><th>Modified</th><th></th></tr></thead>
			<tbody>
				{#each visible as a (a.path)}
					<tr>
						<td><code>{a.path}</code></td>
						<td>{a.kind === 'stock' ? 'game pak' : a.kind}</td>
						<td>{bytes(a.size)}</td>
						<td class="muted">{when(a.mtime)}</td>
						<td class="actions">
							{#if a.kind !== 'stock'}
								<button class="danger" onclick={() => remove(a)}>{confirm === a.path ? 'Sure?' : 'Delete'}</button>
							{/if}
						</td>
					</tr>
				{/each}
			</tbody>
		</table>
		{#if !showAll && (assets ?? []).length > 50 && !filter}
			<button class="link" onclick={() => (showAll = true)}>Show all {assets.length}</button>
		{/if}
	{/if}
</section>

<style>
	.host {
		margin-bottom: 18px;
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	h3 {
		margin: 0;
	}
	.box {
		border: 1px solid var(--line);
		border-radius: var(--radius);
		padding: 10px 12px;
	}
	.drop {
		border: 2px dashed var(--line);
		border-radius: var(--radius);
		padding: 18px;
		display: flex;
		flex-direction: column;
		gap: 6px;
		align-items: center;
		text-align: center;
	}
	.drop.dragging {
		border-color: var(--accent);
		background: var(--accent-soft);
	}
	.pick {
		color: var(--accent);
		cursor: pointer;
		font-size: 14px;
	}
	.pick input {
		display: none;
	}
	.upload progress {
		width: 160px;
	}
	.problems {
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
		margin-top: 6px;
		max-height: 240px;
		overflow: auto;
		font-size: 12px;
	}
	.actions {
		text-align: right;
	}
	.small {
		font-size: 12px;
	}
	a.btn {
		text-decoration: none;
		font-size: 14px;
	}
	button.link {
		border: none;
		background: none;
		color: var(--accent);
		padding: 0 4px;
	}
</style>
