<script>
	import { onMount } from 'svelte';
	import { api, bytes } from '$lib/api.js';
	import ServersNav from '$lib/ServersNav.svelte';

	let files = $state([]);
	let mods = $state([]);
	let mod = $state('');
	let current = $state(null);
	let content = $state('');
	let filter = $state('');
	let error = $state('');
	let saved = $state(false);
	let creating = $state(null);
	let confirmDelete = $state(false);

	async function load() {
		const c = await api('/catalog/mods');
		mods = Object.entries(c.components).filter(([, v]) => v.kind === 'mod');
		mod ||= mods[0]?.[0];
		files = await api(`/files?mod=${mod}`);
	}
	onMount(() => load().catch((e) => (error = e.message)));

	async function open(f) {
		current = await api(`/files/${f.id}`);
		content = current.content;
		saved = confirmDelete = false;
	}

	async function save() {
		error = '';
		try {
			await api(`/files/${current.id}`, { method: 'PUT', body: { ...current, content } });
			current.content = content;
			saved = true;
			files = await api(`/files?mod=${mod}`);
		} catch (e) {
			error = e.message;
		}
	}

	async function create() {
		error = '';
		try {
			const row = await api('/files', { method: 'POST', body: { mod, path: creating, content: '' } });
			creating = null;
			files = await api(`/files?mod=${mod}`);
			await open(row);
		} catch (e) {
			error = e.message;
		}
	}

	async function remove() {
		if (!confirmDelete) return (confirmDelete = true);
		await api(`/files/${current.id}`, { method: 'DELETE' });
		current = null;
		files = await api(`/files?mod=${mod}`);
	}

	async function switchMod(key) {
		mod = key;
		current = null;
		files = await api(`/files?mod=${mod}`);
	}

	const visible = $derived(files.filter((f) => f.path.toLowerCase().includes(filter.toLowerCase())));
	const dirty = $derived(current && content !== current.content);
</script>

<h1>Mod files</h1>
<p class="sub">Text files shipped in the mod's game directory: vote configs, q2admin configs, MOTD, map lists, hashes.</p>
<ServersNav />

<div class="row modsel">
	{#each mods as [key, m]}
		<button class:active={mod === key} onclick={() => switchMod(key)}>{m.title}</button>
	{/each}
</div>
{#if error}<p class="error">{error}</p>{/if}

<div class="layout">
	<div class="card list">
		<input placeholder="Filter…" bind:value={filter} />
		<ul>
			{#each visible as f (f.id)}
				<li>
					<button class:active={current?.id === f.id} onclick={() => open(f)}>
						<span>{f.path}</span><span class="muted small">{bytes(f.size)}</span>
					</button>
				</li>
			{/each}
		</ul>
		{#if creating !== null}
			<form class="row" onsubmit={(e) => { e.preventDefault(); create(); }}>
				<input placeholder="configs/new.cfg" bind:value={creating} />
				<button type="submit">Create</button>
			</form>
		{:else}
			<button onclick={() => (creating = '')}>New file</button>
		{/if}
	</div>

	<div class="editor">
		{#if current}
			<div class="row">
				<code>{current.mod}/{current.path}</code>
				<span class="spacer"></span>
				{#if saved && !dirty}<span class="ok">Saved.</span>{/if}
				<button class="primary" onclick={save} disabled={!dirty}>Save</button>
				<button class="danger" onclick={remove}>{confirmDelete ? 'Sure?' : 'Delete'}</button>
			</div>
			<textarea bind:value={content} spellcheck="false"></textarea>
		{:else}
			<p class="muted">Pick a file on the left.</p>
		{/if}
	</div>
</div>

<style>
	.modsel {
		margin-bottom: 12px;
	}
	.modsel button.active {
		border-color: var(--accent);
		background: var(--accent-soft);
	}
	.layout {
		display: grid;
		grid-template-columns: 300px 1fr;
		gap: 16px;
		align-items: start;
	}
	.list {
		display: flex;
		flex-direction: column;
		gap: 8px;
		max-height: 78vh;
		overflow: auto;
	}
	ul {
		list-style: none;
		margin: 0;
		padding: 0;
	}
	li button {
		width: 100%;
		display: flex;
		justify-content: space-between;
		border: none;
		background: none;
		text-align: left;
		padding: 5px 6px;
		font-family: ui-monospace, monospace;
		font-size: 12.5px;
	}
	li button.active {
		background: var(--accent-soft);
	}
	.editor {
		display: flex;
		flex-direction: column;
		gap: 8px;
	}
	textarea {
		min-height: 70vh;
		font-family: ui-monospace, monospace;
		font-size: 13px;
		line-height: 1.5;
	}
	.small {
		font-size: 11px;
	}
	@media (max-width: 860px) {
		.layout {
			grid-template-columns: 1fr;
		}
	}
</style>
