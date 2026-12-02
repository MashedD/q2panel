<script>
	import { page } from '$app/state';
	import { assets } from '$app/paths';
	import '../app.css';

	let { children } = $props();

	const nav = [
		{ href: '/status', label: 'Status', icon: '◉' },
		{ href: '/servers', label: 'Servers', icon: '▦' },
		{ href: '/hosts', label: 'Hosts', icon: '⌂' },
		{ href: '/files', label: 'File server', icon: '⇩' },
		{ href: '/demos', label: 'Demos', icon: '▶' },
		{ href: '/deploy', label: 'Deploy', icon: '⇪' },
		{ href: '/updates', label: 'Updates', icon: '↻' }
	];
</script>

<div class="shell">
	<aside>
		<div class="brand">
			<img src="{assets}/favicon.svg" alt="" width="32" height="32" />
			Q2 Panel
		</div>
		<nav>
			{#each nav as item}
				<a
					href={item.href}
					class:active={page.url.pathname === item.href || page.url.pathname.startsWith(item.href + '/')}
					aria-current={page.url.pathname === item.href ? 'page' : undefined}
				>
					<span class="icon" aria-hidden="true">{item.icon}</span>{item.label}
				</a>
			{/each}
		</nav>
	</aside>
	<main>
		{@render children()}
	</main>
</div>

<style>
	.shell {
		display: grid;
		grid-template-columns: 220px 1fr;
		min-height: 100vh;
	}
	aside {
		background: linear-gradient(180deg, var(--panel), var(--bg));
		border-right: 1px solid var(--line);
		padding: 18px 12px;
		position: sticky;
		top: 0;
		height: 100vh;
		overflow-y: auto;
		box-sizing: border-box;
	}
	.brand {
		display: flex;
		align-items: center;
		gap: 10px;
		font: bold 20px var(--mono);
		text-transform: uppercase;
		letter-spacing: 0.04em;
		padding: 8px;
		margin-bottom: 16px;
		border: 1px solid var(--line);
		background: var(--steel);
		box-shadow: var(--bevel);
		color: var(--accent);
	}
	nav {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}
	nav a {
		display: flex;
		gap: 10px;
		align-items: center;
		padding: 9px 10px;
		border: 1px solid transparent;
		border-radius: var(--radius);
		color: var(--muted);
		text-decoration: none;
	}
	nav a:hover {
		background: var(--hover);
		color: var(--text);
	}
	nav a.active {
		background: var(--accent-soft);
		border-color: var(--line);
		border-inline-start: 3px solid var(--accent-edge);
		padding-inline-start: 8px;
		color: var(--accent);
	}
	.icon {
		width: 18px;
		text-align: center;
		color: var(--accent);
	}
	main {
		padding: 24px 32px;
		min-width: 0;
	}
	@media (max-width: 760px) {
		.shell {
			grid-template-columns: 1fr;
		}
		aside {
			position: static;
			height: auto;
			border-right: 0;
			border-bottom: 1px solid var(--line);
		}
		nav {
			flex-direction: row;
			flex-wrap: wrap;
		}
		main {
			padding: 16px;
		}
	}
</style>
