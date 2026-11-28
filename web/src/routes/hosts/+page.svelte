<script>
	import { onMount } from 'svelte';
	import { api } from '$lib/api.js';

	const empty = () => ({ name: '', address: '', ssh_user: 'debian', ssh_port: 22, ssh_key_path: '', provider: '', notes: '' });

	let hosts = $state([]);
	let legacy = $state([]);
	let form = $state(null); // null = closed, {id?, ...fields}
	let error = $state('');
	let busy = $state({});
	let results = $state({});
	let alertForm = $state({});

	async function saveAlerts(host) {
		results[host.id] = null;
		try {
			await api(`/hosts/${host.id}/alerts`, { method: 'PUT', body: { webhook: alertForm[host.id] ?? '' } });
			results[host.id] = { ok: true, text: alertForm[host.id] ? 'Alerts enabled.' : 'Alerts disabled.' };
			alertForm[host.id] = undefined;
			await load();
		} catch (e) {
			results[host.id] = { ok: false, text: e.message };
		}
	}
	async function testAlerts(host) {
		try {
			await api(`/hosts/${host.id}/alerts/test`, { method: 'POST' });
			results[host.id] = { ok: true, text: 'Test message sent. Check your Discord channel.' };
		} catch (e) {
			results[host.id] = { ok: false, text: e.message };
		}
	}

	async function load() {
		hosts = await api('/hosts');
		const all = await api('/hosts/legacy');
		legacy = all.filter((l) => !hosts.some((h) => h.name === l.name || h.address === l.address));
	}

	onMount(() => load().catch((e) => (error = e.message)));

	async function save() {
		error = '';
		try {
			const { id, ...body } = form;
			body.ssh_port = Number(body.ssh_port);
			await api(id ? `/hosts/${id}` : '/hosts', { method: id ? 'PUT' : 'POST', body });
			form = null;
			await load();
		} catch (e) {
			error = e.message;
		}
	}

	async function remove(host) {
		if (busy[host.id] !== 'confirm-delete') {
			busy[host.id] = 'confirm-delete';
			return;
		}
		busy[host.id] = null;
		await api(`/hosts/${host.id}`, { method: 'DELETE' });
		await load();
	}

	async function run(host, action) {
		busy[host.id] = action;
		results[host.id] = null;
		try {
			const r =
				action === 'bootstrap'
					? await api(`/hosts/${host.id}/bootstrap`, { method: 'POST' })
					: await api(`/hosts/${host.id}/health`);
			results[host.id] = r.ok
				? { ok: true, text: action === 'bootstrap' ? r.log : `Agent ${r.version} on ${r.hostname} is responding.` }
				: { ok: false, text: r.error };
			await load();
		} catch (e) {
			results[host.id] = { ok: false, text: e.message };
		} finally {
			busy[host.id] = null;
		}
	}
</script>

<div class="row">
	<div>
		<h1>Hosts</h1>
		<p class="sub">Your VPSes. The panel connects over SSH and talks to the agent through a tunnel.</p>
	</div>
	<span class="spacer"></span>
	<button class="primary" onclick={() => (form = empty())}>Add VPS</button>
</div>

{#if error}<p class="error">{error}</p>{/if}

{#if legacy.length}
	<div class="card notice">
		<strong>Hosts found in the old quake2-server repo:</strong>
		{#each legacy as l}
			<div class="row">
				<span>{l.name} — {l.ssh_user}@{l.address}</span>
				<button onclick={() => (form = { ...l })}>Import…</button>
			</div>
		{/each}
	</div>
{/if}

{#if form}
	<form class="card form" onsubmit={(e) => { e.preventDefault(); save(); }}>
		<h3>{form.id ? `Edit ${form.name}` : 'New VPS'}</h3>
		<div class="fields">
			<label>Name (e.g. main, ovh-waw)<input bind:value={form.name} required pattern="[a-z0-9][a-z0-9-]{'{0,31}'}" /></label>
			<label>IP address / domain<input bind:value={form.address} required /></label>
			<label>SSH user<input bind:value={form.ssh_user} required /></label>
			<label>SSH port<input type="number" bind:value={form.ssh_port} min="1" max="65535" /></label>
			<label>SSH key (path, empty = ssh-agent)<input bind:value={form.ssh_key_path} placeholder="~/.ssh/id_ed25519" /></label>
			<label>Provider<input bind:value={form.provider} placeholder="OVH, Hetzner…" /></label>
		</div>
		<label>Notes<textarea rows="2" bind:value={form.notes}></textarea></label>
		<div class="row">
			<button class="primary" type="submit">Save</button>
			<button type="button" onclick={() => (form = null)}>Cancel</button>
		</div>
	</form>
{/if}

<div class="card">
	<table>
		<thead>
			<tr><th>Name</th><th>Address</th><th>SSH</th><th>Provider</th><th>Agent</th><th></th></tr>
		</thead>
		<tbody>
			{#each hosts as h (h.id)}
				<tr>
					<td><strong>{h.name}</strong>{#if h.notes}<div class="muted small">{h.notes}</div>{/if}</td>
					<td>{h.address}</td>
					<td class="muted">{h.ssh_user}:{h.ssh_port}{h.ssh_key_path ? ` · ${h.ssh_key_path}` : ''}</td>
					<td>{h.provider || '–'}</td>
					<td>
						{#if h.agent_version}
							<span class="badge {h.agent_outdated ? 'warn' : 'ok'}" title={h.agent_outdated ? 'This panel has newer agent code: click Upgrade agent' : 'Agent is up to date'}>v{h.agent_version}</span>
							{#if h.agent_outdated}<span class="badge warn">update available</span>{/if}
						{:else}
							<span class="badge warn">none</span>
						{/if}
						{#if h.alerts_enabled}<span class="badge ok" title="Discord alerts are on">alerts</span>{/if}
					</td>
					<td class="actions">
						<button onclick={() => run(h, 'health')} disabled={!!busy[h.id]}>Test</button>
						<button
							onclick={() => run(h, 'bootstrap')}
							disabled={!!busy[h.id] && busy[h.id] !== 'confirm-delete'}
							title="Installs or upgrades Docker and the agent on the VPS (needs passwordless sudo)"
						>
							{busy[h.id] === 'bootstrap' ? 'Installing…' : h.agent_version ? 'Upgrade agent' : 'Bootstrap'}
						</button>
						<button onclick={() => (alertForm[h.id] = alertForm[h.id] === undefined ? '' : undefined)} disabled={!h.agent_version}
							title="Discord alerts when a server stops answering or the disk fills up">Alerts</button>
						<button onclick={() => (form = { ...h })}>Edit</button>
						<button class="danger" onclick={() => remove(h)}>
							{busy[h.id] === 'confirm-delete' ? 'Sure?' : 'Delete'}
						</button>
					</td>
				</tr>
				{#if alertForm[h.id] !== undefined}
					<tr>
						<td colspan="6">
							<form class="row alerts" onsubmit={(e) => { e.preventDefault(); saveAlerts(h); }}>
								<label class="grow">Discord webhook URL (Server settings → Integrations → Webhooks). Empty disables alerts.
									<input bind:value={alertForm[h.id]} placeholder="https://discord.com/api/webhooks/…" />
								</label>
								<button class="primary" type="submit">Save</button>
								{#if h.alerts_enabled}<button type="button" onclick={() => testAlerts(h)}>Send test</button>{/if}
							</form>
							<p class="muted small">The agent sends alerts itself (also while this panel is closed): a server not answering for 3 minutes, back online, disk under 10% free.</p>
						</td>
					</tr>
				{/if}
				{#if results[h.id]}
					<tr>
						<td colspan="6">
							<pre class="log" class:error={!results[h.id].ok}>{results[h.id].text}</pre>
						</td>
					</tr>
				{/if}
			{:else}
				<tr><td colspan="6" class="muted">No hosts yet.</td></tr>
			{/each}
		</tbody>
	</table>
</div>

<style>
	.form,
	.notice {
		margin-bottom: 16px;
		display: flex;
		flex-direction: column;
		gap: 10px;
	}
	.form h3 {
		margin: 0;
	}
	.fields {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
		gap: 10px;
	}
	.actions {
		white-space: nowrap;
		text-align: right;
	}
	.small {
		font-size: 12px;
	}
	.alerts {
		align-items: flex-end;
	}
	.grow {
		flex: 1;
	}
	.card {
		overflow-x: auto;
	}
</style>
