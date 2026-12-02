<script>
	import { page } from '$app/state';
	import { api } from '$lib/api.js';
	import ServersNav from '$lib/ServersNav.svelte';
	import CvarTable from '$lib/CvarTable.svelte';
	import Commands from '$lib/Commands.svelte';

	const kind = $derived(page.params.kind);
	const ref = $derived(page.params.ref ?? '');
	let layer = $state(null);
	let mods = $state([]);
	let hosts = $state([]);
	let error = $state('');

	const HELP = {
		global: 'Applies to every server on every host. Engine settings shared by all mods belong here.',
		mod: 'Applies to every server running this mod, on every host.',
		host: 'Applies to every server on this host (e.g. sv_downloadserver pointing at this host).',
		template: 'Preset values for servers created from this template. Servers can still override them.'
	};

	async function load() {
		layer = await api(`/layers/${kind}${ref ? '/' + ref : ''}`);
	}
	$effect(() => {
		kind;
		ref;
		load().catch((e) => (error = e.message));
	});
	$effect(() => {
		api('/catalog/mods').then((c) => (mods = Object.entries(c.components).filter(([, v]) => v.kind === 'mod')));
		api('/hosts').then((h) => (hosts = h));
	});
</script>

<h1>Shared settings</h1>
<p class="sub">Settings are layered: default → global → mod → host → template → server. A higher layer wins.</p>
<ServersNav />

<nav class="layers row">
	<a href="/servers/layer/global" class:active={kind === 'global'}>Global</a>
	{#each mods as [key, mod]}
		<a href="/servers/layer/mod/{key}" class:active={kind === 'mod' && ref === key}>{mod.title}</a>
	{/each}
	{#each hosts as h}
		<a href="/servers/layer/host/{h.id}" class:active={kind === 'host' && ref === String(h.id)}>Host {h.name}</a>
	{/each}
</nav>

{#if error}<p class="error">{error}</p>{/if}
{#if layer}
	<h2>{layer.title}</h2>
	<p class="muted">{HELP[kind] ?? ''}</p>
	<CvarTable rows={layer.rows} {kind} refId={ref} onchange={load} />
	<h3>Commands</h3>
	<Commands {kind} refId={ref} commands={layer.commands} onchange={load} />
{/if}

<style>
	.layers {
		margin-bottom: 12px;
	}
	.layers a {
		padding: 5px 12px;
		border: 1px solid var(--line);
		border-radius: var(--radius);
		color: var(--muted);
		text-decoration: none;
	}
	.layers a.active {
		border-color: var(--accent);
		color: var(--text);
		background: var(--accent-soft);
	}
	h2 {
		margin: 8px 0 4px;
		font-size: 18px;
	}
</style>
