import test from 'node:test'
import assert from 'node:assert/strict'
import { selectableSkills, reselectReports } from '../src/state/skills.js'

test('selection respects server disposition and rollout controls', () => {
  const entries = [
    {name:'report-analysis',origin:'official',enabled:true},
    {name:'skill-creator',origin:'official',enabled:true},
    {name:'weekly-review',origin:'user',enabled:true},
    {name:'requires-composition',origin:'user',enabled:true,selectable:false},
    {name:'disabled',origin:'official',enabled:false}
  ]
  assert.deepEqual(selectableSkills(entries,{enabled:false}), [])
  assert.deepEqual(selectableSkills(entries,{enabled:true}), entries.slice(0,1))
  assert.deepEqual(selectableSkills(entries,{enabled:true,creator:true}), entries.slice(0,3))
})

test('resume only adds approved attachments, preserving the independent draft', () => {
  const files = ['original','other','draft'].map(file_id=>({file_id,status:'ready'}))
  const draft = [files[2]]
  assert.deepEqual(reselectReports(draft, files, ['original','draft']), [files[2],files[0]])
  assert.deepEqual(reselectReports(draft,files,[]),[files[2]])
  files[0].status='needs_confirmation'
  assert.deepEqual(reselectReports(draft,files,['original']),[files[2]])
})
