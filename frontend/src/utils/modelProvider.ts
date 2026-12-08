/** Resolve provider key for an OmniRoute-style model id. */
export function modelProvider(
  id: string,
  ownedBy?: string | null,
): string {
  const raw = (id || '').trim()
  if (!raw) return 'other'
  if (raw.startsWith('local/') || raw.startsWith('litellm/')) return 'local'
  const owned = (ownedBy || '').trim()
  if (owned) return owned
  if (raw.includes('/')) return raw.split('/')[0] || 'other'
  return 'local'
}

export function groupByProvider<T extends { id: string; owned_by?: string | null }>(
  items: T[],
): Array<{ provider: string; items: T[] }> {
  const map = new Map<string, T[]>()
  for (const item of items) {
    const p = modelProvider(item.id, item.owned_by)
    const list = map.get(p)
    if (list) list.push(item)
    else map.set(p, [item])
  }
  return [...map.entries()]
    .sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]))
    .map(([provider, grouped]) => ({ provider, items: grouped }))
}
