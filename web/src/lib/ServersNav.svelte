<script>
	import { page } from '$app/state';

	const links = [
		{ href: '/servers', label: 'Servers', exact: true },
		{ href: '/servers/templates', label: 'Templates' },
		{ href: '/servers/layer/global', label: 'Shared settings', match: '/servers/layer' },
		{ href: '/servers/files', label: 'Mod files' },
		{ href: '/servers/import', label: 'Import' }
	];
	const active = (l) =>
		l.exact ? page.url.pathname === l.href : page.url.pathname.startsWith(l.match ?? l.href);
</script>

<nav class="subnav">
	{#each links as l}<a href={l.href} class:active={active(l)}>{l.label}</a>{/each}
</nav>

<style>
	.subnav {
		display: flex;
		gap: 4px;
		border-bottom: 1px solid var(--line);
		margin-bottom: 18px;
		flex-wrap: wrap;
	}
	.subnav a {
		padding: 8px 12px;
		color: var(--muted);
		text-decoration: none;
		border-bottom: 2px solid transparent;
		margin-bottom: -1px;
	}
	.subnav a.active {
		color: var(--text);
		border-bottom-color: var(--accent);
	}
</style>
