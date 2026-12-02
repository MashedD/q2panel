<script>
	import { onMount } from 'svelte';
	import { api } from '$lib/api.js';
	import ServersNav from '$lib/ServersNav.svelte';

	let templates = $state([]);
	let mods = $state([]);
	let form = $state(null);
	let error = $state('');
	let confirm = $state(null);

	async function load() {
		templates = await api('/templates');
		const c = await api('/catalog/mods');
		mods = Object.entries(c.components).filter(([, v]) => v.kind === 'mod');
	}
	onMount(() => load().catch((e) => (error = e.message)));

	async function save() {
		error = '';
		try {
			const { id, ...body } = form;
			await api(id ? `/templates/${id}` : '/templates', { method: id ? 'PUT' : 'POST', body });
			form = null;
			await load();
		} catch (e) {
			error = e.message;
		}
	}

	async function remove(t) {
		if (confirm !== t.id) return (confirm = t.id);
		error = '';
		try {
			await api(`/templates/${t.id}`, { method: 'DELETE' });
			await load();
		} catch (e) {
			error = e.message;
		}
		confirm = null;
	}
</script>

<div class="row">
	<div>
		<h1>Templates</h1>
		<p class="sub">Presets for new servers. Editing a template changes every server that uses it on the next deploy.</p>
	</div>
	<span class="spacer"></span>
	<button class="primary" onclick={() => (form = { name: '', mod: mods[0]?.[0], description: '' })}>New template</button>
</div>
<ServersNav />
{#if error}<p class="error">{error}</p>{/if}

{#if form}
	<form class="card form" onsubmit={(e) => { e.preventDefault(); save(); }}>
		<div class="fields">
			<label>Name<input bind:value={form.name} required /></label>
			<label>Mod
				<select bind:value={form.mod} disabled={!!form.id}>
					{#each mods as [key, m]}<option value={key}>{m.title}</option>{/each}
				</select>
			</label>
		</div>
		<label>Description<input bind:value={form.description} /></label>
		<div class="row">
			<button class="primary" type="submit">Save</button>
			<button type="button" onclick={() => (form = null)}>Cancel</button>
		</div>
	</form>
{/if}

<div class="grid">
	{#each templates as t (t.id)}
		<article class="card">
			<div class="row">
				<strong>{t.name}</strong>
				<span class="spacer"></span>
				<span class="badge muted">{t.mod}</span>
			</div>
			<p class="muted">{t.description}</p>
			<div class="values">
				{#each Object.entries(t.cvars) as [name, entry]}
					<code>{name} = {entry.value}</code>
				{:else}
					<span class="muted">No values yet.</span>
				{/each}
			</div>
			<div class="row foot">
				<span class="muted small">Used by {t.used_by} server{t.used_by === 1 ? '' : 's'}</span>
				<span class="spacer"></span>
				<a class="btn" href="/servers/layer/template/{t.id}">Edit values</a>
				<button onclick={() => (form = { id: t.id, name: t.name, mod: t.mod, description: t.description })}>Rename</button>
				<button class="danger" onclick={() => remove(t)}>{confirm === t.id ? 'Sure?' : 'Delete'}</button>
			</div>
		</article>
	{/each}
</div>

<style>
	.grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
		gap: 12px;
	}
	.form {
		display: flex;
		flex-direction: column;
		gap: 10px;
		margin-bottom: 16px;
	}
	.fields {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
		gap: 10px;
	}
	.values {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		font-size: 12px;
	}
	.values code {
		background: var(--bg);
		border: 1px solid var(--line);
		border-radius: var(--radius);
		padding: 1px 6px;
	}
	.foot {
		margin-top: 12px;
	}
	.small {
		font-size: 12px;
	}
	a.btn {
		text-decoration: none;
		font-size: 14px;
	}
</style>
