<script>
	import { onMount } from 'svelte';
	import { api } from '$lib/api.js';

	let { hostId, hostName } = $props();

	let data = $state(null);
	let error = $state('');
	let form = $state(null);
	let busy = $state(false);

	async function load() {
		try {
			data = await api(`/hosts/${hostId}/demo-upload`);
			error = '';
		} catch (e) {
			error = e.message;
		}
	}
	onMount(load);

	async function saveCreds() {
		busy = true;
		error = '';
		try {
			data = await api(`/hosts/${hostId}/demo-upload`, { method: 'PUT', body: form });
			form = null;
		} catch (e) {
			error = e.message;
		} finally {
			busy = false;
		}
	}

	async function toggle(server, enabled) {
		error = '';
		try {
			await api(`/servers/${server.id}/demo-upload`, { method: 'PUT', body: { enabled } });
		} catch (e) {
			error = e.message;
		}
		await load();
	}

	const agentServer = (name) => data?.agent?.servers?.[name];
	const when = (t) => (t ? new Date(t * 1000).toLocaleString() : '–');
</script>

<section class="card upload">
	<div class="row">
		<strong>Upload to q2stats</strong>
		<span class="muted">{hostName}</span>
		{#if data}
			{#if data.configured}<span class="badge ok">R2 credentials set · bucket {data.bucket}</span>{:else}<span class="badge warn">waiting for R2 credentials</span>{/if}
		{/if}
		<span class="spacer"></span>
		<button onclick={() => (form = form ? null : { endpoint: data?.endpoint ?? '', bucket: data?.bucket ?? '', access_key_id: '', secret_access_key: '' })}>
			{data?.configured ? 'Change credentials' : 'Enter credentials'}
		</button>
		<button onclick={load}>Refresh</button>
	</div>
	<p class="muted small">
		Finished demos go to the q2stats Cloudflare R2 bucket as <code>&lt;bucket&gt;/&lt;g_demo_hostname&gt;/&lt;file&gt;</code>, so
		q2stats links each match to its demo. Only useful on servers that also send stats (q2stats on). The credentials come
		from the bucket owner (wst).
	</p>
	{#if error}<p class="error">{error}</p>{/if}

	{#if form}
		<form class="creds" onsubmit={(e) => { e.preventDefault(); saveCreds(); }}>
			<label>R2 endpoint<input bind:value={form.endpoint} placeholder="https://<account>.r2.cloudflarestorage.com" /></label>
			<label>Bucket<input bind:value={form.bucket} placeholder="q2demos" autocomplete="off" /></label>
			<label>Access key id<input bind:value={form.access_key_id} autocomplete="off" /></label>
			<label>Secret access key<input type="password" bind:value={form.secret_access_key} autocomplete="new-password" /></label>
			<div class="row">
				<button class="primary" type="submit" disabled={busy}>Save</button>
				<span class="muted small">Stored encrypted in the panel and on the VPS (root only). Leave all empty to stop uploading.</span>
			</div>
		</form>
	{/if}

	{#if data}
		<table>
			<thead><tr><th>Server</th><th>Prefix (g_demo_hostname)</th><th>q2stats</th><th>Upload</th><th>Uploaded</th><th>Waiting</th></tr></thead>
			<tbody>
				{#each data.servers as s (s.id)}
					<tr>
						<td><strong>{s.name}</strong></td>
						<td><code>{s.prefix || '–'}</code></td>
						<td>{s.q2stats ? 'on' : 'off'}</td>
						<td>
							<label class="check"><input type="checkbox" checked={s.upload_demos} onchange={(e) => toggle(s, e.currentTarget.checked)} /> {s.upload_demos ? 'on' : 'off'}</label>
						</td>
						<td>{agentServer(s.name)?.uploaded ?? '–'}</td>
						<td>{agentServer(s.name)?.waiting ?? '–'}</td>
					</tr>
				{/each}
			</tbody>
		</table>
		{#if data.agent?.last_error}<p class="error small">Last error: {data.agent.last_error}</p>{/if}
		{#if data.agent?.error}<p class="warn small">Agent: {data.agent.error}</p>{/if}
		{#if data.agent?.last_round}<p class="muted small">Checked every minute · last check {when(data.agent.last_round)}</p>{/if}
	{/if}
</section>

<style>
	.upload {
		margin-bottom: 14px;
		display: flex;
		flex-direction: column;
		gap: 8px;
	}
	.creds {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
		gap: 10px;
		align-items: end;
	}
	.creds .row {
		grid-column: 1 / -1;
	}
	.check {
		flex-direction: row;
		align-items: center;
		gap: 6px;
		font-size: 13px;
	}
	.check input {
		width: auto;
	}
	.small {
		font-size: 12px;
	}
</style>
