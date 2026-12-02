<script>
	// Edits the cvars of ONE layer (kind/ref). Rows show the catalog definition,
	// the value on this layer, and the effective value with the layer it comes from.
	import { api } from '$lib/api.js';

	let { rows, kind, refId = '', onchange } = $props();

	const LAYER_LABEL = { default: 'default', global: 'global', mod: 'mod', host: 'host', template: 'template', server: 'server' };

	let search = $state('');
	let onlySet = $state(false);
	let category = $state('');
	let errors = $state({});
	let saving = $state({});
	let custom = $state({ name: '', value: '' });

	const base = $derived(`/layers/${kind}${refId !== '' ? '/' + refId : ''}`);
	// Rows arrive sorted by the server's category order; keep that order.
	const categories = $derived([...new Set(rows.map((r) => r.def?.category ?? 'Custom'))]);
	const visible = $derived(
		rows.filter((r) => {
			if (onlySet && r.layers?.[kind] === undefined) return false;
			if (category && (r.def?.category ?? 'Custom') !== category) return false;
			if (!search) return true;
			const q = search.toLowerCase();
			return r.name.toLowerCase().includes(q) || (r.def?.desc ?? '').toLowerCase().includes(q);
		})
	);
	const grouped = $derived(
		Object.entries(
			visible.reduce((acc, r) => {
				(acc[r.def?.category ?? 'Custom'] ??= []).push(r);
				return acc;
			}, {})
		)
	);

	async function save(row, value) {
		if (row.layers?.[kind] === value) return;
		saving[row.name] = true;
		errors[row.name] = '';
		try {
			await api(`${base}/cvars/${row.name}`, { method: 'PUT', body: { value } });
			await onchange?.();
		} catch (e) {
			errors[row.name] = e.message;
		} finally {
			saving[row.name] = false;
		}
	}

	async function reset(row) {
		errors[row.name] = '';
		await api(`${base}/cvars/${row.name}`, { method: 'DELETE' });
		await onchange?.();
	}

	async function addCustom() {
		if (!custom.name) return;
		try {
			await api(`${base}/cvars/${custom.name}`, { method: 'PUT', body: { value: custom.value } });
			custom = { name: '', value: '' };
			await onchange?.();
		} catch (e) {
			errors.__custom = e.message;
		}
	}

	const shown = (row) => row.layers?.[kind] ?? row.effective ?? '';
	const optionLabel = (def, option, i) => (def.labels ? `${option} – ${def.labels[i]}` : option);
</script>

<div class="toolbar row">
	<input class="search" placeholder="Search cvars or descriptions…" bind:value={search} />
	<select bind:value={category} class="cat">
		<option value="">All categories</option>
		{#each categories as c}<option value={c}>{c}</option>{/each}
	</select>
	<label class="check"><input type="checkbox" bind:checked={onlySet} /> Only set on this layer</label>
</div>

{#each grouped as [cat, items] (cat)}
	<h3 class="cat-title">{cat}</h3>
	<div class="table">
		{#each items as row (row.name)}
			{@const def = row.def}
			{@const here = row.layers?.[kind] !== undefined}
			<div class="cvar" class:here>
				<div class="info">
					<code>{row.name}</code>
					{#if !def}<span class="badge warn" title="Not in the catalog; kept as-is">custom</span>{/if}
					{#if def?.restart === 'server'}<span class="badge muted" title="Takes effect after a server restart">restart</span>{/if}
					{#if def?.restart === 'map'}<span class="badge muted" title="Takes effect on the next map">next map</span>{/if}
					<div class="desc">{def?.desc ?? ''}</div>
				</div>
				<div class="value">
					{#if def?.type === 'bool'}
						<select value={shown(row)} onchange={(e) => save(row, e.currentTarget.value)} disabled={saving[row.name]}>
							<option value="0">0 – off</option>
							<option value="1">1 – on</option>
						</select>
					{:else if def?.type === 'enum'}
						<select value={shown(row)} onchange={(e) => save(row, e.currentTarget.value)} disabled={saving[row.name]}>
							{#if !def.options.includes(shown(row))}<option value={shown(row)}>{shown(row)}</option>{/if}
							{#each def.options as option, i}<option value={option}>{optionLabel(def, option, i)}</option>{/each}
						</select>
					{:else}
						<input
							value={shown(row)}
							disabled={saving[row.name]}
							onkeydown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
							onchange={(e) => save(row, e.currentTarget.value)}
						/>
					{/if}
					{#if errors[row.name]}<div class="error small">{errors[row.name]}</div>{/if}
				</div>
				<div class="source">
					{#if here}
						<span class="badge src-{kind}">set here</span>
						<button class="link" onclick={() => reset(row)} title="Remove from this layer and inherit">reset</button>
					{:else if row.file}
						<a class="badge src-file" href="/servers/files" title="Set by {row.file}, which runs before the cvars. Setting it here overrides it at startup; a config vote re-runs the file.">{row.file}</a>
					{:else}
						<span class="badge src-{row.source}" title="Inherited value">{LAYER_LABEL[row.source] ?? row.source}</span>
					{/if}
					{#if def?.default != null && shown(row) !== def.default}
						<div class="muted small">default {def.default === '' ? '""' : def.default}</div>
					{/if}
				</div>
			</div>
		{/each}
	</div>
{:else}
	<p class="muted">No cvars match.</p>
{/each}

<form class="card custom row" onsubmit={(e) => { e.preventDefault(); addCustom(); }}>
	<strong>Add a cvar</strong>
	<input placeholder="name" bind:value={custom.name} list="cvar-names" style="max-width: 240px" />
	<datalist id="cvar-names">{#each rows as r}<option value={r.name}></option>{/each}</datalist>
	<input placeholder="value" bind:value={custom.value} style="max-width: 320px" />
	<button type="submit">Set on this layer</button>
	{#if errors.__custom}<span class="error">{errors.__custom}</span>{/if}
</form>

<style>
	.toolbar {
		margin-bottom: 12px;
		position: sticky;
		top: 0;
		background: var(--bg);
		padding: 8px 0;
		z-index: 1;
	}
	.search {
		max-width: 360px;
	}
	.cat {
		max-width: 200px;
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
	.cat-title {
		margin: 18px 0 6px;
		font-size: 13px;
		text-transform: uppercase;
		letter-spacing: 0.06em;
		color: var(--muted);
	}
	.table {
		border: 1px solid var(--line);
		border-radius: var(--radius);
		background: var(--card);
	}
	.cvar {
		display: grid;
		grid-template-columns: minmax(0, 1.4fr) minmax(160px, 1fr) 130px;
		gap: 12px;
		padding: 9px 12px;
		border-bottom: 1px solid var(--line);
		align-items: start;
	}
	.cvar:last-child {
		border-bottom: none;
	}
	.cvar.here {
		background: var(--accent-soft);
	}
	code {
		font-weight: 600;
	}
	.desc {
		color: var(--muted);
		font-size: 12.5px;
		margin-top: 2px;
	}
	.small {
		font-size: 12px;
	}
	.badge {
		font-size: 11px;
		margin-left: 4px;
	}
	.src-server,
	.src-template {
		color: var(--accent);
	}
	.src-default {
		color: var(--muted);
	}
	.src-file {
		color: var(--warn);
		text-decoration: none;
		word-break: break-all;
	}
	button.link {
		border: none;
		background: none;
		color: var(--accent);
		padding: 0 4px;
		font-size: 12px;
	}
	.custom {
		margin-top: 18px;
	}
	@media (max-width: 760px) {
		.cvar {
			grid-template-columns: 1fr;
		}
	}
</style>
