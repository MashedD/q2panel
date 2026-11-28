<script>
	import { onMount } from 'svelte';
	import { api } from '$lib/api.js';

	let data = $state(null);
	let available = $state({});
	let checking = $state(false);
	let saving = $state({});
	let custom = $state({});
	let error = $state('');

	async function load() {
		data = await api('/versions');
	}
	onMount(() => load().catch((e) => (error = e.message)));

	async function check() {
		checking = true;
		error = '';
		try {
			const entries = await Promise.all(
				data.components.map(async (c) => [c.name, await api(`/versions/${c.name}/available`).catch((e) => ({ error: e.message }))])
			);
			available = Object.fromEntries(entries);
			data = await api('/versions/resolve', { method: 'POST' });
		} catch (e) {
			error = e.message;
		} finally {
			checking = false;
		}
	}

	async function use(name, ref) {
		saving[name] = true;
		error = '';
		try {
			data = await api(`/versions/${name}`, { method: 'PUT', body: { ref } });
			custom[name] = '';
		} catch (e) {
			error = e.message;
		} finally {
			saving[name] = false;
		}
	}

	const latest = (name) => available[name]?.tags?.[0];
	const short = (commit) => (commit ? commit.slice(0, 8) : '–');
</script>

<div class="row">
	<div>
		<h1>Updates</h1>
		<p class="sub">Versions of the engine and mods. Picking a new version changes the image; Deploy builds it on each host and restarts servers once they are empty.</p>
	</div>
	<span class="spacer"></span>
	<button class="primary" onclick={check} disabled={checking || !data}>{checking ? 'Checking…' : 'Check for updates'}</button>
</div>
{#if error}<p class="error">{error}</p>{/if}

{#if data}
	<div class="card">
		<table>
			<thead><tr><th>Component</th><th>Version</th><th>Commit</th><th>Latest release</th><th>Change</th></tr></thead>
			<tbody>
				{#each data.components as c (c.name)}
					{@const top = latest(c.name)}
					<tr>
						<td><strong>{c.title}</strong><div class="muted small">{c.kind} · <a href={c.repo.replace(/\.git$/, '')} target="_blank" rel="noreferrer">{c.repo.replace('https://github.com/', '').replace(/\.git$/, '')}</a></div></td>
						<td><code>{c.ref.length === 40 ? short(c.ref) : c.ref}</code></td>
						<td><code class="muted">{short(c.commit)}</code>{#if !c.commit}<span class="muted small"> not resolved yet</span>{/if}</td>
						<td>
							{#if available[c.name]?.error}
								<span class="error small">{available[c.name].error}</span>
							{:else if top}
								<code>{top.name}</code>
								{#if top.commit === c.commit}<span class="badge ok">current</span>{:else}<span class="badge warn">available</span>{/if}
							{:else}
								<span class="muted">–</span>
							{/if}
						</td>
						<td class="change">
							{#if top && top.commit !== c.commit}
								<button onclick={() => use(c.name, top.name)} disabled={saving[c.name]}>Use {top.name}</button>
							{/if}
							{#if available[c.name]?.tags}
								<select onchange={(e) => e.currentTarget.value && use(c.name, e.currentTarget.value)} disabled={saving[c.name]}>
									<option value="">Other version…</option>
									{#each available[c.name].tags as t}<option value={t.name}>{t.name}</option>{/each}
									{#each available[c.name].branches as b}<option value={b.name}>branch {b.name}</option>{/each}
								</select>
							{/if}
							<form class="row" onsubmit={(e) => { e.preventDefault(); custom[c.name] && use(c.name, custom[c.name]); }}>
								<input placeholder="tag, branch or full commit" bind:value={custom[c.name]} />
							</form>
						</td>
					</tr>
				{/each}
			</tbody>
		</table>
	</div>
	<p class="muted">
		Image for these versions: <code>{data.image_tag}</code>. Hosts that don't have it yet build it during the next
		<a href="/deploy">Deploy</a> (a few minutes; game servers keep running meanwhile).
	</p>
{/if}

<style>
	.small {
		font-size: 12px;
	}
	.change {
		display: flex;
		flex-direction: column;
		gap: 6px;
		min-width: 220px;
	}
	a {
		color: var(--accent);
	}
</style>
