<script>
	let { title, milestone, items } = $props();
</script>

<h1>{title}</h1>
<p class="sub">Coming in milestone {milestone}.</p>
<div class="card">
	<ul>
		{#each items as item}<li>{item}</li>{/each}
	</ul>
</div>
