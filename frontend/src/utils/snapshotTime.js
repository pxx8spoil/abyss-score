export function formatSnapshotTime(value) {
  if (!value) return ''
  const text = String(value).replace('T', ' ').replace('Z', '')
  return text.length >= 16 ? text.slice(0, 16) : text
}

export function snapshotTimeText(round) {
  if (!round || !round.snapshot_at) return ''
  const settled = formatSnapshotTime(round.snapshot_at)
  const edited = formatSnapshotTime(round.snapshot_edited_at)
  if (!edited || edited === settled) return `结算于 ${settled}`
  return `结算于 ${settled}，最后编辑于 ${edited}`
}
