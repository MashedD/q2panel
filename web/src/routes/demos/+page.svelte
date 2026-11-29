<script>
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { api, bytes } from '$lib/api.js';
	import DemoUpload from '$lib/DemoUpload.svelte';

	let data = $state(null);
	let error = $state('');
	let server = $state(page.url.searchParams.get('server') ?? '');
	let search = $state('');
	let confirm = $state('');
	let retention = $state({});
	let saved = $state({});
	let limit = $state(100);

	async function load() {
		try {
			data = await api('/demos');
			for (const h of data.hosts) retention[h.host_id] ??= h.retention_days;
		} catch (e) {
			error = e.message;
		}
	}
	onMount(load);

	const rows = $derived(
		(data?.hosts ?? []).flatMap((h) => h.demos.map((d) => ({ ...d, host: h.host, host_id: h.host_id })))
	);
	const servers = $derived([...new Set(rows.map((r) => r.server))].sort());
	const visible = $derived(
		rows.filter((r) => (!server || r.server === server) && (!search || r.name.toLowerCase().includes(search.toLowerCase())))
	);
	const total = $derived(visible.reduce((s, r) => s + r.size, 0));

	async function remove(r) {
		const key = `${r.host_id}/${r.server}/${r.name}`;
		if (confirm !== key) return (confirm = key);
		confirm = '';
		try {
			await api(`/hosts/${r.host_id}/demos/${r.server}/${encodeURIComponent(r.name)}`, { method: 'DELETE' });
			await load();
		} catch (e) {
			error = e.message;
		}
	}

	async function saveRetention(h) {
		error = '';
		try {
			await api(`/hosts/${h.host_id}/retention`, { method: 'PUT', body: { demo_retention_days: Number(retention[h.host_id]) } });
			saved[h.host_id] = true;
			setTimeout(() => (saved[h.host_id] = false), 2000);
		} catch (e) {
			error = e.message;
		}
	}
</script>

<h1>Demos</h1>
<p class="sub">Server-side demos (MVD) from every server. Downloads stream through the panel.</p>
{#if error}<p class="error">{error}</p>{/if}

{#if data}
	<div class="row toolbar">
		<select bind:value={server} style="max-width: 200px">
			<option value="">All servers</option>
			{#each servers as s}<option value={s}>{s}</option>{/each}
		</select>
		<input placeholder="Search file names (map, date…)" bind:value={search} style="max-width: 320px" />
		<span class="muted">{visible.length} demos · {bytes(total)}</span>
		<span class="spacer"></span>
		{#each data.hosts as h (h.host_id)}
			<label class="inline" title="Demos older than this are deleted automatically (0 keeps them forever)">
				{h.host}: keep
				<input type="number" min="0" max="3650" bind:value={retention[h.host_id]} onchange={() => saveRetention(h)} />
				days {#if saved[h.host_id]}<span class="ok">saved</span>{/if}
			</label>
		{/each}
	</div>
	{#each data.hosts.filter((h) => h.error) as h}<p class="warn">{h.host}: {h.error}</p>{/each}
	{#each data.hosts.filter((h) => !h.error) as h (h.host_id)}<DemoUpload hostId={h.host_id} hostName={h.host} />{/each}

	<div class="card">
		<table>
			<thead><tr><th>File</th><th>Server</th><th>Size</th><th>Recorded</th><th></th></tr></thead>
			<tbody>
				{#each visible.slice(0, limit) as r (r.host_id + r.server + r.name)}
					<tr>
						<td><code>{r.name}</code>{#if r.uploaded} <span class="badge ok" title="uploaded to q2stats">q2stats</span>{/if}</td>
						<td>{r.server}{#if data.hosts.length > 1} <span class="muted">({r.host})</span>{/if}</td>
						<td>{bytes(r.size)}</td>
						<td class="muted">{new Date(r.mtime * 1000).toLocaleString()}</td>
						<td class="actions">
							<a class="btn" href="/api/hosts/{r.host_id}/demos/{r.server}/{encodeURIComponent(r.name)}" download={r.name}>Download</a>
							<button class="danger" onclick={() => remove(r)}>{confirm === `${r.host_id}/${r.server}/${r.name}` ? 'Sure?' : 'Delete'}</button>
						</td>
					</tr>
				{:else}
					<tr><td colspan="5" class="muted">No demos.</td></tr>
				{/each}
			</tbody>
		</table>
		{#if visible.length > limit}<button onclick={() => (limit += 200)}>Show more</button>{/if}
	</div>
{/if}

<style>
	.toolbar {
		margin-bottom: 12px;
	}
	.inline {
		flex-direction: row;
		align-items: center;
		gap: 6px;
		font-size: 13px;
	}
	.inline input {
		width: 70px;
	}
	.actions {
		text-align: right;
		white-space: nowrap;
	}
	a.btn {
		text-decoration: none;
		font-size: 14px;
		display: inline-block;
	}
</style>
