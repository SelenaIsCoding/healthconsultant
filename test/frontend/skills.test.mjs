import test from 'node:test'
import assert from 'node:assert/strict'
import { trigger, mergeStep, toggle, keyAction } from '../../frontend/src/state/skills.js'

test('commands respect word boundaries, IME, paste and amounts',()=>{
  assert.equal(trigger('查看 $报告','insertText').query,'报告')
  for(const [s,type] of [['$报告','insertFromPaste'],['a/b','insertText'],['$100','insertText'],['/tmp/a','insertText']]) assert.equal(trigger(s,type),null)
  assert.equal(keyAction({key:'Enter',isComposing:true},true),null)
  assert.equal(keyAction({key:'Enter'},true),'choose')
  assert.equal(keyAction({key:'Escape'},true),'close')
})
test('steps and drafts preserve independent calls and ignore late events',()=>{
  const steps=[]
  for(const [step_id,seq] of [['a',2],['b',4],['a',1]]) mergeStep(steps,{step:'decide',step_id,seq})
  mergeStep(steps,{step:'route'})
  mergeStep(steps,{step:'route'})
  assert.deepEqual(steps.map(s=>s.seq),[2,4,undefined])
  assert.deepEqual(toggle(['a','b'],'b',3),['a'])
  assert.deepEqual(toggle(['a'],'b',1),['b'])
})
