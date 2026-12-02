<script>
	import { onMount, tick } from 'svelte';
	import { api } from '$lib/api.js';

	let { hostId, server } = $props();

	let lines = $state([]);
	let offset = $state(null);
	let file = $state('');
	let error = $state('');
	let filter = $state('');
	let paused = $state(false);
	let follow = $state(true);
	let box;

	async function poll() {
		if (paused) return;
		try {
			const data = await api(`/hosts/${hostId}/servers/${server}/logs${offset === null ? '?lines=500' : `?offset=${offset}`}`);
			error = '';
			file = data.file ?? '';
			if (data.reset) lines = [];
			if (data.text) {
				const fresh = data.text.replace(/\n$/, '').split('\n');
				lines = [...lines, ...fresh].slice(-3000);
				if (follow) {
					await tick();
					box?.scrollTo(0, box.scrollHeight);
				}
			}
			offset = data.offset;
		} catch (e) {
			error = e.message;
		}
	}

	onMount(() => {
		poll();
		const timer = setInterval(poll, 2000);
		return () => clearInterval(timer);
	});

	const visible = $derived(filter ? lines.filter((l) => l.toLowerCase().includes(filter.toLowerCase())) : lines);
	const kind = (line) =>
		/error|couldn't|failed|warning/i.test(line) ? 'bad' : /connected|entered the game|: /.test(line) ? 'chat' : '';
</script>

<div class="row bar">
	<input placeholder="Filter lines…" bind:value={filter} style="max-width: 280px" />
	<label class="check"><input type="checkbox" bind:checked={follow} /> follow</label>
	<button onclick={() => (paused = !paused)}>{paused ? 'Resume' : 'Pause'}</button>
	<button onclick={() => (lines = [])}>Clear</button>
	<span class="spacer"></span>
	<span class="muted small">{file ? `state/${server}/logs/${file}` : 'no log yet'} · updates every 2 s</span>
</div>
{#if error}<p class="error">{error}</p>{/if}
<pre class="live" bind:this={box}>{#each visible as line}<span class={kind(line)}>{line}
</span>{/each}</pre>

<style>
	.bar {
		margin-bottom: 8px;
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
	.live {
		background: var(--bg);
		border: 1px solid var(--line);
		color: var(--text);
		border-radius: var(--radius);
		padding: 12px;
		height: 62vh;
		overflow: auto;
		font-size: 12.5px;
		line-height: 1.45;
		margin: 0;
	}
	.live .bad {
		color: var(--bad);
	}
	.live .chat {
		color: var(--accent);
	}
	.small {
		font-size: 12px;
	}
</style>
