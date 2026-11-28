<script>
	import { page } from '$app/state';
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
		<div class="brand">Q2 <span>Panel</span></div>
		<nav>
			{#each nav as item}
				<a href={item.href} class:active={page.url.pathname.startsWith(item.href)}>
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
		background: var(--panel);
		border-right: 1px solid var(--line);
		padding: 18px 12px;
		position: sticky;
		top: 0;
		height: 100vh;
		box-sizing: border-box;
	}
	.brand {
		font-weight: 800;
		font-size: 20px;
		letter-spacing: 0.04em;
		padding: 0 10px 18px;
		color: var(--accent);
	}
	.brand span {
		color: var(--text);
		font-weight: 500;
	}
	nav {
		display: flex;
		flex-direction: column;
		gap: 2px;
	}
	nav a {
		display: flex;
		gap: 10px;
		align-items: center;
		padding: 9px 10px;
		border-radius: 8px;
		color: var(--muted);
		text-decoration: none;
	}
	nav a:hover {
		background: var(--hover);
		color: var(--text);
	}
	nav a.active {
		background: var(--accent-soft);
		color: var(--text);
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
