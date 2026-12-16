import test from 'node:test'
import assert from 'node:assert/strict'
import { planChanges } from '../src/state/plans.js'

const before = {
  goal: '运动', status: 'active', cloud: false, questions: ['何时复盘？'],
  items: [{ title: '记录', status: 'pending', depends_on: [], available: true },
          { title: '复盘', status: 'pending', depends_on: [0], available: false }]
}

test('plan preview ignores server availability but reports removed dependencies', () => {
  const after = {...before, items: before.items.map(({available, ...item}) => item)}
  assert.deepEqual(planChanges(before, after), [])
  after.items[1].depends_on = []
  assert.deepEqual(planChanges(before, after), ['里程碑 2 的依赖从 1 改为 无'])
})

test('preview exposes authorization, question, goal, completion and removal changes', () => {
  const after = {...before, cloud:true, goal:'散步', questions:[], items:[{...before.items[0],status:'completed'}]}
  const changes = planChanges(before, after)
  for (const word of ['允许云端处理','何时复盘？','散步','已完成','移除里程碑 2']) {
    assert.ok(changes.some(line => line.includes(word)))
  }
})
