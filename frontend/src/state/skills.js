export function trigger(text, inputType) {
  if (!['insertText','insertCompositionText','deleteContentBackward'].includes(inputType)) return null
  const match = text.match(/(?:^|\s)([$/])([^\s/$]*)$/u)
  if (!match || /^\d/.test(match[2])) return null
  return { command:match[1], query:match[2], start:text.length-match[2].length-1, end:text.length }
}
export function keyAction(event, open) {
  if (event.isComposing || event.keyCode===229 || event.shiftKey || event.ctrlKey || event.metaKey) return null
  if (!open) return event.key==='Enter' ? 'send' : null
  return ({Enter:'choose', ArrowDown:'next', ArrowUp:'previous', Escape:'close'})[event.key]
}
export function toggle(ids,id,max) {
  if (ids.includes(id)) return ids.filter(k=>k!==id)
  return max===1 ? [id] : ids.length>=max ? ids : [...ids,id]
}
export function mergeStep(steps,event) {
  const i=steps.findIndex(s=>(s.step_id||s.step)===(event.step_id||event.step))
  if (i<0) steps.push(event)
  else if (event.seq==null || event.seq>steps[i].seq) steps[i]=event
}
export const statuses={running:'执行中',paused:'已暂停',waiting_input:'等待补充',waiting_review:'等待专业审核',waiting_confirmation:'等待确认',failed:'未完成',completed:'已完成',escalated:'紧急处理',cancelled:'已退出'}

export function selectableSkills(entries, caps) {
  if (!caps.enabled) return []
  return entries.filter(item => item.enabled && item.selectable !== false &&
    (caps.creator || (item.origin === 'official' && item.name !== 'skill-creator')))
}

export function reselectReports(draft, files, required) {
  const chosen = new Set(draft.map(file => file.file_id))
  return [...draft, ...files.filter(file => file.status === 'ready' &&
    required.includes(file.file_id) && !chosen.has(file.file_id))]
}
