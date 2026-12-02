<script>
	import { onMount } from 'svelte';
	import { api } from '$lib/api.js';

	let { host } = $props();

	let diff = $state(null);
	let deployment = $state(null);
	let legacy = $state(null);
	let revisions = $state([]);
	let job = $state(null);
	let error = $state('');
	let notice = $state('');
	let confirm = $state('');
	let open = $state({});
	let showSame = $state(false);
	let showRevisions = $state(false);

	async function refresh() {
		error = '';
		const [d, dep, revs] = await Promise.all([
			api(`/hosts/${host.id}/diff`).catch((e) => ({ error: e.message, files: [] })),
			api(`/hosts/${host.id}/deployment`).catch((e) => ({ agent_error: e.message })),
			api(`/hosts/${host.id}/revisions`).catch(() => [])
		]);
		diff = d;
		deployment = dep;
		revisions = revs;
		legacy = dep.agent ? await api(`/hosts/${host.id}/legacy`).catch(() => null) : null;
		if (dep.agent?.running_job && !job) follow(dep.agent.running_job);
	}
	onMount(refresh);

	async function follow(started) {
		job = started;
		while (job.status === 'running') {
			await new Promise((r) => setTimeout(r, 1000));
			try {
				job = await api(`/hosts/${host.id}/jobs/${job.id}`);
			} catch (e) {
				error = e.message;
				break;
			}
		}
		await refresh();
	}

	async function act(key, fn) {
		if (confirm !== key) {
			confirm = key;
			return;
		}
		confirm = '';
		error = notice = '';
		try {
			const result = await fn();
			if (result?.job) follow(result.job);
			else if (result?.id && result?.status) follow(result);
		} catch (e) {
			error = e.message;
		}
	}

	const deploy = (policy) => act(`deploy-${policy}`, () => api(`/hosts/${host.id}/deploy`, { method: 'POST', body: { policy } }));
	const restartPending = () => act('pending', () => api(`/hosts/${host.id}/converge`, { method: 'POST', body: { policy: 'force' } }));
	const takeover = (name) => act(`take-${name}`, () => api(`/hosts/${host.id}/legacy/takeover`, { method: 'POST', body: { names: [name] } }));
	const giveback = (name) => act(`give-${name}`, () => api(`/hosts/${host.id}/legacy/giveback`, { method: 'POST', body: { names: [name] } }));
	const redeploy = (rev) => act(`rev-${rev.id}`, () => api(`/hosts/${host.id}/revisions/${rev.id}/redeploy`, { method: 'POST', body: { policy: 'when-empty' } }));

	async function importPasswords() {
		error = notice = '';
		try {
			const r = await api(`/hosts/${host.id}/legacy/secrets`, { method: 'POST' });
			const parts = Object.entries(r.imported).map(([s, names]) => `${s} (${names.length})`);
			notice = `Imported passwords for ${parts.join(', ') || 'no servers'}.`;
			await refresh();
		} catch (e) {
			error = e.message;
		}
	}

	const busy = $derived(job?.status === 'running');
	const pending = $derived(Object.entries(deployment?.agent?.pending ?? {}));
	const ours = $derived(deployment?.agent?.services ?? {});
	const STATUS = { added: 'new', changed: 'changed', removed: 'removed', same: 'same' };
	const lineClass = (line) =>
		line.startsWith('+') && !line.startsWith('+++') ? 'add' : line.startsWith('-') && !line.startsWith('---') ? 'del' : line.startsWith('@@') ? 'hunk' : '';
	const ask = (key, label, sure = 'Sure? Click again') => (confirm === key ? sure : label);
</script>

<section class="card host">
	<header class="row">
		<h3>{host.name}</h3>
		{#if diff && !diff.error && !diff.agent_error}
			{#if diff.changed}<span class="badge warn">{diff.changed} file{diff.changed === 1 ? '' : 's'} differ</span>{:else}<span class="badge ok">in sync</span>{/if}
		{/if}
		{#if deployment?.agent}
			<span class="badge muted">deployed revision {deployment.agent.revision ?? '–'}</span>
			{#if deployment.image_built === false}<span class="badge warn" title={deployment.image_tag}>image will be built on deploy</span>{/if}
		{/if}
		<span class="spacer"></span>
		<button onclick={refresh} disabled={busy}>Refresh</button>
		<button class="primary" onclick={() => deploy('when-empty')} disabled={busy || !deployment?.agent}
			title="Write the files and restart changed servers; busy servers restart once empty">
			{ask('deploy-when-empty', 'Deploy')}
		</button>
		<button onclick={() => deploy('force')} disabled={busy || !deployment?.agent} title="Restart changed servers now, even with players">
			{ask('deploy-force', 'Deploy & restart now', 'Players will be dropped. Sure?')}
		</button>
	</header>

	{#if deployment?.agent_error}<p class="warn">Agent not reachable: {deployment.agent_error}. Bootstrap it in <a href="/hosts">Hosts</a>.</p>{/if}
	{#if error}<p class="error">{error}</p>{/if}
	{#if notice}<p class="ok">{notice}</p>{/if}

	{#if job}
		<div class="job">
			<div class="row">
				<strong>{job.kind}</strong>
				<span class="badge {job.status === 'ok' ? 'ok' : job.status === 'failed' ? 'bad' : 'warn'}">{job.status}</span>
				<span class="spacer"></span>
				{#if !busy}<button class="link" onclick={() => (job = null)}>dismiss</button>{/if}
			</div>
			<pre class="log">{job.log.join('\n')}</pre>
		</div>
	{/if}

	{#if pending.length}
		<div class="box">
			<div class="row">
				<strong>Waiting for empty servers:</strong>
				{#each pending as [name, info]}<span class="badge warn">{name.replace('quake2-', '')} ({info.players} online)</span>{/each}
				<span class="spacer"></span>
				<button onclick={restartPending} disabled={busy}>{ask('pending', 'Restart now')}</button>
			</div>
			<p class="muted small">They restart automatically within ~20 s of the last player leaving.</p>
		</div>
	{/if}

	{#if legacy?.servers.length}
		<div class="box">
			<div class="row">
				<strong>Old deployment</strong>
				<span class="muted">containers not managed by the panel</span>
				<span class="spacer"></span>
				<button onclick={importPasswords} disabled={busy} title="Copy rcon/admin/reserved passwords and q2stats settings into the panel">Import passwords</button>
			</div>
			<table>
				<thead><tr><th>Server</th><th>Port</th><th>State</th><th>In panel</th><th></th></tr></thead>
				<tbody>
					{#each legacy.servers as s (s.container)}
						<tr>
							<td><strong>{s.name}</strong> <span class="muted small">{s.container}</span></td>
							<td>{s.port ?? '–'}</td>
							<td>{s.state}</td>
							<td>{s.in_panel ? 'yes' : 'no'}</td>
							<td class="actions">
								{#if s.state === 'running' && s.in_panel}
									<button onclick={() => takeover(s.name)} disabled={busy || !ours[`quake2-${s.name}`] && !deployment?.agent?.revision}
										title="Stop the old container and start the panel's server on the same port (demos and highscores are copied)">
										{ask(`take-${s.name}`, 'Take over')}
									</button>
								{:else if s.state !== 'running' && ours[`quake2-${s.name}`]}
									<button onclick={() => giveback(s.name)} disabled={busy} title="Stop the panel's server and start the old container again">
										{ask(`give-${s.name}`, 'Give back')}
									</button>
								{/if}
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
			<p class="muted small">Order: Import passwords → Deploy (servers whose port is taken wait) → Take over one server and test → the rest.</p>
		</div>
	{/if}

	{#if diff && !diff.error}
		<div class="row files-head">
			<strong>Changes</strong>
			<span class="spacer"></span>
			<label class="check"><input type="checkbox" bind:checked={showSame} /> show unchanged</label>
		</div>
		<ul class="files">
			{#each diff.files.filter((f) => showSame || f.status !== 'same') as f (f.path)}
				<li>
					<button class="file" onclick={() => (open[f.path] = !open[f.path])} disabled={f.status === 'same'}>
						<span class="badge st-{f.status}">{STATUS[f.status]}</span>
						<code>{f.path}</code>
					</button>
					{#if open[f.path] && f.diff}
						<pre class="diff">{#each f.diff.split('\n') as line}<span class={lineClass(line)}>{line}
</span>{/each}</pre>
					{/if}
				</li>
			{:else}
				<li class="muted">Nothing to deploy.</li>
			{/each}
		</ul>
	{:else if diff?.error}
		<p class="error">{diff.error}</p>
	{:else}
		<p class="muted">Comparing…</p>
	{/if}

	{#if revisions.length}
		<button class="link" onclick={() => (showRevisions = !showRevisions)}>{showRevisions ? 'Hide' : 'Show'} deploy history ({revisions.length})</button>
		{#if showRevisions}
			<table class="revs">
				<thead><tr><th>#</th><th>When</th><th>Image</th><th>Summary</th><th>Status</th><th></th></tr></thead>
				<tbody>
					{#each revisions as r (r.id)}
						<tr>
							<td>{r.id}</td>
							<td>{new Date(r.created_at + (r.created_at.endsWith('Z') ? '' : 'Z')).toLocaleString()}</td>
							<td><code class="small">{r.image_tag.replace('q2-server:', '')}</code></td>
							<td>{r.summary}</td>
							<td><span class="badge {r.status === 'ok' ? 'ok' : r.status === 'failed' ? 'bad' : 'muted'}">{r.status}</span></td>
							<td class="actions">
								<button onclick={() => redeploy(r)} disabled={busy} title="Deploy exactly these files and image again (rollback). Panel settings stay as they are.">
									{ask(`rev-${r.id}`, 'Redeploy')}
								</button>
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		{/if}
	{/if}
</section>

<style>
	.host {
		margin-bottom: 18px;
		display: flex;
		flex-direction: column;
		gap: 10px;
	}
	h3 {
		margin: 0;
	}
	.box {
		border: 1px solid var(--line);
		border-radius: var(--radius);
		padding: 10px 12px;
	}
	.job pre {
		max-height: 340px;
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
	.files {
		list-style: none;
		padding: 0;
		margin: 0;
	}
	.file {
		border: none;
		background: none;
		display: flex;
		gap: 10px;
		align-items: center;
		padding: 3px 0;
		text-align: left;
	}
	.st-added {
		color: var(--ok);
	}
	.st-changed {
		color: var(--warn);
	}
	.st-removed {
		color: var(--bad);
	}
	.st-same {
		color: var(--muted);
	}
	.diff {
		background: var(--bg);
		border: 1px solid var(--line);
		border-radius: var(--radius);
		padding: 10px;
		max-height: 60vh;
		overflow: auto;
		font-size: 12px;
		margin: 4px 0 10px;
	}
	.diff .add {
		color: var(--ok);
	}
	.diff .del {
		color: var(--bad);
	}
	.diff .hunk {
		color: var(--accent);
	}
	.actions {
		text-align: right;
		white-space: nowrap;
	}
	.small {
		font-size: 12px;
	}
	button.link {
		border: none;
		background: none;
		color: var(--accent);
		padding: 0;
		align-self: flex-start;
	}
	.revs {
		font-size: 13px;
	}
	a {
		color: var(--accent);
	}
</style>
