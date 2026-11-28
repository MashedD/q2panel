<script>
	import { onMount } from 'svelte';
	import { api } from '$lib/api.js';
	import HostDeploy from '$lib/HostDeploy.svelte';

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

<h1>Deploy</h1>
<p class="sub">
	Compare the panel with each host, apply changes, take over servers from the old deployment, roll back.
</p>
{#if error}<p class="error">{error}</p>{/if}

{#each hosts as host (host.id)}
	<HostDeploy {host} />
{:else}
	<div class="card">No hosts yet. Add one in <a href="/hosts">Hosts</a>.</div>
{/each}
