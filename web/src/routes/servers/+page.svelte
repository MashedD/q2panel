<script>
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { api } from '$lib/api.js';
	import ServersNav from '$lib/ServersNav.svelte';

	let servers = $state([]);
	let hosts = $state([]);
	let templates = $state([]);
	let mods = $state({});
	let form = $state(null);
	let error = $state('');

	async function load() {
		[servers, hosts, templates] = await Promise.all([api('/servers'), api('/hosts'), api('/templates')]);
		const catalog = await api('/catalog/mods');
		mods = Object.fromEntries(Object.entries(catalog.components).filter(([, c]) => c.kind === 'mod'));
	}
	onMount(() => load().catch((e) => (error = e.message)));

	async function openForm() {
		const mod = Object.keys(mods)[0];
		form = { host_id: hosts[0]?.id, mod, template_id: null, hostname: '', name: '', idEdited: false, port: 27910, start_map: mods[mod]?.start_map ?? 'q2dm1', q2stats: false, q2admin: true };
		await suggestPort();
	}

	async function suggestPort() {
		if (form?.host_id) form.port = (await api(`/hosts/${form.host_id}/free-port`)).port;
	}

	function pickMod(mod) {
		form.mod = mod;
		form.template_id = null;
		form.start_map = mods[mod]?.start_map ?? 'q2dm1';
	}

	// The id is internal (container, files, URLs); players see the hostname.
	const slugify = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 32).replace(/-+$/, '');
	function hostnameChanged() {
		if (!form.idEdited) form.name = slugify(form.hostname);
	}

	async function create() {
		error = '';
		try {
			const { idEdited, ...rest } = form;
			const body = { ...rest, port: Number(form.port), host_id: Number(form.host_id) };
			const server = await api('/servers', { method: 'POST', body });
			goto(`/servers/${server.id}`);
		} catch (e) {
			error = e.message;
		}
	}

	const byHost = $derived(hosts.map((h) => ({ host: h, servers: servers.filter((s) => s.host_id === h.id) })));
</script>

<div class="row">
	<div>
		<h1>Servers</h1>
		<p class="sub">Game servers on every host. Changes are saved here and applied from Deploy.</p>
	</div>
	<span class="spacer"></span>
	<button class="primary" onclick={openForm} disabled={!hosts.length}>Add server</button>
</div>
<ServersNav />

{#if error}<p class="error">{error}</p>{/if}
{#if !hosts.length}
	<div class="card">Add a VPS in <a href="/hosts">Hosts</a> first, then <a href="/servers/import">import</a> the old setup or add servers.</div>
{/if}

{#if form}
	<form class="card form" onsubmit={(e) => { e.preventDefault(); create(); }}>
		<h3>New server</h3>
		<div class="mods">
			{#each Object.entries(mods) as [key, mod]}
				<button type="button" class="mod" class:selected={form.mod === key} onclick={() => pickMod(key)}>
					<strong>{mod.title}</strong>
					<span class="muted">{mod.desc}</span>
				</button>
			{/each}
		</div>
		<div class="fields">
			<label>Template
				<select bind:value={form.template_id}>
					<option value={null}>None (mod settings only)</option>
					{#each templates.filter((t) => t.mod === form.mod) as t}<option value={t.id}>{t.name}</option>{/each}
				</select>
			</label>
			<label>Host
				<select bind:value={form.host_id} onchange={suggestPort}>
					{#each hosts as h}<option value={h.id}>{h.name} ({h.address})</option>{/each}
				</select>
			</label>
			<label class="wide">Server name shown to players (hostname)
				<input bind:value={form.hostname} oninput={hostnameChanged} placeholder="dropslugs.com | OpenTDM #1 | DE" required />
			</label>
			<label>Server id (internal: a-z, 0-9, -)
				<input bind:value={form.name} oninput={() => (form.idEdited = true)} required pattern="[a-z0-9][a-z0-9-]{'{0,31}'}" />
			</label>
			<label>UDP port<input type="number" bind:value={form.port} min="1024" max="65535" /></label>
			<label>Start map ("random" = from maps.txt)<input bind:value={form.start_map} /></label>
			<label class="check"><input type="checkbox" bind:checked={form.q2stats} /> Send stats to q2stats</label>
			{#if mods[form.mod]?.proxy}
				<label class="check"><input type="checkbox" bind:checked={form.q2admin} /> Load {mods[form.mod].proxy} (admin proxy)</label>
			{/if}
		</div>
		{#if form.template_id}
			<p class="muted">{templates.find((t) => t.id === form.template_id)?.description}</p>
		{/if}
		<p class="muted small">Passwords (rcon, admin, reserved slots) are generated automatically.</p>
		<div class="row">
			<button class="primary" type="submit">Create</button>
			<button type="button" onclick={() => (form = null)}>Cancel</button>
		</div>
	</form>
{/if}

{#each byHost as group (group.host.id)}
	<section class="card group">
		<h3>{group.host.name} <span class="muted">{group.host.address}</span></h3>
		<table>
			<thead><tr><th>Name</th><th>Mod</th><th>Template</th><th>Port</th><th>Start map</th><th>q2stats</th><th>q2admin</th><th></th></tr></thead>
			<tbody>
				{#each group.servers as s (s.id)}
					<tr>
						<td><a href="/servers/{s.id}"><strong>{s.name}</strong></a>{#if !s.enabled} <span class="badge muted">disabled</span>{/if}</td>
						<td>{mods[s.mod]?.title ?? s.mod}</td>
						<td class="muted">{s.template ?? '–'}</td>
						<td>{s.port}</td>
						<td>{s.start_map}</td>
						<td>{s.q2stats ? 'yes' : '–'}</td>
							<td>{s.proxy ? (s.q2admin ? 'yes' : 'off') : '–'}</td>
						<td style="text-align:right"><a href="/servers/{s.id}">Configure →</a></td>
					</tr>
				{:else}
					<tr><td colspan="8" class="muted">No servers on this host.</td></tr>
				{/each}
			</tbody>
		</table>
	</section>
{/each}

<style>
	.form {
		display: flex;
		flex-direction: column;
		gap: 12px;
		margin-bottom: 16px;
	}
	.form h3,
	.group h3 {
		margin: 0 0 8px;
	}
	.mods {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
		gap: 10px;
	}
	.mod {
		display: flex;
		flex-direction: column;
		gap: 4px;
		text-align: left;
		padding: 12px;
	}
	.mod.selected {
		border-color: var(--accent);
		background: var(--accent-soft);
	}
	.fields {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
		gap: 10px;
	}
	.wide {
		grid-column: 1 / -1;
	}
	.check {
		flex-direction: row;
		align-items: center;
		gap: 6px;
	}
	.check input {
		width: auto;
	}
	.group {
		margin-bottom: 16px;
		overflow-x: auto;
	}
	.small {
		font-size: 12px;
	}
	a {
		color: var(--accent);
	}
</style>
