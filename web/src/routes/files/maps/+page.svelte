<script>
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { api } from '$lib/api.js';

	let hosts = $state([]);
	let hostId = $state(Number(page.url.searchParams.get('host')) || null);
	let data = $state(null);
	let error = $state('');
	let search = $state('');
	let show = $state('all'); // all | listed | unlisted
	let limit = $state(150);
	let saving = $state({});
	let changed = $state(0);

	async function load() {
		error = '';
		data = null;
		try {
			data = await api(`/hosts/${hostId}/maplists`);
		} catch (e) {
			error = e.message;
		}
	}
	onMount(async () => {
		hosts = await api('/hosts');
		hostId ??= hosts[0]?.id;
		if (hostId) await load();
	});

	const MODES = { openffa: ['none', 'rotation', 'vote'], plain: ['none', 'rotation'], opentdm: ['none', 'rotation', 'vote'] };
	const LABEL = { none: '–', rotation: 'rotation', vote: 'vote only' };
	const label = (kind, option) => (kind === 'opentdm' && option === 'rotation' ? 'listed' : kind === 'plain' && option === 'rotation' ? 'random start' : LABEL[option]);

	const visible = $derived.by(() => {
		if (!data) return [];
		const q = search.toLowerCase();
		return data.maps.filter((m) => {
			if (q && !m.name.includes(q) && !m.source.toLowerCase().includes(q)) return false;
			const listed = data.lists.some((l) => l.entries[m.name]);
			return show === 'all' || (show === 'listed' ? listed : !listed);
		});
	});

	async function set(list, map, mode) {
		const key = `${list.file_id}/${map}`;
		saving[key] = true;
		try {
			await api(`/maplists/${list.file_id}`, { method: 'PUT', body: { map, mode } });
			if (mode === 'none') delete list.entries[map];
			else list.entries[map] = mode;
			data = { ...data };
			changed++;
		} catch (e) {
			error = e.message;
		} finally {
			saving[key] = false;
		}
	}
</script>

<div class="row">
	<div>
		<a href="/files" class="muted">← File server</a>
		<h1>Map lists</h1>
		<p class="sub">
			Every map the server has, and where it is used. <strong>rotation</strong> = played automatically (and votable);
			<strong>vote only</strong> = OpenFFA flag 1, players can vote it but it is never picked automatically.
			OpenTDM: <code>maplist.txt</code> (g_maplistfile) decides which maps can be voted; <strong>listed</strong> maps appear in
			<code>maplist</code> and the vote menu, vote-only maps only by name. Its <code>maps.txt</code> only picks the random start map.
		</p>
	</div>
</div>

{#if hosts.length > 1}
	<div class="row" style="margin-bottom: 10px">
		{#each hosts as h}<button class:active={hostId === h.id} onclick={() => { hostId = h.id; load(); }}>{h.name}</button>{/each}
	</div>
{/if}
{#if error}<p class="error">{error}</p>{/if}
{#if changed}
	<div class="card notice row">
		<span>{changed} change{changed === 1 ? '' : 's'} saved in the panel.</span>
		<a class="btn primary-link" href="/deploy">Deploy to apply →</a>
		<span class="muted small">(servers restart when empty and load the new lists)</span>
	</div>
{/if}

{#if !data && !error}<p class="muted">Loading maps…</p>{/if}
{#if data}
	<div class="row toolbar">
		<input placeholder="Search map or pack…" bind:value={search} style="max-width: 300px" />
		<select bind:value={show} style="max-width: 200px">
			<option value="all">All maps</option>
			<option value="listed">In at least one list</option>
			<option value="unlisted">In no list</option>
		</select>
		<span class="muted">{visible.length} of {data.maps.length} maps</span>
	</div>
	<div class="card scroll">
		<table>
			<thead>
				<tr>
					<th>Map</th>
					<th>Pack</th>
					<th>HTTP</th>
					{#each data.lists as l (l.file_id)}
						<th title={l.servers.length ? `used by ${l.servers.join(', ')}` : 'not used by any server right now'}>
							{l.mod}/{l.path.replace('mapcfg/', '')}
							<div class="muted small">{l.servers.join(', ') || 'unused'} · {Object.keys(l.entries).length}</div>
						</th>
					{/each}
				</tr>
			</thead>
			<tbody>
				{#each visible.slice(0, limit) as m (m.name)}
					<tr>
						<td><code>{m.name}</code></td>
						<td class="muted small">{m.source}</td>
						<td>{#if m.http}<span class="ok" title="downloadable over HTTP">✓</span>{:else if /^pak\d/i.test(m.source)}<span class="muted" title="stock map, clients have it">stock</span>{:else}<span class="warn" title="not published for HTTP download">–</span>{/if}</td>
						{#each data.lists as l (l.file_id)}
							{@const mode = l.entries[m.name] ?? 'none'}
							<td>
								<select class="mode {mode}" value={mode} disabled={saving[`${l.file_id}/${m.name}`]}
									onchange={(e) => set(l, m.name, e.currentTarget.value)}>
									{#each MODES[l.kind] as option}<option value={option}>{label(l.kind, option)}</option>{/each}
								</select>
							</td>
						{/each}
					</tr>
				{/each}
			</tbody>
		</table>
		{#if visible.length > limit}<button onclick={() => (limit += 300)}>Show more ({visible.length - limit} left)</button>{/if}
	</div>
{/if}

<style>
	.toolbar {
		margin-bottom: 10px;
	}
	.scroll {
		overflow-x: auto;
	}
	th {
		white-space: nowrap;
		vertical-align: bottom;
	}
	td {
		padding: 4px 8px;
	}
	select.mode {
		width: auto;
		padding: 2px 6px;
		font-size: 12.5px;
	}
	select.mode.rotation {
		border-color: var(--ok);
		color: var(--ok);
	}
	select.mode.vote {
		border-color: var(--accent);
		color: var(--accent);
	}
	.notice {
		margin-bottom: 10px;
	}
	.primary-link {
		color: var(--accent);
		text-decoration: none;
		font-weight: 600;
	}
	button.active {
		border-color: var(--accent);
		background: var(--accent-soft);
	}
	.small {
		font-size: 11.5px;
	}
</style>
