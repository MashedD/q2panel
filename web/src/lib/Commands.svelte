<script>
	// Edits the extra console commands of one layer, one per line.
	import { api } from '$lib/api.js';

	let { kind, refId = '', commands, onchange } = $props();

	const toText = (list, when) => list.filter((c) => (c.when === 'pre') === (when === 'pre')).map((c) => c.text).join('\n');
	let pre = $state('');
	let post = $state('');
	let error = $state('');
	let saved = $state(false);

	$effect(() => {
		pre = toText(commands, 'pre');
		post = toText(commands, 'post');
	});

	async function save() {
		error = '';
		saved = false;
		const lines = (text, when) => text.split('\n').map((t) => t.trim()).filter(Boolean).map((text) => ({ text, when }));
		try {
			const path = `/layers/${kind}${refId !== '' ? '/' + refId : ''}/commands`;
			await api(path, { method: 'PUT', body: { commands: [...lines(pre, 'pre'), ...lines(post, 'post')] } });
			saved = true;
			await onchange?.();
		} catch (e) {
			error = e.message;
		}
	}
</script>

<div class="card cmds">
	<label>Run before the cvars (typically <code>exec configs/defaults.cfg</code>)
		<textarea rows="3" bind:value={pre} spellcheck="false"></textarea>
	</label>
	<label>Run after the cvars
		<textarea rows="8" bind:value={post} spellcheck="false"></textarea>
	</label>
	<div class="row">
		<button class="primary" onclick={save}>Save commands</button>
		{#if saved}<span class="ok">Saved.</span>{/if}
		{#if error}<span class="error">{error}</span>{/if}
	</div>
</div>

<style>
	.cmds {
		display: flex;
		flex-direction: column;
		gap: 10px;
	}
	textarea {
		font-family: ui-monospace, monospace;
		font-size: 13px;
	}
</style>
