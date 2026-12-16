const states = {active: '进行中', paused: '已暂停', completed: '已完成', pending: '待完成'}
const dependencies = item => item.depends_on.map(i => i + 1).sort((a,b) => a - b).join('、') || '无'
const permission = cloud => cloud ? '允许云端处理' : '仅保存'

export function planChanges(before, after) {
  if (!before) return []
  const lines = []
  function change(label, from, to) {
    if (from !== to) lines.push(`${label}从 ${from} 改为 ${to}`)
  }
  change('目标', before.goal, after.goal)
  change('状态', states[before.status], states[after.status])
  change('授权', permission(before.cloud), permission(after.cloud))
  change('待决问题', before.questions.join('、') || '无', after.questions.join('、') || '无')
  for (let i = 0; i < Math.max(before.items.length, after.items.length); i++) {
    const old = before.items[i]
    const next = after.items[i]
    const label = `里程碑 ${i + 1}`
    if (!old) lines.push(`新增${label}「${next.title}」`)
    else if (!next) lines.push(`移除${label}「${old.title}」`)
    else {
      change(label, old.title, next.title)
      change(label + ' 的状态', states[old.status], states[next.status])
      change(label + ' 的依赖', dependencies(old), dependencies(next))
    }
  }
  return lines
}
