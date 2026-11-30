// 把后端返回的 markdown 表格文本转成 HTML（只处理表格，够用）
export function mdTableToHtml(md) {
  const lines = md.split('\n').filter(l => l.trim().startsWith('|'))
  if (lines.length < 2) return ''
  const cells = l => l.trim().replace(/^\||\|$/g, '').split('|').map(c => c.trim())
  const th = cells(lines[0])
  const rows = lines.slice(2).map(cells)  // 第2行是分隔线
  const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  return (
    '<table><tr>' + th.map(c => `<th>${esc(c)}</th>`).join('') + '</tr>' +
    rows.map(r => '<tr>' + th.map((_, i) => `<td>${esc(r[i] ?? '')}</td>`).join('') + '</tr>').join('') +
    '</table>'
  )
}
