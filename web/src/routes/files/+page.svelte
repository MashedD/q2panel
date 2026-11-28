<script>
	import { onMount } from 'svelte';
	import { api } from '$lib/api.js';
	import HostFiles from '$lib/HostFiles.svelte';

	let hosts = $state([]);
	let error = $state('');
	onMount(async () => {
		try {
			hosts = await api('/hosts');
		} catch (e) {
			error = e.message;
		}
	});
</script>

<h1>File server</h1>
<p class="sub">Game data on each host (paks and map packs), HTTP downloads for clients, and maps missing from rotations.</p>
{#if error}<p class="error">{error}</p>{/if}
{#each hosts as host (host.id)}
	<HostFiles {host} />
{:else}
	<div class="card">No hosts yet.</div>
{/each}
