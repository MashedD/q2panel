export class ApiError extends Error {}

export async function api(path, { method = 'GET', body } = {}) {
	const response = await fetch(`/api${path}`, {
		method,
		headers: body ? { 'Content-Type': 'application/json' } : {},
		body: body ? JSON.stringify(body) : undefined
	});
	const data = await response.json().catch(() => ({}));
	if (!response.ok) {
		const detail = Array.isArray(data.detail)
			? data.detail.map((d) => `${d.loc?.at(-1)}: ${d.msg}`).join(', ')
			: data.detail;
		throw new ApiError(detail || `HTTP ${response.status}`);
	}
	return data;
}

export function bytes(n) {
	if (!n && n !== 0) return '–';
	const units = ['B', 'KB', 'MB', 'GB', 'TB'];
	let i = 0;
	while (n >= 1024 && i < units.length - 1) {
		n /= 1024;
		i++;
	}
	return `${n.toFixed(i ? 1 : 0)} ${units[i]}`;
}
