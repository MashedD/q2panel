<script>
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { api } from '$lib/api.js';
	import CvarTable from '$lib/CvarTable.svelte';
	import Commands from '$lib/Commands.svelte';
	import LiveLog from '$lib/LiveLog.svelte';
	import RconConsole from '$lib/RconConsole.svelte';

	const id = $derived(page.params.id);
	let detail = $state(null);
	let templates = $state([]);
	let hosts = $state([]);
	let secretsList = $state([]);
	let revealed = $state({});
	let rendered = $state(null);
	let tab = $state('settings');
	let general = $state(null);
	let error = $state('');
	let message = $state('');
	let confirmDelete = $state(false);

	async function load() {
		detail = await api(`/servers/${id}`);
		general ??= { ...detail.server };
	}
	async function loadTab(name) {
		tab = name;
		error = '';
		if (name === 'general' && !templates.length) [templates, hosts] = await Promise.all([api('/templates'), api('/hosts')]);
		if (name === 'passwords') secretsList = await api(`/servers/${id}/secrets`);
		if (name === 'preview') rendered = await api(`/servers/${id}/render`);
	}

	$effect(() => {
		id;
		general = null;
		load().catch((e) => (error = e.message));
	});

	async function saveGeneral() {
		error = message = '';
		try {
			const { id: _, host, template, proxy, ...body } = general;
			body.port = Number(body.port);
			await api(`/servers/${id}`, { method: 'PUT', body });
			general = null;
			await load();
			message = 'Saved.';
		} catch (e) {
			error = e.message;
		}
	}

	async function remove() {
		if (!confirmDelete) return (confirmDelete = true);
		await api(`/servers/${id}`, { method: 'DELETE' });
		goto('/servers');
	}

	async function reveal(name) {
		revealed[name] = revealed[name] === undefined ? (await api(`/servers/${id}/secrets/${name}/reveal`, { method: 'POST' })).value : undefined;
	}
	async function setSecret(name, value) {
		error = '';
		try {
			await api(`/servers/${id}/secrets/${name}`, { method: 'PUT', body: { value } });
			revealed[name] = undefined;
			secretsList = await api(`/servers/${id}/secrets`);
		} catch (e) {
			error = e.message;
		}
	}

	let restartState = $state('');
	async function restart(when) {
		if (restartState !== `confirm-${when}`) return (restartState = `confirm-${when}`);
		restartState = 'busy';
		error = message = '';
		try {
			const r = await api(`/hosts/${detail.server.host_id}/servers/${detail.server.name}/restart`, { method: 'POST', body: { when } });
			message = r.deferred ? `${r.players} player(s) online: the server restarts as soon as it is empty.` : 'Restarting…';
		} catch (e) {
			error = e.message;
		}
		restartState = '';
	}

	const tabs = [
		['settings', 'Settings'],
		['logs', 'Logs'],
		['console', 'Console'],
		['commands', 'Commands'],
		['passwords', 'Passwords'],
		['general', 'General'],
		['preview', 'Preview cfg']
	];
	const changed = $derived(detail?.cvars.filter((r) => r.layers.server !== undefined).length ?? 0);
</script>

{#if detail}
	{@const s = detail.server}
	<div class="row">
		<div class="title">
			<a href="/servers" class="muted">← Servers</a>
			<h1>{s.name}</h1>
			<p class="sub">
				{s.mod} on {s.host} · UDP {s.port} · template {s.template ?? 'none'} · {changed} setting{changed === 1 ? '' : 's'} specific to this server
			</p>
		</div>
		<span class="spacer"></span>
		<button onclick={() => restart('empty')} disabled={restartState === 'busy'} title="Restart once nobody is playing">
			{restartState === 'confirm-empty' ? 'Sure?' : 'Restart when empty'}
		</button>
		<button onclick={() => restart('now')} disabled={restartState === 'busy'} title="Restart immediately; players are reconnected">
			{restartState === 'confirm-now' ? 'Players will reconnect. Sure?' : 'Restart now'}
		</button>
	</div>

	<nav class="tabs">
		{#each tabs as [key, label]}
			<button class:active={tab === key} onclick={() => loadTab(key)}>{label}</button>
		{/each}
		<a class="tablink" href="/demos?server={s.name}">Demos →</a>
	</nav>

	{#if error}<p class="error">{error}</p>{/if}
	{#if message}<p class="ok">{message}</p>{/if}

	{#if tab === 'settings'}
		<p class="muted">
			Values set here apply only to <strong>{s.name}</strong>. Inherited values come from
			<a href="/servers/layer/global">global</a>, <a href="/servers/layer/mod/{s.mod}">mod</a>,
			<a href="/servers/layer/host/{s.host_id}">host</a>{#if s.template_id}, <a href="/servers/layer/template/{s.template_id}">template</a>{/if} settings.
		</p>
		<CvarTable rows={detail.cvars} kind="server" refId={String(s.id)} onchange={load} />
	{:else if tab === 'logs'}
		<LiveLog hostId={s.host_id} server={s.name} />
	{:else if tab === 'console'}
		<RconConsole hostId={s.host_id} server={s.name} />
	{:else if tab === 'commands'}
		<p class="muted">Extra console commands for this server only (e.g. <code>addlrconcmd</code>, <code>setmaster</code>). Inherited commands:</p>
		<pre class="log">{detail.commands.filter((c) => c.source !== 'server').map((c) => `${c.text}    // ${c.source}${c.when === 'pre' ? ', before cvars' : ''}`).join('\n') || '(none)'}</pre>
		<Commands kind="server" refId={String(s.id)} commands={detail.commands.filter((c) => c.source === 'server')} onchange={load} />
	{:else if tab === 'passwords'}
		<p class="muted">Stored encrypted in the panel and written to a separate 0600 file on the VPS, never into server.cfg.</p>
		<div class="card">
			<table>
				<tbody>
					{#each secretsList as sec (sec.name)}
						<tr>
							<td><code>{sec.name}</code><div class="muted small">{sec.desc}</div></td>
							<td>
								{#if revealed[sec.name] !== undefined}
									<input
										value={revealed[sec.name]}
										onchange={(e) => setSecret(sec.name, e.currentTarget.value)}
										style="font-family: monospace"
									/>
								{:else}
									<span class:muted={!sec.set}>{sec.set ? '••••••••••••' : 'not set'}</span>
								{/if}
							</td>
							<td class="actions">
								<button onclick={() => reveal(sec.name)}>{revealed[sec.name] !== undefined ? 'Hide' : 'Show / edit'}</button>
								{#if sec.generate}<button onclick={() => setSecret(sec.name, null)}>Generate new</button>{/if}
								{#if sec.set && !sec.generate}<button onclick={() => setSecret(sec.name, '')}>Clear</button>{/if}
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{:else if tab === 'general' && general}
		<form class="card form" onsubmit={(e) => { e.preventDefault(); saveGeneral(); }}>
			<div class="fields">
				<label>Name<input bind:value={general.name} /></label>
				<label>Host
					<select bind:value={general.host_id}>{#each hosts as h}<option value={h.id}>{h.name}</option>{/each}</select>
				</label>
				<label>Template
					<select bind:value={general.template_id}>
						<option value={null}>None</option>
						{#each templates.filter((t) => t.mod === general.mod) as t}<option value={t.id}>{t.name}</option>{/each}
					</select>
				</label>
				<label>UDP port<input type="number" bind:value={general.port} /></label>
				<label>Start map ("random" for a random line of the maps file)<input bind:value={general.start_map} /></label>
				<label>Maps file for "random"<input bind:value={general.random_maps_file} /></label>
				<label class="check"><input type="checkbox" bind:checked={general.q2stats} /> Send stats to q2stats</label>
				{#if general.proxy}
					<label class="check" title="Off: the mod runs without q2admin (no lrcon, q2admin bans, flood or cvar checks). Restarts the server on deploy.">
						<input type="checkbox" bind:checked={general.q2admin} /> Load {general.proxy} (admin proxy)
					</label>
				{/if}
				<label class="check"><input type="checkbox" bind:checked={general.enabled} /> Enabled</label>
			</div>
			<label>Notes<textarea rows="2" bind:value={general.notes}></textarea></label>
			<div class="row">
				<button class="primary" type="submit">Save</button>
				<span class="spacer"></span>
				<button type="button" class="danger" onclick={remove}>{confirmDelete ? 'Really delete this server?' : 'Delete server'}</button>
			</div>
		</form>
	{:else if tab === 'preview' && rendered}
		<p class="muted">Exactly what the VPS will get (passwords masked).</p>
		<h3>server.cfg</h3>
		<pre class="log tall">{rendered['server.cfg']}</pre>
		<h3>secrets.cfg</h3>
		<pre class="log">{rendered['secrets.cfg']}</pre>
	{/if}
{:else if error}
	<p class="error">{error}</p>
{/if}

<style>
	.tabs {
		display: flex;
		gap: 4px;
		border-bottom: 1px solid var(--line);
		margin-bottom: 16px;
		flex-wrap: wrap;
	}
	.tabs button {
		border: none;
		border-bottom: 2px solid transparent;
		border-radius: 0;
		background: none;
		color: var(--muted);
		padding: 8px 12px;
	}
	.tabs .tablink {
		padding: 8px 12px;
		color: var(--muted);
		text-decoration: none;
	}
	.tabs button.active {
		color: var(--text);
		border-bottom-color: var(--accent);
	}
	.form {
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.fields {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
		gap: 10px;
	}
	.check {
		flex-direction: row;
		align-items: center;
		gap: 6px;
	}
	.check input {
		width: auto;
	}
	.actions {
		text-align: right;
		white-space: nowrap;
	}
	.small {
		font-size: 12px;
	}
	pre.tall {
		max-height: 70vh;
	}
	a {
		color: var(--accent);
	}
</style>
