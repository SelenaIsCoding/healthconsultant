function limitation(row) {
  if (!row.date) return '日期未知'
  if (!row.unit) return '单位未知'
  if (!Number.isInteger(row.source?.page) || row.source.page < 1) return '来源页码未知'
  if (!/^-?\d+(?:\.\d+)?$/.test(row.value)) return '数值含比较符或格式不明确'
  if (!row.comparable) return '该指标或单位不支持直接比较'
}

export function compareReports(metrics, ids) {
  const groups = new Map()
  const separate = []
  const series = []
  for (const row of metrics) {
    if (!ids.includes(row.file_id)) continue
    const reason = limitation(row)
    if (reason) {
      separate.push({...row, reason})
      continue
    }
    const key = JSON.stringify([row.name, row.unit])
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key).push(row)
  }
  for (const rows of groups.values()) {
    const dates = new Set(rows.map(row => row.date))
    const files = new Set(rows.map(row => row.file_id))
    if (files.size < 2 || dates.size !== rows.length) {
      const reason = files.size < 2 ? '其他报告缺少同名同单位的可比值' : '同日有多项记录，时序不明确'
      separate.push(...rows.map(row => ({...row, reason})))
    } else {
      series.push(rows.sort((a,b) => a.date.localeCompare(b.date)))
    }
  }
  return {series, separate}
}
