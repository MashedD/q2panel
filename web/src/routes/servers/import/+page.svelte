<script>
	import { onMount } from 'svelte';
	import { api } from '$lib/api.js';
	import ServersNav from '$lib/ServersNav.svelte';

	let legacy = $state(null);
	let hosts = $state([]);
	let selected = $state('');
	let preview = $state(null);
	let hostId = $state(null);
	let result = $state(null);
	let error = $state('');
	let busy = $state(false);
	let existing = $state([]);

	onMount(async () => {
		try {
			[legacy, hosts, existing] = await Promise.all([api('/import/legacy'), api('/hosts'), api('/servers')]);
			if (legacy.hosts.length) await pick(legacy.hosts[0]);
		} catch (e) {
			error = e.message;
		}
	});

	async function pick(name) {
		selected = name;
		preview = result = null;
		hostId = hosts.find((h) => h.name === name)?.id ?? hosts[0]?.id ?? null;
		preview = await api(`/import/legacy/${name}`);
	}

	const alreadyImported = $derived(preview?.servers.some((s) => existing.some((e) => e.name === s.name)));

	async function run() {
		busy = true;
		error = '';
		try {
			result = await api(`/import/legacy/${selected}`, { method: 'POST', body: { host_id: Number(hostId), replace: alreadyImported } });
			existing = await api('/servers');
		} catch (e) {
			error = e.message;
		} finally {
			busy = false;
		}
	}
</script>

<h1>Import</h1>
<p class="sub">Bring the old <code>quake2-server</code> setup into the panel. Nothing on the VPS changes during import.</p>
<ServersNav />
{#if error}<p class="error">{error}</p>{/if}

{#if legacy && !legacy.hosts.length}
	<div class="card">No legacy hosts found in <code>{legacy.repo}</code>.</div>
{/if}

{#if legacy?.hosts.length}
	<div class="row" style="margin-bottom: 12px">
		<span class="muted">Legacy host:</span>
		{#each legacy.hosts as name}
			<button class:active={selected === name} onclick={() => pick(name)}>{name}</button>
		{/each}
	</div>
{/if}

{#if preview}
	<div class="card">
		<h3>What will be imported</h3>
		<ul>
			<li>
				{preview.layers.global} global cvars{#each Object.entries(preview.layers).filter(([k]) => k !== 'global') as [k, n]}, {n} cvars for {k.replace('mod:', '')}{/each}
			</li>
			<li>{preview.report.mod_files} mod files (vote configs, q2admin, MOTD, map lists, hashes)</li>
			<li>Component versions from versions.env</li>
		</ul>
		<table>
			<thead><tr><th>Server</th><th>Mod</th><th>Port</th><th>Settings specific to this server</th></tr></thead>
			<tbody>
				{#each preview.servers as s}
					<tr><td><strong>{s.name}</strong></td><td>{s.mod}</td><td>{s.port}</td><td class="muted">{s.overrides.join(', ') || '–'}</td></tr>
				{/each}
			</tbody>
		</table>
		{#if preview.report.unknown_cvars.length}
			<p class="warn">Not in the cvar catalog (kept as custom): {preview.report.unknown_cvars.join(', ')}</p>
		{/if}
		{#each preview.report.warnings as w}<p class="warn">{w}</p>{/each}
		<p class="muted">
			Passwords are not imported here: they live only on the VPS and are fetched by the agent in the next milestone.
			New random passwords can be generated per server in the meantime.
		</p>
		{#if hosts.length}
			<div class="row">
				<label class="inline">Into host
					<select bind:value={hostId}>{#each hosts as h}<option value={h.id}>{h.name} ({h.address})</option>{/each}</select>
				</label>
				<button class="primary" onclick={run} disabled={busy || !hostId}>
					{busy ? 'Importing…' : alreadyImported ? 'Re-import (overwrite)' : 'Import'}
				</button>
			</div>
		{:else}
			<p>Add the host in <a href="/hosts">Hosts</a> first (it offers the legacy SSH settings).</p>
		{/if}
	</div>
{/if}

{#if result}
	<div class="card ok-card">
		<strong class="ok">Imported {result.servers.length} servers and {result.mod_files} files.</strong>
		Check them in <a href="/servers">Servers</a> and compare with the VPS in <a href="/deploy">Deploy</a>.
	</div>
{/if}

<style>
	button.active {
		border-color: var(--accent);
		background: var(--accent-soft);
	}
	.inline {
		flex-direction: row;
		align-items: center;
		gap: 8px;
		font-size: 14px;
	}
	.inline select {
		width: auto;
	}
	.ok-card {
		margin-top: 12px;
	}
	a {
		color: var(--accent);
	}
</style>
