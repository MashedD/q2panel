<script>
	import { tick } from 'svelte';
	import { api } from '$lib/api.js';

	let { hostId, server } = $props();

	let command = $state('');
	let entries = $state([]);
	let history = $state([]);
	let cursor = $state(-1);
	let busy = $state(false);
	let box;

	const quick = [
		['status', 'Players with IPs and pings'],
		['serverinfo', 'Server cvars visible to clients'],
		['sv mvd_status', 'MVD recording status'],
		['dumpuser', 'Userinfo of a player (add the slot number)']
	];

	async function send(text = command) {
		text = text.trim();
		if (!text || busy) return;
		busy = true;
		history = [text, ...history.filter((h) => h !== text)].slice(0, 50);
		cursor = -1;
		command = '';
		const entry = { command: text, output: '', error: '' };
		entries = [...entries, entry];
		try {
			entry.output = (await api(`/hosts/${hostId}/servers/${server}/rcon`, { method: 'POST', body: { command: text } })).output;
		} catch (e) {
			entry.error = e.message;
		}
		entries = [...entries];
		busy = false;
		await tick();
		box?.scrollTo(0, box.scrollHeight);
	}

	function keys(e) {
		if (e.key === 'ArrowUp' && history.length) {
			cursor = Math.min(cursor + 1, history.length - 1);
			command = history[cursor];
			e.preventDefault();
		} else if (e.key === 'ArrowDown') {
			cursor = Math.max(cursor - 1, -1);
			command = cursor < 0 ? '' : history[cursor];
			e.preventDefault();
		}
	}
</script>

<p class="muted">
	Runs commands with the server's rcon password (read on the VPS, never sent to the browser). Examples:
	<code>gamemap q2dm1</code>, <code>say Restart in 5 minutes</code>, <code>kick 3</code>, <code>set g_vote_time 45</code>.
	Settings changed here are lost on restart; make permanent changes in Settings.
</p>
<div class="row quick">
	{#each quick as [cmd, title]}<button onclick={() => (cmd === 'dumpuser' ? (command = 'dumpuser ') : send(cmd))} {title}>{cmd}</button>{/each}
</div>
<pre class="console" bind:this={box}>{#each entries as e}<span class="cmd">] {e.command}
</span>{#if e.error}<span class="err">{e.error}
</span>{:else}{e.output}{/if}{/each}{#if !entries.length}<span class="muted">Output appears here.</span>{/if}</pre>
<form class="row" onsubmit={(e) => { e.preventDefault(); send(); }}>
	<input class="input" placeholder="rcon command (↑/↓ for history)" bind:value={command} onkeydown={keys} disabled={busy} spellcheck="false" />
	<button class="primary" type="submit" disabled={busy || !command.trim()}>Send</button>
</form>

<style>
	.quick {
		margin-bottom: 8px;
	}
	.console {
		background: var(--bg);
		border: 1px solid var(--line);
		color: var(--text);
		border-radius: var(--radius);
		padding: 12px;
		height: 50vh;
		overflow: auto;
		font-size: 12.5px;
		margin: 0 0 8px;
		white-space: pre-wrap;
	}
	.console .cmd {
		color: var(--warn);
	}
	.console .err {
		color: var(--bad);
	}
	.input {
		font-family: ui-monospace, monospace;
		flex: 1;
	}
	form {
		flex-wrap: nowrap;
	}
</style>
